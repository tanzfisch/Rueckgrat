"""
the tools' texts for the llm: every prompt of a tool (its instructions with parameters and examples), its one line for the
tool index (*_DESCRIPTION), the notes its results and planned results give the reply, the texts of its own llm calls, and
the sections ToolRegistry wraps around the tools' instructions. each Tool class picks its own constants from here.
the laya decision questions (Tool.question) stay with their tools, they are tuned with their scores.

plain constants are used as they are: the tool prompts hold literal json examples with single braces, never call .format on them.
templates, filled with str.format (literal braces doubled):
  TOOL_PLANNED_PART                           name: the tool's name
  TOOL_CUT_OFF_PART                           name: the tool whose last call was cut off
  TOOL_LENGTH_PART                            name: the tool of the last call of a setup reply that hit its token limit
  TOOLS_RECOMMENDED_PART, TOOLS_REPLY_PART,
  TOOLS_OPTIONAL_PART, TOOLS_MANDATORY_PART   tools: the instructions of the offered tools (ToolRegistry.get_tools_prompt)
  MAP_LOOKING_UP_PART                         query: the address of the call
  MAP_SHOWN_PART                              name: the found place's display name
  POLL_SHOWN_PART                             question, options (joined by " | "), choices: POLL_ONE_CHOICE_PART or POLL_SEVERAL_CHOICES_PART
  PRICE_FOUND_PART                            query, findings: one PRICE_FINDING_LINE per find, best first
  PRICE_FINDING_LINE                          place, title, price, currency, shop, note: " (the note)" or ""
  PRICE_NONE_PART                             query: the product searched for
  WEBSEARCH_FOUND_PART                        query: the search, answers: one WEBSEARCH_ANSWER_LINE per answer, most accurate first
  WEBSEARCH_ANSWER_LINE                       source: the site's name, answer: what the page says, url: the page
  WRITE_FILE_ATTACHED_PART                    file_names: the files, comma separated
  WRITE_FILE_NOT_ATTACHED_PART                problems: what could not be attached, "; " separated
  WRITE_FILE_SAVED_PART                       paths: where write_file kept its files, comma separated
  WRITE_FILE_PROMPT                           documents: the folder write_file keeps a plain name in, files: the sandbox files folder
  WRITE_FILE_REFUSED_PART                     name: the file write_file does not write (audio, image, archive)
  FILE_EXISTS_PART                            path: the full path that is taken
  FILE_TOO_LARGE_PART                         path: where it is kept, size, limit: MB
  SHARE_FILE_PROMPT                           files: the sandbox files folder
  TEXT_TO_SPEECH_PROMPT                       files: the sandbox files folder, tts: the folder the audio files are kept in
  TEXT_TO_SPEECH_MADE_PART                    name: the audio file, minutes: its length
  TEXT_TO_SPEECH_NOT_TEXT_PART                name: the file that is not text
  TEXT_TO_SPEECH_FAILED_PART                  name: the call's name, reason: what went wrong
  TEXT_TO_SPEECH_PLANNED_PART                 name: the call's name
  JOIN_FILES_PROMPT                           files: the sandbox files folder, tts: the folder audio is kept in,
                                              documents: the folder text is kept in
  JOIN_FILES_MADE_PART                        name: the joined file, count: how many files, length: JOIN_FILES_AUDIO_PART or ""
  JOIN_FILES_AUDIO_PART                       minutes: the audio's length
  JOIN_FILES_FAILED_PART                      name: the call's name, reason: what went wrong
  MAKE_PDF_PROMPT                             files: the sandbox files folder, documents: the folder a plain name is kept in
  MAKE_PDF_MADE_PART                          name: the pdf
  MAKE_PDF_DIAGRAMS_PART                      errors: "diagram n: why" of each diagram not drawn, "; " separated
  MAKE_PDF_NOT_TEXT_PART                      name: the file that is not text
  MAKE_PDF_FAILED_PART                        name: the call's name, reason: what went wrong
  BASH_PROMPT                                 files: the sandbox files folder, timeout: seconds per command, workdir: the
                                              conversation's own folder, project_dir, documents, images: the folders of
                                              the layout, project_file: a project's PROJECT.md in its folder,
                                              projects: BASH_PROJECT_LINE lines, BASH_NO_PROJECTS_PART or
                                              BASH_PROJECTS_UNKNOWN_PART, turns: BASH_ONE_TURN_PART (a tool setup) or
                                              BASH_LOOP_PART (an agent job's worker, Worker)
  READ_FILE_PROMPT, EDIT_FILE_PROMPT          files: the sandbox files folder
  PROJECT_PROMPT                              files: the sandbox files folder, index: a project's index.md in its folder
  PROJECT_*_PART, PROJECT_*_LINE              #263 the project tool's results (ProjectTool): paths in full, the index's rows
  READ_FILE_PART                              path: the full path, first, last: the lines shown, total: its lines, lines: the
                                              numbered lines
  EDIT_FILE_WRITTEN_PART                      path: the full path, lines: its lines now
  EDIT_FILE_REPLACED_PART                     path, lines, old_lines, new_lines: the lines of the old and the new text
  READ_FILE_EMPTY_PART, READ_FILE_BINARY_PART path: the full path
  READ_FILE_TOO_LARGE_PART, EDIT_FILE_TOO_LARGE_PART  path, limit: MB
  EDIT_FILE_NOT_FOUND_PART, EDIT_FILE_NO_FILE_PART    path
  EDIT_FILE_MANY_PART                         path, count: how often the old text is in the file
  BASH_PROJECT_LINE                           name: a project's folder, summary: the first line of its PROJECT.md
  SPAWN_JOB_PROMPT                            jobs: SPAWN_JOB_JOBS_PART or "" (SpawnAgentJobTool.prompt_for)
  SPAWN_JOB_JOBS_PART                         jobs: SPAWN_JOB_JOB_LINE lines, the conversation's newest jobs first
  SPAWN_JOB_WORKING_PART                      folder: the conversation's last job's folder (SpawnAgentJobTool.working_line)
  SPAWN_JOB_JOB_LINE                          id: the job's id, folder: its folder, status, prompt: its start
  SPAWN_JOB_STARTED_PART                      job_id, folder: the folder the job works in, how: SPAWN_JOB_CONTINUES_PART
                                              or SPAWN_JOB_NEW_PART
  SEARCH_MEMORY_CONVERSATION_QUESTION_PART    summary: the start of an earlier conversation's summary
  SPAWN_JOB_REPORT_PROMPT                     prompt, summary, details, folder: the job's folder, attachments:
                                              SPAWN_JOB_ATTACHMENTS_PART or ""
  SPAWN_JOB_ATTACHMENTS_PART                  names: one "- name" line per held file
  SPAWN_JOB_CANCELLED_PROMPT                  prompt, name: the job's name
  SPAWN_JOB_FAILED_PROMPT                     prompt, name, reason, attachments: SPAWN_JOB_PARTIAL_PART or ""
  SPAWN_JOB_PARTIAL_PART                      names: one "- name" line per file the failed job's workers held
  FIND_TOOLS_PART                             task: what the find_tools call asked a tool for
  FIND_TOOLS_FOUND_PART, FIND_TOOLS_NONE_PART,
  FIND_TOOLS_OFFERED_PART                     task, tools (not for none): the tools found, comma separated
  FIND_TOOLS_ROUND_PART                       task: added to the original prompt of the rounds of the found tools
  TOOL_NOTES_PART                             notes: the TOOL_NOTE_* lines of the offered tools, one "- " line each
A tool's own texts never name another tool: how tools are used together is in the TOOL_NOTE_* texts (ToolRegistry.TOOL_NOTES).
"""

# ---------------------------------------------------------------- tool index, how the tools are offered (ToolRegistry, Tool)

# how tools are used together, the tools themselves know nothing of each other. ToolRegistry.TOOL_NOTES: a note goes into a
# tool setup when one of its tools is offered there and all of them can be used in it
TOOL_NOTES_PART = """
HOW THE TOOLS WORK TOGETHER
{notes}
"""
TOOL_NOTE_SPAWN_JOB_CALCULATE = "Simple arithmetic goes to calculate, not to spawn_job."
TOOL_NOTE_BASH_WRITE_FILE = ("A software project or several files at once are made with bash in your sandbox files, not with write_file: "
                             "write_file writes one text file.")
TOOL_NOTE_BASH_SHARE_FILE = ("The user does not see the files bash makes: give them files or a project folder with share_file afterwards. "
                             "share_file calls in the same answer as the bash calls that make the files run after them.")
TOOL_NOTE_CONVERT_WEBSEARCH = "Prefer convert over websearch for exchange rates and metal prices."
TOOL_NOTE_WEATHER_WEBSEARCH = "Prefer weather over websearch for the weather."
TOOL_NOTE_SPAWN_JOB_TASK = ("spawn_job is for work now, not for anything at a later time or repeating (reminders, alarms, every day, "
                            "every hour, watching a price): that is task.")
