"""Image files: inspect them, and convert, resize or compress them (V2.22.12.0; the "Images" tool group had been
"planned" since 2.20).

This is about the image file, not what it shows: reading text in an image is OCR (ocr_extract_text,
read_document), saying what it shows is image_describe.

- image_inspect(path): format, size in pixels, file size, colour mode, transparency, frames, DPI, the EXIF
  orientation and a few EXIF facts (camera, date taken).
- image_convert(paths, format?, max_width?, max_height?, quality?, filename?): one or more images to PNG, JPEG,
  WebP, TIFF, BMP or GIF, optionally scaled down to fit (never enlarged) and compressed. The EXIF orientation is
  applied first, so a phone photo comes out upright; transparency becomes white for formats without it; colour
  profiles are kept where the format can carry them. Every output is opened again before it is reported.

HEIC/HEIF (iPhone photos) is read with pillow-heif when installed, otherwise with macOS's own `sips`.
Results go where the caller's FileScope says: a Chat's workspace (Download button) or a Project's artifacts.
"""
from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path
from typing import Any

FORMATS = {"png": "PNG", "jpg": "JPEG", "jpeg": "JPEG", "webp": "WEBP", "tiff": "TIFF", "tif": "TIFF",
           "bmp": "BMP", "gif": "GIF"}
SUFFIX = {"PNG": "png", "JPEG": "jpg", "WEBP": "webp", "TIFF": "tiff", "BMP": "bmp", "GIF": "gif"}
NO_ALPHA = {"JPEG", "BMP"}
HEIF_SUFFIXES = {".heic", ".heif", ".hif"}
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp", ".gif", ".avif", *HEIF_SUFFIXES}
MAX_FILES = 50
MAX_PIXELS = 120_000_000
_EXIF_TAGS = {271: "camera_make", 272: "camera_model", 306: "date_time", 36867: "date_taken", 305: "software"}


def available() -> bool:
    return importlib.util.find_spec("PIL") is not None


def _heif_plugin() -> bool:
    if importlib.util.find_spec("pillow_heif") is None:
        return False
    try:
        import pillow_heif
        pillow_heif.register_heif_opener()
        return True
    except Exception:
        return False


def _open(path: Path, workdir: Path) -> Any:
    """The image, opened with Pillow; HEIC through pillow-heif or, on macOS, sips."""
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = MAX_PIXELS
    if path.suffix.lower() in HEIF_SUFFIXES and not _heif_plugin():
        if sys.platform == "darwin" and shutil.which("sips"):
            converted = workdir / f"{path.stem}-{uuid.uuid4().hex[:6]}.png"
            run = subprocess.run(["sips", "-s", "format", "png", str(path), "--out", str(converted)],
                                 capture_output=True, text=True, timeout=120)
            if run.returncode != 0 or not converted.is_file():
                raise ValueError(f"{path.name} could not be read as HEIC: {(run.stderr or run.stdout).strip()[:200]}")
            path = converted
        else:
            raise ValueError("HEIC photos need the Python package pillow-heif (Tools → Python → Libraries).")
    try:
        image = Image.open(path)
        image.load()
    except Image.DecompressionBombError as exc:
        raise ValueError(f"{path.name} is larger than {MAX_PIXELS:,} pixels.") from exc
    except Exception as exc:
        raise ValueError(f"{path.name} is not an image Pillow can read ({type(exc).__name__}).") from exc
    return image


