"""the worker's memory of its turns: how many it keeps whole (_history), what its short lines say (_short), the notices for a
repeated read and for calls without a written file (_notice), its note in the trace. run from rueckgrat/hub (pytest.ini).
no network, no docker, no model calls: the worker's llm (_ask) and tools (_run) are replaced."""
import json

# sandbox_volume and a tool first: importing the agent jobs first hits a circular import of the tools package
from app.utils import sandbox_volume  # noqa: F401 (import order)
from app.tools.share_file_tool import ShareFileTool  # noqa: F401 (import order)
from app.agent_jobs import prompts
from app.agent_jobs.protocol import Protocol
from app.agent_jobs.worker import Worker, MIN_KEEP_TURNS, NO_PROGRESS_CALLS

PATH = "/home/projects/demo/app/image_page.py"


class FakeInfrastructure:
    def __init__(self, slot):
        self._slot = slot

    def slot_context(self):
        return self._slot


def read_text(first=1, count=35):
    """a read_file result of count lines of about 55 characters (READ_FILE_PART)"""
    lines = "\n".join(f"{number:>5}| " + f"line {number} of the page".ljust(50, "x") for number in range(first, first + count))
    return f"{PATH}: lines {first} to {first + count - 1} of 400\n{lines}"


def read_call(first=1):
    return {"tool": "read_file", "path": PATH, "start": first, "lines": 35}


def worker_with_turns(count, slot=40000, first_chars=22700):
    """a job's worker with count turns of three 35-line reads each, a first message of first_chars"""
    worker = Worker("worker", "make it blue", infrastructure=FakeInfrastructure(slot) if slot else None)
    worker.set_folder("projects/demo")
    worker.tools, worker._first = [], "x" * first_chars
    for number in range(count):
        calls = [{"call": read_call(1 + 35 * (number * 3 + i)), "text": read_text(1 + 35 * (number * 3 + i)), "ok": True} for i in range(3)]
        worker.turns.append({"note": f"turn {number + 1}", "calls": calls})
    return worker


def whole_turns(worker):
    return len(worker._history()[1]) // 2


def job_worker(monkeypatch, results):
    """a job's worker whose llm writes the next call of results ((call, result text, ok)) and whose tools return the result"""
    worker = Worker("worker", "make it blue")
    worker.set_folder("projects/demo")
    worker.tools, worker._first = ["bash", "project", "read_file", "edit_file"], "x"
    queue = list(results)
    monkeypatch.setattr(worker, "_ask", lambda: json.dumps({"note": "next", "calls": [queue[0][0]]}))
    monkeypatch.setattr(worker, "_run", lambda call: queue.pop(0)[1:])
    return worker


def results_of(worker):
    return [turn["calls"][0]["text"] for turn in worker.turns]


# ---------------------------------------------------------------- the turns it keeps whole

def test_a_40k_slot_keeps_more_than_the_four_turns_it_used_to(capsys):
    worker = worker_with_turns(30)
    kept = whole_turns(worker)
    with capsys.disabled():
        print(f"\nwhole turns of 3 reads of 35 lines in a 40k slot: {kept}")
    assert 6 <= kept <= 9
    assert worker._history()[1][-2]["content"].startswith('{"note":"turn 30"')     # the newest turn is the last one shown
    earlier = worker._history()[0]
    assert f"{30 - kept}. turn {30 - kept}" in earlier and f"{31 - kept}." not in earlier     # the lines are the turns before, numbered as the turns


def test_the_whole_turns_fit_what_is_left_of_the_prompt_share():
    worker = worker_with_turns(30)
    shown = worker._history()[1]
    size = sum(len(message["content"]) for message in shown)
    assert size <= worker._keep_chars() + len(shown[-1]["content"]) + len(shown[-2]["content"])      # at most the turn that crossed the line
    assert size + len(worker._first) + worker._earlier_chars() <= worker._slot_chars(0.75) + len(shown[-1]["content"]) + len(shown[-2]["content"])


def test_a_big_first_message_or_a_small_slot_still_keeps_the_minimum():
    assert whole_turns(worker_with_turns(30, first_chars=200000)) == MIN_KEEP_TURNS
    assert whole_turns(worker_with_turns(30, slot=None, first_chars=0)) == MIN_KEEP_TURNS     # 8192 tokens: the room is gone
    assert whole_turns(worker_with_turns(2)) == 2                                               # fewer turns than the minimum