TOOL_NOTE_WRITE_FILE_TEXT_TO_SPEECH = ("write_file writes text only, never audio. An audio file comes from text_to_speech: write a "
                                       "long text into files first, then text_to_speech speaks the files.")
TOOL_NOTE_WRITE_FILE_MAKE_PDF = ("A PDF comes from make_pdf, write_file can not write one: make_pdf takes the markdown itself, "
                                 "or the markdown files written before.")
TOOL_NOTE_TEXT_TO_SPEECH_JOIN_FILES = ("Audio made of several parts (chapters, episodes, scenes) is one text_to_speech call over all its "
                                       "text files in order, or one text_to_speech call per part followed by join_files, which joins the "
                                       "audio files in order.")

TOOL_PLANNED_PART = "{name} runs in the background, its result is shown to the user under your answer when it is done"

TOOL_CUT_OFF_PART = ("the last {name} call was cut off, the tool setup got too long, it did NOT run. "
                     "Its work is missing: tell the user which part is not done")
TOOL_LENGTH_PART = ("the tool setup hit its length limit after the last {name} call: the calls it did not write are missing, "
                    "tell the user which part is not done")

TOOLS_RECOMMENDED_PART = """
These tools may be needed, the detection was not sure. YOU decide whether the user's latest message really asks for what a tool does.
Call one only when it clearly fits the message, not because it is offered. Their full instructions:
{tools}

HOW TO CALL:
Call a recommended tool only when the message needs it. If none of them fits, output nothing for them.
If you do call a tool, write ONE line of JSON per call, exactly in the format shown above, with the values for the query filled in.
Writing about a call does nothing, only a JSON line runs the tool. Do not describe the call in words, no headings like "TOOL CALL:", no analysis.
"""

TOOLS_REPLY_PART = """
TOOLS IN YOUR REPLY:
You can use these tools on your own in any reply, the user does not have to ask for them. Their full instructions:
{tools}

HOW TO CALL:
Write your reply to the user first. Only when a tool is useful, add ONE line of JSON per call at the very end of your reply, exactly in the format shown above.
The user does not see these lines. Never mention or describe a call in your reply, only a JSON line runs the tool. Most replies need no call.
"""

TOOLS_OPTIONAL_PART = """
These tools are optional: YOU decide on your own whether to use them. The user does not ask for them and does not have to mention them.
Judge from the conversation whether a tool helps you answer well, e.g. remembering something worth keeping or looking up an earlier memory. Their full instructions:
{tools}

HOW TO CALL:
Call an optional tool whenever you find it useful for this message, also when the user did not ask for it. If none of them is useful, output nothing for them.
If you do call a tool, write ONE line of JSON per call, exactly in the format shown above, with the values for the query filled in.
Writing about a call does nothing, only a JSON line runs the tool. Do not describe the call in words, no headings like "TOOL CALL:", no analysis.
"""

TOOLS_MANDATORY_PART = """
These tools must be called. Their full instructions:
{tools}

HOW TO CALL:
Your answer MUST be the tool calls, ONE line of JSON per call, exactly in the format shown above, with the values for the query filled in. Do not skip any of them.
Writing about a call does nothing, only a JSON line runs the tool. Do not describe the call in words, no headings like "TOOL CALL:", no analysis.
"""

# ---------------------------------------------------------------- notes shared by the image tools (generate_image, take_photo)

IMAGE_ATTACHED_NOTE_PART = "it is attached to your message"

# ---------------------------------------------------------------- calculator

CALCULATOR_DESCRIPTION = "exact arithmetic and math (sums, percentages, tips, powers, roots, trigonometry)"

CALCULATOR_PROMPT = """
CALCULATE:
Use for any arithmetic or math (sums, percentages, tips, powers, roots, trigonometry).
Operators: + - * / // % ** ( )
Functions: sqrt, abs, round, min, max, floor, ceil, exp, ln, log10, log2, sin, cos, tan (radians), factorial
Constants: pi, e

Parameters:
- expression (string, required): the math expression to evaluate

Example:
{"tool": "calculate", "expression": "0.15 * 84.50"}
"""

# ---------------------------------------------------------------- bash

BASH_DESCRIPTION = ("runs a bash command in your own persistent sandbox files, shared by all your conversations with the user (git, python, curl, sudo apt-get, network): "
                    "where you create and work on projects and files")

BASH_PROMPT = """
BASH:
Use to work with your files, shared by all your conversations with the user: create, read, edit, list, move and delete files and folders, run command line tools and scripts, clone and work on git repositories, download files. Each call runs one bash command (pipes, &&, heredocs are fine) in your own Linux container (Debian) as a normal user with sudo, with network.
- $HOME is {files}, the files in it are kept (for a week after the last message to you). Like an open terminal, the next call of this conversation goes on in the folder its last one ended in, with its exported variables and an activated venv. A new conversation starts in {workdir}. What sudo apt-get installs stays while the container runs, until it is reset or the sandbox is updated. Running processes do not carry over: what a command starts in the background ends with it.
- The folders, each for one purpose:
  - {project_dir}/<project-name>/: one folder per project (short, lowercase, e.g. fractal_explorer), all its files and subfolders inside. Each has a {project_file}: its first line says in one sentence what the project is, then its status and how to run it. Write it when you create the project, update it when the project changes. The hidden .rueckgrat/ folder holds these notes, not the project's own files.
  - {workdir}: this conversation's own folder: scratch work, quick scripts and downloads that belong to no project.
  - {documents}/: the files written for the user, each in its own folder (<hash>/<name>). Read or copy them, do not change them.
  - {images}/: generated images.
- The projects so far (folder: first line of its {project_file}):
{projects}
- Available: bash, coreutils, git, python3 with pip and venv (numpy, pandas, matplotlib, scipy, scikit-learn, scikit-image, seaborn, pillow and plotly are installed), curl, wget, unzip, and for C and C++ gcc, g++, make, cmake, ninja, pkg-config, the common -dev libraries and SDL2 (with image, ttf and mixer). A missing system package: sudo apt-get update && sudo apt-get install -y <package>. git commit works, an author is set. There is no display: GUI programs run without a window.
- {cpus} CPU cores and {memory} GB of memory: builds run {cpus} jobs at once (make and cmake are set up for it, nproc shows more cores than you have).
- Python packages go in a venv in the project folder: python3 -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt
- The command must finish within {timeout} seconds. A program that keeps running (a game, a GUI, a server) runs with a time limit: timeout 10 python3 main.py, exit code 124 then means it ran 10 seconds without crashing. Keep the output short: use head, tail, grep or wc instead of printing big files whole.
- {files} is your own filesystem: create every project and its files here. Nothing loose at the top of {files}.
- Continue earlier work: an existing project is changed in its folder (cd into it first), not started again.
{turns}
- The user does not see these files.

Parameters:
- command (string, required): the bash command, newlines written as \\n

Examples:
{{"tool": "bash", "command": "ls -la"}}
{{"tool": "bash", "command": "git clone --depth 1 https://github.com/psf/requests.git && ls requests"}}
{{"tool": "bash", "command": "mkdir -p shopping_list && printf 'milk\\neggs\\n' > shopping_list/items.txt && cat shopping_list/items.txt"}}
{{"tool": "bash", "command": "mkdir -p ~/projects/fractal_explorer/.rueckgrat && cd ~/projects/fractal_explorer && printf '%s\\n' 'Fractal explorer: a Mandelbrot viewer in python.' '' 'Status: started.' 'Run: python3 main.py' > {project_file}"}}
{{"tool": "bash", "command": "cat > ~/projects/fractal_explorer/main.py << 'EOF'\\nprint('hello')\\nEOF"}}
"""

BASH_PROJECT_LINE = "  - {name}: {summary}"
BASH_NO_PROJECTS_PART = "  none yet"
BASH_PROJECTS_UNKNOWN_PART = "  (not listed here, ls ~/projects shows them)"

BASH_ONE_TURN_PART = """- You write all calls of this step at once and get no second turn: write every command the task needs now, in order, nothing left for later. They run one after another, a later call sees what an earlier one made.
- To create or change a project: one call per file with its whole content in a heredoc (mkdir -p in the first call). Every file the task asks for gets its call."""
BASH_LOOP_PART = """- You see the result of each call before your next one: look first (ls, cat, grep), then change, then build and run what you changed to see that it works.
- A failing command shows its exit code and output: read the error, fix its cause and run it again."""

# ---------------------------------------------------------------- reset_sandbox

RESET_SANDBOX_DESCRIPTION = "starts over with a fresh sandbox from the clean image, your files stay"

