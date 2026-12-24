"""Recognise text in images and scanned PDFs; describe what an image shows (V2.22.8.0).

Text recognition uses Apple Vision (VNRecognizeTextRequest) through pyobjc: it ships with
macOS, needs no model download and runs outside Ollama, so it does not compete with the 4B
model for memory. Describing an image (a photo, a chart) is a separate step that sends the
image to the configured Ollama model, which can see images (qwen3.5 reports "vision").

Two recognition passes are merged: English first (it reads Latin text, digits and punctuation
more accurately) and Simplified Chinese, whose lines replace the English ones only where they
contain Chinese characters. Results are cached by file content under .agent_state/ocr, so a
follow-up question about the same image does not recognise it again.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import importlib.util
import io
import json
import re
import sys
from pathlib import Path
from typing import Any

ENGINE = "apple_vision"
ENGINE_VERSION = "vision-1"
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".heic", ".heif", ".tif", ".tiff", ".bmp", ".webp", ".gif"}
PDF_SUFFIX = ".pdf"
_MAX_PAGES = 20
_MAX_SIDE = 4000
_DESCRIBE_SIDE = 1280
_PAGE_CHARS = 6000
_TOTAL_CHARS = 14000
_MAX_BYTES = 50_000_000
# An image whose recognised text is shorter than this is treated as a photo: the system
# describes what it shows instead of (or as well as) quoting its text.
PHOTO_TEXT_THRESHOLD = 30
_TEXT_LAYER_MIN = 20
_CJK = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]")
_FULL_WIDTH = str.maketrans({"（": "(", "）": ")", "，": ",", "：": ":", "；": ";", "！": "!", "？": "?"})


def available() -> bool:
    """True when Apple Vision can be called from this Python."""
    return sys.platform == "darwin" and importlib.util.find_spec("Vision") is not None \
        and importlib.util.find_spec("Quartz") is not None


def is_visual(path: Path | str) -> bool:
    suffix = Path(str(path)).suffix.lower()
    return suffix in IMAGE_SUFFIXES or suffix == PDF_SUFFIX


def _cache_dir() -> Path:
    from ..agent_config_paths import get_agent_workspace
    return get_agent_workspace() / ".agent_state" / "ocr"


def _digest(path: Path, extra: str = "") -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            hasher.update(chunk)
    hasher.update(f"|{ENGINE_VERSION}|{extra}".encode())
    return hasher.hexdigest()


def _cache_get(key: str) -> dict[str, Any] | None:
    try:
        return json.loads((_cache_dir() / f"{key}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _cache_put(key: str, value: dict[str, Any]) -> None:
    try:
        directory = _cache_dir()
        directory.mkdir(parents=True, exist_ok=True)
        temp = directory / f"{key}.tmp"
        temp.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
        temp.replace(directory / f"{key}.json")
    except OSError:
        pass


# ---------------------------------------------------------------- Apple Vision

def _cgimage_from_source(source: Any, max_side: int) -> Any:
    import Quartz
    if source is None:
        raise ValueError("The image could not be opened (unsupported or damaged file).")
    options = {
        Quartz.kCGImageSourceCreateThumbnailFromImageAlways: True,
        Quartz.kCGImageSourceCreateThumbnailWithTransform: True,
        Quartz.kCGImageSourceThumbnailMaxPixelSize: max_side,
    }
    image = Quartz.CGImageSourceCreateThumbnailAtIndex(source, 0, options)
    if image is None:
        raise ValueError("The image could not be decoded.")
    return image


def _cgimage_from_file(path: Path, max_side: int = _MAX_SIDE) -> Any:
    import Quartz
    from Foundation import NSURL
    return _cgimage_from_source(Quartz.CGImageSourceCreateWithURL(NSURL.fileURLWithPath_(str(path)), None), max_side)


def _cgimage_from_bytes(data: bytes, max_side: int = _MAX_SIDE) -> Any:
    import Quartz
    from Foundation import NSData
    blob = NSData.dataWithBytes_length_(data, len(data))
    return _cgimage_from_source(Quartz.CGImageSourceCreateWithData(blob, None), max_side)


def _observations(image: Any, languages: list[str]) -> list[dict[str, Any]]:
    import Vision
    request = Vision.VNRecognizeTextRequest.alloc().init()
    request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
    request.setUsesLanguageCorrection_(True)
    request.setRecognitionLanguages_(languages)
    handler = Vision.VNImageRequestHandler.alloc().initWithCGImage_options_(image, None)
    ok, error = handler.performRequests_error_([request], None)
    if not ok:
        raise ValueError(f"Text recognition failed: {error}")
    items = []
    for observation in request.results() or []:
        candidates = observation.topCandidates_(1)
        if not candidates:
            continue
        candidate = candidates[0]
        box = observation.boundingBox()
        text = str(candidate.string()).strip()
        if not text:
            continue
        # Vision's origin is bottom-left; store top-left, as a reader looks at the page.
        items.append({"text": text, "confidence": round(float(candidate.confidence()), 2),
                      "x": float(box.origin.x), "y": float(1 - box.origin.y - box.size.height),
                      "w": float(box.size.width), "h": float(box.size.height)})
    return items


def _overlap(a: dict[str, Any], b: dict[str, Any]) -> float:
    width = min(a["x"] + a["w"], b["x"] + b["w"]) - max(a["x"], b["x"])
    height = min(a["y"] + a["h"], b["y"] + b["h"]) - max(a["y"], b["y"])
    if width <= 0 or height <= 0:
        return 0.0
    smaller = min(a["w"] * a["h"], b["w"] * b["h"]) or 1e-9
    return width * height / smaller


def merge_passes(english: list[dict[str, Any]], chinese: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """English lines, except where the Chinese pass found Chinese characters in the same place."""
    cjk = [item for item in chinese if _CJK.search(item["text"])]
    kept = [item for item in english if not any(_overlap(item, other) > 0.3 for other in cjk)]
    merged = kept + [dict(item, text=item["text"]) for item in cjk]
    return sorted(merged, key=lambda item: (round(item["y"], 3), item["x"]))


def rows_from_items(items: list[dict[str, Any]]) -> list[str]:
    """Reading order: group boxes into rows by height, left to right; a wide gap becomes ' | '
    so a table's columns stay apart (Thickness | 7.5mil)."""
    rows: list[list[dict[str, Any]]] = []
    for item in sorted(items, key=lambda value: value["y"] + value["h"] / 2):
        centre = item["y"] + item["h"] / 2
        if rows:
            last = rows[-1]
            mean_centre = sum(v["y"] + v["h"] / 2 for v in last) / len(last)
            mean_height = sum(v["h"] for v in last) / len(last)
            if abs(centre - mean_centre) <= max(mean_height, item["h"]) * 0.5:
                last.append(item)
                continue
        rows.append([item])
    lines = []
    for row in rows:
        row.sort(key=lambda value: value["x"])
        height = sum(v["h"] for v in row) / len(row)
        text = row[0]["text"]
        for previous, current in zip(row, row[1:]):
            gap = current["x"] - (previous["x"] + previous["w"])
            text += (" | " if gap > height * 1.5 else " ") + current["text"]
        lines.append(text)
    return lines