# ---------------------------------------------------------------- the short lines

def test_a_short_line_says_which_lines_of_which_file_it_read():
    worker = worker_with_turns(6, first_chars=200000)
    earlier = worker._history()[0]
    assert f"- read_file read {PATH} lines 1-35 of 400 -> ok" in earlier
    failed = Worker._short({"call": read_call(), "text": f"{PATH} is not there", "ok": False})
    assert "-> failed" in failed and "lines 1-35" not in failed


# ---------------------------------------------------------------- the notices

def test_the_same_read_again_says_when_it_was_made_before(monkeypatch):
    worker = job_worker(monkeypatch, [(read_call(), read_text(), True), (read_call(300), read_text(300), True),
                                      (read_call(), read_text(), True), (read_call(), read_text(), True)])
    for _ in range(4):
        worker.step()
    first, other, again, third = results_of(worker)
    assert prompts.WORKER_REPEAT_PART.split("{")[0] not in first + other
    assert again.endswith(prompts.WORKER_REPEAT_PART.format(turn=1, turns=2))
    assert third.endswith(prompts.WORKER_REPEAT_PART.format(turn=3, turns=1))


def test_a_written_file_starts_the_repeats_again(monkeypatch):
    edit = {"tool": "edit_file", "path": PATH, "old": "a", "new": "b"}
    worker = job_worker(monkeypatch, [(read_call(), read_text(), True), (edit, "edited", True), (read_call(), read_text(), True)])
    for _ in range(3):
        worker.step()
    assert results_of(worker)[2] == read_text()     # no notice: the file changed since


def test_a_lookup_and_other_tools_get_no_repeat_notice(monkeypatch):
    bash = {"tool": "bash", "command": "pytest"}
    worker = job_worker(monkeypatch, [(bash, "exit code 1", False), (bash, "exit code 1", False)])
    for _ in range(2):
        worker.step()
    assert results_of(worker) == ["exit code 1", "exit code 1"]
    lookup = Worker("lookup", "find it")
    lookup.tools = []
    assert lookup._notice(read_call(), True, "text") == "text" and lookup._notice(read_call(), True, "text") == "text"


def test_calls_without_a_written_file_get_one_notice_to_look_at_the_todo(monkeypatch):
    calls = [(read_call(1 + 35 * number), read_text(1 + 35 * number), True) for number in range(NO_PROGRESS_CALLS + 5)]
    worker = job_worker(monkeypatch, calls)
    for _ in calls:
        worker.step()
    notice = prompts.WORKER_NO_PROGRESS_PART.format(calls=NO_PROGRESS_CALLS)
    assert [number for number, text in enumerate(results_of(worker), 1) if notice in text] == [NO_PROGRESS_CALLS]


def test_a_written_file_starts_the_count_again(monkeypatch):
    edit = {"tool": "edit_file", "path": PATH, "old": "a", "new": "b"}
    calls = [(read_call(1 + 35 * number), read_text(1 + 35 * number), True) for number in range(NO_PROGRESS_CALLS - 1)]
    calls += [(edit, "edited", True)] + [(read_call(1 + 35 * number), read_text(1 + 35 * number), True) for number in range(NO_PROGRESS_CALLS - 1)]
    worker = job_worker(monkeypatch, calls)
    for _ in calls:
        worker.step()
    assert not any("calls in a row without writing" in text for text in results_of(worker))


# ---------------------------------------------------------------- the trace

def test_a_turns_note_is_in_the_jobs_trace(monkeypatch):
    worker = job_worker(monkeypatch, [(read_call(), read_text(), True)])
    worker.protocol = Protocol()
    worker.step()
    lines = [line for line in worker.protocol._lines if line["action"] == "note"]
    assert len(lines) == 1 and lines[0]["data"]["note"] == "next" and lines[0]["data"]["turn"] == 1


def test_the_finish_rule_traces_the_default_path_and_compares_it_with_the_goal():
    text = prompts.JOB_FINISH_TOOL_PART
    assert "default path" in text and "compare it with the goal" in text and "not done" in text
    assert "scout" not in text.lower() and "scout" not in prompts.WORKER_NOTES_PART.lower()