RESET_SANDBOX_PROMPT = """
RESET_SANDBOX:
Starts over with a fresh sandbox, the Linux container your commands run in, made again from its clean image: what sudo apt-get installed, changed system settings and every running process go, your files in {files} stay. Use it when you broke the system (packages, settings, a hung process) and want to start over, or the user asks for a clean system. Install what you still need again afterwards.
- what "files": only when the user explicitly asks for it, never on your own: your files in {files} go back to the backup made before the last background job that worked on them, everything changed since then is replaced. The system stays.
- what "all": only when the user explicitly asks for it: a fresh sandbox and the files back to the backup.

Parameters:
- what (string, optional): "system" (the default), "files" or "all"

Examples:
{{"tool": "reset_sandbox"}}
{{"tool": "reset_sandbox", "what": "files"}}
"""

RESET_SANDBOX_WHAT_PART = "what is {what}: it must be \"system\", \"files\" or \"all\""
RESET_SANDBOX_NO_BACKUP_PART = "there is no backup of the files yet, nothing was changed"
RESET_SANDBOX_DONE_PARTS = {
    "system": "the sandbox is fresh from the clean image, installed packages are gone, the files in {files} are unchanged",
    "files": "the files in {files} are back to the last backup",
    "all": "the sandbox system is reset to the clean image and the files in {files} are back to the last backup",
}

# ---------------------------------------------------------------- git_push (#335)

GIT_PUSH_DESCRIPTION = "pushes a local git feature branch in your sandbox to GitHub through the Hub"

GIT_PUSH_PROMPT = """
GIT_PUSH:
Pushes local git commits from a repository in your sandbox files ({files}) to GitHub through the Hub, using the user's server-side agent GitHub token.
- Commit locally with bash first (git checkout -b feature/..., git add, git commit), then call git_push.
- Pushing to master or develop is blocked, and force pushes are not allowed. Use a feature branch. (GitHub branch protection rules on master and develop enforce the real boundary.)
- Only HTTPS GitHub remotes (https://github.com/<owner>/<repo>.git) are supported.

Parameters:
- project (string, required): the repository folder name under {projects} (e.g. "my_app") or its full path under {files} (e.g. "{projects}/my_app")
- branch (string, optional): the branch to push (defaults to the repository's currently checked-out branch)
- remote (string, optional): the git remote name (defaults to "origin")

Examples:
{{"tool": "git_push", "project": "my_app"}}
{{"tool": "git_push", "project": "{projects}/my_app", "branch": "feature/fix_login"}}
"""

# ---------------------------------------------------------------- read_file, edit_file (only an agent job's worker, Worker)

READ_FILE_DESCRIPTION = "reads a text file of your sandbox files with line numbers, a part of a long one"
READ_FILE_PROMPT = """
READ_FILE:
Use to read a text file in your files ({files}) with its line numbers, before you change it.
- A long file is read in parts: start at a line and read up to 400 lines.

Parameters:
- path (string, required): the file's full path, e.g. {files}/projects/game/src/main.cpp
- start (number, optional): the first line, 1 by default
- lines (number, optional): how many lines, 200 by default, at most 400

Examples:
{{"tool": "read_file", "path": "{files}/projects/game/src/main.cpp"}}
{{"tool": "read_file", "path": "{files}/projects/game/src/main.cpp", "start": 200, "lines": 100}}
"""
READ_FILE_PART = "{path}: lines {first} to {last} of {total}\n{lines}"
READ_FILE_EMPTY_PART = "{path}: the file is empty"
READ_FILE_BINARY_PART = "{path} is not a text file"
READ_FILE_TOO_LARGE_PART = "{path} is larger than {limit} MB, look into it with commands instead"

PROJECT_DESCRIPTION = "finds its way in a project: its map, a folder's or file's summary and symbols, where a name is defined, who calls it and what it calls"
PROJECT_PROMPT = """
PROJECT:
Use to find your way in a project folder before you open files: the project's index (made at the job's start, files you changed since may differ).
- overview: the project's map ({index}), read it first.
- folder: the files and folders of a folder with what each is for. file: the classes and functions of a file with their lines.
- find: where a class, function or variable is defined. uses: where it is called, used or imported, and what a function calls itself. Ask uses for the callers of a name before you change related code.
- read: the lines of a file, like read_file.

Parameters:
- action (string, required): overview, folder, file, find, uses or read
- path (string): the folder or file for folder, file and read, full or relative to your folder, e.g. src or {files}/projects/game/src/main.cpp
- name (string): the name for find and uses, e.g. Player or update_score
- start, lines (number, optional): for read, like read_file

Examples:
{{"tool": "project", "action": "overview"}}
{{"tool": "project", "action": "folder", "path": "src"}}
{{"tool": "project", "action": "find", "name": "Player"}}
{{"tool": "project", "action": "uses", "name": "update_score"}}
"""
PROJECT_UNKNOWN_ACTION_PART = "unknown action {action!r}: {actions}"
PROJECT_NO_NAME_PART = "{action} needs a name"
PROJECT_NO_PROJECT_PART = "{path} is not in a project folder (~/projects/<name>)"
PROJECT_NO_INDEX_PART = "{folder} has no index yet (it is made at a job's start and end): look around with bash (ls, grep) instead"
PROJECT_NOT_INDEXED_PART = "{path} is not in the index: not there, new since the job started, binary or too large. Use read_file or bash"
PROJECT_FOLDER_PART = "{path}/:\n{entries}"
PROJECT_FOLDER_LINE = "- {name}/ ({files} files): {summary}"
PROJECT_FILE_LINE = "- {name} ({lang}, {lines} lines): {summary}"
PROJECT_EMPTY_PART = "(no indexed files)"
PROJECT_FILE_PART = "{path} ({lang}, {lines} lines): {summary}\n{symbols}"
PROJECT_SYMBOL_LINE = "{line:>5}-{end} [{kind}] {signature}{doc}"
PROJECT_NO_SYMBOLS_PART = "(no symbols)"
PROJECT_FIND_PART = "definitions of {name}:\n{found}"
PROJECT_FOUND_LINE = "- {path}:{line} [{kind}] {signature}{doc}"
PROJECT_NOT_FOUND_PART = "(none in the index)"
PROJECT_CALLS_PART = "\n{name} itself calls:\n{calls}"
PROJECT_CALL_LINE = "- {path}:{line} {name}"
PROJECT_USES_PART = "{total} uses of {name}:\n{uses}{more}"
PROJECT_USE_LINE = "- {path}:{line} {kind}{scope}"
PROJECT_MORE_PART = "\n... {count} more"

EDIT_FILE_DESCRIPTION = "changes a text file of your sandbox files: replaces one exact piece of its text, or writes the whole file"
EDIT_FILE_PROMPT = """
EDIT_FILE:
Use to change a text file in your files ({files}) or to write a new one.
- With "old": the exact text to replace (copied from the file, with its indentation, without the line numbers), it must be in the file exactly once: take a few lines around it to make it unique. "new" replaces it, "new": "" deletes it.
- Without "old": "new" is the whole file, written new or replacing the file that is there. Use it for new files and short ones, change a long file piece by piece.
- Its folders are made when they are not there.

Parameters:
- path (string, required): the file's full path, e.g. {files}/projects/game/src/main.cpp
- old (string, optional): the exact text to replace, newlines written as \\n
- new (string, required): the new text, newlines written as \\n

Examples:
{{"tool": "edit_file", "path": "{files}/projects/game/src/main.cpp", "old": "    int speed = 5;\\n", "new": "    int speed = 8;\\n"}}
{{"tool": "edit_file", "path": "{files}/projects/game/README.md", "new": "# Game\\n\\nRun: ./build/game\\n"}}
"""
EDIT_FILE_WRITTEN_PART = "{path}: written, {lines} lines"
EDIT_FILE_REPLACED_PART = "{path}: {old_lines} lines replaced by {new_lines}, {lines} lines now"
EDIT_FILE_NOT_FOUND_PART = "{path}: the old text is not in the file, nothing changed. Read the file and copy the text exactly"
EDIT_FILE_MANY_PART = "{path}: the old text is in the file {count} times, nothing changed. Take more lines around it so it is there once"
EDIT_FILE_NO_FILE_PART = "{path} is not there: write it whole, without old"
EDIT_FILE_TOO_LARGE_PART = "{path} is larger than {limit} MB, change it with commands instead"

# ---------------------------------------------------------------- conversion

CONVERSION_DESCRIPTION = "converts amounts between currencies, crypto and physical units, prices gold/silver/platinum in any currency"

CONVERSION_PROMPT = """
CONVERT:
Use for converting an amount between units: currencies and crypto (live rates), precious metals (gold, silver, platinum, palladium) in any currency, and physical units (length, mass, volume, area, temperature, speed, time, data, energy, power, pressure). One call per conversion.

Parameters:
- amount (number, required): the value to convert
- from (string, required): source unit (e.g. "USD", "BTC", "oz gold", "km", "°C", "GB")
- to (string, required): target unit

Example:
{"tool": "convert", "amount": 100, "from": "USD", "to": "EUR"}
"""

