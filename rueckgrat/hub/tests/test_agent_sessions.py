"""agent sessions: a job is one worker in one folder, kept with the job (jobs.folder), so a follow-up of the
conversation continues there and continue_job picks an earlier job. run from rueckgrat/hub (pytest.ini). no network, no
docker, no model calls: SandboxVolume's docker calls are replaced.
"""
import json
import subprocess

import pytest

# sandbox_volume and a tool first: importing the agent jobs first hits a circular import of the tools package
from app.utils import sandbox_volume
from app.utils.sandbox_volume import SandboxVolume, AGENT_FOLDER, PROJECT_FILE, TODO_FILE, MOUNT_PATH
from app.tools.share_file_tool import ShareFileTool  # noqa: F401 (import order)
from app.tools.spawn_agent_job_tool import SpawnAgentJobTool
from app.agent_jobs import prompts
from app.agent_jobs.controller import Controller, BUILT
from app.agent_jobs.worker import Worker, JOB_TOOLS
from app.agent_jobs.check import Check, CLEAN_PATH
from app.utils.db import ChatDB


# ---------------------------------------------------------------- fakes

class FakeVolume:
    """the contact's files without docker: its projects, the conversation's bash folder, the folders reserved"""
    projects_list = []
    current = "workdir/9"
    reserved = []

    def __init__(self, user_id, contact_id):
        pass

    def projects(self):
        return [(name, "") for name in self.projects_list]

    def current_dir(self, conversation_id):
        return self.current

    def reserve_project(self, name):
        name = SandboxVolume.project_name(name)
        taken = set(self.projects_list) | set(FakeVolume.reserved)
        folder = name if name not in taken else next(f"{name}_{i}" for i in range(2, 99) if f"{name}_{i}" not in taken)
        FakeVolume.reserved.append(folder)
        return folder

    project_name = staticmethod(SandboxVolume.project_name)
    workdir = staticmethod(SandboxVolume.workdir)


class FakeDB:
    def __init__(self, jobs):
        self.jobs = jobs

    def conversation_jobs(self, conversation_id, limit=5):
        return [job for job in self.jobs if job.get("conversation_id", 9) == conversation_id][:limit]


@pytest.fixture
def volume(monkeypatch):
    FakeVolume.projects_list, FakeVolume.current, FakeVolume.reserved = [], "workdir/9", []
    monkeypatch.setattr("app.agent_jobs.controller.SandboxVolume", FakeVolume)
    return FakeVolume


def job(job_id, folder, prompt="a job", summary="done", status="done", conversation_id=9):
    return {"id": job_id, "status": status, "prompt": prompt, "conversation_id": conversation_id,
            "folder": folder or "", "result": {"summary": summary}}


def controller(prompt, jobs=(), db=None, **kwargs):
    context = {"tool_registry": None, "db": db or FakeDB(list(jobs)), "user_id": 1, "contact_id": 2, "conversation_id": 9}
    return Controller(prompt, "new-job", tool_context=context, **kwargs)


# ---------------------------------------------------------------- the folder (Controller.choose_folder)

def test_follow_up_continues_the_last_jobs_folder(volume):
    volume.projects_list = ["colour_page", "other"]
    jobs = [job("j2", "projects/colour_page", "make a green colour page", "index.html with a green page")]
    c = controller("make it look blue instead of green", jobs)
    assert c.choose_folder() == "projects/colour_page"
    assert c.continues()
    assert volume.reserved == []        # never colour_page_2
    text = c._continue_text()
    assert "THIS JOB CONTINUES" in text and "make a green colour page -> index.html with a green page" in text


def test_follow_up_continues_even_when_the_folder_is_gone(volume):
    c = controller("make it look blue instead of green", [job("j2", "projects/colour_page")])
    assert c.choose_folder() == "projects/colour_page"      # Worker._enter makes it again
    assert volume.reserved == []


def test_continue_job_picks_an_earlier_job_not_the_last(volume):
    volume.projects_list = ["snake_game", "colour_page"]
    jobs = [job("j3", "projects/colour_page"), job("j1", "projects/snake_game", "write a snake game")]
    c = controller("make the snake faster", jobs, continue_job="j1")
    assert c.choose_folder() == "projects/snake_game"
    assert c.continues()
    assert "write a snake game" in c._continue_text()


