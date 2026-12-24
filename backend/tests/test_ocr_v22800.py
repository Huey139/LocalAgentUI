"""V2.22.8.0: OCR (Apple Vision), image description, chat attachments.

Apple Vision and the model are never called: recognition and the vision call are patched.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from backend.tools import ocr_tools


def _item(text, x, y, w=0.1, h=0.02, confidence=1.0):
    return {"text": text, "confidence": confidence, "x": x, "y": y, "w": w, "h": h}


@pytest.fixture
def ocr_env(tmp_path, monkeypatch):
    monkeypatch.setattr(ocr_tools, "_cache_dir", lambda: tmp_path / "ocr-cache")
    monkeypatch.setattr(ocr_tools, "available", lambda: True)
    monkeypatch.setattr(ocr_tools, "_cgimage_from_file", lambda path, max_side=4000: object())
    monkeypatch.setattr(ocr_tools, "_cgimage_from_bytes", lambda data, max_side=4000: object())
    calls = {"recognise": 0}

    def fake_recognise(image):
        calls["recognise"] += 1
        lines = calls.get("lines", ["Thickness | 7.5mil", "Tensile Strength | 40 MPa"])
        return {"lines": lines, "text": "\n".join(lines), "low_confidence": 0, "boxes": []}

    monkeypatch.setattr(ocr_tools, "recognise_image", fake_recognise)
    return calls


def test_rows_keep_table_columns_apart():
    items = [_item("Thickness", 0.1, 0.40), _item("7.5mil", 0.46, 0.401, w=0.06),
             _item("Adhesive", 0.1, 0.43), _item("Ashland", 0.46, 0.43, w=0.07),
             _item("Total Peace", 0.6, 0.10, w=0.12), _item("of Mind", 0.725, 0.10, w=0.07)]
    assert ocr_tools.rows_from_items(items) == ["Total Peace of Mind", "Thickness | 7.5mil", "Adhesive | Ashland"]


def test_chinese_pass_replaces_only_lines_with_chinese():
    english = [_item("AUSTIN BAiT", 0.06, 0.16, w=0.12), _item("Safety", 0.2, 0.3)]
    chinese = [_item("AUSTIN奥司汀", 0.06, 0.16, w=0.12), _item("Satety", 0.2, 0.3)]
    merged = [item["text"] for item in ocr_tools.merge_passes(english, chinese)]
    assert merged == ["AUSTIN奥司汀", "Safety"]


def test_recognised_file_is_cached_and_photos_are_marked(tmp_path, ocr_env):
    image = tmp_path / "spec.png"
    image.write_bytes(b"fake-png-1")
    first = ocr_tools.recognise_file(image)
    second = ocr_tools.recognise_file(image)
    assert first == second and ocr_env["recognise"] == 1
    assert first["kind"] == "image" and not first["photo_like"] and "7.5mil" in first["pages"][0]["text"]
    ocr_env["lines"] = ["NZ 123"]
    photo = tmp_path / "car.jpg"
    photo.write_bytes(b"fake-jpg")
    assert ocr_tools.recognise_file(photo)["photo_like"] is True


def test_extract_text_tool_result_and_empty_note(tmp_path, ocr_env):
    from backend.tools.file_management_tools import WorkspaceFileManager
    (tmp_path / "a.png").write_bytes(b"x")
    manager = WorkspaceFileManager(tmp_path, tmp_path / ".agent_state")
    result = ocr_tools.extract_text(manager, "a.png")
    assert result["pages"][0]["text"].startswith("Thickness | 7.5mil") and "' | '" in result["note"]
    ocr_env["lines"] = []
    (tmp_path / "b.png").write_bytes(b"y")
    assert "image_describe" in ocr_tools.extract_text(manager, "b.png")["note"]


def test_text_files_and_missing_vision_are_refused(tmp_path, monkeypatch):
    (tmp_path / "notes.txt").write_text("hi")
    with pytest.raises(ValueError, match="Not an image"):
        ocr_tools.recognise_file(tmp_path / "notes.txt")
    (tmp_path / "x.png").write_bytes(b"x")
    monkeypatch.setattr(ocr_tools, "available", lambda: False)
    with pytest.raises(ValueError, match="pyobjc-framework-Vision"):
        ocr_tools.recognise_file(tmp_path / "x.png")


def test_pdf_uses_text_layer_and_recognises_scanned_pages(tmp_path, ocr_env, monkeypatch):
    pytest.importorskip("pypdfium2")
    reportlab = pytest.importorskip("reportlab.pdfgen.canvas")
    pdf = tmp_path / "mixed.pdf"
    canvas = reportlab.Canvas(str(pdf))
    canvas.drawString(72, 720, "Quarterly sales report with a proper text layer, page one.")
    canvas.showPage()
    canvas.showPage()  # page 2: no text, as a scan would be
    canvas.save()
    result = ocr_tools.recognise_file(pdf)
    assert result["kind"] == "pdf" and result["page_count"] == 2
    assert [page["source"] for page in result["pages"]] == ["text_layer", "ocr"]
    assert ocr_env["recognise"] == 1


def test_tools_are_registered_only_when_granted(tmp_path, monkeypatch):
    from backend.tools.file_management_tools import WorkspaceFileManager
    from backend.tools.tool_manager import ToolManager
    monkeypatch.setattr(ocr_tools, "available", lambda: True)
    from backend.tools import catalog
    monkeypatch.setattr(catalog, "group_status", lambda group: ("ready", []))
    manager = ToolManager()
    files = WorkspaceFileManager(tmp_path, tmp_path / ".agent_state")
    ocr_tools.register_ocr_tools(manager, files, model="m", effective_tools={"ocr_extract_text"})
    assert manager.names() == ["ocr_extract_text"]
    manager = ToolManager()
    ocr_tools.register_ocr_tools(manager, files, model="m", effective_tools={"ocr_extract_text", "image_describe"})
    assert set(manager.names()) == {"ocr_extract_text", "image_describe"}


def test_photo_context_adds_the_models_description(tmp_path, ocr_env, monkeypatch):
    ocr_env["lines"] = ["GT-R"]
    photo = tmp_path / "car.png"
    photo.write_bytes(b"car")
    monkeypatch.setattr(ocr_tools, "image_jpeg_base64", lambda path, max_side=1280: "QUJD")
    seen = {}

    async def fake_vision(model, system, prompt, image_b64):
        seen.update(model=model, prompt=prompt, image=image_b64)
        return "A dark grey sports car in a studio."

    monkeypatch.setattr(ocr_tools, "_vision_call", fake_vision)
    text = asyncio.run(ocr_tools.context_text(photo, "chat_attachments/car.png", "qwen3.5:4b", language="zh"))
    assert "GT-R" in text and "dark grey sports car" in text
    assert seen["model"] == "qwen3.5:4b" and seen["image"] == "QUJD" and "Chinese" in seen["prompt"]


def test_document_context_does_not_call_the_model(tmp_path, ocr_env, monkeypatch):
    doc = tmp_path / "spec.png"
    doc.write_bytes(b"doc")

    async def must_not_run(*args):
        raise AssertionError("a document with text needs no description")

    monkeypatch.setattr(ocr_tools, "_vision_call", must_not_run)
    text = asyncio.run(ocr_tools.context_text(doc, "chat_attachments/spec.png", "m"))
    assert "Tensile Strength | 40 MPa" in text and "text recognised by OCR" in text


def test_description_failure_keeps_the_recognised_text(tmp_path, ocr_env, monkeypatch):
    ocr_env["lines"] = []
    photo = tmp_path / "blank.png"
    photo.write_bytes(b"blank")
    monkeypatch.setattr(ocr_tools, "image_jpeg_base64", lambda path, max_side=1280: "QUJD")

    async def broken(*args):
        raise ConnectionError("model busy")

    monkeypatch.setattr(ocr_tools, "_vision_call", broken)
    text = asyncio.run(ocr_tools.context_text(photo, "x/blank.png", "m"))
    assert "could not be described" in text


def test_ocr_is_granted_once_to_existing_builtin_agents(tmp_path):
    from backend.agents.agent_registry import AgentRegistry
    config = tmp_path / "specialist_agents.json"
    config.write_text(json.dumps({
        "data_analyst": {"capabilities": ["data_analysis", "python_execution"], "model": "m"},
        "developer": {"capabilities": ["data_analysis"], "model": "m"},
    }), encoding="utf-8")
    registry = AgentRegistry(config_path=config)
    assert "ocr" in registry.get("data_analyst").capabilities
    assert "ocr" not in registry.get("developer").capabilities
    stored = json.loads(config.read_text(encoding="utf-8"))
    assert stored["__granted_defaults__"] == ["ocr", "image_processing"]  # V2.22.12.0 adds image_processing
    # The owner removes it again: it does not come back.
    stored["data_analyst"]["capabilities"] = ["data_analysis"]
    config.write_text(json.dumps(stored), encoding="utf-8")
    assert "ocr" not in AgentRegistry(config_path=config).get("data_analyst").capabilities


def test_images_are_context_eligible_when_vision_is_available(tmp_path, monkeypatch):
    from backend import main
    monkeypatch.setattr(ocr_tools, "available", lambda: True)
    assert main._context_eligible(tmp_path / "scan.PNG") and main._context_eligible(tmp_path / "doc.pdf")
    monkeypatch.setattr(ocr_tools, "available", lambda: False)
    assert not main._context_eligible(tmp_path / "scan.png") and main._context_eligible(tmp_path / "a.csv")


def test_summary_numbers_must_come_from_the_recognised_text():
    from backend import main
    answer = "The film is 7.5mil thick with a tensile strength of 45 MPa."
    grounded = asyncio.run(main._ground_project_answer(
        None, [{"role": "user", "content": "summarise"}], answer, "summarise",
        recognised_texts=["Thickness | 7.5mil\nTensile Strength | 40 MPa"]))
    assert grounded.startswith(answer) and "45" in grounded[len(answer):]
    untouched = asyncio.run(main._ground_project_answer(None, [], answer, "summarise"))
    assert untouched == answer