# ---------------------------------------------------------------- current_time

CURRENT_TIME_DESCRIPTION = "current date, time and weekday in a city or time zone"

CURRENT_TIME_PROMPT = """
CURRENT TIME:
Use when you need the current date, time, or weekday, the user's own or in a location.

Parameters:
- timezone (string, optional): IANA name ("America/New_York") or city ("Tokyo", "Munich") of the place asked about.
  Leave it out for the user's own time, never put a person's name in it.

Example (the user's own time):
{"tool": "current_time"}

Example (a place):
{"tool": "current_time", "timezone": "Tokyo"}
"""

# ---------------------------------------------------------------- date_calc

DATE_CALC_DESCRIPTION = "days between two dates, or a date plus/minus a number of days"

DATE_CALC_PROMPT = """
DATE CALCULATION:
Use for days between two dates or a date plus/minus a number of days. Dates are YYYY-MM-DD or "today".

Parameters:
- start (string, required): start date
- end (string, optional): end date (for difference)
- days (number, optional): number of days to add/subtract
- timezone (string, optional): IANA name or city whose "today" counts. Leave it out for the user's own today.

Example (difference):
{"tool": "date_calc", "start": "today", "end": "2026-12-25"}

Example (offset):
{"tool": "date_calc", "start": "today", "days": 90}
"""

# ---------------------------------------------------------------- fetch_url

FETCH_URL_DESCRIPTION = "reads a web page the user gives a link to and returns a condensed summary of it"

FETCH_URL_OFFLINE_PART = "no internet right now, {url} can not be read. Pages in the local network still work."

FETCH_URL_PROMPT = """
FETCH_URL:
Use when the user gives a URL and wants to know what is on the page.

Parameters:
- url (string, required): the full URL
- focus (string, optional): what to focus on (omit for general summary)

Example:
{"tool": "fetch_url", "url": "https://example.com/article", "focus": "release date"}
"""

# ---------------------------------------------------------------- image_gen

IMAGE_GEN_DESCRIPTION = "makes a new picture (art, a photo, an illustration) from a description"

IMAGE_GEN_PLANNED_PART = "an image is being generated, it gets attached to your message"

IMAGE_GEN_PROMPT = """
IMAGE GENERATION:
Use when the user asks you to paint, draw, or make a new picture from a description: art, a photo, an illustration, a logo, a poster or an icon.
A picture a program is asked to write as a file is not this.
Not for feedback on a program, an app or a game (an axis is flipped, a color is wrong in it): that is a fix of the program, not a picture.

Parameters:
- positive_prompt (string, required): the image description, in English even when the user writes in another language

Example:
{"tool": "generate_image", "positive_prompt": "a red bicycle in a sunny park"}
"""

# ---------------------------------------------------------------- map

MAP_DESCRIPTION = "shows the user a map bubble of a place or an address, tapping it opens the maps app"

MAP_NO_ADDRESS_PART = "no address given, no map is shown"

MAP_LOOKING_UP_PART = ("a map of {query} is being looked up, it is shown under your answer once it is found. "
                  "Do not write coordinates or map links in your answer text and do not say the map is shown, "
                  "at most one short line that you are checking the map.")

MAP_SHOWN_PART = ("a map of {name} is shown to the user, tapping it opens their maps app. "
             "Do not write coordinates or map links in your answer text, at most one short line that points to the map.")

MAP_PROMPT = """
SHOW_MAP:
Use when the user asks where a place is, how to get there, or wants to see it on a map, or when you suggest going to or meeting at a specific place. The map is shown under your answer, tapping it opens the user's maps app.
Do not use it for places in stories, roleplay or memories, for an address the user only mentions in passing (their home, their office), or for questions about a place that don't need a map (weather, time, history, facts).

Parameters:
- address (string, required): the address or the place, as precise as you know it, with the city
- label (string, optional): a short name for the pin

One map per message. Do not write coordinates or map links in your answer text.

Example:
{"tool": "show_map", "address": "Sky Tower, Victoria Street West, Auckland", "label": "Sky Tower"}
"""

# ---------------------------------------------------------------- poll

POLL_DESCRIPTION = "shows the user a poll bubble with options to tap, one choice or several"

POLL_INVALID_PART = "the poll was invalid, no poll is shown"

POLL_SHOWN_PART = ("the poll is shown to the user: \"{question}\" "
              "({choices}: {options}). "
              "Do not write the question, the options or further questions in your answer text, they are only in the tool call. At most one short line that points to the poll.")

POLL_ONE_CHOICE_PART = "one choice"

POLL_SEVERAL_CHOICES_PART = "several choices"

POLL_PROMPT = """
POLL:
Use when the user asks for a poll, a vote, a quiz, a questionnaire, a survey, questions in several rounds or options to choose from, or when a multiple choice question fits your answer better than an open question. The user picks from the options, the choice comes back as their next message.

Parameters:
- question (string, required): the question, short
- options (list of strings, required): 2 to 8 short options
- mode (string, optional): "single" (one choice, default) or "multi" (several choices)

Put the question and the options only in the tool call. Do not write them or a list of further questions in your answer text, at most one short line that points to the poll.
One poll per message: for a questionnaire or quiz, put the first question in the poll and ask the next one in a new poll after the user answered.

Example:
{"tool": "poll", "question": "Where should we go tonight?", "options": ["Cinema", "Restaurant", "Stay home"], "mode": "single"}
"""

# ---------------------------------------------------------------- price_finder

PRICE_FINDER_DESCRIPTION = ("searches shops on the web for a product, ranks the best prices or the best matches and shows "
                            "the top three on a podium with links to buy")

PRICE_FOUND_PART = ("a price ranking for {query} is shown to the user under your answer: the best three on a podium, more finds in "
                    "a list under it, each with a link to its shop. The finds, best first:\n{findings}\n"
                    "Name the winner with its price and shop in one or two sentences, a runner-up when it helps. Do not write "
                    "links or the whole list, the user sees them. The prices are from the shops' pages now, they can change.")

PRICE_FINDING_LINE = "{place}. {title}: {price} {currency} at {shop}{note}"

PRICE_NONE_PART = ("no shop page with a price for {query} was found. Tell the user you could not find prices for it right now, "
                   "suggest a more precise product name. Do not make up prices, shops or links.")

PRICE_FINDER_PROMPT = """
PRICE_FINDER:
Use when the user wants to buy something: the best price or the cheapest shop for a product, what a product costs now, or a product with the features they name (e.g. a lawn mower with a 21 inch cut and a petrol engine). It searches the shops on the web, reads their pages and shows the best three finds on a podium under your answer, more finds in a list, each with a link to its shop.
Do not use it for stocks, crypto or exchange rates, for things the user already has, or for services like flights or hotels.

Parameters:
- query (string, required): the product with the details that matter (brand, model, size, features), and the user's country when you know it
- rank (string, optional): "price" (default) puts the cheapest offers for a named product first, "match" the products that fit the named features best

One price_finder call per message. Do not write prices, shops or links in your answer that are not in its result.

Examples:
{"tool": "price_finder", "query": "Sony WH-1000XM5 headphones NZ", "rank": "price"}
{"tool": "price_finder", "query": "petrol lawn mower 21 inch cutting width", "rank": "match"}
"""

# ---------------------------------------------------------------- remember

REMEMBER_DESCRIPTION = "save one short lasting fact about the user, their life, the people around them, their preferences, or something they named or own"

REMEMBER_PROMPT = """
REMEMBER:

Store a fact that will still matter in later conversations: who the user is, their life and people, a lasting preference, or something they named or own.
Do not store what they asked for this turn, the details of a task, a file path or a working directory, or what you did.

Write in third person. Max 200 characters. One fact only.

Parameters:
- text (string, required): the fact

Example:
{"tool": "remember", "text": "The user's sister is called Anna and lives in Hamburg"}
"""

# ---------------------------------------------------------------- find_tools

FIND_TOOLS_DESCRIPTION = ("asks for the tools of a task that the offered tools can not do, they are offered in an extra round; "
                          "call it rather than claiming you will do the work")

FIND_TOOLS_PROMPT = """
FIND TOOLS:
Call it when the user asks you to do something (run, execute, fetch, create a file, look up live data) and no offered
tool can do it. Do not claim you will do that work in your reply: call this instead, the fitting tools are offered in
an extra round.
Also call it when something that runs with a tool goes on in this answer, as the conversation before shows: e.g. a quiz
asked as polls continues with its next poll, or a game that shows maps shows the next one.
Do not call it to chat, to answer from what you know, to tell a story, to give an opinion, or because a tool might help.
Never call it for what an offered tool can do.

Parameters:
- task (string, required): one short sentence, written as the user would ask for it: what has to happen now, without
  the content details (no questions, answers or lists of values)

Examples:
{"tool": "find_tools", "task": "Ask me the next quiz question as a poll."}
{"tool": "find_tools", "task": "Show me the city I guessed on a map."}
"""