def recognise_image(image: Any) -> dict[str, Any]:
    english = _observations(image, ["en-US", "zh-Hans"])
    chinese = _observations(image, ["zh-Hans", "en-US"])
    items = merge_passes(english, chinese)
    for item in items:
        if not _CJK.search(item["text"]):
            item["text"] = item["text"].translate(_FULL_WIDTH)
    lines = rows_from_items(items)
    return {"lines": lines, "text": "\n".join(lines),
            "low_confidence": sum(1 for item in items if item["confidence"] < 0.4),
            "boxes": [{"text": item["text"], "confidence": item["confidence"],
                       "box": [round(item["x"], 3), round(item["y"], 3), round(item["w"], 3), round(item["h"], 3)]}
                      for item in items][:300]}


# ---------------------------------------------------------------- files

def _pdf_pages(path: Path, pages: list[int] | None) -> list[dict[str, Any]]:
    from pypdf import PdfReader
    reader = PdfReader(str(path))
    if reader.is_encrypted:
        try:
            reader.decrypt("")
        except Exception as exc:
            raise ValueError("The PDF is password protected.") from exc
    count = len(reader.pages)
    wanted = sorted({p for p in (pages or []) if 1 <= p <= count}) or list(range(1, count + 1))
    result = []
    document = None
    for number in wanted[:_MAX_PAGES]:
        try:
            layer = (reader.pages[number - 1].extract_text() or "").strip()
        except Exception:
            layer = ""
        if len(layer) >= _TEXT_LAYER_MIN:
            result.append({"page": number, "source": "text_layer", "text": layer, "lines": layer.splitlines()})
            continue
        if importlib.util.find_spec("pypdfium2") is None:
            raise ValueError("pypdfium2 is needed to read scanned PDF pages; install it on the Tools page.")
        import pypdfium2 as pdfium
        document = document or pdfium.PdfDocument(str(path))
        bitmap = document[number - 1].render(scale=2).to_pil()
        buffer = io.BytesIO()
        bitmap.save(buffer, format="PNG")
        recognised = recognise_image(_cgimage_from_bytes(buffer.getvalue()))
        result.append({"page": number, "source": "ocr", **recognised})
    return [{"page_count": count}] + result


