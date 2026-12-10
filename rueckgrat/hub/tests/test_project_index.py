"""#263 the project index (ProjectIndex, SourceFile), the project tool (ProjectTool) and the git clone (Controller).
run from rueckgrat/hub (pytest.ini), with tree-sitter and tree-sitter-language-pack installed (the pack downloads the
grammars it does not have on first use). no docker, no model calls: the files are a local folder (LocalVolume) and the
model a stub.
"""
import json
import os
import re
import shutil
import subprocess

import pytest

# sandbox_volume and a tool first: importing the agent jobs first hits a circular import of the tools package
from app.utils import project_index
from app.utils.sandbox_volume import SandboxVolume, AGENT_FOLDER, INDEX_FILE, INDEX_DB, CONVENTIONS_FILE, BUILT
from app.utils.project_index import ProjectIndex, SourceFile
from app.utils.prompts import INDEX_CONVENTIONS_SECTIONS, INDEX_NOT_FOUND_PART, INDEX_NEVER_COMMIT_PART, INDEX_NO_CONVENTIONS_PART
from app.tools.project_tool import ProjectTool
from app.agent_jobs.controller import Controller
from app.agent_jobs.worker import Worker, JOB_TOOLS
from app.agent_jobs.check import Check

tree_sitter = pytest.importorskip("tree_sitter_language_pack")


# ---------------------------------------------------------------- fakes