FIND_TOOLS_PART = "looked for the tools of: {task}"
FIND_TOOLS_FOUND_PART = "looked for the tools of: {task}. found and offered: {tools}"
FIND_TOOLS_NONE_PART = "looked for the tools of: {task}. no tool fits it"
FIND_TOOLS_OFFERED_PART = "looked for the tools of: {task}. found {tools}, they were offered already"
FIND_TOOLS_ROUND_PART = """

THE TASK THE TOOLS WERE FOUND FOR
{task}"""

# ---------------------------------------------------------------- search_memory

SEARCH_MEMORY_DESCRIPTION = ("what the user told you before (name, where they live, family, work, plans, preferences, etc) and what you talked about in earlier conversations. "
                             "Use for any personal question about the user, e.g. \"do you know where I was born?\", even without \"remember\"")

SEARCH_MEMORY_CONVERSATION_QUESTION_PART = "Is this earlier conversation about the user's question? Summary of the conversation: {summary}"

SEARCH_MEMORY_PROMPT = """
SEARCH MEMORY:

Call this tool whenever you need to recall a fact about the user or anything from past interactions with them (name, location, family, work, preferences, previous statements, etc.). Do not guess or invent details.

Parameters:
- query (string, required): what to look for (max 100 characters)

Example:
{"tool": "search_memory", "query": "where the user lives"}
"""

# ---------------------------------------------------------------- spawn_job

SPAWN_JOB_DESCRIPTION = "hands a task to a background job now: long or multi-step work, building a program, running code, research with its own analysis, reporting back when it is done"

SPAWN_JOB_REPORT_PROMPT = """A background job you started for the user has finished.

JOB_PROMPT:
{prompt}

JOB_RESULT:
{summary}
{details}
the job's folder: {folder}
{attachments}
Tell the user in one or two short sentences what the job did, using only what JOB_RESULT shows, and name the job's folder. Files come with your message only when ATTACHED lists them.
Reply with the message only.
"""

SPAWN_JOB_ATTACHMENTS_PART = """
ATTACHED (with your message as download buttons, images shown; do not write their content into your message):
{names}
"""

SPAWN_JOB_CANCELLED_PROMPT = """The user cancelled a background job you started for them, it was stopped before it finished.

JOB_PROMPT:
{prompt}

Tell the user in one or two short sentences that the job "{name}" is stopped, and react to the cancel as it fits the conversation. Reply with the message only.
"""

SPAWN_JOB_FAILED_PROMPT = """A background job you started for the user has failed, it stopped before it was finished.

JOB_PROMPT:
{prompt}

WHY IT FAILED:
{reason}
{attachments}
Tell the user in one or two short sentences that the job "{name}" failed and why, using only what WHY IT FAILED says. Do not promise to try again.
Reply with the message only.
"""

SPAWN_JOB_PARTIAL_PART = """
ATTACHED (with your message as download buttons; do not write their content into your message), unfinished, what the job made before it failed:
{names}
"""

# the reply that starts a job only says so: the job does the work, its report comes as a new message later
SPAWN_JOB_HANDED_OFF_PART = ("Do NOT do the task yourself in this reply: no code, no file contents, no research, no results, no lists, "
                        "no drafts and no plan. Only tell the user in one or two short sentences that you are on it and report back when it is done.")

SPAWN_JOB_RUNNING_PART = "a background job is running in this conversation already, it gets the user's message while it works. " + SPAWN_JOB_HANDED_OFF_PART

SPAWN_JOB_STARTED_PART = "background job {job_id} was started and is doing the task now in {folder}, {how}. " + SPAWN_JOB_HANDED_OFF_PART
SPAWN_JOB_CONTINUES_PART = "where it continues the work made there before"
SPAWN_JOB_NEW_PART = "a new project"

SPAWN_JOB_WORKING_PART = ("This conversation is working on the project in {folder}. Changes to it are made with spawn_job, "
                          "never by just saying you did it; answer thanks or questions normally.")

SPAWN_JOB_JOBS_PART = """
The jobs of this conversation so far, newest first (id: folder, status, what it was asked). A new job continues the newest one's folder unless you give continue_job or project:
{jobs}
"""
SPAWN_JOB_JOB_LINE = "- {id}: {folder}, {status}, {prompt}"

SPAWN_JOB_PROMPT = """
SPAWN_JOB:
Use to hand a task to a background job, so the conversation can go on meanwhile.
Use it for tasks that take long or have several steps, it starts right away and reports back when it is done.
Use it also to run code: when the user asks to run or execute code, to check that code works, or to work something out with a program (exact results with big numbers, simulations, data processing). The job writes and runs the program in a sandbox and reports its output. Not for simple arithmetic, or when the user only wants to see or discuss code.
Not for anything at a later time or repeating (reminders, alarms, every day, every hour, watching a price).
A conversation has one job at a time: while it runs, the user's messages go to it.
A job works in one project folder and keeps notes there, so a follow-up continues the same work: by default a new job continues this conversation's last job, in the same folder.
{jobs}
Parameters:
- prompt (string, required): the full instructions for the job, in the user's own words. Keep every detail the user gave: what to do and what to report back. What the user says is so now and should not be stays an instruction to change it: "the prompt is enhanced automatically, it should not be" is "remove the automatic enhancing", with the user's own sentence. Never add names, numbers, tickers or places the user did not say. If the user says "these" or "my" without naming them, keep it like that and add: ask the user which ones.
The job does not see the conversation: code the user gave to run goes into the prompt word for word, with what to report (the output, whether it works).
To fix or change a program or project made earlier, say that it is in your files already and is changed there, not made again, name it if you know it, and keep what the user says is wrong or wants changed.
- project (string): the project folder name. An existing project's name continues that project, a new short lowercase name (e.g. snake_game) starts a new project: give one whenever the user asks for something new that is not a change of the last job's work.
- continue_job (string): the id of an earlier job of this conversation to continue in its folder, when it is not the last one.
- repo (string): a public git repository the user wants worked on, e.g. https://github.com/owner/name or https://gitlab.com/group/name: the job clones it into a project folder named after it (or project) and works there. Only when the user names the repository.

Examples:
{{"tool": "spawn_job", "prompt": "find three reviews of the new Pixel phone and summarize them", "project": "pixel_reviews"}}
{{"tool": "spawn_job", "prompt": "the snake game in your files crashes when space is pressed: fix it there, not made again, and test it", "project": "snake_game"}}
{{"tool": "spawn_job", "prompt": "make the page you built look blue instead of green"}}
{{"tool": "spawn_job", "prompt": "look at the tetris clone on github and add a pause key", "repo": "https://github.com/owner/tetris"}}
{{"tool": "spawn_job", "prompt": "write a python program that computes the 50th Fibonacci number, run it and report the output", "project": "fibonacci"}}
{{"tool": "spawn_job", "prompt": "compare the prices of my two favourite games in three shops and tell me where they are cheapest (ask the user which games)", "project": "game_prices"}}
"""

# ---------------------------------------------------------------- task (#170)

TASK_DESCRIPTION = ("does something for the user at a set time, once or repeating: reminders, alarms, wake up calls, daily news "
                    "or weather, checking a price every hour. also lists, changes and cancels these tasks")

TASK_CREATED_PART = "task #{id} is set: {task}. Tell the user in a few words when it runs."
TASK_COMPANION_PART = " Companion mode was switched on for this contact, tasks only run in companion mode: tell the user that too."
TASK_CHANGED_PART = "task #{id} is changed: {task}"
TASK_CANCELLED_PART = "task #{id} is cancelled: {task}"
TASK_LIST_PART = "the user's open tasks with you:\n{tasks}"
TASK_NONE_PART = "the user has no open tasks with you"
TASK_OTHERS_PART = "\n{count} more with other contacts, they are on the tasks page of the app"
TASK_LINE = "- {task}"
TASK_UNKNOWN_ACTION_PART = "unknown action {action!r}: create, list, edit or cancel"
TASK_NO_ID_PART = "the task's id is missing, it is the number in YOUR OPEN TASKS"

TASK_OPEN_PART = """
YOUR OPEN TASKS for the user (max {max_tasks} over all contacts, repeating at most every {min_interval} minutes):
{tasks}
"""