def test_continue_job_of_another_conversation_is_ignored(volume):
    jobs = [job("j3", "projects/colour_page"), job("x1", "projects/secret", conversation_id=7)]
    c = controller("go on", jobs, continue_job="x1")
    assert c.choose_folder() == "projects/colour_page"


def test_a_new_project_name_from_the_chat_starts_a_new_folder(volume):
    volume.projects_list = ["colour_page"]
    c = controller("write a snake game", [job("j2", "projects/colour_page")], project="Snake Game")
    assert c.choose_folder() == "projects/snake_game"
    assert not c.continues()
    assert c._continue_text() == ""
    assert volume.reserved == ["snake_game"]


def test_an_existing_project_name_from_the_chat_continues_it(volume):
    volume.projects_list = ["snake_game", "colour_page"]
    c = controller("make the snake faster", [job("j2", "projects/colour_page")], project="snake_game")
    assert c.choose_folder() == "projects/snake_game"
    assert c.continues() and volume.reserved == []


def test_a_named_project_path_wins_over_the_last_job(volume):
    volume.projects_list = ["wordstat", "colour_page"]
    c = controller("add a --json flag to ~/projects/wordstat", [job("j2", "projects/colour_page")])
    assert c.choose_folder() == "projects/wordstat"
    assert c.continues()


def test_the_conversations_bash_folder_counts_without_file_words(volume):
    volume.projects_list = ["colour_page"]
    volume.current = "projects/colour_page/css"
    c = controller("make it look blue instead of green")
    assert c.choose_folder() == "projects/colour_page"


def test_a_project_named_in_words_continues_it(volume):
    volume.projects_list = ["colour_page", "snake_game"]
    c = controller("change the Colour Page so the title is bigger")
    assert c.choose_folder() == "projects/colour_page"


def test_without_anything_to_continue_a_new_folder_named_after_the_job(volume):
    c = controller("research electric bikes and compare them")
    assert c.choose_folder() == "projects/research_electric_bikes"
    assert not c.continues()


def test_the_folder_is_chosen_once(volume):
    c = controller("make it blue", [job("j2", "projects/colour_page")])
    c.choose_folder()
    c.tool_context["db"].jobs = [job("j9", "projects/other")]
    assert c.choose_folder() == "projects/colour_page"


# ---------------------------------------------------------------- the jobs table keeps the folder

@pytest.fixture
def db(tmp_path):
    db = ChatDB(str(tmp_path / "chat.db"))
    user_id = db.create_user("martin")
    contact_id = db.create_contact(user_id, "aiko")
    return db, db.create_conversation(user_id, contact_id)


def test_a_follow_up_in_the_db_resolves_to_the_previous_jobs_folder(db, volume):
    db, conversation_id = db
    assert db.add_job("first", "make a green colour page", conversation_id)
    assert db.set_job("first", "done", {"summary": "made it", "details": ""}, folder="projects/colour_page")
    assert db.add_job("new-job", "make it look blue instead of green", conversation_id)
    c = Controller("make it look blue instead of green", "new-job",
                   tool_context={"tool_registry": None, "db": db, "user_id": 1, "contact_id": 2, "conversation_id": conversation_id})
    assert c.choose_folder() == "projects/colour_page"
    assert "make a green colour page -> made it" in c._continue_text()


def test_conversation_jobs_newest_first_with_their_folder(db):
    db, conversation_id = db
    db.add_job("a", "first", conversation_id)
    db.set_job("a", "running", folder="projects/one")
    db.add_job("b", "second", conversation_id)
    jobs = db.conversation_jobs(conversation_id)
    assert [j["id"] for j in jobs] == ["b", "a"]
    assert jobs[0]["folder"] == "" and jobs[0]["result"] == {}
    assert jobs[1]["folder"] == "projects/one" and jobs[1]["result"] == {}


def test_a_stale_job_keeps_its_folder(db):
    db, conversation_id = db
    db.add_job("a", "first", conversation_id)
    db.set_job("a", "running", folder="projects/one")
    assert db.fail_stale_jobs() == 1
    result = db.conversation_jobs(conversation_id)[0]
    assert result["status"] == "failed"
    assert result["folder"] == "projects/one"
    assert result["result"] == {"error": "interrupted", "details": "hub restarted"}


