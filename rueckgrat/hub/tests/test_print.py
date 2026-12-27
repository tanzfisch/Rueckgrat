"""#325 printing on the hub machine's default printer: HubPrinter (lpstat / lp, mocked) and the print tool's actions,
files and prompt. no CUPS, no printer, no docker, no network."""
import os

import pytest

from app.utils import printer as printer_module
from app.utils.printer import HubPrinter, PrinterError, MAX_COPIES
from app.tools.print_tool import PrintTool
from app.tools.tool_registry import ToolRegistry
from app.agent_jobs.worker import JOB_TOOLS


class FakeCups:
    """answers lpstat and lp like CUPS does, keeps the calls and the bytes lp was given"""

    def __init__(self, default="Office", printers=("Office", "Workshop"), fail=None, states=None):
        self.default = default
        self.printers = list(printers)
        self.fail = fail            # stderr of every call, when CUPS can not be reached
        self.states = states or {}
        self.calls = []
        self.sent = []

    def __call__(self, args):
        self.calls.append(list(args))
        if self.fail:
            return 1, "", self.fail
        if args[:2] == ["lpstat", "-d"]:
            if self.default:
                return 0, f"system default destination: {self.default}\n", ""
            return 1, "no system default destination\n", ""
        if args[:2] == ["lpstat", "-e"]:
            return 0, "".join(f"{name}\n" for name in self.printers), ""
        if args[:2] == ["lpstat", "-p"]:
            name = args[2]
            return 0, self.states.get(name, f"printer {name} is idle.  enabled since Sun 27 Dec 2026 00:04:48\n"), ""
        if args[0] == "lp":
            path = args[-1]
            with open(path, "rb") as f:
                self.sent.append((list(args), os.path.basename(path), f.read()))
            target = args[args.index("-d") + 1]
            return 0, f"request id is {target}-42 (1 file(s))\n", ""
        raise AssertionError(args)

    def lp_calls(self):
        return [args for args, _, _ in self.sent]


# ------------------------------------------------------------ HubPrinter

def test_default_printer_and_status():
    cups = FakeCups(states={"Workshop": "printer Workshop disabled since Sun 27 Dec 2026 00:04:48 -\n"})
    status = HubPrinter(cups).status()
    assert status["default"] == "Office" and status["error"] == ""
    assert status["printers"] == [{"name": "Office", "state": "idle", "default": True},
                                  {"name": "Workshop", "state": "disabled", "default": False}]


def test_no_default_printer_is_reported_with_the_printers():
    cups = FakeCups(default=None)
    printer = HubPrinter(cups)
    assert printer.default_printer() is None
    status = printer.status()
    assert status["default"] is None and [p["name"] for p in status["printers"]] == ["Office", "Workshop"]
    with pytest.raises(PrinterError, match="no default printer.*Office, Workshop"):
        printer.print_bytes(b"hello", "a.txt")
    assert not cups.sent


def test_cups_unreachable_and_missing_client(monkeypatch):
    cups = FakeCups(fail="lpstat: Unable to connect to server: No such file or directory\n")
    status = HubPrinter(cups).status()
    assert status["error"] and "CUPS" in status["error"]
    with pytest.raises(PrinterError, match="CUPS"):
        HubPrinter(cups).print_bytes(b"hello", "a.txt")
    monkeypatch.setattr(printer_module.shutil, "which", lambda name: None)
    with pytest.raises(PrinterError, match="cups-client"):
        HubPrinter().default_printer()


def test_print_text_arguments_and_job_id():
    cups = FakeCups()
    sent = HubPrinter(cups).print_bytes(b"hello\n", "text.txt", copies="3", title="My  note\n", sides="duplex")
    assert sent == {"printer": "Office", "job": "Office-42", "copies": 3}
    args, name, data = cups.sent[0]
    assert data == b"hello\n" and name.endswith(".txt")
    assert args[:7] == ["lp", "-d", "Office", "-n", "3", "-t", "My note"]
    assert args[7:9] == ["-o", "sides=two-sided-long-edge"]
    assert args[9] == "--" and not os.path.exists(args[10])     # the temporary file is removed


def test_copies_sides_and_printer_override():
    printer = HubPrinter(FakeCups())
    assert printer.copies(None) == 1 and printer.copies(0) == 1 and printer.copies(99) == MAX_COPIES
    with pytest.raises(PrinterError):
        printer.copies("many")
    assert printer.sides("two sided short edge") == "two-sided-short-edge"
    assert printer.sides("") is None
    with pytest.raises(PrinterError):
        printer.sides("three-sided")
    cups = FakeCups()
    sent = HubPrinter(cups).print_bytes(b"%PDF-1.4", "plan.pdf", printer="Workshop")
    assert sent["printer"] == "Workshop" and sent["job"] == "Workshop-42"
    with pytest.raises(PrinterError, match="no printer called"):
        HubPrinter(cups).print_bytes(b"x", "a.txt", printer="Nowhere")
    with pytest.raises(PrinterError, match="not a valid printer name"):
        HubPrinter(cups).print_bytes(b"x", "a.txt", printer="-o evil")