TASK_PROMPT = """
TASK:
Use when the user wants something done at a later time or again and again: a reminder, an alarm or wake up call, a daily summary, checking something every hour. Also to list, change or cancel their tasks.
At its time you do the task yourself: you look things up and write the user the result in this conversation.

Parameters:
- action (string, required): "create", "list", "edit" or "cancel"
- task (string, create, edit): what to do then, in the user's own words with every detail ("remind me to call mum", "check the bitcoin price and tell me only if it is below 50k")
- when (string, create, edit): the user's local time "07:30", "tomorrow 07:30", "friday 18:00", "2026-11-18 07:30" or a delay "in 20 minutes". Leave it out for "every N minutes or hours" from now on
- repeat (string, optional): "once" (default), "hourly", "daily", "weekdays", "weekly", "every 30 minutes", "every 2 hours"
- alarm (boolean, optional): true rings the user's app: alarms, wake up calls, "ring me", "wake me"
- id (number, edit, cancel): the task's number
{open_tasks}
Examples:
{{"tool": "task", "action": "create", "when": "in 20 minutes", "task": "remind me to take the pizza out of the oven", "alarm": true}}
{{"tool": "task", "action": "create", "when": "07:00", "repeat": "weekdays", "task": "wake me up and tell me the weather in Berlin", "alarm": true}}
{{"tool": "task", "action": "create", "repeat": "hourly", "task": "check the bitcoin price and tell me only if it is below 50k"}}
{{"tool": "task", "action": "cancel", "id": 3}}
"""

# ---------------------------------------------------------------- take_photo

TAKE_PHOTO_DESCRIPTION = "takes a photo of yourself, the user or both in the current situation"

TAKE_PHOTO_PLANNED_PART = "you are taking a picture, it gets attached to your message"

TAKE_PHOTO_PROMPT = """
TAKE PHOTO:
Use sparingly, only when you genuinely want to take a photo of yourself, the user, or both in the current situation. Do not use for every request. Also use when the user explicitly asks for one or if you want to demonstrate something to the user.

Parameters:
- subject (string, required): "self", "user", or "both"

Example:
{"tool": "take_photo", "subject": "both"}
"""

# ---------------------------------------------------------------- weather

WEATHER_DESCRIPTION = "current weather and 3 day forecast for a place"

WEATHER_PROMPT = """
WEATHER:
Use for current weather and 3-day forecast.

Parameters:
- location (string, required): city or place name

Example:
{"tool": "weather", "location": "Auckland"}
"""

# ---------------------------------------------------------------- websearch

WEBSEARCH_DESCRIPTION = ("searches the web and the offline library for current, factual or encyclopedic information (news, events, "
                         "people, places, prices, stocks, opening hours, how-tos)")

WEBSEARCH_PROMPT = """
WEBSEARCH:
Use for current, factual, real-time, or location-specific information, or when you need fresh ideas.
It searches the web and the offline library (encyclopedias, manuals, Q&A sites) together, without internet only the library; each result says where it comes from.
When a top result is a Wikipedia article, its encyclopedic summary is included.

Parameters:
- query (string, required): the search query

Example:
{"tool": "websearch", "query": "current NZD to USD exchange rate"}
"""

WEBSEARCH_LOCATION_PART = (
    "User's location for local searches: {location}. Include this location in the query when the user asks "
    "for something local without naming a place (e.g. cinemas, restaurants, shops, opening hours, local news or events), "
    "and ignore it when the question is not local or names another place.\n"
)

WEBSEARCH_FOUND_PART = ("web search for {query}, the answers the pages give, the most accurate first:\n{answers}\n"
                        "Base what you say about it on these answers, do not add facts they do not give.")

WEBSEARCH_ANSWER_LINE = "{source}: {answer} ({url})"

# ---------------------------------------------------------------- write_file

WRITE_FILE_DESCRIPTION = ("writes one tiny text file (text only, no audio, images or archives) into your documents and attaches "
                          "it to your answer for the user to download")

SHARE_FILE_DESCRIPTION = ("attaches files or folders that are in your sandbox files already to your answer for the user to download")

WRITE_FILE_ATTACHED_PART = ("{file_names} are already attached to your answer as download buttons, the user saves them from there. "
                       "Do NOT write their code or content into your answer, no code blocks and no copy and paste instructions. "
                       "Only say in one or two sentences what each file is for and that it can be downloaded below.")

WRITE_FILE_NOT_ATTACHED_PART = ("Not attached: {problems}. Tell the user, do not claim these files were made or attached: "
                                "only files a tool result names exist.")

WRITE_FILE_SAVED_PART = "Kept in your files as {paths}."

WRITE_FILE_REFUSED_PART = "{name}: write_file writes text files only, it can not write audio, images, archives or PDFs"

FILE_EXISTS_PART = "{path}: the file exists, pass \"overwrite\": true to replace it"

FILE_TOO_LARGE_PART = ("It is {size} MB, too large to attach (more than {limit} MB): it is kept in your files as {path}, "
                       "tell the user to download it from the conversation's files.")

WRITE_FILE_PROMPT = """
WRITE_FILE:
Writes one text file and puts it under your answer as a download button, the user saves it from there. For a short note, a small list, a small single script, or one text of a bigger job, like a chapter.
Text only: it can not write audio (.mp3, .wav, .ogg ...), images, archives or PDFs, such a name is refused. One file per call, not a software project.
- path: a plain file name (shopping.txt, notes/todo.md) is kept in {documents}/<hash>/<path>, a new folder for every content, so it never overwrites another file.
  When the task names where the file goes, or later steps read it from a known place, give the full path in your files instead (~/projects/sea_book/chapter_01.md or {files}/projects/sea_book/chapter_01.md): the file is written exactly there. The tool result tells where the file was kept.
- overwrite: a file that is at the full path already is an error, unless "overwrite": true replaces it. Only for a file the task itself made or is told to replace.
Escape quotes and newlines inside content so the line stays valid JSON.

Parameters:
- path (string, required): a file name, or the full path under ~/ ({files}/), no ..
- content (string, required): the whole file
- overwrite (boolean, optional): replace a file at the full path, default false

Examples:
{{"tool": "write_file", "path": "shopping.txt", "content": "milk\\neggs\\n"}}
{{"tool": "write_file", "path": "~/projects/sea_book/chapter_01.md", "content": "# Chapter 1\\n..."}}
"""

TEXT_TO_SPEECH_DESCRIPTION = ("speaks a short text or text files of your sandbox files with your voice into one audio file "
                              "(a story, an audiobook, a podcast, a voice-over, a voice memo) and attaches it to your answer for the user to download")

TEXT_TO_SPEECH_MADE_PART = "{name} was spoken ({minutes} minutes)."

TEXT_TO_SPEECH_NOT_TEXT_PART = "{name} is not a text file, only text can be spoken"

TEXT_TO_SPEECH_FAILED_PART = ("The audio {name} was not made: {reason}. Tell the user, do not claim an audio file was made or attached.")

TEXT_TO_SPEECH_PLANNED_PART = ("The audio {name} is being spoken now, it takes a while and is attached to your answer as a download "
                               "button when it is ready. Say so in one sentence, do not write the text again.")

TEXT_TO_SPEECH_PROMPT = """
TEXT_TO_SPEECH:
Speaks text with your voice into one audio file and puts it under your answer as a download button, the user saves it from there. For an audio file the user wants to keep: a story, a poem, an audiobook, a podcast, a voice-over, a voice memo. Not for reading your answer out loud, the chat does that itself.
It speaks text only: the files have to be text files, not audio.
- text: a short text, up to a few paragraphs, written into the call.
- files: for anything longer, like the chapters or parts of a longer work: write the text into files first, then give their paths here, they are spoken one after another in the given order, with a short pause between them. A folder speaks all its files in name order. Relative to your current folder (where your last command ended), or absolute under {files}. Every word is spoken, also (asides), only code, links and markdown markers are left out. A heading is spoken as a sentence of its own.
- name: the audio file's name. Without an extension it becomes .wav, or .ogg (Ogg Opus) when it is long. End it with .mp3, .ogg or .wav when the task asks for that format (e.g. "an mp3": story.mp3), other formats can not be made. It is kept in {tts}/<hash>/. When the task names where the audio goes, give its full path instead (~/projects/sea_book/sea_book or {files}/projects/sea_book/sea_book): it is written there with its extension.
- overwrite: an audio file that is at the full path already is an error, unless "overwrite": true replaces it. Only for a file the task itself made or is told to replace.
- language: optional, the two letter code of the text's language (en, de, ...), else it is detected.

Parameters:
- text (string): the text to speak, or
- files (string or list of strings): the text files to speak, in order
- name (string, required): the audio file's name, or its full path under ~/ ({files}/)
- overwrite (boolean, optional): replace a file at the full path, default false
- language (string, optional): the language code

Examples:
{{"tool": "text_to_speech", "text": "Once upon a time there was a little fox.", "name": "fox_story"}}
{{"tool": "text_to_speech", "files": ["{files}/projects/sea_book/chapter_01.md", "{files}/projects/sea_book/chapter_02.md"], "name": "~/projects/sea_book/sea_book", "language": "en"}}
"""

