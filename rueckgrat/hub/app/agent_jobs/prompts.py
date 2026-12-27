"""
the agents' prompts (#152): a job is one worker (Worker, #230) in its folder, the Controller around it; a worker reaches one goal in
a loop of tool calls: a job's, or the lookup of a task or companion pass.

placeholders, filled with str.format (literal json braces are doubled):
  WORKER_PROMPT              role (the worker's role), task (its goal with its folder line), check (WORKER_CHECK_PART or ""),
                             notes (WORKER_NOTES_PART for a job's worker, else ""), tools (the tools' instructions
                             with WORKER_FINISH_TOOL_PART or JOB_FINISH_TOOL_PART), per_turn (calls per turn),
                             reply_chars (about how many characters one reply holds, Worker._reply_chars)
  WORKER_CHECK_PART          check: the job's check of the files it names, a command, folder: where it runs (Worker.folder)
  WORKER_NOTES_PART          notes: the job's AGENT_FOLDER, absolute, project_file, todo_file: its files there,
                             old_project_file: where a project made before AGENT_FOLDER has its PROJECT.md,
                             index_file, conventions_file: #263 the project's index.md and conventions.md there
  FOLDER_PART                path: a job worker's folder, absolute (Worker.folder)
  WORKER_EARLIER_PART        lines: the older turns, one short line per call (the same turns in a row as one), the newest that fit
  WORKER_LEFT_OUT_PART       count: the oldest turns that did not fit, at the start of the lines
  WORKER_LEFT_OUT_NOTES_PART count: the same for a job's worker, whose notes keep what they did
  WORKER_RESULTS_PART        results: the results of a turn's calls, "[n] tool: text" each
  WORKER_REPEAT_PART         turn: a turn that made the same call, turns: how many turns ago (Worker._notice, added to a repeated read's result)
  WORKER_NO_PROGRESS_PART    calls: the calls in a row without a written file (Worker._notice, added once to the last one's result)
  WORKER_BUDGET_LEFT_PART    calls (left), total, minutes (left)
  WORKER_NOT_RUN_PART        count: calls per turn
  WORKER_UNREADABLE_PART     text: the start of what could not be read
  WORKER_UNKNOWN_TOOL_PART   tool: the name it wrote, tools: its tools, comma separated
  WORKER_CHANGED_PART        files: the full paths a worker changed, comma separated
  WORKER_COMMANDS_PART       commands: its last commands with their exit codes, "; " separated
  SAVED_FILES_PART           paths: the full paths of the files a worker's tools wrote, comma separated (Worker.result_text)
  ATTACHED_FILES_PART        names: the files a worker holds for the user, comma separated (Worker.result_text)
  TOOLS_USED_PART            tools: the tools a worker called, comma separated, or "none" (Worker.result_text)
  PASS_GOAL_PART             goal: what a task or companion pass looks up (worker.lookup)
  PASS_FAILED_PART           reason: why a pass's lookup failed
  CONTINUE_PART              jobs: EARLIER_JOB_LINE lines or NO_EARLIER_JOBS_PART, after the goal of a job whose folder
                             holds earlier work (Controller._continue_text)
  EARLIER_JOB_LINE           prompt, summary: an earlier job of the conversation in the same folder
  CHECK_FAILED_PART          check: the job's final check, output: its output (Controller.step)
  WORKER_ERROR_PART          error: why a job's worker without a check crashed
  WORKER_NO_ANSWER_PART      turns: failed turns in a row, reason: why the last chat got no reply (Worker.step, ends it as an error)
  WORKER_NO_CALLS_PART       turns: replies in a row without a call (Worker.step, ends it as an error)
  USER_MESSAGES_PART         messages: the user's messages while the job runs, one "- " line each (Controller._start,
                             Worker._ask)
  RETRY_PART                 failed: CHECK_FAILED_PART or WORKER_ERROR_PART, after the goal of the retry (Controller._start)
  CHECKED_PART               check: the check the job passed (Controller.step)
  JOB_FAILED_PART            attempts, failed: why the job failed (Controller.step)
  REPO_INVALID_PART          repo: the repo spawn_job gave that is not a public git repository's address (Controller._clone)
  REPO_SSH_PART              repo: an ssh address, which the sandbox cannot clone (no keys)
  CLONE_FAILED_PART          repo, folder, output: the clone's error output (Controller._clone)
"""

# ---------------------------------------------------------------- the workers (Worker)

