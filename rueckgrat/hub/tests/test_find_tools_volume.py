"""find_tools detections see the contact's files, so a change to an earlier project can lift spawn_job.
run from rueckgrat/hub (pytest.ini). no network, no docker, no model calls.
"""
from types import SimpleNamespace

from app.utils.sandbox_volume import SandboxVolume
from app.tools.share_file_tool import ShareFileTool  # noqa: F401 (import order)
from app.tasks.tool_execution_task import ToolExecutionTask


class _FindTools:
    def task(self, call):
        return call.get("task")


class _Registry:
    PROMPT_TOOLS = []
    tools = {"find_tools": _FindTools()}

    def __init__(self):
        self.task_queue = SimpleNamespace(run=lambda detection: None)

    def bands(self, mandatory, recommended):
        return list(mandatory), list(recommended)

    def available(self, names, excluded=()):
        return list(names)

    def companions(self, names, excluded=()):
        return []

    def optional(self, name):
        return False


def test_find_tools_passes_the_contact_files_to_detection(monkeypatch):
    seen = {}

    class Detection:
        tool_names, recommended = [], []

        def __init__(self, prompt, registry, infrastructure, excluded_tools=(), volume=None):
            seen.update(prompt=prompt, volume=volume)

        def trace(self, *args, **kwargs):
            pass

        def source(self):
            return "laya"

    monkeypatch.setattr("app.tasks.tool_detection_task.ToolDetectionTask", Detection)
    request = SimpleNamespace(contact_id=2, conversation_id=9, content="make it blue")
    ToolExecutionTask(1, request, None, None, None, _Registry(), [])._find_tools(
        [{"tool": "find_tools", "task": "Update the fractal explorer code."}])
    assert seen["prompt"] == "Update the fractal explorer code."
    assert isinstance(seen["volume"], SandboxVolume)
    assert seen["volume"].user_id == 1 and seen["volume"].contact_id == 2
