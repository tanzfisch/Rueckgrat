# Agents

This document describes how agents work in the hub: what an agent is, how a background job is started and run, how agents use the tools, how results get back to the user, the lifecycle and state of a job, the user's tasks and the companion passes, and how agents use files and memory.

It follows what the code actually does (`rueckgrat/hub/app/agent_jobs/`, `rueckgrat/hub/app/companion/`, the `spawn_job` and `task` tools). How the tools are chosen and what each tool does is in `tools.md`. How the Backroom frames travel over the websocket is in `communication.md`.

From the chat, a job is work a contact does in the background:

- one agent works on the job in a loop: it calls tools, looks at the results and decides the next step until it is done, with its plan as a todo list it keeps itself
- every job has an id and a project folder, kept with the job, so a follow-up ("make it look blue instead of green") continues the same project instead of starting a new one
- the agent keeps its notes in the project's hidden `.rueckgrat/` folder (`PROJECT.md`, `todo.md`): what the project is, how to run and test it, decisions and open items
- it builds and tests its work while it works; a check in a clean shell is the final gate, a failed job is retried once
- messages from the user during the job reach the running agent; the contact reports the result, the agent never talks to the user itself
- agents work on projects in their own sandbox file system and can generate images

The rest of this document describes how that is implemented.

# What an agent is

In the hub an agent is an `AgentJob` (`agent_jobs/agent_job.py`): something that runs on its own thread with its own time limit, does its work in LLM calls and with the hub's tools, and writes what it decides into a protocol. Nobody waits for it while it runs. When it has something for the user, it writes a normal assistant message into a conversation.

There are three kinds:

| Kind (protocol and Backroom) | Class | Started by | What it does |
| --- | --- | --- | --- |
| `job` | `Controller` with one `Worker` | the `spawn_job` tool in a chat turn (or in a task pass) | Runs one worker loop on a piece of work in its project folder, then reports |
| `task` | `TaskJob` | `CompanionScheduler`, when a task of the user is due | Does a task the user asked for at a set time and writes the result |
| `companion` | `CompanionJob` | `CompanionScheduler`, when a row of a companion's calendar is due | One pass of a proactive companion: plans its day, maybe writes first |

```mermaid
flowchart LR
  chat["Chat turn<br/>MetaTask"]
  spawn["spawn_job tool"]
  taskTool["task tool"]
  sched["CompanionScheduler<br/>one thread"]
  ctrl["Controller<br/>(job)"]
  workers["Workers<br/>Worker"]
  taskJob["TaskJob<br/>(task)"]
  compJob["CompanionJob<br/>(companion)"]
  conv["Conversation<br/>assistant message"]
  monitor["JobMonitor<br/>Backroom"]

  chat --> spawn --> ctrl --> workers
  chat --> taskTool -->|"calendar row"| sched
  sched --> taskJob
  sched --> compJob
  taskJob -->|"may call spawn_job"| spawn
  ctrl -->|"report"| conv
  taskJob --> conv
  compJob -->|"held, then posted"| conv
  ctrl -.-> monitor
  taskJob -.-> monitor
  compJob -.-> monitor
```

## Contacts