def recognise_file(path: Path, pages: list[int] | None = None) -> dict[str, Any]:
    """Text of an image or a PDF (text layer where there is one, OCR elsewhere). Cached."""
    path = Path(path)
    suffix = path.suffix.lower()
    if not path.is_file():
        raise ValueError("File does not exist.")
    if not is_visual(path):
        raise ValueError("Not an image or PDF; read text files with workspace_read.")
    if path.stat().st_size > _MAX_BYTES:
        raise ValueError("File exceeds the 50 MB recognition limit.")
    if not available():
        raise ValueError("Text recognition needs macOS with pyobjc-framework-Vision installed (Tools page → OCR).")
    key = _digest(path, f"pages={sorted(pages) if pages else 'all'}")
    cached = _cache_get(key)
    if cached:
        return cached
    if suffix == PDF_SUFFIX:
        pages_out = _pdf_pages(path, pages)
        page_count = pages_out.pop(0)["page_count"]
        kind = "pdf"
    else:
        image = _cgimage_from_file(path)
        pages_out = [{"page": 1, "source": "ocr", **recognise_image(image)}]
        page_count = 1
        kind = "image"
    char_count = sum(len(re.sub(r"\s", "", page.get("text", ""))) for page in pages_out)
    result = {"engine": ENGINE, "kind": kind, "page_count": page_count, "pages": pages_out,
              "char_count": char_count, "photo_like": kind == "image" and char_count < PHOTO_TEXT_THRESHOLD}
    _cache_put(key, result)
    return result


def extract_text(file_manager: Any, path: str, pages: Any = None) -> dict[str, Any]:
    """Tool result: the recognised text per page, in reading order, within a size budget."""
    target = file_manager.resolve(path)
    wanted = [int(p) for p in pages if str(p).isdigit()] if isinstance(pages, list) else None
    result = recognise_file(target, wanted)
    shown, truncated, out_pages = 0, False, []
    for page in result["pages"]:
        text = page.get("text", "")
        if len(text) > _PAGE_CHARS:
            text, truncated = text[:_PAGE_CHARS] + " …", True
        if shown + len(text) > _TOTAL_CHARS:
            text, truncated = text[: max(0, _TOTAL_CHARS - shown)] + " …", True
        shown += len(text)
        entry = {"page": page["page"], "source": page["source"], "text": text}
        if page.get("low_confidence"):
            entry["low_confidence_lines"] = page["low_confidence"]
        out_pages.append(entry)
        if shown >= _TOTAL_CHARS:
            break
    response: dict[str, Any] = {"path": path, "engine": ENGINE, "kind": result["kind"],
                                "page_count": result["page_count"], "pages": out_pages,
                                "char_count": result["char_count"]}
    if result["char_count"] == 0:
        response["note"] = ("No text was recognised. If the image is a photo or a chart, call image_describe "
                            "to see what it shows. 未识别到文字。")
    elif result.get("photo_like"):
        response["note"] = ("Very little text: this looks like a photo or a graphic; image_describe tells what it shows. "
                            "Columns that were far apart are joined with ' | '.")
    else:
        response["note"] = ("Recognised text in reading order. Columns that were far apart are joined with ' | ' "
                            "(a table row reads 'name | value'). Check numbers on low-confidence lines before using them."
                            + (" PARTIAL: some text was cut off; pass pages=[n] to read more." if truncated else ""))
    return response