def test_spawn_job_prompt_names_the_conversations_jobs(monkeypatch):
    class Registry:
        db = FakeDB([job("abc123", "projects/colour_page", "make a green colour page")])
    monkeypatch.setattr(SpawnAgentJobTool, "tool_registry", Registry())
    text = SpawnAgentJobTool.prompt_for(1, 2, 9)
    assert "- abc123: ~/projects/colour_page, done, make a green colour page" in text
    assert "continue_job" in text
    assert "{" + "jobs}" not in SpawnAgentJobTool.prompt()


# ---------------------------------------------------------------- the agent's files in AGENT_FOLDER

def test_project_files_are_in_the_agent_folder():
    assert AGENT_FOLDER == ".rueckgrat"
    assert PROJECT_FILE == ".rueckgrat/PROJECT.md" and TODO_FILE == ".rueckgrat/todo.md"


def test_projects_reads_the_agent_folder_and_falls_back_to_an_old_project_md(tmp_path, monkeypatch):
    (tmp_path / "projects" / "new_one" / AGENT_FOLDER).mkdir(parents=True)
    (tmp_path / "projects" / "new_one" / PROJECT_FILE).write_text("# New one: made after the change\nmore\n")
    (tmp_path / "projects" / "new_one" / "PROJECT.md").write_text("not this one\n")
    (tmp_path / "projects" / "old_one").mkdir()
    (tmp_path / "projects" / "old_one" / "PROJECT.md").write_text("Old one: made before\n")
    (tmp_path / "projects" / "bare").mkdir()
    monkeypatch.setattr(sandbox_volume, "MOUNT_PATH", str(tmp_path))
    volume = SandboxVolume(1, 2)
    monkeypatch.setattr(volume, "_output", lambda command, read_only=True: subprocess.run(command, capture_output=True).stdout)
    assert volume.projects() == [("bare", ""), ("new_one", "New one: made after the change"), ("old_one", "Old one: made before")]


def test_the_notes_are_never_delivered():
    assert BUILT.search("projects/colour_page/.rueckgrat/todo.md")
    assert not BUILT.search("projects/colour_page/index.html")


def test_share_file_still_shares_the_agent_folder():
    assert AGENT_FOLDER not in sandbox_volume.EXCLUDED


# ---------------------------------------------------------------- the worker loop

def job_worker(folder="projects/colour_page"):
    worker = Worker("worker", "make it blue")
    worker.set_folder(folder)
    worker.tools = []
    return worker


def test_a_jobs_worker_is_told_about_its_notes_and_its_check():
    text = job_worker()._prompt()
    assert "/home/projects/colour_page/.rueckgrat/" in text and TODO_FILE in text and PROJECT_FILE in text
    assert '"check"' in text        # JOB_FINISH_TOOL_PART
    lookup = Worker("lookup", "find it")._prompt()
    assert ".rueckgrat" not in lookup and '"check"' not in lookup


def test_finish_keeps_the_check_the_worker_names(monkeypatch):
    worker = job_worker()
    worker._first = "x"
    monkeypatch.setattr(worker, "_ask", lambda: json.dumps(
        {"note": "done", "calls": [{"tool": "finish", "summary": "the page is blue", "check": "test -s index.html"}]}))
    assert worker.step()
    assert worker.result["summary"] == "the page is blue" and worker.result["check"] == "test -s index.html"


def test_the_user_messages_reach_the_running_worker(monkeypatch):
    worker = job_worker()
    worker._first = "FIRST"
    seen = []
    monkeypatch.setattr(worker, "chat", lambda messages, *args, **kwargs: seen.append(messages) or '{"note": "", "calls": []}')
    worker.add_message("make it a darker blue")
    worker._ask()
    assert "THE USER WROTE WHILE THE JOB RAN" in seen[0][0]["content"] and "- make it a darker blue" in seen[0][0]["content"]


def test_the_final_check_adds_the_workers_check_to_the_named_files(monkeypatch):
    ran = []
    monkeypatch.setattr(Check, "run", lambda self, context: ran.append(self.command()) or (True, ""))
    c = controller("write index.html")
    worker = job_worker()
    worker.check = Check("", "write index.html", worker.folder()).command()
    worker.result = {"summary": "ok", "check": "python3 -m pytest -q"}
    assert c._check(worker) == (True, "")
    assert ran == ["test -s index.html && ( python3 -m pytest -q )"]