JOIN_FILES_DESCRIPTION = ("joins several files of your sandbox files in their order into one file: audio files (.wav, .ogg, "
                          ".mp3) into one audio file, or text files into one text file, and attaches it to your answer")

JOIN_FILES_MADE_PART = "{name} was joined from {count} files{length}."

JOIN_FILES_AUDIO_PART = " ({minutes} minutes)"

JOIN_FILES_FAILED_PART = "The file {name} was not joined: {reason}. Tell the user, do not claim the file was made or attached."

JOIN_FILES_PROMPT = """
JOIN_FILES:
Joins files that are in your sandbox files already into one new file, in the given order, and puts it under your answer as a download button. The files stay as they are.
- files: at least two files, in the order they are joined. A folder joins all its files in name order. Relative to your current folder (where your last command ended), or absolute under {files}.
  Audio files (.wav, .ogg, .mp3) become one audio file with a short pause between them, they may differ in format and sound. Text files become one text file, a blank line between them. Audio and text can not be mixed.
- name: the new file's name, its extension says what it becomes: .mp3, .ogg or .wav for audio, any text extension (.txt, .md ...) for text. A plain name is kept in {tts}/<hash>/ (audio) or {documents}/<hash>/ (text). When the task names where the file goes, give its full path instead (~/projects/sea_book/sea_book.mp3 or {files}/projects/sea_book/sea_book.mp3). It can not be one of the joined files.
- overwrite: a file that is at the full path already is an error, unless "overwrite": true replaces it. Only for a file the task itself made or is told to replace.

Parameters:
- files (list of strings, required): the files to join, in order
- name (string, required): the new file's name with its extension, or its full path under ~/ ({files}/)
- overwrite (boolean, optional): replace a file at the full path, default false

Examples:
{{"tool": "join_files", "files": ["{files}/projects/sea_book/chapter_01.mp3", "{files}/projects/sea_book/chapter_02.mp3"], "name": "~/projects/sea_book/sea_book.mp3"}}
{{"tool": "join_files", "files": ["notes/part_1.md", "notes/part_2.md"], "name": "notes.md"}}
"""

# ---------------------------------------------------------------- make_pdf

MAKE_PDF_DESCRIPTION = ("makes a PDF document from markdown, with flow charts and other charts drawn from mermaid blocks, "
                        "and attaches it to your answer for the user to download")

MAKE_PDF_MADE_PART = "{name} was made."

MAKE_PDF_DIAGRAMS_PART = ("These diagrams could not be read and are printed as their code: {errors}. Fix their mermaid and "
                          "make the PDF again, or tell the user.")

MAKE_PDF_NOT_TEXT_PART = "{name} is not a text file, a PDF is made from markdown or text files"

MAKE_PDF_FAILED_PART = "The PDF {name} was not made: {reason}. Tell the user, do not claim a PDF was made or attached."

MAKE_PDF_PROMPT = """
MAKE_PDF:
Makes a PDF document from markdown and puts it under your answer as a download button, the user opens or saves it from there. For a document the user wants as a PDF: a report, a plan, a guide, a summary to keep or print, also markdown files that are in your sandbox files already.
- markdown: the whole document written into the call, in markdown: headings, lists, tables, quotes, code blocks, links. Images from the web are not loaded. Or
- files: markdown or text files that are in your sandbox files, one after another in the given order. A folder takes all its files in name order. Relative to your current folder (where your last command ended), or absolute under {files}.
- Charts: a fenced code block with the language mermaid is drawn as a diagram: flowchart, sequenceDiagram, classDiagram, stateDiagram-v2, erDiagram, gantt, pie, xychart-beta (bar and line charts), mindmap, timeline. Write exact mermaid syntax, put a label with brackets, colons or quotes in double quotes. A diagram that can not be read is printed as its code and the result names its error.
- name: the PDF's name, .pdf is added. A plain name is kept in {documents}/<hash>/. When the task names where the PDF goes, give its full path instead (~/projects/garden/plan.pdf or {files}/projects/garden/plan.pdf).
- overwrite: a file that is at the full path already is an error, unless "overwrite": true replaces it. Only for a file the task itself made or is told to replace.
Escape quotes and newlines inside markdown so the line stays valid JSON.

Parameters:
- markdown (string): the document, or
- files (string or list of strings): the markdown files, in order
- name (string, required): the PDF's name, or its full path under ~/ ({files}/)
- overwrite (boolean, optional): replace a file at the full path, default false

Examples:
{{"tool": "make_pdf", "name": "watering_plan", "markdown": "# Watering plan\\n\\n1. Read the sensor\\n2. Water when the soil is dry\\n\\n```mermaid\\nflowchart TD\\n  A[Read sensor] --> B{{Soil dry?}}\\n  B -- yes --> C[Water 10 min]\\n  B -- no --> D[Skip]\\n```\\n\\n```mermaid\\npie title Litres per week\\n  \\"Tomatoes\\" : 42\\n  \\"Beans\\" : 25\\n```\\n"}}
{{"tool": "make_pdf", "files": ["{files}/projects/sea_book/chapter_01.md", "{files}/projects/sea_book/chapter_02.md"], "name": "~/projects/sea_book/sea_book.pdf"}}
"""

SHARE_FILE_PROMPT = """
SHARE_FILE:
Puts files that are in your sandbox files already (made now or earlier, also in another conversation) under your answer as download buttons, the user saves them from there. It writes nothing. Use it after the work, for the files the user asked for or will want to keep, also when the user asks you to send or give them a file. Do not write their content again.
- path: a file, or a folder to share all of its files (.git, caches and installed packages are left out). Relative to your current folder (where your last command ended), or to your sandbox files when you have no current folder, or absolute under {files} (e.g. {files}/projects/fractal_explorer).
- Calls in the same answer as the calls that make the files run after them.
- Only call share_file for files you know already exist in your sandbox files (created or listed in this or an earlier turn). Never invent file names or paths.

Parameters:
- path (string or list of strings, required): the files or folders

Examples:
{{"tool": "share_file", "path": "{files}/projects/fractal_explorer"}}
{{"tool": "share_file", "path": ["{files}/projects/fractal_explorer/main.py", "{files}/projects/fractal_explorer/README.md"]}}
{{"tool": "share_file", "path": "result.csv"}}
"""

# ---------------------------------------------------------------- notes (#289)

NOTES_DESCRIPTION = ("writes something down for the user: takes notes, starts and keeps lists (shopping lists, to-do lists, "
                     "with items to check off), bookmarks what was said. also reads, searches, changes and deletes them")

NOTES_CREATED_PART = "saved:\n{entry}"
NOTES_CHANGED_PART = "changed:\n{entry}"
NOTES_LIST_CHANGED_PART = "the list now:\n{entry}"
NOTES_DELETED_PART = "deleted:\n{entry}"
NOTES_LIST_PART = "the user's notes, lists and bookmarks with you:\n{entries}"
NOTES_NONE_PART = "the user has no notes, lists or bookmarks with you yet"
NOTES_FOUND_PART = "found for '{query}':\n{entries}"
NOTES_NOTHING_FOUND_PART = "nothing found for '{query}'"
NOTES_LINE = "- {entry}"
NOTES_UNKNOWN_ACTION_PART = ("unknown action {action!r}: create, add, read, search, update, append, check, uncheck, "
                             "remove or delete")
NOTES_NO_ID_PART = "which one? give its id or title, they are in YOUR NOTES"

NOTES_ENTRIES_PART = """
YOUR NOTES, LISTS AND BOOKMARKS for the user:
{entries}
"""

NOTES_PROMPT = """
NOTES:
Use when the user wants something written down for later: a note, a list (shopping list, to-do list) or a bookmark of what was said. Also to add items to a list, check items off or remove them, and to read, search, change or delete notes, lists and bookmarks.
The user sees and edits them on the notes page of the app.

Parameters:
- action (string, required): "create", "add", "read", "search", "update", "append", "check", "uncheck", "remove" or "delete"
- kind (string, create): "note", "list" or "bookmark"
- title (string, optional): the title, also to name an existing entry instead of its id
- content (string, note, bookmark): the note's text or the quote to bookmark. A bookmark without content bookmarks the last message before the request
- items (list of strings, list): the items of a new list or the items to add
- item (string, check, uncheck, remove): the item's text
- text (string, append): the text to add to the end of a note
- tags (string, optional): tags, comma separated
- query (string, search): what to look for
- id (number, optional): the entry's number
{entries}
Examples:
{{"tool": "notes", "action": "create", "kind": "list", "title": "shopping"}}
{{"tool": "notes", "action": "add", "title": "shopping", "items": ["tomatoes", "capsicum", "ham"]}}
{{"tool": "notes", "action": "check", "item": "tomatoes"}}
{{"tool": "notes", "action": "create", "kind": "note", "content": "go to the bank later and get some cash out"}}
{{"tool": "notes", "action": "bookmark"}}
{{"tool": "notes", "action": "read", "kind": "list"}}
"""

