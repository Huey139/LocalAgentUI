"""V2.22.12.0: the Images tool group (planned since 2.20): inspect image files and convert, resize or compress
them, in a Chat or a Project Task."""
from __future__ import annotations

from pathlib import Path

import pytest

PIL = pytest.importorskip("PIL")
from PIL import Image  # noqa: E402

from backend.agents import agent_runtime  # noqa: E402
from backend.agents.agent_registry import AgentDefinition  # noqa: E402
from backend.tools import image_tools  # noqa: E402
from backend.tools.file_access import FileScope  # noqa: E402


class Sink:
    def __init__(self, root: Path):
        self.root = root

    def directory(self):
        folder = self.root / "outputs"
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def publish(self, path):
        return {"artifact_name": path.name}

    def message(self, names):
        return ", ".join(names)


def _scope(tmp_path):
    uploads = tmp_path / "chat_attachments"
    uploads.mkdir()
    sink = Sink(tmp_path / "ws")
    return FileScope([("chat_attachments", lambda: uploads), ("chat-files", lambda: sink.root)], sink), uploads


def test_inspect_reports_size_format_transparency_and_orientation(tmp_path):
    scope, uploads = _scope(tmp_path)
    Image.new("RGBA", (300, 200), (255, 0, 0, 128)).save(uploads / "logo.png")
    photo = Image.new("RGB", (400, 300), (10, 120, 200))
    exif = photo.getexif()
    exif[0x0112] = 6  # stored rotated 90°
    exif[272] = "iPhone 15"
    photo.save(uploads / "photo.jpg", exif=exif)
    logo = image_tools.image_inspect(scope, {"path": "chat_attachments/logo.png"})
    assert (logo["format"], logo["width"], logo["height"], logo["has_transparency"]) == ("PNG", 300, 200, True)
    shot = image_tools.image_inspect(scope, {"path": "chat_attachments/photo.jpg"})
    assert shot["exif_orientation"] == 6 and shot["exif"]["camera_model"] == "iPhone 15" and "upright" in shot["note"]


def test_convert_flattens_transparency_resizes_and_turns_photos_upright(tmp_path):
    scope, uploads = _scope(tmp_path)
    Image.new("RGBA", (2000, 1000), (0, 0, 0, 0)).save(uploads / "big.png")
    photo = Image.new("RGB", (400, 300), (10, 120, 200))
    exif = photo.getexif()
    exif[0x0112] = 6
    photo.save(uploads / "photo.jpg", exif=exif)
    result = image_tools.image_convert(scope, {"paths": ["chat_attachments/big.png", "chat_attachments/photo.jpg"],
                                               "format": "jpg", "max_width": 800, "quality": 80, "filename": "shots"})
    outputs = scope.sink.directory()
    assert [item["artifact_name"] for item in result["files"]] == ["shots_1.jpg", "shots_2.jpg"]
    with Image.open(outputs / "shots_1.jpg") as first:
        assert first.size == (800, 400) and first.mode == "RGB" and first.getpixel((10, 10)) == (255, 255, 255)
    with Image.open(outputs / "shots_2.jpg") as second:
        assert second.size == (300, 400)  # upright: the EXIF rotation was applied
    assert "2000×1000 → 800×400" == result["converted"][0]["pixels"]
    assert not list(outputs.glob(".img-*"))


def test_images_are_never_enlarged_and_keep_their_format_by_default(tmp_path):
    scope, uploads = _scope(tmp_path)
    Image.new("RGB", (120, 80), "white").save(uploads / "small.webp")
    result = image_tools.image_convert(scope, {"paths": ["chat_attachments/small.webp"], "max_width": 1000})
    assert result["files"][0]["artifact_name"] == "small.webp" and result["converted"][0]["pixels"] == "120×80 → 120×80"


def test_errors_are_explained(tmp_path, monkeypatch):
    scope, uploads = _scope(tmp_path)
    (uploads / "fake.png").write_bytes(b"not an image")
    with pytest.raises(ValueError, match="not an image"):
        image_tools.image_inspect(scope, {"path": "chat_attachments/fake.png"})
    with pytest.raises(ValueError, match="Unknown format"):
        image_tools.image_convert(scope, {"paths": ["chat_attachments/fake.png"], "format": "psd"})
    (uploads / "photo.heic").write_bytes(b"heic")
    monkeypatch.setattr(image_tools, "_heif_plugin", lambda: False)
    monkeypatch.setattr(image_tools.sys, "platform", "linux")
    with pytest.raises(ValueError, match="pillow-heif"):
        image_tools.image_inspect(scope, {"path": "chat_attachments/photo.heic"})


def test_tools_per_scope_and_qa_may_only_inspect():
    runtime = agent_runtime.AgentRuntime("http://127.0.0.1:9", "m")
    analyst = AgentDefinition("data_analyst", "Data Analyst", "", "", "m", ("image_processing",))
    names = set(runtime._tool_manager(analyst, None, chat_id="chat-1").names())
    assert {"image_inspect", "image_convert"} <= names
    qa = AgentDefinition("qa_agent", "QA", "", "", "m", ("quality_assurance", "image_processing"))
    qa_names = set(runtime._tool_manager(qa, "project-12345678", project_task=True, task_id="t").names())
    assert "image_inspect" in qa_names and "image_convert" not in qa_names