# ---------------------------------------------------------------- describing an image

DESCRIBE_SYSTEM = (
    "You look at one image and describe it for a user who cannot see it. Say what it is (a photo, a document, a "
    "table, a chart, a screenshot), the main objects and their colours and positions, and any text you can read. "
    "Quote text in the image exactly, in its own language. Be concrete and brief: 3-6 sentences. Do not guess brands, models or people's identities you cannot read from "
    "the image; say 'looks like' when unsure. Exact numbers come from the recognised text when it is given."
)


def image_jpeg_base64(path: Path, max_side: int = _DESCRIBE_SIDE) -> str:
    """The image (or a PDF's first page) as base64 JPEG, small enough for a 4B vision model."""
    import Quartz
    from Foundation import NSMutableData
    path = Path(path)
    if path.suffix.lower() == PDF_SUFFIX:
        import pypdfium2 as pdfium
        buffer = io.BytesIO()
        pdfium.PdfDocument(str(path))[0].render(scale=1.5).to_pil().save(buffer, format="PNG")
        image = _cgimage_from_bytes(buffer.getvalue(), max_side)
    else:
        image = _cgimage_from_file(path, max_side)
    data = NSMutableData.data()
    destination = Quartz.CGImageDestinationCreateWithData(data, "public.jpeg", 1, None)
    Quartz.CGImageDestinationAddImage(destination, image, {Quartz.kCGImageDestinationLossyCompressionQuality: 0.85})
    if not Quartz.CGImageDestinationFinalize(destination):
        raise ValueError("The image could not be prepared for the model.")
    return base64.b64encode(bytes(data)).decode("ascii")