def test_lp_failure_is_an_error():
    class Failing(FakeCups):
        def __call__(self, args):
            if args[0] == "lp":
                return 1, "", "lp: Error - The printer or class does not exist.\n"
            return super().__call__(args)
    with pytest.raises(PrinterError, match="does not exist"):
        HubPrinter(Failing()).print_bytes(b"hello", "a.txt")


# ------------------------------------------------------------ PrintTool

class FakeVolume:
    files = {}
    resolved = []

    def __init__(self, user_id, contact_id):
        self.user_id, self.contact_id = user_id, contact_id

    def resolve(self, path, conversation_id=None):
        FakeVolume.resolved.append((path, conversation_id))
        path = path.replace("\\", "/")
        for prefix in ("/home/sandbox/files/", "~/"):
            if path.startswith(prefix):
                path = path[len(prefix):]
        parts = [p for p in path.split("/") if p not in ("", ".")]
        if ".." in parts or path.startswith("/"):
            raise ValueError("outside")
        return "/".join(parts)

    def read_file(self, path):
        if path not in FakeVolume.files:
            raise FileNotFoundError(path)
        data = FakeVolume.files[path]
        return os.path.basename(path), len(data), iter([data])


@pytest.fixture
def tool_env(monkeypatch):
    cups = FakeCups()
    monkeypatch.setattr(PrintTool, "printer", HubPrinter(cups))
    monkeypatch.setattr("app.tools.print_tool.SandboxVolume", FakeVolume)
    monkeypatch.setattr(PrintTool, "_markdown_pdf", staticmethod(lambda markdown, title: b"%PDF-rendered " + markdown.encode()))
    FakeVolume.files = {"docs/plan.pdf": b"%PDF-1.4 plan", "docs/notes.md": b"# Notes\n", "pic.png": b"\x89PNG\r\n",
                        "blob.bin": b"\x00\x01\x02", "readme.txt": b"read me"}
    FakeVolume.resolved = []
    return cups


def run(**call):
    tool = PrintTool(None, None, 1, 2, 3, {"tool": "print", **call})
    tool.message_id = 7
    tool.execute()
    return tool.get_result()["print"]


def test_tool_prints_files(tool_env):
    result = run(path="docs/plan.pdf", copies=2)
    assert "error" not in result and result["job"] == "Office-42" and result["printer"] == "Office"
    assert "sent to the printer Office, 2 copies" in result["text"]
    args, name, data = tool_env.sent[0]
    assert data == b"%PDF-1.4 plan" and name.endswith(".pdf") and args[4] == "2"
    assert FakeVolume.resolved[-1] == ("docs/plan.pdf", 3)

    run(path="~/pic.png")
    assert tool_env.sent[-1][2] == b"\x89PNG\r\n"
    run(path="readme.txt")
    assert tool_env.sent[-1][2] == b"read me" and tool_env.sent[-1][1].endswith(".txt")


def test_tool_renders_markdown_files_and_markdown(tool_env):
    run(path="docs/notes.md")
    args, name, data = tool_env.sent[-1]
    assert data == b"%PDF-rendered # Notes\n" and name.endswith(".pdf") and args[6] == "notes.pdf"
    run(markdown="# List\n\n- a\n", title="List")
    assert tool_env.sent[-1][2].startswith(b"%PDF-rendered # List") and tool_env.sent[-1][1].endswith(".pdf")


def test_tool_prints_text(tool_env):
    result = run(text="hello printer", sides="two-sided-short-edge")
    assert "error" not in result
    args, name, data = tool_env.sent[-1]
    assert data == b"hello printer" and name.endswith(".txt")
    assert "sides=two-sided-short-edge" in args


@pytest.mark.parametrize("path", ["../../etc/passwd", "/etc/passwd", "~/../x", "docs/../../secret.pdf"])
def test_tool_rejects_paths_outside_the_files(tool_env, path):
    result = run(path=path)
    assert "not a path in your files" in result["error"]
    assert not tool_env.sent


def test_tool_rejects_missing_unprintable_and_ambiguous(tool_env):
    assert "not in your files" in run(path="missing.pdf")["error"]
    assert "not a file that can be printed" in run(path="blob.bin")["error"]
    assert "exactly one" in run(text="a", markdown="b")["error"]
    assert "unknown action" in run(action="cancel", text="a")["error"]
    assert not tool_env.sent


def test_tool_status(tool_env):
    result = run(action="status")
    assert result["default"] == "Office" and result["printers"] == ["Office", "Workshop"]
    assert "default printer of the hub machine is Office" in result["text"]
    assert run()["default"] == "Office"          # nothing to print: status
    assert not tool_env.sent


def test_tool_reports_no_default_printer(tool_env, monkeypatch):
    monkeypatch.setattr(PrintTool, "printer", HubPrinter(FakeCups(default=None)))
    result = run(text="hello")
    assert "no default printer" in result["error"] and "Nothing was printed" in result["text"]
    status = run(action="status")
    assert "no default printer" in status["text"] and "Workshop" in status["text"]


def test_tool_is_registered_and_prompt_formats():
    assert "print" in ToolRegistry.TOOL_RANK
    assert "print" in JOB_TOOLS
    prompt = PrintTool.prompt()
    assert "/home/documents" in prompt and "{files}" not in prompt
    assert PrintTool.name() == "print" and PrintTool.detection == "llm"