FOLDER_PART = "\n\nYOUR FOLDER: {path}/ (your commands start there)"
SAVED_FILES_PART = "files saved: {paths}"
ATTACHED_FILES_PART = "files offered to the user: {names}"
TOOLS_USED_PART = "tools used: {tools}"

WORKER_PROMPT = """You are the {role}, an agent that works in the background in turns: each turn you write 1 to {per_turn} tool calls and see their results.

YOUR GOAL:
{task}
{check}{notes}{clarify}
- Facts come only from tool results and from your goal.
- One reply holds at most about {reply_chars} characters: write or change a bigger file in parts.
- Call finish when your goal is reached.

THE TOOLS:
{tools}

Reply with json only, a short note (what you learned, what you do next) and your calls:
{{"note": "...", "calls": [{{"tool": "...", ...}}]}}
"""

WORKER_CLARIFY_PART = """
CLARIFYING AMBIGUITIES:
- Read your goal and do at most one quick read-only check of the workspace (e.g. list files or read existing project notes/index) to see what is already there.
- If the goal is concrete and unambiguous (clear deliverable, format, and inputs), proceed directly without asking unnecessary questions.
- If the goal is open-ended or underspecified — for example, the format, scope, target structure, or style is unspecified (like "build a report and organize it nicely"), or expected source files/data are missing from the workspace — STOP and ask the user BEFORE creating files, making guesses, or running a long sequence of tool calls:
  - Prefer the poll tool whenever there are concrete options to choose from (2 to 8 short options, single or multi choice, e.g. report format, sections, or organization style).
  - Use ask_user only when the answer is open-ended and cannot be expressed as a few concrete options (e.g. asking what data or details to include when the workspace is empty).
  - Keep questions short and direct. Calling poll or ask_user pauses the job until the user answers; their answer comes back as the tool result and you continue from there.
"""

ASK_USER_TOOL_PART = """
ASK_USER:
Use when something in the goal is genuinely ambiguous or needs an open-ended decision from the user that cannot be given as concrete options in a poll. Prefer the poll tool whenever there are concrete choices. Calling ask_user pauses the job until the user replies; their answer comes back as this call's result.

Parameters:
- question (string, required): one short, direct question for the user

Example:
{"tool": "ask_user", "question": "Which output file name and format would you like?"}
"""