def inspect_image(path: Path) -> dict[str, Any]:
    from PIL import ExifTags
    with tempfile.TemporaryDirectory() as work:
        image = _open(path, Path(work))
        info: dict[str, Any] = {
            "format": image.format or path.suffix.lstrip(".").upper(),
            "width": image.width, "height": image.height,
            "megapixels": round(image.width * image.height / 1_000_000, 2),
            "mode": image.mode,
            "has_transparency": image.mode in {"RGBA", "LA", "PA"} or "transparency" in image.info,
            "frames": int(getattr(image, "n_frames", 1) or 1),
            "file_size": path.stat().st_size,
            "color_profile": bool(image.info.get("icc_profile")),
        }
        dpi = image.info.get("dpi")
        if dpi:
            info["dpi"] = [round(float(value)) for value in dpi][:2]
        try:
            exif = image.getexif()
        except Exception:
            exif = {}
        orientation = exif.get(0x0112) if exif else None
        if orientation and orientation != 1:
            info["exif_orientation"] = int(orientation)
            info["note"] = "The photo is stored rotated; image_convert turns it upright."
        facts = {}
        for tag, name in _EXIF_TAGS.items():
            value = exif.get(tag) if exif else None
            if value is None and exif and hasattr(exif, "get_ifd"):
                try:
                    value = exif.get_ifd(ExifTags.IFD.Exif).get(tag)
                except Exception:
                    value = None
            if value:
                facts[name] = str(value).strip("\x00 ")[:80]
        if facts:
            info["exif"] = facts
        image.close()
    return info


def _human(size: int) -> str:
    return f"{size / 1024:.0f} KB" if size < 1024 * 1024 else f"{size / 1024 / 1024:.1f} MB"


def convert_one(source: Path, target_dir: Path, fmt: str, *, max_width: int | None, max_height: int | None,
                quality: int, stem: str) -> dict[str, Any]:
    from PIL import Image, ImageOps
    with tempfile.TemporaryDirectory() as work:
        image = _open(source, Path(work))
        before = (image.width, image.height)
        icc = image.info.get("icc_profile")
        image = ImageOps.exif_transpose(image)
        if max_width or max_height:
            limit = (max_width or image.width, max_height or image.height)
            if image.width > limit[0] or image.height > limit[1]:
                image.thumbnail(limit, Image.Resampling.LANCZOS)
        if fmt in NO_ALPHA and (image.mode in {"RGBA", "LA", "P", "PA"} or "transparency" in image.info):
            rgba = image.convert("RGBA")
            flat = Image.new("RGB", rgba.size, (255, 255, 255))
            flat.paste(rgba, mask=rgba.getchannel("A"))
            image = flat
        elif fmt == "JPEG" and image.mode not in {"RGB", "L", "CMYK"}:
            image = image.convert("RGB")
        elif fmt == "GIF" and image.mode not in {"P", "L"}:
            image = image.convert("P", palette=Image.Palette.ADAPTIVE)
        target = target_dir / f"{stem}.{SUFFIX[fmt]}"
        options: dict[str, Any] = {}
        if fmt == "JPEG":
            options = {"quality": quality, "optimize": True, "progressive": True}
        elif fmt == "WEBP":
            options = {"quality": quality, "method": 4}
        elif fmt == "PNG":
            options = {"optimize": True}
        if icc and fmt in {"JPEG", "PNG", "WEBP", "TIFF"}:
            options["icc_profile"] = icc
        image.save(target, fmt, **options)
        image.close()
    with Image.open(target) as check:
        check.load()
        after = (check.width, check.height)
    return {"file": target, "from": f"{before[0]}×{before[1]}", "to": f"{after[0]}×{after[1]}",
            "size_before": source.stat().st_size, "size_after": target.stat().st_size}


# ---------------------------------------------------------------- tools

def _paths(args: dict[str, Any]) -> list[str]:
    value = args.get("paths") if args.get("paths") is not None else args.get("path")
    if isinstance(value, str):
        value = [part.strip() for part in value.replace("\n", ",").split(",") if part.strip()]
    return [str(item) for item in (value or [])]


def image_inspect(scope: Any, args: dict[str, Any]) -> dict[str, Any]:
    names = _paths(args)
    if not names:
        raise ValueError("Give the image path.")
    results = []
    for name in names[:MAX_FILES]:
        path = scope.resolve(name)
        results.append({"path": scope.display(path), **inspect_image(path)})
    return results[0] if len(results) == 1 else {"images": results}