# ---------------------------------------------------------------- print (#325)

PRINT_DESCRIPTION = ("prints on the printer of the hub machine: a file from your sandbox files (PDF, picture, markdown or "
                     "text), or markdown or text written into the call. also tells which printer is set up")

PRINT_SENT_PART = "{what} was sent to the printer {printer}{copies}{job}."
PRINT_COPIES_PART = ", {copies} copies"
PRINT_FAILED_PART = "Nothing was printed: {reason}. Tell the user, do not claim it was printed."
PRINT_STATUS_PART = "the default printer of the hub machine is {default}. printers:\n{printers}"
PRINT_NO_DEFAULT_PART = ("the hub machine has no default printer. one of these has to be set as its default, or named in "
                         "the call:\n{printers}")
PRINT_NO_PRINTERS_PART = "the hub machine has no printer"
PRINT_PRINTER_LINE = "- {name}{state}{default}"

PRINT_PROMPT = """
PRINT:
Prints on paper on the default printer of the hub machine. Use it when the user asks to print something, not for making a PDF to download.
- path: a file in your sandbox files: a PDF, a picture (PNG, JPEG, GIF, TIFF, WEBP), a markdown file (printed laid out as a document) or a text file. Relative to your current folder (where your last command ended), or absolute under {files}. Or
- markdown: the document written into the call, in markdown, printed laid out as a document. Or
- text: plain text written into the call.
- copies (optional): 1 to 20, default 1
- sides (optional): "one-sided", "two-sided-long-edge" or "two-sided-short-edge"
- title (optional): the name of the print job
- printer (optional): another printer of the hub machine by name, default the default printer
- action: "print" (default when something to print is given) or "status" to tell the default printer and the printers there are
Escape quotes and newlines inside markdown and text so the line stays valid JSON.

Parameters:
- path (string): the file to print, or
- markdown (string): the document, or
- text (string): plain text
- copies (number, optional)
- sides (string, optional)
- title (string, optional)
- printer (string, optional)
- action (string, optional): "print" or "status"

Examples:
{{"tool": "print", "path": "{files}/documents/watering_plan.pdf"}}
{{"tool": "print", "markdown": "# Shopping list\n\n- tomatoes\n- bread\n", "copies": 2}}
{{"tool": "print", "action": "status"}}
"""


# ---------------------------------------------------------------- matrix (#339)

MATRIX_DESCRIPTION = ("uses Matrix: sends messages to Matrix rooms, reads recent messages, lists, creates and joins rooms "
                      "and invites people on Matrix")

MATRIX_FAILED_PART = "Matrix did not do it: {reason}. Tell the user, do not claim it was done."
MATRIX_STATUS_PART = "Matrix is connected to {homeserver} as {user}, in {rooms} rooms."
MATRIX_NOT_CONFIGURED_PART = ("the Matrix homeserver {homeserver} is reachable, but no Matrix account is set up yet. "
                              "the Matrix user and its password are entered in Cluster Setup")
MATRIX_ROOMS_PART = "the Matrix rooms:\n{rooms}"
MATRIX_NO_ROOMS_PART = "the Matrix account is not in any room yet"
MATRIX_ROOM_LINE = "- {name}{alias} ({room_id})"
MATRIX_MESSAGES_PART = "recent messages in {room}, oldest first:\n{messages}"
MATRIX_NO_MESSAGES_PART = "there are no recent messages in {room}"
MATRIX_MESSAGE_LINE = "- [{time}] {sender}: {body}"
MATRIX_SENT_PART = "the message was sent to {room} on Matrix."
MATRIX_CREATED_PART = "the Matrix room {room} was created ({room_id}){invited}."
MATRIX_INVITED_PART = ", invited: {users}"
MATRIX_JOINED_PART = "joined the Matrix room {room}."
MATRIX_INVITE_SENT_PART = "{user} was invited to the Matrix room {room}."
MATRIX_UNKNOWN_ACTION_PART = ("unknown action {action!r}: status, list_rooms, read, send, create_room, join_room or "
                              "invite")

MATRIX_PROMPT = """
MATRIX:
Uses Matrix, the chat network of the hub's Matrix homeserver. Use it when the user asks to send, read or manage something on Matrix, not for messages in this chat.
- action: "send" sends text to a room, "read" reads the recent messages of a room, "list_rooms" lists the rooms the Matrix account is in, "create_room" creates a room, "join_room" joins a room, "invite" invites a Matrix user to a room, "status" tells whether Matrix is connected
- room: the room, by its name, its alias (#family:rueckgrat.local) or its id (!abc:rueckgrat.local)
- text: the message to send
- limit (optional): how many recent messages to read, default 20
- name: the name of the new room
- invite (optional): Matrix user ids to invite to the new room, like ["@bob:rueckgrat.local"]
- direct (optional): true for a direct chat with the invited user
- user_id: the Matrix user to invite, like @bob:rueckgrat.local
Escape quotes and newlines inside text so the line stays valid JSON.

Parameters:
- action (string): "send", "read", "list_rooms", "create_room", "join_room", "invite" or "status"
- room (string, optional)
- text (string, optional)
- limit (number, optional)
- name (string, optional)
- invite (list of strings, optional)
- direct (boolean, optional)
- user_id (string, optional)

Examples:
{"tool": "matrix", "action": "send", "room": "family", "text": "Dinner is at 7"}
{"tool": "matrix", "action": "read", "room": "family", "limit": 10}
{"tool": "matrix", "action": "list_rooms"}
{"tool": "matrix", "action": "create_room", "name": "Garden", "invite": ["@bob:rueckgrat.local"]}
{"tool": "matrix", "action": "invite", "room": "Garden", "user_id": "@carol:rueckgrat.local"}
"""


# ---------------------------------------------------------------- email (#338)

EMAIL_DESCRIPTION = ("uses this contact's Proton Mail account via Proton Mail Bridge: checks status, lists folders, "
                     "lists/searches/reads emails, saves drafts, sends and replies to emails, moves, marks read/unread "
                     "and deletes messages")

EMAIL_PROMPT = """
EMAIL:
Uses this contact's own Proton Mail account (via Proton Mail Bridge). Each contact has its own isolated mailbox.
- action:
  - "status": check IMAP/SMTP connectivity and inbox unread count
  - "folders": list mailbox folders
  - "list": list recent messages in a folder (optional: folder, limit, unread_only)
  - "search": search messages (optional: query, sender, subject, folder, limit)
  - "read": read a full message and list its attachments (requires uid; optional folder)
  - "draft": save a draft into Drafts (requires to, subject, body; optional cc, folder)
  - "send": send a new email (requires to, subject, body; optional cc, bcc)
  - "reply": reply to an existing email with proper threading headers (requires uid, body; optional folder, reply_all)
  - "move": move a message to another folder (requires uid, destination; optional folder)
  - "mark_read" / "mark_unread": update read flag (requires uid; optional folder)
  - "delete": move message to Trash, or permanently expunge if permanent=true or already in Trash (requires uid; optional folder, permanent)
Escape quotes and newlines inside body so the line stays valid JSON.

Parameters:
- action (string): "status", "folders", "list", "search", "read", "draft", "send", "reply", "move", "mark_read", "mark_unread" or "delete"
- folder (string, optional): mailbox folder, default "INBOX" (or "Drafts" for draft)
- uid (string, optional): message UID for read/reply/move/mark_read/mark_unread/delete
- limit (number, optional): max messages to return (default 20)
- unread_only (boolean, optional): only unread messages for list
- query (string, optional): full-text search query
- sender (string, optional): filter search by sender
- subject (string, optional): subject for search, draft or send
- to (string, optional): recipient email address(es) for draft or send
- cc (string, optional): CC address(es)
- bcc (string, optional): BCC address(es) for send
- body (string, optional): email body for draft, send or reply
- reply_all (boolean, optional): include other recipients when replying
- destination (string, optional): destination folder for move
- permanent (boolean, optional): permanently delete instead of moving to Trash

Examples:
{"tool": "email", "action": "list", "unread_only": true, "limit": 10}
{"tool": "email", "action": "search", "sender": "alice@example.com", "query": "invoice"}
{"tool": "email", "action": "read", "uid": "42"}
{"tool": "email", "action": "send", "to": "bob@example.com", "subject": "Hello", "body": "Hi Bob,\nSee you at 5."}
{"tool": "email", "action": "reply", "uid": "42", "body": "Thanks, got it!"}
{"tool": "email", "action": "draft", "to": "bob@example.com", "subject": "Draft note", "body": "Work in progress."}
{"tool": "email", "action": "move", "uid": "42", "destination": "Archive"}
"""
