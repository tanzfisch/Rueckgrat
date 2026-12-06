"""companion share_file: a pass may offer files of the contact's sandbox, resolved in those files, and holds them
for the message it posts. run from rueckgrat/hub (pytest.ini). no network, no docker, no model calls.
"""
import pytest

# sandbox_volume and share_file_tool first: importing companion_job first loads app.companion
# and app.agent_jobs mid-way through the tools package and hits a circular import
from app.utils.sandbox_volume import SandboxVolume, MOUNT_PATH
from app.tools.share_file_tool import ShareFileTool
from app.companion.companion_job import ALWAYS_TOOLS


def test_companion_always_tools_include_share_file():
    assert "share_file" in ALWAYS_TOOLS


def test_resolve_without_conversation_is_the_contact_files():
    volume = SandboxVolume(1, 2)
    assert volume.resolve("projects/notes.txt") == "projects/notes.txt"
    assert volume.resolve("projects/notes.txt", None) == "projects/notes.txt"
    assert volume.resolve(f"{MOUNT_PATH}/projects/notes.txt") == "projects/notes.txt"
    assert volume.resolve("~/projects/notes.txt") == "projects/notes.txt"
    assert volume.resolve("notes.txt") == "notes.txt"


def test_resolve_rejects_paths_outside_the_files():
    volume = SandboxVolume(1, 2)
    with pytest.raises(ValueError):
        volume.resolve("../etc/passwd")
    with pytest.raises(ValueError):
        volume.resolve("/etc/passwd")


def test_resolve_with_a_conversation_uses_its_current_folder(monkeypatch):
    volume = SandboxVolume(1, 2)
    monkeypatch.setattr(volume, "current_dir", lambda conversation_id: "workdir/9")
    assert volume.resolve("notes.txt", 9) == "workdir/9/notes.txt"
    assert volume.resolve(f"{MOUNT_PATH}/projects/notes.txt", 9) == "projects/notes.txt"


def test_share_file_without_a_message_resolves_in_the_contact_files():
    tool = ShareFileTool(None, None, 1, 2, 9, {"tool": "share_file", "path": "projects/notes.txt"})
    assert tool.message_id is None
    assert not tool.has_message()
    assert tool._resolve("projects/notes.txt", SandboxVolume(1, 2)) == "projects/notes.txt"
    assert tool._resolve("notes.txt", SandboxVolume(1, 2)) == "notes.txt"


def test_share_file_with_a_message_resolves_against_the_conversation_folder(monkeypatch):
    tool = ShareFileTool(None, None, 1, 2, 9, {"tool": "share_file", "path": "notes.txt"})
    tool.message_id = 41
    assert tool.has_message()
    volume = SandboxVolume(1, 2)
    monkeypatch.setattr(volume, "current_dir", lambda conversation_id: "workdir/9")
    assert tool._resolve("notes.txt", volume) == "workdir/9/notes.txt"


def test_companion_share_holds_the_file_for_the_message(monkeypatch):
    class Volume:
        def resolve(self, path, conversation_id):
            assert path == "projects/notes.txt"
            assert conversation_id is None
            return "projects/notes.txt"

        def files(self, real, max_bytes=None):
            assert real == "projects/notes.txt"
            return [("projects/notes.txt", 5, b"hello")]

    tool = ShareFileTool(None, None, 1, 2, 9, {"tool": "share_file", "path": "projects/notes.txt"})
    monkeypatch.setattr(tool, "volume", lambda: Volume())
    tool.execute()
    result = tool.get_result()["share_file"]
    assert result["file_names"] == ["notes.txt"]
    assert result["attachments"] == [
        {"tool": "share_file", "name": "notes.txt", "path": "projects/notes.txt", "sandbox": True}]