Every agent belongs to one contact and one conversation (its `tool_context`: tool registry, db, user, contact, conversation and the user's name). When an agent talks to the user, it uses the contact's persona: `AgentJob.persona_messages` builds the same system prompt as a chat reply (`PromptCompiler` with the contact and the conversation) and adds the agent's own task as the user message. The workers of a job do not use the persona. They get a neutral worker prompt.

## The AgentJob base

`AgentJob` gives every agent the same frame:

- `start()` runs `run()` on a daemon thread named `agent-<role>-<id>`. `run()` calls `step()` until it returns `True`, the agent is stopped, or the time limit has passed (`result = {"error": "timed_out", ...}`).
- An exception in `run()` becomes `result = {"error": repr(e)}` and a `failed` protocol line.
- `chat()` is one LLM call with `JOB_LLM_TIMEOUT` (1800 s, a worker passes what is left of its time) and `max_new_tokens` from `Infrastructure.long_reply_tokens()` (a share of the LLM slot's context), optionally with a JSON schema the node turns into a grammar. Every call is written to the conversation's trace with the name of its caller.
- Tools: only a `Worker` (`agent_jobs/worker.py`) calls tools, in its loop (see Workers). A job's controller runs one worker for the job; a task or companion pass runs one worker for its lookup (`lookup`, see the passes below). Every agent uses tools the same way.
- `post_message()` stores a text as the contact's assistant message, then pushes it as a `{"chat": ...}` frame if the user has a `/ws` open. A task with its alarm on adds `"alarm": true`.
- `trace()` writes one line into the agent's protocol.

The hub wires the class at startup (`main.py`): `AgentJob.set_turns(...)` so agents can wait while a reply is being made in the same conversation, and `AgentJob.connections` (open `/ws` connections per user) so a message is only pushed to a connected user. It is in the database either way.

# Starting a job: spawn_job

A job starts when the tool setup of a chat turn calls `spawn_job` with a `prompt`, optionally a `project` (a folder name: an existing project continues, a new name starts one), a `continue_job` (the id of an earlier job of the conversation) and a `repo` (#263, a public git repository to clone and work on, see "The project index"). The tool's prompt lists the conversation's newest jobs with their ids and folders (`SpawnAgentJobTool.prompt_for`, `ChatDB.conversation_jobs`), so the chat has the handle. When the conversation already has a job with a folder, a later turn always offers `spawn_job` and the chat is told that changes to that project go through it. `SpawnAgentJobTool.execute` (`tools/spawn_agent_job_tool.py`):

1. Checks that no job runs in this conversation yet. There is at most one job per conversation. If one runs, the tool returns `SPAWN_JOB_RUNNING_PART` with the running job's id. The user's message has already gone into that job's inbox (see below).
2. Saves a `jobs` row with a new uuid4 id (`status = 'initializing'`).
3. Creates the protocol (`job_protocols`, kind `job`) with the conversation and the user message that started the job.
4. Creates the `Controller` and registers the job in `SpawnAgentJobTool.running`.
5. Chooses the job's folder (`Controller.choose_folder`, see below) and stores it with the job at once (`jobs.folder`, `projects/<name>`), registers the job in the `JobMonitor`.
6. Starts the job on a thread named `job-<id>` and returns `SPAWN_JOB_STARTED_PART` at once, with the job id, the folder and whether it continues earlier work. The chat reply then tells the user that the job runs.

```mermaid
sequenceDiagram
  participant Chat
  participant Hub as Hub (MetaTask)
  participant Spawn as spawn_job
  participant Ctrl as Controller
  participant W as Worker
  participant LLM

  Chat->>Hub: {"chat": ...}
  Hub->>Hub: tool detection, tool setup rounds
  Hub->>Spawn: spawn_job {prompt, project?, continue_job?, repo?}
  Spawn->>Ctrl: choose_folder, start (thread job-<id>)
  Spawn-->>Hub: "background job <id> was started in ~/projects/<name>"
  Hub-->>Chat: the reply (the job runs)
  Ctrl->>W: spawn the worker in the folder
  loop until finish, calls or time used up
    W->>LLM: WORKER_PROMPT, one turn of calls
    W->>W: run the calls, keep .rueckgrat/todo.md and PROJECT.md
  end
  W-->>Ctrl: result with its check
  Ctrl->>Ctrl: the final check (failed: one retry)
  Ctrl->>LLM: SPAWN_JOB_REPORT_PROMPT in the contact's persona
  Ctrl-->>Chat: {"chat": report}, files attached
```

`spawn_job` is not on a job's worker or a companion pass (`JOB_TOOLS`, the companion's `ALWAYS_TOOLS`). A `TaskJob`'s lookup has it (`TaskJob.ALWAYS_TOOLS`). A worker can never start another `Controller`: `Controller.spawn` refuses one, so the tree of agents is one level deep.

# Tools

Agents use tools in one way: a `Worker` loop (see Workers). Its tools are fixed when it starts: the list of its kind (`JOB_TOOLS`, `TaskJob.ALWAYS_TOOLS`, the companion's `ALWAYS_TOOLS`), of the ones the registry can use now (a companion: also without the tools the user's settings exclude). A chat turn instead runs tool setup rounds (`ToolExecutionTask`): `tools.md` describes that path (detection with or without Laya, bands, rounds), the table of all tools and what each tool does.

A few of the tool rules matter most for agents:

- The priority tools are `task` and `spawn_job`. A sure priority tool is the only mandatory tool of its setup (only `task` can still be offered next to a sure `spawn_job`), and after a round in which one was called nothing else runs. So a chat turn that starts a job does not also write files or run commands.
- Calls made for an agent are background calls. With no stored message to attach to, tools hold their files and data in the result, and the agent attaches them to the message it posts.
- Each kind of agent has its own list: a job's workers cannot start jobs, set tasks, remember, poll, show maps, take photos or offer files (the job delivers them); the lookups of task and companion passes have their own lists (see "Who can use which tool" in `tools.md`). `read_file`, `edit_file` and `project` (`ToolRegistry.LOOP_TOOLS`) are only for a job's worker: no tool setup detects or offers them.

# The Controller

`Controller` (`agent_jobs/controller.py`) is the first agent of a job, a thin frame around one worker: it decides the folder, runs the worker, runs the final check and builds the result. There is no plan of steps made up front: the worker plans in its own todo list as it goes. Only the check decides whether the job is done, never what the worker says.

```mermaid
flowchart TD
  folder["choose_folder: in code<br/>the job it continues, else the conversation's last job's"]
  prepare["_prepare: a repo is cloned<br/>the folder's index brought up to date"]
  start["_start: the worker<br/>job + CONTINUE_PART + the user's messages"]
  work["the worker's turns<br/>until finish, calls or time used up"]
  check{"_check: the files the job names<br/>+ the worker's own check, clean shell"}
  retry["_start again<br/>the job + what failed, same folder and notes"]
  fail["the job fails<br/>the files made so far are sent"]
  result["result: summary, details with the check, folder<br/>files (delivery)"]
  reindex["_index: the index up to date<br/>a failure never fails the job"]

  folder --> prepare --> start --> work --> check
  check -->|"passed"| reindex --> result
  check -->|"failed, first attempt"| retry --> work
  check -->|"failed again"| fail
```

- Folder (`choose_folder`, once, before the worker starts, no LLM call): the first of these that fits. The job of the conversation `continue_job` names (`ChatDB.conversation_jobs`, only the conversation's own jobs). The `project` the chat named: a listed project (`SandboxVolume.projects`) continues, another name gets a new folder. A project the job names by its path (`~/projects/<folder>`), likewise. The folder of the conversation's last job. The project the conversation's bash is in (`_current_project`). The only listed project the job names in words, case and separators aside ("the colour page" for `colour_page`, `_named`). Else a new folder named after the job's first words. A new folder is reserved (`SandboxVolume.reserve_project`: on a clash `<name>_2`, ..., so a new job never builds on top of another project); a continued folder is used as it is and made again by the worker when it is gone. So a follow-up in the same conversation always lands in the folder of the job before it, unless the chat gives a new `project`. `Controller.folder()` returns it, `continues()` says whether it holds earlier work.
- Continuing: the worker's goal gets `CONTINUE_PART`: change the work there, do not start it again, read the notes first, and the conversation's earlier jobs in that folder (prompt and summary, the newest `EARLIER_JOBS`, 3).
- The worker (`_start`, `spawn`): one `Worker` with the folder and a worker's time limit (`HUB_JOB_WORKER_MINUTES`, at most the controller's). Its goal is the job, `CONTINUE_PART` and the user's messages so far (`USER_MESSAGES_PART`).
- Check (`_check`, `agent_jobs/check.py`): the final gate when the worker has ended. It is `test -s` of the files the job names (`Check.default`) and the command the worker gave in `finish` (`check`), joined with `&&`, run in the folder in a clean shell: `env -i` with the sandbox `HOME` (`/home`, the same as bash), `PYTHONNOUSERSITE=1` and `PATH=/usr/local/bin:/usr/bin:/bin`, so no saved shell state, exported variables, stand-in for sudo or user-site Python package installed outside the project passes. It passes with exit code 0, or 124 when its own `timeout` stopped a program that was still running. A check that uses `sudo`, `su`, `apt`, `apt-get`, `dpkg`, `pip install`, `npm install` or `/tmp` (`Check.FORBIDDEN`) is dropped for the files check alone. A job without any check passes unless its worker crashed.
- Retry: a failed check runs the job once more (`MAX_TASK_RETRIES` = 1) with a new worker in the same folder, so with the same notes, whose goal adds what failed (`RETRY_PART`: the check and its output, or the worker's error). No LLM call. If it fails again, the job fails with `JOB_FAILED_PART`.
- Result: `{summary, details, folder, attachments?}`: the worker's summary, its result (`Worker.result_text`) with the check (`CHECKED_PART`, `NOT_CHECKED_PART`) and the folder. No LLM call.
- Files (`delivery`): the files the worker's tools held for the user, and the files of the folder the job names that are there, else the files the worker changed, without build output and without the notes (`BUILT`: `build/`, `CMakeFiles/`, `target/`, `.rueckgrat/`, `*.o`, ...), at most `MAX_DELIVERED` (20). When that is more than one sandbox file, the report attaches one zip of them named like the folder (`demo.zip`), not each file; a single file stays a file. A failed job sends them too.

## The project index

A large project does not fit into one context, so each project folder gets an index (#263, `ProjectIndex`, `utils/project_index.py`): a map the worker reads instead of the whole project. It lives in the folder's `.rueckgrat/` next to the notes, is made by the hub (never by the worker) and is never delivered (`BUILT`) or committed (a clone's `.git/info/exclude`):

- `index.md` (`INDEX_FILE`), the top layer the worker reads first (`WORKER_NOTES_PART`): the project's summary, its main folders (two levels when they fit in 30 lines) with their file counts and summaries, its entry points (python main guards, functions named `main`), the files that say how it builds and tests (CMake, make, pyproject, package.json, Dockerfiles, compose, shell scripts, CI workflows, at most two folders below the top), a pointer to `conventions.md` and its size and languages (`INDEX_MD`).
- `index.db` (`INDEX_DB`), sqlite: `files` (path, language, content hash, size, lines, summary), `symbols` (name, kind, path, first and last line, signature, first doc line), `refs` (name, kind `call`, `class`, `import` ..., path, line and the function or class it is in) and `folders` (path, summary, the hash of what its summary was made from). The paths are relative to the project folder. The hub reads and writes it through `SandboxVolume`'s reader containers: it is loaded into memory (`sqlite3` `deserialize`) and written back whole.
- `conventions.md` (`CONVENTIONS_FILE`), always made for a cloned project (`scan_conventions`): five short sections (`INDEX_CONVENTIONS_SECTIONS`): how to check a change, how the parts talk to each other, code style, where things go, housekeeping, and the list of its sources. One LLM call writes it from the project's docs and configs (README, CONVENTIONS, CONTRIBUTING, DEVELOPMENT, AGENTS.md, CLAUDE.md, `.cursorrules`, `.github/copilot-instructions.md`, `.editorconfig`, linter and formatter configs, Makefile, package.json, pytest.ini, CI workflows, `docs/`; `CONVENTION`; the project's own rules, `CONVENTION_FIRST`, get twice the share) and a code sample from the index (`_sample`: folders, test files, the signatures of the files whose classes most others use) so style and layout can be read where nothing says them. Only what an agent could get wrong, a section the sources don't cover says not found, the agent never commits (always there), and the reply is cut to 60 lines. The prompt is held to `CONVENTIONS_TOKENS` (5000 estimated tokens, kept from when the call went to the small instruct LLM whose slot is 8192; it is safe for the general LLM too). Without an LLM it says not distilled yet. In a new project the worker writes it itself as it decides them.

Symbols and references come from tree-sitter (`SourceFile`): `tree-sitter-language-pack` has the grammar of each language and its tags query, whose `definition.*` and `reference.*` captures are the symbols and the calls and class uses, for every language with a tags query (Python too). The imports come from the pack's import extraction, C and C++ includes from the `#include` lines. A file without a grammar (markdown, json, yaml ...) is indexed without symbols. Files larger than `HUB_INDEX_MAX_KB` (256 KB), binary files, build output and the notes are skipped (`BUILT`); there is no limit on how many files. The hub image comes with the common grammars (`TREE_SITTER_LANGUAGE_PACK_CACHE_DIR=/hub/grammars`), others are downloaded on first use.

When (`Controller._prepare` before the worker, `Controller._index` after the check passed): `update` parses the new and changed files again by content hash and forgets the ones that are gone, so after the first time it is cheap. Then the LLM writes the summaries that are missing (`summarize`), bottom up: the files without one (a changed file loses its own), then every folder whose files' or folders' summaries changed, deepest first, then the project from its top level (`INDEX_FILES_PROMPT`, `INDEX_FOLDERS_PROMPT`, `INDEX_PROJECT_PROMPT`, json of `{"summaries": {path: text}}`, up to 25 items or about 9000 characters per call). The model is the general LLM (`llm`, full precision), not the small instruct LLM. Then `index.md` and `index.db` are written. A folder outside `projects/` (a conversation's workdir) gets no index. An index that can't be made is logged and traced (`index`, ok false) and never fails the job.

The worker reaches it through the `project` tool (`ProjectTool`, see `tools.md`): `overview`, `folder`, `file`, `find`, `uses`, `read`.

A git project: `spawn_job` with `repo` (a public `http(s)` repository on any host, `GIT_REPO`: a port and a path of several parts are fine, the scheme is optional and defaults to https; ssh is refused, the sandbox has no keys, `REPO_SSH_PART`). Anything else fails the job with `REPO_INVALID_PART`. The folder is named after the repository (the last part of its path) unless `project` names one. Before the worker, `_clone` runs `git clone --depth 1` into the reserved folder in the contact's sandbox (`SandboxContainer`, `CLONE_TIMEOUT` 900 s, `GIT_TERMINAL_PROMPT=0` so a private or missing repository fails at once; a folder with a `.git` is not cloned again), turns off `core.fileMode` (the contacts' files are also an SMB share, which cannot keep executable bits: every file looks like 0755) and adds `.rueckgrat/` to `.git/info/exclude` (`clone_script`). A job that continues a folder that already had a repository gets the same `core.fileMode` setting (`_ignore_filemode`, `filemode_script`). A failed clone fails the job (`CLONE_FAILED_PART`). The job then continues the repository's work (`CONTINUE_PART`), after a full index, the conventions and the summaries.

Subagents are not used: one coherent piece of work stays with one worker. A side quest with its own small context (e.g. research that returns a short summary) is future work.

## User messages while a job runs

Every chat message the user sends to a conversation is also handed to its running job (`SpawnAgentJobTool.add_message`, called in `main.py` before the chat turn starts). The controller passes it to the running worker (`Worker.add_message`), whose next turn shows it under its goal (`USER_MESSAGES_PART`), and keeps it for a retry's goal. The chat turn itself still runs normally. If that turn calls `spawn_job` again, it gets `SPAWN_JOB_RUNNING_PART` instead of a second job.

# Workers

A worker (`Worker`, `agent_jobs/worker.py`, #230) reaches one goal in a loop: a whole job, or the lookup of a task or companion pass. Each `step()` is one turn:

1. The model sees its role, its goal, its folder (`FOLDER_PART`), the files check (`WORKER_CHECK_PART`), a job's notes (`WORKER_NOTES_PART`, below), the user's messages so far, its tools with their instructions (`BASH_LOOP_PART` instead of the one-turn rules of a tool setup) and `finish`, its turns so far and what is left of its budget.
2. It replies with one LLM call (temperature 0.3): `{"note": "...", "calls": [...]}` with 1 to `CALLS_PER_TURN` (3) calls. With `HUB_JOB_WORKER_JSON` on (the default) the reply is held to that JSON by a schema (`turn_schema`, the node's grammar). Without it, `parse_turn` reads JSON, fenced JSON, `{"name", "arguments"}` and the XML that Qwen models write (`<tool_call><function=NAME><parameter=KEY>VALUE`). Nothing is dropped silently: what can't be read, a call of a tool the worker does not have, a reply without a call, calls over the turn's limit and a reply that was cut off each come back to the model in its next turn.
3. The calls run one after another (`ToolRegistry.execute`, in the background, with `JOB_LLM_TIMEOUT` for tools that call the LLM). The model sees each result in its next turn, cut to 4000 characters (start and end). A bash call counts as failed when its exit code is not 0 or 124.

The grammar and thinking: the node turns Qwen's thinking off on every call (`enable_thinking: false`) and keeps `reasoning_content` and `<think>` out of the content, so thinking never meets the grammar. The schema's `note` comes before the calls, so a model reasons there first. A reply that comes back empty from a node that answered is asked once more without the grammar (`_ask`); a node that did not answer (`Infrastructure.chat` returns `None` and names the reason in `info["error"]`, which `AgentJob.chat` keeps in `llm_error`) is not asked again. Without the grammar (`HUB_JOB_WORKER_JSON=false`) the model may think and write freely, at the cost of more replies that can't be read.

Its tools are fixed when it starts, with no tool detection:

- A job's worker: `JOB_TOOLS` (the shell and files, lookup, images and speech, `search_memory`), not `take_photo` or `share_file`: the job delivers the files.
- A pass's lookup: its kind's list (`TaskJob.ALWAYS_TOOLS`, the companion's `ALWAYS_TOOLS`; a companion also drops the tools the user's settings exclude). See below.
- A worker with `bash` or `edit_file` backs the contact's files up before it starts (`SandboxVolume.snapshot`, see Files): what a files reset brings back. A failed backup does not stop it.
- A job's worker with `bash` starts in its folder: one uncounted `mkdir -p <folder> && cd <folder>` before its first turn (`_enter`), so a new project folder exists and its commands start there.

A job's worker keeps its state in files, in the folder's hidden `.rueckgrat/` (`AGENT_FOLDER`, `WORKER_NOTES_PART`): `todo.md` is its plan as a checklist with one item for each thing the goal asks (also what has to be removed or changed), written first and ticked off as it goes (an item only goes when it is done), and under it the facts it learns (where things are, what calls what, with file and line), because only its last turns are shown whole: before it reads a file again it writes down what it needs from it; `PROJECT.md` (`PROJECT_FILE`) says in its first line what the project is (`SandboxVolume.projects` lists that line), then how to run and test it, the decisions and what is still open. It reads them first when it continues and updates them before it finishes, so a resumed job, a retry or another model picks the work up cold. A project made before this kept its `PROJECT.md` at the top of the folder: `projects` still reads that one when there is no `.rueckgrat/PROJECT.md`, and the worker is told to move it. It builds, runs and tests what it makes while it works and names the command that proves it in `finish`. A syntax check alone does not show that the goal is reached: its summary says only what it checked and names every part of the goal that is not done or not checked (`JOB_FINISH_TOOL_PART`). When the folder has an index (`index.md`, see "The project index"), it reads that first and finds files and names with the `project` tool and asks `uses` for who calls a name before it changes related code; it follows `conventions.md`, and writes it in a new project.

The context stays small: the newest turns are shown whole as long as they fit (`_history`, at least `MIN_KEEP_TURNS` (4)): `PROMPT_SHARE` (75%) of the LLM slot's context in characters minus the first message and the room of the earlier lines (`_keep_chars`), so the rest of the slot stays for the reply. In a 40k-token slot with a first message of about 8k tokens, a turn of three 35-line reads is about 7k characters and 8 turns are shown whole. Older turns become one short line per call at the end of the first message (`_earlier`; a read says which lines of which file it read), and long arguments of the turns shown again are cut. Turns that are the same several times in a row are one entry (`5-40 (the same 36 times):`). The lines get `EARLIER_SHARE` (10%) of the LLM slot's context in characters (`Infrastructure.slot_context()`, 8192 tokens when unknown); when a very long job has more, the oldest turns are left out and `WORKER_LEFT_OUT_PART` says how many (a job's worker: `WORKER_LEFT_OUT_NOTES_PART`, its notes keep what matters of them).

A job's worker is also told when it loops (`Worker._notice`, added to a call's result): a `read_file` or `project` call it made before with the same arguments and no file written since gets `WORKER_REPEAT_PART` (which turn, how many turns ago), and `NO_PROGRESS_CALLS` (40) calls in a row without a worked `edit_file` or `write_file` get `WORKER_NO_PROGRESS_PART` once (look at the todo, work on an open item or finish and name what is not done). A written file starts both again. A pass's lookup has no notes and no notices. Each turn's note is a line `note` in the job's protocol (`trace`).

## How a worker ends

A worker ends in one of four ways, and the first three are just "done": the controller's check decides the rest.

- `finish(summary)`, as the last call of a turn when the goal is reached or it can get no further. A job's worker also gives its `check` (`JOB_FINISH_TOOL_PART`). Calls after it in the same turn are not run. It is not counted.
- Its calls are used up: `HUB_JOB_WORKER_CALLS` (1000) calls per worker (`PASS_CALLS`, 8, for a lookup). Its last note is the summary.
- Its time is up: `HUB_JOB_WORKER_MINUTES` (480) minutes, the same 8 h as the controller (`compose.yml`, the hub's environment). Its last note is the summary.
- It is stuck: `MAX_FAILED_TURNS` (3) turns in a row without a call (a down LLM, a model that writes nothing it can use) end it with an `error`, with the LLM's reason when the node did not answer. A turn without a call counts as one call, and after a chat the node did not answer it waits `FAILED_CHAT_WAIT` (2 s). A lookup that fails this way is a failed lookup (`PASS_FAILED_PART`).

A crash (an exception) is an `error` too. The prompt says that facts come only from tool results and the goal, that one reply holds at most about `long_reply_tokens()` × 3 characters (`_reply_chars`), so a bigger file is written in parts, and that only the check decides whether the goal is reached.

Its result is `{summary, details, tools, changed, check?, saved?, attachments?}` or `{error, details}`. `Worker.result_text` is how a result goes into the job's result and a pass's prompt. It lists the tools that were really called and the files that were really changed or saved (with full paths) or held.

# Results back to the user

When the controller has finished, `SpawnAgentJobTool._run` saves the result and reports:

- done: `jobs.status = 'done'` with the result JSON. The report task is `SPAWN_JOB_REPORT_PROMPT` with the summary, the details (the worker's result with its check), the job's folder (the report names it) and the names of the attached files (`SPAWN_JOB_ATTACHMENTS_PART`): one or two sentences on what the job did, using only what the result shows; files come with the message only when ATTACHED lists them.
- failed: `jobs.status = 'failed'`. The report task is `SPAWN_JOB_FAILED_PROMPT` with the reason (cut to `FAIL_REASON_CHARS`, 1200 characters): after how many attempts and what failed (the check and its output, or the worker's error). The report uses only what the reason says and does not promise to try again. The files made so far are attached anyway (`Controller.delivery`), as unfinished (`SPAWN_JOB_PARTIAL_PART`).
- cancelled: `jobs.status = 'cancelled'`. The report task is `SPAWN_JOB_CANCELLED_PROMPT`.

The report is one LLM call in the contact's persona (temperature 0.7). Without a reply, a fixed sentence is used instead. The report waits while a reply is being made in the conversation (`Turns.busy`). Then it is posted with `AgentJob.post_message` as the contact's assistant message, so later replies see it in the history. The files the workers held are attached to that message (`ToolRegistry.attach_held`), for a done or a failed job, not for a cancelled one. The `JobMonitor` links the message to the job ("open protocol" under it).

At the end of the job a `"done"` status goes to the user, if they are connected and no reply is being made, so the spinner of the workers' tool status messages stops.

# Lifecycle and state

## The jobs table

`jobs` holds one row per `spawn_job` job. Its `folder` column is the job's folder from the moment it is chosen, for a running, failed or cancelled job too (`fail_stale_jobs` keeps it), so the next job of the conversation continues there (`ChatDB.conversation_jobs`).

| Status | Set by |
| --- | --- |
| `initializing` | `add_job`, when the tool starts the job |
| `running` | the job thread, before the controller runs |
| `done` | the job thread, with the result (`{summary, details, ...}`) |
| `done_with_warnings` | jobs of before 0.32.0 only (steps the sandbox could not check), kept so their rows still read |
| `failed` | the job thread, on an error, or at hub start for a job that was still `initializing` or `running` (`fail_stale_jobs`: `{"error": "interrupted", "details": "hub restarted"}`) |
| `cancelled` | the job thread, after a cancel |

## Protocols

Every job, task pass and companion pass has a protocol (`agent_jobs/protocol.py`), written to the database as it happens:

- `job_protocols`: one row (kind `job`, `task` or `companion`, the contact, the conversation, the user message that started it, the report message, the calendar row of a pass, the current plan, the time limit, `status`). A protocol is `running` until it ends as `done`, `failed` or `cancelled` (`done_with_warnings` only for jobs of before 0.32.0). At hub start, protocols still `running` become `interrupted`, and protocols older than 24 hours (`PROTOCOL_RETENTION_HOURS`) are deleted.
- `protocol_lines`: one line per action (`job_started`, `project`, `step_started`, `spawned`, `tools`, `done`, `check`, `retry`, `user_message`, `delivery`, `result`, `cancelled`, `timed_out`, `job_finished`, `pass_started`, `pass_finished`, ...), with agent, step and task. Text values longer than 80 characters are moved to the protocol's outputs.
- The tool calls of each worker, with arguments, success, error and duration.

A write that fails is logged and never fails the job.

## Time limits

| What | Limit |
| --- | --- |
| A `spawn_job` controller | `DEFAULT_TIME_LIMIT`, 28800 s (8 hours) |
| Each of its workers | `HUB_JOB_WORKER_MINUTES` (480 min) and `HUB_JOB_WORKER_CALLS` (1000 calls), at most the controller's limit, from the moment the worker starts |
| One LLM call of an agent | `JOB_LLM_TIMEOUT`, 1800 s (a worker: at most what is left of its time) |
| A task pass or a companion pass | 5400 s |

A controller that times out stops its workers as well.

## Cancel

The Backroom's cancel sends `{"cancel_job": {"job_id"}}`. `JobMonitor.cancel` only acts on a running job of the same user that has a cancel callback, which only `spawn_job` jobs have. `SpawnAgentJobTool._cancel` marks the job cancelled and stops the controller and its workers. The job thread then saves it as cancelled, and the contact reports it.

## The Backroom

`JobMonitor` (`agent_jobs/job_monitor.py`) is the live view of all running jobs and passes, one per hub. The controller's progress is 0 until the folder is chosen and half way while its worker runs (step 1 of 1 is `1 / 2`). The frames (`jobs`, `job_update`, `protocol_lines`, `protocol_output`) are described in `communication.md`. In the chat client this is `backroom_page.py`. A job card shows `done_with_warnings` as "done with warnings", in the warning color (`backroom_job_card.py`).

# The user's tasks

The `task` tool (`tools/task_tool.py`) manages things the user wants a contact to do at a set time, once or repeating: `create`, `list`, `edit`, `cancel`. A task is a row of `companion_calendar` with kind `task` (`UserTasks`, also behind the `/tasks` routes). Its prompt lists the contact's open tasks with their ids. A tool note tells the setup that `spawn_job` is for work now and `task` for anything later or repeating.

When a task is due, `CompanionScheduler` runs a `TaskJob` (`companion/task_job.py`) on its own thread:

1. It picks the conversation the task was asked in, or opens a new one if that was deleted (the contact's other tasks without a conversation move there too). It reads the contact's background jobs of the last day with their real state from the `JobMonitor` (`_jobs`, the newest `JOB_LINES` (5)): they go into the lookup's goal and the message's prompt (`TASK_JOBS_PART`), so a task that checks a job reads its state there instead of starting a job to check it, and the message never says a failed or finished job is still running.
2. Its lookup (`lookup`): a `Worker` loop on the task text (`PASS_GOAL_PART`), with `PASS_CALLS` (8) calls and what is left of the pass's time. Its tools: `TaskJob.ALWAYS_TOOLS` (`search_memory`, `spawn_job`, a poll or a map, and lookup). It finishes with what it found; a failed lookup says so in the message's prompt, so the message does not claim it worked.
3. One LLM call in the contact's persona (`user_task_prompt`, temperature 0.7) writes the message. A task that only reports a change and finds none answers `TASK_SILENT`, and nothing is posted. Without a reply, the message is the task text with ⏰.
4. It waits for a reply being made in the conversation, at most 120 s, then posts the message (with the alarm if the task has it) and the files, poll or map the tools held.

Tasks fire whatever the companion's chattiness or quiet hours. A one-off task that was due while the hub was down runs late and says so. A repeating task skips the runs it missed then and re-arms.

# Companion passes

A companion is opt-in per contact. The contact gets a life of its own between conversations and may write first. Every night it plans its day on a private calendar: events of its own life, news scans, an evening reflection and check-ins with the user, only what fits its character. Each planned entry runs as a companion pass with the usual tools (e.g. websearch for the news) and may send the user a message, sometimes with a photo. The evening reflection carries open threads into the next day's planning.

A contact with `profile.companion = 1` has a calendar (`companion_calendar`). `CompanionScheduler` (`companion/scheduler.py`) is one thread that sleeps until the next due row (at most 60 s), then runs the passes one by one on that thread. No `TaskQueue` worker is held, so chats are never starved by companions.

- A new companion gets a daily `planning` row at 00:05 local time and a first planning right away.
- A due row fires once if its occurrence is at or after the cutoff (the last local midnight, or the companion's last run if that is later). Older rows are marked `missed`. Daily rows re-arm to their next future occurrence.

A `CompanionJob` (`companion/companion_job.py`) is one pass:

1. Its lookup (`lookup`): a `Worker` loop on the pass's intent (`prompts.intent`), like a task's. Its tools: the companion's `ALWAYS_TOOLS` (`search_memory`, `take_photo` if the contact's settings allow photos, lookup, a poll or a map, and `share_file` for the contact's sandbox files). It may not make images, files or audio, start jobs or reset the sandbox. A failed lookup is left out.
2. One LLM call in the contact's persona with the local time, the day's calendar, the last reflection, the last 10 messages, the conversation summary and the lookups. It answers in JSON: `calendar` (new rows of kind `event`, `check_in`, `news` or `reflection`, later today or tomorrow, at most 36 h ahead), `message` and `thoughts`.
3. New rows are checked and capped by the contact's chattiness. A message is only sent if `CompanionSettings.may_message` allows it (limits per day, the gap between messages, quiet hours, a user who wrote within the last 30 minutes), no reply is being made, and the contact is still a companion.
4. A message is held as two versions (`Outreach`): `surprise` is posted when the user opens the contact, `reach_out` when the reach window passes (one hour by default). The photo, files, poll or map the tools held are kept with it and posted with whichever version is sent; an offered file is read from the sandbox files only then.

What each pass decided is kept in `companion_log`.

# Files

Each contact has persistent sandbox files: a Docker named volume (`SandboxVolume`, `utils/sandbox_volume.py`). It is mounted at `/home` into the contact's sandbox container, where the `bash` commands of all its conversations run, so projects outlive a conversation. The hub starts its containers through the host's Docker socket. Its layout:

```
projects/<name>/        one folder per project
projects/<name>/.rueckgrat/  the agent's notes: PROJECT.md (its first line names the project), todo.md
workdir/<conversation>/ where bash starts in a conversation
data/documents/<hash>/  the files write_file writes (<hash> of the content)
data/images/            generated images
data/tts/               generated speech files
.cache/rueckgrat/shell/<conversation>/  the bash terminal of a conversation
```

The sandbox, reader and backup containers use the image `rueckgrat-sandbox` (`SANDBOX_IMAGE`, `rueckgrat/sandbox/Dockerfile`): `python:3.11-trixie` (Debian with git, curl, gcc, g++, make, autoconf and the common `-dev` libraries) with SDL2 (image, ttf, mixer), pkg-config, cmake and ninja, and numpy, pandas, matplotlib, pillow, seaborn, scikit-learn, scipy, scikit-image and plotly in the system `python3` (a project venv does not see them). The user `sandbox` (uid 1000, home `/home`) has passwordless sudo.

The sandbox container (`SandboxContainer`, `utils/sandbox_container.py`): one per contact (`rueckgrat-sandbox-contact-<id>`, label `rueckgrat.contact_files=sandbox`), made on the first command with `sleep infinity` and `init`, kept running, so what `sudo apt-get` installs stays while it lives. Each command runs with `docker exec` as uid 1000 in its own session (`setsid`) under `timeout` (120 s); what it left running is killed when it ends, so the commands of several conversations can run at once. The folder, variables and functions of a conversation carry over through the shell state (`RESTORE`). Limits: 2 GB memory, 2 CPUs (`MAKEFLAGS` and `CMAKE_BUILD_PARALLEL_LEVEL` set to 2, the prompt says so), 256 processes; all capabilities dropped except `CHOWN`, `DAC_OVERRIDE`, `FOWNER`, `FSETID`, `SETUID`, `SETGID`, `KILL`, `AUDIT_WRITE` (what sudo and apt need); not privileged, no Docker socket, no host folder. `no-new-privileges` is off (sudo needs it), so root inside the container would be root of the host's kernel with those capabilities: the containers run in gVisor (`HUB_SANDBOX_RUNTIME`, `runsc` by default, `install.sh` installs it on the host from gVisor's apt repository and registers it with Docker with `--allow-suid`, `register_gvisor`) to keep it away from the kernel. gVisor ignores the setuid bit of `sudo` without `--allow-suid`, so sudo fails ("unable to change to root gid"): a `runsc` without it gets a warning in the hub's log, with the command that registers it again (`sudo runsc install -- --allow-suid && sudo systemctl reload docker`; the sandbox containers made before need removing, `docker rm -f` them, the next command makes them again). A Docker without `runsc` gets `runc` and a warning in the hub's log (`runtime`). The `SandboxReaper` stops containers idle for `HUB_SANDBOX_IDLE_MINUTES` (1440, 24 hours), the next command starts them again. When the hub starts, and on use, a container of an older image or another runtime is made again: the files stay, and the packages `sudo apt` installed are installed again (`_replay`). The image records them after every apt run (dpkg's `Post-Invoke`, `/usr/local/sbin/rueckgrat-packages`: the manually installed packages beyond the image's) in the files (`.cache/rueckgrat/apt-packages`); a package the new image's Debian lacks is logged and left out.

The backup: a second volume per contact (`rueckgrat-backup-contact-<id>`, label `rueckgrat.contact_files=backup`) that only the hub's helper containers mount, the agent never reaches it. Before a worker with `bash` or `edit_file` starts, the files are copied into its `latest/` (`SandboxVolume.snapshot`); files larger than `HUB_SANDBOX_BACKUP_MAX_MB` (0, no limit) are not copied, the backup before stays and the worker's trace says so. `reset_sandbox` resets the sandbox: `system` (the default, a fresh start when the system is broken) removes the container and the record of its packages (`SandboxContainer.reset`: made again from the clean image on the next command, nothing installed again, the files stay); `files`, only when the user asks, copies the current files to `safety/` (a last resort for the admin, the agent cannot bring it back) and brings back `latest/` (`SandboxVolume.restore`), the record of the packages written again from the container; `all` both.

The workers of a job write into this same volume, a job in its project folder. `.rueckgrat/` is never delivered with a job's report (`BUILT`); `share_file`, the zip download and the network drive treat it like any other folder (`share_file` skips hidden files, so it names them as not attached). The files a worker's tools hold for the user (`write_file`, `share_file`, `generate_image`, ...) end up attached to the job's report.

The user can open these folders as a network drive (`FileShare`, `utils/file_share.py`). `HUB_FILE_SHARE` picks `webdav` (served by the hub) or `smb` (the hub manages the SMB service's users and shares), or none. There is one folder per contact, named `<name> (<id>)`, with the hub login. The app's network settings show each folder's address. Names in `HUB_FILE_SHARE_EXCLUDE` (virtual environments, caches, installed packages) are not shared. The user sees the files while the AI works on them.

The volume is removed with the contact, or by the maintenance task after 30 days without a message in any of the contact's conversations, together with its backup and sandbox container.

# Memory and conversation

- An agent's messages (job reports, task results, companion messages) are normal assistant messages of the contact. Later chat replies see them in the history.
- `search_memory` and `find_tools` are prompt tools that every tool setup offers. Agents have no tool setup: a job's worker and the lookups of task and companion passes have `search_memory`. `remember` is not offered to workers or passes, and a chat reply calls it itself at its end (`REPLY_TOOLS`).
- A job's memory is its folder: the notes in `.rueckgrat/` and the earlier jobs of the conversation in that folder (`CONTINUE_PART`), not the conversation. The workers see neither the chat history nor the contact's persona.
- A companion pass reads the conversation's last messages and summary. A task pass and a job report use the contact's persona with the conversation (`PromptCompiler`).
- After a chat turn, `UpdateContextTask` updates the conversation's context. Agent messages do not start one.