def image_convert(scope: Any, args: dict[str, Any]) -> dict[str, Any]:
    from .file_export import safe_filename
    if scope.sink is None:
        raise ValueError("This Agent has nowhere to write images in this scope.")
    names = _paths(args)
    if not names:
        raise ValueError("Give the image path(s).")
    if len(names) > MAX_FILES:
        raise ValueError(f"At most {MAX_FILES} images per call.")
    sources = [scope.resolve(name) for name in names]
    requested = str(args.get("format") or "").strip().lower().lstrip(".")
    if requested and requested not in FORMATS:
        raise ValueError(f"Unknown format {requested!r}. Formats: png, jpg, webp, tiff, bmp, gif.")

    def number(key: str, low: int, high: int) -> int | None:
        value = args.get(key)
        if value in (None, "", 0):
            return None
        try:
            return max(low, min(high, int(value)))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{key} must be a whole number.") from exc

    max_width, max_height = number("max_width", 16, 20000), number("max_height", 16, 20000)
    quality = number("quality", 30, 100) or 85
    output_dir = scope.sink.directory()
    staging = output_dir / f".img-{uuid.uuid4().hex}"
    staging.mkdir()
    converted, used = [], set()
    try:
        for index, source in enumerate(sources):
            fmt = FORMATS.get(requested) or ("JPEG" if source.suffix.lower() in HEIF_SUFFIXES
                                             else FORMATS.get(source.suffix.lower().lstrip("."), "PNG"))
            base = str(args.get("filename") or "").strip()
            stem = Path(safe_filename(f"{base}_{index + 1}" if base and len(sources) > 1 else base or source.stem,
                                      SUFFIX[fmt])).stem
            while stem.lower() in used:
                stem += "_2"
            used.add(stem.lower())
            converted.append(convert_one(source, staging, fmt, max_width=max_width, max_height=max_height,
                                         quality=quality, stem=stem))
        finals = []
        for item in converted:
            final = output_dir / item["file"].name
            item["file"].replace(final)
            item["file"] = final
            finals.append(final)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    published = [scope.sink.publish(path) for path in finals]
    total_before = sum(item["size_before"] for item in converted)
    total_after = sum(item["size_after"] for item in converted)
    return {
        "files": published,
        "converted": [{"file": item["file"].name, "pixels": f"{item['from']} → {item['to']}",
                       "size": f"{_human(item['size_before'])} → {_human(item['size_after'])}"} for item in converted],
        "total_size": f"{_human(total_before)} → {_human(total_after)}",
        "message": scope.sink.message([path.name for path in finals]),
    }


def register_image_tools(manager: Any, scope: Any, *, allow_convert: bool = True) -> None:
    if not available():
        return
    manager.register(
        "image_inspect",
        "Facts about an image file: format, width and height in pixels, file size, colour mode, transparency, "
        "frames, DPI, whether a photo is stored rotated, and EXIF camera and date. Not what the image shows "
        "(image_describe) or the text in it (OCR). Read-only.",
        {"type": "object", "properties": {"path": {"type": "string"},
                                          "paths": {"type": "array", "items": {"type": "string"}}}},
        lambda args: image_inspect(scope, args),
    )
    if not allow_convert:
        return
    manager.register(
        "image_convert",
        "Convert, resize or compress images and save the results for the user: PNG, JPEG (jpg), WebP, TIFF, BMP "
        "or GIF; HEIC iPhone photos can be read. max_width/max_height scale an image down to fit (never up); "
        "quality (30-100, default 85) sets JPEG/WebP compression. Photos are turned upright from their EXIF "
        "orientation; transparency becomes white in JPEG. Several images in one call; each result is checked. "
        "Without format, HEIC becomes JPEG and other images keep their format.",
        {"type": "object", "properties": {
            "paths": {"type": "array", "items": {"type": "string"}, "description": "Images, as their paths were shown"},
            "format": {"type": "string", "enum": ["png", "jpg", "webp", "tiff", "bmp", "gif"]},
            "max_width": {"type": "integer"}, "max_height": {"type": "integer"},
            "quality": {"type": "integer", "minimum": 30, "maximum": 100},
            "filename": {"type": "string", "description": "Optional name (numbered when several images)"},
        }, "required": ["paths"]},
        lambda args: image_convert(scope, args),
    )