class LocalVolume(SandboxVolume):
    """the contact's files in a local folder (root): what ProjectIndex and ProjectTool read and write"""
    root = ""
    cwd = ""

    def __init__(self, user_id=1, contact_id=2):
        super().__init__(user_id, contact_id)

    def _local(self, path):
        return os.path.join(self.root, self.clean_path(path))

    def exists(self):
        return True

    def files(self, path="", exclude=True, max_bytes=None):
        top = self._local(path)
        if not os.path.isdir(top):
            raise FileNotFoundError(path)
        for folder, folders, names in os.walk(top):
            folders[:] = [name for name in folders if not (exclude and name in (".git", "__pycache__", "node_modules"))]
            for name in names:
                full = os.path.join(folder, name)
                size = os.path.getsize(full)
                data = open(full, "rb").read() if max_bytes is None or size <= max_bytes else None
                yield os.path.relpath(full, self.root), size, data

    def read_file(self, path):
        full = self._local(path)
        if not os.path.isfile(full):
            raise FileNotFoundError(path)
        data = open(full, "rb").read()
        return os.path.basename(full), len(data), iter([data])

    def write_file(self, path, data):
        full = self._local(path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        open(full, "wb").write(data)
        return path

    def has_file(self, path):
        return os.path.exists(self._local(path))

    def current_dir(self, conversation_id):
        return self.cwd


class StubAgent:
    """an agent whose llm names every path of the call in its summary"""
    def __init__(self):
        self.calls = []

    def stopped(self):
        return False

    def chat(self, messages, temperature, json_schema=None, timeout=None, llm="llm"):
        self.calls.append(llm)
        paths = re.findall(r"^### (.+)$", messages[0]["content"], re.MULTILINE)
        if json_schema is None:
            return "## Code style\n- four spaces [README.md]"
        return json.dumps({"summaries": {path: f"about {path}" for path in paths}})


PY = b'''import os
from a.b import c, d

class Foo(Base):
    """a foo"""
    def bar(self, x: int) -> int:
        """bars a value

        more text"""
        return baz(x) + self.qux()

def main():
    Foo().bar(1)

if __name__ == "__main__":
    main()
'''

CPP = b'''#include <vector>
#include "widget.h"
namespace ns {
/// a widget on the screen
class Widget : public Base {
public:
    void draw(int x) { paint(x); }
};
}
int main(int argc, char** argv) { ns::Widget w; w.draw(1); return 0; }
'''

JS = b'''import { helper } from "./util.js";
/** adds two numbers */
export function add(p, q) { return helper(p) + q; }
'''


@pytest.fixture
def project(tmp_path):
    """projects/demo with python, c++ and javascript, a build folder and notes"""
    LocalVolume.root, LocalVolume.cwd = str(tmp_path), "projects/demo"
    demo = tmp_path / "projects" / "demo"
    for path, data in {"app/main.py": PY, "src/widget.cpp": CPP, "web/add.js": JS, "README.md": b"# Demo\n\nA demo.\n",
                       "CMakeLists.txt": b"project(demo)\n", "build/out.txt": b"built\n", f"{AGENT_FOLDER}/todo.md": b"- [ ] x\n",
                       "logo.png": b"\x89PNG\0\0\0"}.items():
        (demo / path).parent.mkdir(parents=True, exist_ok=True)
        (demo / path).write_bytes(data)
    return demo


def index_of(folder="projects/demo"):
    return ProjectIndex(LocalVolume(), folder)


def by_name(symbols):
    return {symbol["name"]: symbol for symbol in symbols}


# ---------------------------------------------------------------- symbols and references (SourceFile)

def test_python_symbols_docs_and_references():
    symbols, refs = SourceFile("app/main.py", PY).parse()
    found = by_name(symbols)
    assert found["Foo"]["kind"] == "class" and found["Foo"]["doc"] == "a foo" and found["Foo"]["line"] == 4
    assert found["bar"]["kind"] == "method" and found["bar"]["doc"] == "bars a value"
    assert found["bar"]["signature"] == "def bar(self, x: int) -> int:" and (found["bar"]["line"], found["bar"]["end_line"]) == (6, 10)
    assert found["main"]["kind"] == "function" and found["__main__"]["kind"] == "entry"
    calls = {(ref["name"], ref["scope"]) for ref in refs if ref["kind"] == "call"}
    assert ("baz", "bar") in calls and ("bar", "main") in calls and ("main", "") in calls
    imports = {ref["name"] for ref in refs if ref["kind"] == "import"}
    assert {"os", "a.b", "c", "d"} <= imports


def test_cpp_symbols_docs_and_includes():
    symbols, refs = SourceFile("src/widget.cpp", CPP).parse()
    found = by_name(symbols)
    assert found["Widget"]["kind"] == "class" and found["Widget"]["doc"] == "a widget on the screen"
    assert found["draw"]["kind"] == "method" and found["main"]["kind"] == "function"
    assert found["main"]["signature"] == "int main(int argc, char** argv)"
    assert ("paint", "call", "draw") in {(ref["name"], ref["kind"], ref["scope"]) for ref in refs}
    assert {"vector", "widget.h"} <= {ref["name"] for ref in refs if ref["kind"] == "import"}


def test_javascript_symbols_and_imports():
    symbols, refs = SourceFile("web/add.js", JS).parse()
    assert by_name(symbols)["add"]["doc"] == "adds two numbers"
    assert ("helper", "add") in {(ref["name"], ref["scope"]) for ref in refs if ref["kind"] == "call"}
    assert "./util.js" in {ref["name"] for ref in refs if ref["kind"] == "import"}


def test_a_file_without_a_grammar_is_indexed_without_symbols():
    source = SourceFile("notes.txt", b"just text\n")
    assert source.language() == "text" and source.parse() == ([], [])


# ---------------------------------------------------------------- keeping it up to date (update)

def test_update_skips_build_output_notes_and_binary_files(project):
    index = index_of()
    counts = index.update()
    folders, files = index.folder_entries("")
    assert [name for name, _, _ in folders] == ["app", "src", "web"]
    assert {name for name, _, _, _ in files} == {"CMakeLists.txt", "README.md"}
    assert counts["files"] == 5 and counts["skipped"] == 1 and counts["changed"] == 5


def test_update_is_incremental_by_content_hash(project):
    index = index_of()
    index.update()
    index.summarize(StubAgent())
    index.save()
    again = index_of()
    assert again.exists() and again.update()["changed"] == 0
    (project / "app" / "main.py").write_bytes(PY.replace(b"def main():", b"def start():"))
    (project / "web" / "add.js").unlink()
    counts = again.update()
    assert counts["changed"] == 1 and counts["removed"] == 1
    assert again.find("start") and not again.find("add")
    assert again.file_symbols("app/main.py")[0][2] == ""        # changed: its summary goes, to be written again
    assert again.file_symbols("src/widget.cpp")[0][2] == "about src/widget.cpp"     # unchanged: kept
    assert [name for name, _, _ in again.folder_entries("")[0]] == ["app", "src"]   # web/ is gone


def test_files_over_the_size_limit_are_skipped(project, monkeypatch):
    monkeypatch.setattr(project_index, "MAX_FILE_KB", 1)
    (project / "app" / "big.py").write_bytes(b"x = 1\n" * 400)
    counts = index_of().update()
    assert counts["skipped"] == 2 and index_of().file_symbols("app/big.py") is None


def test_summaries_are_written_bottom_up_by_the_summary_llm(project):
    index, agent = index_of(), StubAgent()
    index.update()
    written = index.summarize(agent)
    assert written == 5 + 4         # the files, then app, src, web and the project
    assert set(agent.calls) == {"llm"}      # the general llm, full precision
    assert index.folder_entries("")[0][0] == ("app", 1, "about app")
    assert index.summarize(agent) == 0      # nothing changed: nothing asked again


def test_write_overview_is_the_top_layer(project):
    index = index_of()
    index.update()
    index.summarize(StubAgent())
    text = index.write_overview()
    assert text == (project / INDEX_FILE).read_text()
    assert (project / INDEX_DB).exists()
    assert "about ." in text and "- `app/` (1 files): about app" in text
    assert "`app/main.py:15`" in text and "`src/widget.cpp:10` int main" in text
    assert "`CMakeLists.txt`" in text and "5 files" in text
    assert "## Conventions" not in text


def test_conventions_from_the_docs_and_their_sources(project):
    index = index_of()
    index.update()
    assert index.scan_conventions(StubAgent()) == 1
    text = (project / CONVENTIONS_FILE).read_text()
    assert "- four spaces [README.md]" in text and "- `README.md`" in text
    assert "## Conventions" in index.write_overview()
    for name in INDEX_CONVENTIONS_SECTIONS:
        assert f"## {name}" in text                         # the five sections are always there, the reply had one
    assert text.count(INDEX_NOT_FOUND_PART) == 4 and INDEX_NEVER_COMMIT_PART in text.split("## Housekeeping")[1]


def test_conventions_are_written_without_any_source_or_llm(project):
    """most projects have no conventions file: conventions.md is made anyway, from the code"""
    (project / "README.md").unlink()
    index = index_of()
    index.update()
    assert index.scan_conventions(StubAgent()) == 0
    text = (project / CONVENTIONS_FILE).read_text()
    assert all(f"## {name}" in text for name in INDEX_CONVENTIONS_SECTIONS) and "## Sources\n\n" + INDEX_NOT_FOUND_PART in text
    assert index.scan_conventions() == 0                    # no llm: not distilled yet, the commit rule is there
    text = (project / CONVENTIONS_FILE).read_text()
    assert INDEX_NO_CONVENTIONS_PART in text and INDEX_NEVER_COMMIT_PART in text


def test_the_conventions_reply_is_cut_to_its_lines(project):
    class Long(StubAgent):
        def chat(self, messages, temperature, json_schema=None, timeout=None, llm="llm"):
            return "## Code style\n" + "".join(f"- rule {i}\n" for i in range(300))
    index = index_of()
    index.update()
    index.scan_conventions(Long())
    text = (project / CONVENTIONS_FILE).read_text()
    assert "- rule 58" in text and "- rule 59" not in text and "## Housekeeping" in text


# ---------------------------------------------------------------- the project tool (ProjectTool)

def run_tool(monkeypatch, **call):
    monkeypatch.setattr("app.tools.project_tool.SandboxVolume", LocalVolume)
    monkeypatch.setattr("app.tools.file_tools.SandboxVolume", LocalVolume)
    tool = ProjectTool(None, None, 1, 2, 9, {"tool": "project", **call})
    tool.execute()
    return tool.get_result()["project"]


@pytest.fixture
def indexed(project):
    index = index_of()
    index.update()
    index.summarize(StubAgent())
    index.write_overview()
    return project


def test_project_tool_overview_folder_and_file(indexed, monkeypatch):
    assert run_tool(monkeypatch, action="overview")["text"].startswith("# demo: the project's map")
    folder = run_tool(monkeypatch, action="folder", path="app")["text"]
    assert folder.startswith("/home/projects/demo/app/:") and "- main.py (python, 16 lines): about app/main.py" in folder
    file = run_tool(monkeypatch, action="file", path="/home/projects/demo/app/main.py")["text"]
    assert "    6-10 [method] def bar(self, x: int) -> int:  # bars a value" in file


def test_project_tool_find_uses_and_read(indexed, monkeypatch):
    assert "- /home/projects/demo/src/widget.cpp:5 [class] class Widget : public Base  # a widget on the screen" in run_tool(monkeypatch, action="find", name="Widget")["text"]
    assert "widget" in run_tool(monkeypatch, action="find", name="widg")["text"].lower()       # a part of the name, any case
    uses = run_tool(monkeypatch, action="uses", name="bar")["text"]
    assert uses.startswith("1 uses of bar:") and "/home/projects/demo/app/main.py:13 call in main" in uses
    read = run_tool(monkeypatch, action="read", path="app/main.py", start=4, lines=2)["text"]
    assert "lines 4 to 5 of 16" in read and "class Foo(Base):" in read


def test_project_tool_uses_shows_what_a_function_calls_itself(indexed, monkeypatch):
    uses = run_tool(monkeypatch, action="uses", name="bar")["text"]
    assert uses.endswith("bar itself calls:\n- /home/projects/demo/app/main.py:10 baz\n- /home/projects/demo/app/main.py:10 qux")     # its callers first, then its own calls
    assert "itself calls" not in run_tool(monkeypatch, action="uses", name="baz")["text"]    # baz is not defined here: no calls of its own


def test_project_tool_errors(indexed, monkeypatch):
    assert "unknown action" in run_tool(monkeypatch, action="explain")["error"]
    assert "needs a name" in run_tool(monkeypatch, action="find")["error"]
    assert "not in the index" in run_tool(monkeypatch, action="file", path="nothing.py")["error"]
    LocalVolume.cwd = "workdir/9"
    assert "not in a project folder" in run_tool(monkeypatch, action="overview")["error"]
    LocalVolume.cwd = "projects/other"
    assert "no index yet" in run_tool(monkeypatch, action="overview")["error"]


def test_the_project_tool_is_a_workers_loop_tool():
    from app.tools.tool_registry import ToolRegistry
    assert "project" in JOB_TOOLS and "project" in ToolRegistry.LOOP_TOOLS and "project" in ToolRegistry.CHAT_EXCLUDED_TOOLS


# ---------------------------------------------------------------- the notes are never delivered

def test_the_index_files_are_never_delivered():
    for path in (INDEX_FILE, INDEX_DB, CONVENTIONS_FILE):
        assert BUILT.search(f"projects/demo/{path}")
    c = Controller("change it", "job", tool_context=None)
    c._folder = "projects/demo"
    c.workers = [type("W", (), {"attachments": [], "result": {"changed": [f"/home/projects/demo/{INDEX_DB}", f"/home/projects/demo/{INDEX_FILE}",
                                                                          "/home/projects/demo/app/main.py"]}})()]
    assert [item["name"] for item in c.delivery()] == ["app/main.py"]


# ---------------------------------------------------------------- the git repository (Controller)

@pytest.mark.parametrize("repo, url", [
    ("https://github.com/tanzfisch/Rueckgrat", "https://github.com/tanzfisch/Rueckgrat.git"),
    ("github.com/tanzfisch/Rueckgrat.git", "https://github.com/tanzfisch/Rueckgrat.git"),
    ("https://github.com/tanzfisch/Rueckgrat/", "https://github.com/tanzfisch/Rueckgrat.git"),
    ("https://gitlab.com/a/b", "https://gitlab.com/a/b.git"),
    ("https://gitlab.com/group/sub/repo", "https://gitlab.com/group/sub/repo.git"),
    ("http://git.example.com:8443/foo/bar.git", "http://git.example.com:8443/foo/bar.git"),
    ("192.168.2.10/owner/repo", "https://192.168.2.10/owner/repo.git"),
    ("git@github.com:tanzfisch/Rueckgrat.git", ""),
    ("ssh://git@github.com/tanzfisch/Rueckgrat.git", ""),
    ("https://github.com/a/b; rm -rf ~", ""),
    ("", "")])
def test_repo_url_accepts_a_public_git_host(repo, url):
    assert Controller.repo_url(repo) == url


def test_the_repository_names_the_folder_unless_a_project_is_given():
    assert Controller("work on it", "j", repo="https://github.com/tanzfisch/Rueckgrat")._project == "Rueckgrat"
    assert Controller.repo_name("https://gitlab.com/group/sub/My-Repo.git") == "My-Repo"
    assert Controller("work on it", "j", repo="https://github.com/tanzfisch/Rueckgrat", project="spine")._project == "spine"


def test_an_invalid_repository_fails_the_job():
    c = Controller("work on it", "j", repo="not a repository")
    with pytest.raises(RuntimeError, match="not the address of a public git repository"):
        c._clone()


def test_an_ssh_repository_is_rejected():
    c = Controller("work on it", "j", repo="git@github.com:tanzfisch/Rueckgrat.git")
    with pytest.raises(RuntimeError, match="cannot be cloned over ssh"):
        c._clone()


def test_the_clone_does_not_prompt_for_credentials():
    script = Controller.clone_script("https://example.com/repo.git", "/home/projects/repo")
    assert "GIT_TERMINAL_PROMPT=0" in script and "GIT_ASKPASS=true" in script


def test_the_clone_ignores_file_modes():
    script = Controller.clone_script("https://example.com/repo.git", "/home/projects/repo")
    assert "git config core.fileMode false" in script
    assert "git -C" in Controller.filemode_script("/home/projects/repo") and "core.fileMode false" in Controller.filemode_script("/home/projects/repo")


@pytest.fixture
def origin(tmp_path):
    if shutil.which("git") is None:
        pytest.skip("no git")
    origin = tmp_path / "origin"
    origin.mkdir()
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    for command in (["git", "init", "-q"], ["git", "add", "-A"], ["git", "commit", "-q", "-m", "first"]):
        if command[1] == "add":
            (origin / "main.py").write_text("print('hi')\n")
        subprocess.run(command, cwd=origin, check=True, env=env)
    return origin


def test_the_clone_keeps_the_agent_folder_out_of_git(origin, tmp_path):
    target = tmp_path / "home" / "projects" / "origin"
    target.mkdir(parents=True)      # reserved by choose_folder, empty
    script = Controller.clone_script(f"file://{origin}", str(target))
    first = subprocess.run(["bash", "-c", script], capture_output=True, text=True)
    assert first.returncode == 0 and "rueckgrat-cloned" in first.stdout and (target / "main.py").exists()
    second = subprocess.run(["bash", "-c", script], capture_output=True, text=True)
    assert second.returncode == 0 and "rueckgrat-cloned" not in second.stdout      # a folder with .git is not cloned again
    assert (target / ".git" / "info" / "exclude").read_text().splitlines().count(f"{AGENT_FOLDER}/") == 1
    assert subprocess.run(["git", "config", "--local", "--get", "core.fileMode"], cwd=target, capture_output=True, text=True).stdout.strip().lower() == "false"
    (target / AGENT_FOLDER).mkdir()
    (target / AGENT_FOLDER / "index.md").write_text("# map\n")
    assert subprocess.run(["git", "status", "--porcelain"], cwd=target, capture_output=True, text=True).stdout == ""


def test_a_continued_repository_ignores_file_modes(origin, tmp_path):
    target = tmp_path / "projects" / "origin"
    subprocess.run(["git", "clone", "-q", f"file://{origin}", str(target)], check=True)
    # a clone from before this setting still has git's default (fileMode true on unix)
    assert subprocess.run(["git", "config", "--local", "--get", "core.fileMode"], cwd=target, capture_output=True, text=True).stdout.strip().lower() != "false"
    assert subprocess.run(["bash", "-c", Controller.filemode_script(str(target))], capture_output=True, text=True).returncode == 0
    assert subprocess.run(["git", "config", "--local", "--get", "core.fileMode"], cwd=target, capture_output=True, text=True).stdout.strip().lower() == "false"


# ---------------------------------------------------------------- the job keeps the index (Controller._index)

def test_an_index_failure_never_fails_the_job(monkeypatch):
    traced = []
    monkeypatch.setattr(Controller, "_ignore_filemode", lambda self: None)
    monkeypatch.setattr(Check, "run", lambda self, context: (True, ""))
    monkeypatch.setattr(Worker, "start", lambda self: setattr(self, "result", {"summary": "done", "changed": []}))
    monkeypatch.setattr(Worker, "join", lambda self, timeout=None: True)
    monkeypatch.setattr(ProjectIndex, "update", lambda self: (_ for _ in ()).throw(OSError("no reader")))
    monkeypatch.setattr(Controller, "choose_folder", lambda self: setattr(self, "_folder", "projects/demo") or self._folder)
    c = Controller("change it", "job", tool_context={"tool_registry": None, "db": None, "user_id": 1, "contact_id": 2, "conversation_id": 9})
    monkeypatch.setattr(c, "trace", lambda action, ok=None, **data: traced.append((action, ok)))
    while not c.step():
        pass
    assert c.result["summary"] == "done"
    assert traced.count(("index", False)) == 2       # at the start and after the check


def test_the_index_runs_at_the_start_and_after_the_check(monkeypatch, project):
    monkeypatch.setattr("app.agent_jobs.controller.SandboxVolume", LocalVolume)
    monkeypatch.setattr(Check, "run", lambda self, context: (True, ""))
    monkeypatch.setattr(Worker, "start", lambda self: ((project / "app" / "extra.py").write_bytes(b"def extra():\n    pass\n"),
                                                       setattr(self, "result", {"summary": "done", "changed": []})))
    monkeypatch.setattr(Worker, "join", lambda self, timeout=None: True)
    monkeypatch.setattr(Controller, "choose_folder", lambda self: setattr(self, "_folder", "projects/demo") or self._folder)
    c = Controller("change it", "job", tool_context={"tool_registry": None, "db": None, "user_id": 1, "contact_id": 2, "conversation_id": 9})
    c.step()
    assert (project / INDEX_FILE).exists() and not index_of().find("extra")
    while not c.step():
        pass
    assert index_of().find("extra")


class RecordingAgent(StubAgent):
    """a StubAgent that keeps the prompt of each call"""
    def __init__(self):
        super().__init__()
        self.prompts = []

    def chat(self, messages, temperature, json_schema=None, timeout=None, llm="llm"):
        self.prompts.append(messages[0]["content"])
        return super().chat(messages, temperature, json_schema, timeout, llm)


def test_the_conventions_call_fits_the_small_slot_of_the_instruct_llm(project):
    """the distilling call was refused with 400: 7 sources of 4000 chars are about 14000 tokens, the instruct llm's slot is 8192"""
    from app.tasks.find_answer_task import estimate_tokens
    from app.utils.project_index import CONVENTIONS_TOKENS
    docs = project / "docs"
    docs.mkdir(exist_ok=True)
    for name in ("agents.md", "communication.md", "tools.md", "test_prompts.md"):
        (docs / name).write_text("".join(f"- rule {i}: use four spaces, never tabs, and keep the lines short ({name})\n" for i in range(120)))
    (project / "DEVELOPMENT.md").write_text("".join(f"- development rule {i}: run the tests before a commit\n" for i in range(200)))
    index = index_of()
    index.update()
    agent = RecordingAgent()
    assert index.scan_conventions(agent) >= 5
    prompt = agent.prompts[0]
    assert estimate_tokens(prompt) <= CONVENTIONS_TOKENS
    for name in ("README.md", "DEVELOPMENT.md", "docs/agents.md", "docs/tools.md"):
        assert f"### {name}" in prompt                      # every source has a share, none is left out for the ones before it


def test_the_conventions_prompt_asks_for_five_sections_from_all_the_sources_and_the_code(project):
    """the prompt names the five sections and says not found instead of inventing; its sources include the project's own rules
    first, CI and test configs; it shows the layout and signatures of the code; all of it fits the budget"""
    from app.tasks.find_answer_task import estimate_tokens
    from app.utils.project_index import CONVENTIONS_TOKENS
    for path, data in {"CONVENTIONS.md": b"- one class per file\n", ".github/workflows/test.yml": b"run: pytest -q tests\n",
                       "pytest.ini": b"[pytest]\ntestpaths = tests\n", "package.json": b'{"scripts": {"test": "jest"}}\n',
                       "Makefile": b"test:\n\tpytest\n", "tests/test_main.py": b"def test_main():\n    pass\n"}.items():
        (project / path).parent.mkdir(parents=True, exist_ok=True)
        (project / path).write_bytes(data)
    index = index_of()
    index.update()
    agent = RecordingAgent()
    assert index.scan_conventions(agent) == 6
    prompt = agent.prompts[0]
    assert all(f"{number}. {name}" in prompt for number, name in enumerate(INDEX_CONVENTIONS_SECTIONS, 1))
    assert INDEX_NOT_FOUND_PART in prompt and "never invent" in prompt and "no generic advice" in prompt
    heads = re.findall(r"^### (.+)$", prompt, re.MULTILINE)
    assert heads[0] == "CONVENTIONS.md"
    assert {".github/workflows/test.yml", "pytest.ini", "package.json", "Makefile"} <= set(heads)
    assert "#### app/main.py" in prompt and "- class Foo(Base):" in prompt and "test files (1): tests/test_main.py" in prompt
    assert estimate_tokens(prompt) <= CONVENTIONS_TOKENS