async def _vision_call(model: str, system: str, prompt: str, image_b64: str) -> str:
    """One Ollama call with an image and no tools. Patched in tests."""
    import httpx
    from ..main import OLLAMA_BASE_URL, _ensure_ollama_model_runtime, _get_model_runtime_config
    from ..core.generation_profiles import apply_step
    from ..core.ollama_native import ollama_native_chat
    await _ensure_ollama_model_runtime(model)
    profile = _get_model_runtime_config(model)
    body: dict[str, Any] = {"model": model, "stream": True, "messages": [
        {"role": "system", "content": system},
        {"role": "user", "content": prompt, "images": [image_b64]},
    ]}
    apply_step(body, model, "qa_verdict", think=False)
    async with httpx.AsyncClient(timeout=httpx.Timeout(600.0, connect=10.0)) as client:
        payload = await ollama_native_chat(client, OLLAMA_BASE_URL, body, num_ctx=int(profile["num_ctx"]))
    return str(((payload.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()


async def describe_image(path: Path, model: str, question: str | None = None, *, language: str = "en") -> dict[str, Any]:
    """What the image shows, as the model sees it. Cached per file, question and model."""
    path = Path(path)
    if not path.is_file() or not is_visual(path):
        raise ValueError("image_describe reads an image or a PDF in the workspace.")
    if not available():
        raise ValueError("Describing images needs macOS with pyobjc-framework-Vision installed (Tools page → OCR).")
    key = _digest(path, f"describe|{model}|{language}|{question or ''}")
    cached = _cache_get(key)
    if cached:
        return cached
    recognised = ""
    try:
        recognised = recognise_file(path).get("pages", [{}])[0].get("text", "")[:2000]
    except ValueError:
        pass
    reply_language = "Chinese (Simplified)" if language.startswith("zh") else "English"
    prompt = (question.strip() if question and question.strip() else "Describe this image.") + \
        f"\nReply in {reply_language}."
    if recognised:
        prompt += "\nText recognised in the image by OCR (use it for exact words and numbers):\n" + recognised
    description = await _vision_call(model, DESCRIBE_SYSTEM, prompt, await asyncio.to_thread(image_jpeg_base64, path))
    result = {"path": path.name, "model": model, "description": description,
              "note": "This is the model's reading of the image, not text taken from it. Exact numbers: use ocr_extract_text."}
    if description:
        _cache_put(key, result)
    return result


# ---------------------------------------------------------------- chat context

async def context_text(path: Path, relative: str, model: str, *, language: str = "en",
                       budget: int = _TOTAL_CHARS) -> str:
    """Text that stands in for an image or a scanned document in a chat turn's context. V2.22.10.0: what is
    not shown (characters past the budget, pages past the 20-page limit) is said, with how to read it."""
    try:
        result = await asyncio.to_thread(recognise_file, path)
    except ValueError as exc:
        return f"[The file could not be read: {exc}]"
    parts: list[str] = []
    text = "\n\n".join(f"[page {page['page']}]\n{page.get('text', '')}" if result["page_count"] > 1 else page.get("text", "")
                       for page in result["pages"]).strip()
    if text:
        label = "text recognised by OCR" if any(page["source"] == "ocr" for page in result["pages"]) else "PDF text"
        shown = text[:budget]
        block = f"({label}, {result['char_count']} characters; columns far apart are joined with ' | ')\n{shown}"
        if len(text) > len(shown):
            block += (f"\n[Shown here: the first {len(shown):,} of {len(text):,} characters. Read the rest with "
                      f"read_document(path=\"{relative}\", part=2) and so on.]")
        if result["page_count"] > len(result["pages"]):
            block += (f"\n[Only pages 1–{len(result['pages'])} of {result['page_count']} were read. Read later pages "
                      f"with read_document(path=\"{relative}\", pages=[{len(result['pages']) + 1}, …]).]")
        parts.append(block)
    if result.get("photo_like") or not text:
        try:
            described = await describe_image(path, model, language=language)
            if described.get("description"):
                parts.append("(what the image shows, as the model sees it; not text from the image)\n" + described["description"])
        except Exception as exc:  # The model may be busy or unavailable; the OCR text still helps.
            parts.append(f"[The image could not be described: {type(exc).__name__}]")
    return "\n\n".join(parts) or "[No text was recognised in this file.]"


ATTACHMENT_NOTE = (
    "\n\nThe user attached an image or a scanned document; its recognised text (and, for a photo, what it shows) is "
    "given above. If the message asks for something specific (a document, a table, a translation, particular values), "
    "do that now with your tools; do not ask whether to start. Otherwise reply with a short summary of 3-5 sentences: what it is "
    "and its key facts and numbers, quoted from the recognised text in its own language (names, terms and values are not "
    "translated). Then offer what can be done next: turn it into a file (Word, PDF, Excel…), translate it, or pull out "
    "particular values. A file made from it keeps the recognised text's language unless the user asks for a translation. "
    "Never invent text or numbers that are not in the recognised text."
)


# ---------------------------------------------------------------- registration

def register_ocr_tools(manager: Any, file_manager: Any, *, model: str | None, effective_tools: set[str]) -> None:
    if not available():
        return
    try:
        from . import catalog
        if catalog.group_status("ocr")[0] != "ready":
            return
    except Exception:
        return
    page_schema = {"type": "array", "items": {"type": "integer", "minimum": 1}, "maxItems": _MAX_PAGES,
                   "description": "Optional 1-based page numbers of a PDF; default all pages (up to 20)."}
    if "ocr_extract_text" in effective_tools:
        manager.register(
            "ocr_extract_text",
            "Recognise the text in an image (PNG, JPG, HEIC, TIFF, WebP…) or a scanned PDF in the workspace. Returns the "
            "text of each page in reading order; columns of a table are joined with ' | '. Use it to turn a picture of a "
            "table into data (then write the CSV/Excel with your usual tools) or to read a scan. Read-only.",
            {"type": "object", "properties": {"path": {"type": "string"}, "pages": page_schema},
             "required": ["path"], "additionalProperties": False},
            lambda a: extract_text(file_manager, a["path"], a.get("pages")),
        )
    if "image_describe" in effective_tools and model:
        async def describe(a: dict[str, Any]) -> dict[str, Any]:
            from ..core import language as language_settings
            return await describe_image(file_manager.resolve(a["path"]), model, a.get("question"),
                                        language="zh" if language_settings.is_zh() else "en")
        manager.register(
            "image_describe",
            "Look at an image in the workspace and say what it shows (objects, scene, chart type), or answer a question "
            "about it. The answer is the model's reading, not recognised text: take exact words and numbers from "
            "ocr_extract_text. Read-only; takes tens of seconds.",
            {"type": "object", "properties": {"path": {"type": "string"},
                                               "question": {"type": "string", "description": "Optional question about the image."}},
             "required": ["path"], "additionalProperties": False},
            describe,
        )