CLARIFY_POLL_MESSAGE = "Quick question before I continue:"
WORKER_ASK_EMPTY_PART = "ask_user requires a non-empty question"
WORKER_USER_ANSWERED_PART = "User answered: {answer}"
WORKER_WAIT_CANCELLED_PART = "waiting for the user was cancelled"
WORKER_POLL_INVALID_PART = "the poll was invalid (needs a short question and 2 to 8 options), no poll was shown"
WORKER_CHECK_PART = "\nTHE CHECK: after you finish, the job runs `{check}` in {folder}/ in a clean shell (HOME is the sandbox home, so ~/... works; no saved variables), with the check you give in finish. Only they decide whether your goal is reached.\n"
WORKER_NOTES_PART = """
YOUR NOTES in {notes}/, your memory between turns and between jobs on this folder (the user does not see them):
- {todo_file}: your plan as a checklist with one item for each thing the goal asks, also what has to be removed or changed, not only what is added. Write it first, tick items off and add new ones as you go. An item goes only when it is done.
- Only your last turns are shown whole: write what you learn (where things are, what calls what, with file and line) into {todo_file} under the checklist as you go, and before you read a file again write down what you need from it.
- {project_file}: its first line says in one sentence what the project is, then how to run and test it, the decisions made and what is still open. Read it first when it is there, update it before you finish.
- A {old_project_file} at the top of your folder is from before: move it to {project_file}.
- {index_file}: the project's map, made by the hub at the start and end of every job (never edit it). When it is there, read it first (project, overview) and find files and names with the project tool instead of reading everything. After you find a name you will change, ask uses for who calls it before you change related code.
- {conventions_file}: the project's conventions (how to check a change, how the parts talk, style, where things go, housekeeping): read it first and follow them. In a new project write it yourself as you decide them.
- Build, run and test what you make while you work, and fix what fails before you finish. A syntax check alone does not show that the goal is reached: check the behaviour the goal asks for.
"""
WORKER_FINISH_TOOL_PART = """
FINISH:
Use as your last call, when your goal is reached or you can get no further.

Parameters:
- summary (string, required): what you made or found, with the facts and numbers the job needs

Example:
{"tool": "finish", "summary": "wordstat builds with cmake, ctest passes 12 tests"}
"""
JOB_FINISH_TOOL_PART = """
FINISH:
Use as your last call, when your goal is reached or you can get no further. Update your notes before. First trace the default path, what runs when the user does nothing special, through the code as it is now (read it again), and compare it with the goal: every mismatch is a part of the goal that is not done.

Parameters:
- summary (string, required): what you made or changed and how you checked it, with the facts and numbers the user needs. Say only what you checked, and name every part of the goal that is not done or not checked.
- check (string): one shell command, run in your folder in a clean shell after you finish, that exits with 0 when the work is done: it builds and tests it, or test -s of the files the job asks for (exit code 124 of a timeout counts as passed). HOME is the sandbox home, so ~/... works. It installs nothing. "" when nothing can be checked.

Example:
{"tool": "finish", "summary": "wordstat builds with cmake, ctest passes 12 tests; all of the goal is done", "check": "cmake -B build && cmake --build build && ctest --test-dir build"}
"""
WORKER_EARLIER_PART = "\n\nYOUR EARLIER TURNS (shortened):\n{lines}"
WORKER_LEFT_OUT_PART = "({count} turns before these are left out)"
WORKER_LEFT_OUT_NOTES_PART = "({count} turns before these are left out, your notes keep what matters of them)"
WORKER_RESULTS_PART = "RESULTS:\n{results}"
WORKER_BUDGET_LEFT_PART = "{calls} of {total} calls and about {minutes} minutes left."
WORKER_NOT_RUN_PART = "not run, at most {count} calls per turn: write it again next turn"
WORKER_UNREADABLE_PART = "unreadable, write the call as json: {text}"
WORKER_CUT_OFF_PART = "your reply was cut off, its last call did not run: write shorter calls, a long file piece by piece"
WORKER_UNKNOWN_TOOL_PART = "{tool} is not your tool, not run (yours: {tools}, finish)"
WORKER_NO_CALL_PART = 'no call in your reply, write json: {"note": "...", "calls": [...]}'
WORKER_REPEAT_PART = "you made this same call in turn {turn} ({turns} turns ago) and wrote no file since: look in your notes first, and write down what you need from it"
WORKER_NO_PROGRESS_PART = "{calls} calls in a row without writing a file: read your todo, then work on an open item or finish and name what of the goal is not done"
WORKER_NO_RESULT_PART = "no result (nothing found)"
WORKER_CHANGED_PART = "files changed: {files}"
WORKER_COMMANDS_PART = "commands: {commands}"
PASS_GOAL_PART = """{goal}

What you find is for a message that is written after you finish: look up or do with your tools what that message needs
(facts, numbers, links, a poll, a map, files to offer). Then finish, what you found in the summary: the facts, numbers
and links as the tools gave them. When nothing needs a tool, finish at once, the summary "nothing to look up"."""
PASS_FAILED_PART = "the lookup failed: {reason}"

# ---------------------------------------------------------------- the Controller: folder, retry, result

CHECK_FAILED_PART = "the check `{check}` failed:\n{output}"
WORKER_ERROR_PART = "the worker ended with an error: {error}"
WORKER_NO_ANSWER_PART = "the llm did not answer {turns} times in a row: {reason}"
WORKER_NO_CALLS_PART = "{turns} replies in a row without a call"
USER_MESSAGES_PART = "\n\nTHE USER WROTE WHILE THE JOB RAN:\n{messages}"
RETRY_PART = "\n\nTHE LAST ATTEMPT did not reach the goal, {failed}"
CHECKED_PART = "checked: `{check}` passed"
NOT_CHECKED_PART = "not checked"
JOB_FAILED_PART = "the job did not reach its goal after {attempts} attempt(s), {failed}"
REPO_INVALID_PART = "{repo} is not the address of a public git repository (https://<host>/<path>)"
REPO_SSH_PART = "{repo} cannot be cloned over ssh: the sandbox has no keys, use an https address of a public repository"
CLONE_FAILED_PART = "{repo} could not be cloned into {folder}: {output}"
CONTINUE_PART = """

THIS JOB CONTINUES the work in your folder: change it there, do not start it again. Read your notes first.
THE EARLIER JOBS HERE (newest first, the job -> what it did):
{jobs}"""
EARLIER_JOB_LINE = "- {prompt} -> {summary}"
NO_EARLIER_JOBS_PART = "- none of this conversation, the folder holds what was made before"