def test_a_forbidden_check_from_the_worker_falls_back_to_the_named_files(monkeypatch):
    ran = []
    monkeypatch.setattr(Check, "run", lambda self, context: ran.append(self.command()) or (True, ""))
    worker = job_worker()
    worker.check = "test -s index.html"
    worker.result = {"summary": "ok", "check": "sudo apt-get install -y foo"}
    controller("write index.html")._check(worker)
    assert ran == ["test -s index.html"]


def test_the_check_script_uses_the_sandbox_home():
    command = "cd ~/projects/demo && test -s main.py"
    script = Check(command, "", f"{MOUNT_PATH}/projects/demo").script()
    assert "mktemp" not in script and "rm -rf" not in script
    assert f"HOME={MOUNT_PATH}" in script
    assert "PYTHONNOUSERSITE=1" in script
    assert f"PATH={CLEAN_PATH}" in script and "env -i" in script
    assert command in script


def test_a_jobs_worker_has_no_share_file():
    assert "share_file" not in JOB_TOOLS


def test_a_job_is_one_worker_and_its_result_names_the_folder(monkeypatch, volume):
    monkeypatch.setattr(Check, "run", lambda self, context: (True, ""))
    monkeypatch.setattr(Worker, "start", lambda self: setattr(self, "result", {"summary": "the page is blue", "changed": [],
                                                                              "check": "test -s index.html"}))
    monkeypatch.setattr(Worker, "join", lambda self, timeout=None: True)
    c = controller("make it look blue instead of green", [job("j2", "projects/colour_page", "make a green page")])
    while not c.step():
        pass
    assert len(c.workers) == 1 and c.workers[0].folder() == "/home/projects/colour_page"
    assert "THIS JOB CONTINUES" in c.workers[0].prompt
    assert c.result["folder"] == "projects/colour_page" and c.result["summary"] == "the page is blue"


def test_spawn_job_stores_the_folder_before_the_job_runs(db, volume):
    db, conversation_id = db
    db.add_job("first", "make a green page", conversation_id)
    db.set_job("first", "done", {"summary": "made it"}, folder="projects/colour_page")
    db.add_job("second", "make it blue", conversation_id)
    tool = SpawnAgentJobTool(db, None, 1, 2, conversation_id, {"tool": "spawn_job", "prompt": "make it blue"})
    tool.job_id = "second"
    tool.controller = Controller("make it blue", "second", tool_context={"tool_registry": None, "db": db, "user_id": 1,
                                                                         "contact_id": 2, "conversation_id": conversation_id})
    assert tool._choose_folder() == "projects/colour_page"
    row = db.conversation_jobs(conversation_id)[0]
    assert row["folder"] == "projects/colour_page" and row["result"] == {}


# ---------------------------------------------------------------- delivery (Controller.delivery)

def test_delivery_of_several_files_is_one_zip():
    c = controller("add a.py and b.py")
    c._folder = "projects/demo"
    c._named_files = lambda: ["projects/demo/a.py", "projects/demo/b.py"]
    items = c.delivery()
    assert len(items) == 1
    assert items[0]["name"] == "demo.zip" and items[0].get("zip") is True
    assert [f["name"] for f in items[0]["files"]] == ["a.py", "b.py"]
    assert [f["path"] for f in items[0]["files"]] == ["projects/demo/a.py", "projects/demo/b.py"]


def test_delivery_of_one_file_stays_a_file():
    c = controller("add a.py")
    c._folder = "projects/demo"
    c._named_files = lambda: ["projects/demo/a.py"]
    items = c.delivery()
    assert len(items) == 1
    assert items[0] == {"tool": "share_file", "name": "a.py", "path": "projects/demo/a.py", "sandbox": True}


def test_delivery_keeps_other_held_items_next_to_the_zip():
    c = controller("add a.py and b.py")
    c._folder = "projects/demo"
    c._named_files = lambda: ["projects/demo/a.py", "projects/demo/b.py"]
    c.workers = [type("W", (), {"attachments": [{"tool": "generate_image", "name": "hero.png"}], "result": {}})()]
    names = [item["name"] for item in c.delivery()]
    assert names == ["hero.png", "demo.zip"]

