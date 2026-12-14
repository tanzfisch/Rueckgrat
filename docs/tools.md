# Tools

This document describes the hub's tools: what a tool is, every tool there is, which tools a chat turn or an agent can use, how the tools of a message are chosen (detection, bands, rounds and the priority tools), how the calls run, how Laya's questions and thresholds are tuned, and what each tool does.

It follows what the code actually does (`rueckgrat/hub/app/tools/`, `tasks/tool_detection_task.py`, `tasks/tool_execution_task.py` and `hub/laya_tune/`). How agents use the tools is in `agents.md`.

# What a tool is

A tool is a subclass of `Tool` (`tools/tool.py`), itself a `Task` on the hub's task queue. One call of a tool is one JSON object such as `{"tool": "weather", "location": "Auckland"}`, written by the LLM in a tool setup round. The tool runs it and returns `{tool name: result}`, where the result has a `text` for the reply or an `error`, and maybe `sources`, `attachments` or held data.

A tool class describes itself with a few attributes:

| Attribute | Meaning |
| --- | --- |
| `description` | one line for the tool index and the LLM classifier (given in full) |
| `question` | the yes/no questions Laya is asked about the message |
| `thresholds` | (recommended, mandatory) for the scores, default (0.55, 0.9): a score below recommended is no, from recommended the tool is offered, from mandatory it is called |
| `question_llm` | plain-text criteria for the LLM classifier of a `both` or `llm` tool; Laya never asks them. Empty (default): the classifier gets the texts of `question` |
| `classify_judge` | the LLM classifier's question and its mandatory / recommended / none lines for this tool. Empty (default): `TOOL_CLASSIFY_JUDGE`, whether doing what the message asks needs the tool. websearch asks whether it is a factual question instead, since the classifier said no to every fact it already knew |
| `detection` | who judges it: `"laya"` (default, its Laya questions alone), `"both"` (Laya and the LLM classifier; the classifier leads: no is no, recommended is recommended, mandatory stays mandatory only when Laya at least recommends, else recommended) or `"llm"` (the classifier alone, no Laya questions). Set by hand per tool |
| `whole_message` | its questions are also judged on the whole message |
| `text_only` | no Laya questions, only `text_score` detects it |
| `text_score()` | a score from code (a pattern or the message's shape), on the same scale as Laya's |
| `offered_with` | it is a companion: also offered as optional together with these tools. A companion with no questions of its own is not a detection candidate |
| `requires`, `requires_any` | capabilities it needs (all of `requires`, one of `requires_any`). Without them it is not detected, offered, listed or run |
| `overrides` | tools it makes needless when both are detected |
| `caps` | tools its `text_score`, once it reaches recommended, demotes to recommended (never mandatory) |
| `sequential` | its calls in one round run one after another, in their order |

`ToolRegistry` (`tools/tool_registry.py`) registers the tools at hub start and holds the rules for using them. `ToolRegistry.tools` only returns the tools whose capabilities are available right now (`Infrastructure.available`), so a tool disappears while its node or the internet is down.

# All tools

There are 26 tools, registered in this order in `ToolRegistry.__init__`.

| Tool | With Laya | Without Laya | Priority | Kind | Needs |
| --- | --- | --- | --- | --- | --- |
| `websearch` | Laya (recommended 0.2, never forced); always offered to a job's worker and a companion `news` pass's lookup | LLM classifier; the same always-runs | | detected | internet or library |
| `generate_image` | Laya | LLM classifier | | detected, detached | image |
| `take_photo` | not detected: a prompt tool; in a chat turn a reply tool | the same | | optional, detached | image |
| `convert` | Laya | LLM classifier | | detected | |
| `calculate` | Laya | LLM classifier | | detected | |
| `current_time` | Laya | LLM classifier | | detected | |
| `date_calc` | Laya | LLM classifier | | detected | |
| `weather` | Laya | LLM classifier | | detected | internet |
| `fetch_url` | only its text score: a link in the message (mandatory) | the same (never given to the LLM classifier) | | detected | |
| `remember` | not detected: a prompt tool; in a chat turn a reply tool | the same | | optional, detached | embedding |
| `search_memory` | not detected: a prompt tool | the same | | optional | embedding |
| `spawn_job` | Laya, also on the whole message; text score for a complex message; the project questions | LLM classifier, sure when wanted; the text score; no project questions | yes, second; ends the setup | detected | |
| `poll` | Laya | LLM classifier | | detected, detached | |
| `show_map` | Laya; text score for a short "where is ..." | LLM classifier; the text score | | detected, detached | internet or offline map |
| `price_finder` | Laya | LLM classifier | | detected, overrides `websearch` | internet |
| `bash` | Laya; the project questions | LLM classifier; no project questions | | detected, sequential | |
| `read_file` | not detected: a worker's loop tool | the same | | loop, sequential | |
| `edit_file` | not detected: a worker's loop tool | the same | | loop, sequential | |
| `project` | not detected: a worker's loop tool | the same | | loop, sequential | |
| `write_file` | Laya; the project questions | LLM classifier; no project questions | | detected, detached | |
| `share_file` | Laya; also a companion of `bash` when the detection did not pick it | LLM classifier; the same companion offer | | detected, companion, sequential | |
| `find_tools` | not detected: a prompt tool | the same | | optional | |
| `task` | Laya | LLM classifier, sure when wanted | yes, first; ends the setup | detected | |
| `text_to_speech` | Laya | LLM classifier | | detected, detached | tts |
| `join_files` | Laya | LLM classifier | | detected | |
| `make_pdf` | Laya | LLM classifier | | detected | |

Without Laya, the LLM classifier judges every candidate: its mandatory verdict makes a tool mandatory (recommended for a tool never forced, mandatory 1.0), recommended recommended, and a `task` or `spawn_job` it wants is sure; if it fails, only the text scores count. The kinds:

- detected: the detection decides whether it is mandatory, recommended or not offered.
- optional: one of the `PROMPT_TOOLS` (`remember`, `search_memory`, `take_photo`, `find_tools`). Every tool setup offers them, and the model decides on its own whether to call them.
- companion: also offered as optional whenever one of its `offered_with` tools is offered. A companion with Laya questions (`share_file`) is a detection candidate as well; one without (`reset_sandbox`) is only a companion.
- loop: in `LOOP_TOOLS`. Only a job's worker has them, in its loop (see `agents.md`); no tool setup detects or offers them.
- detached: in `DETACHED_TOOLS`. In a chat turn its calls can go on in the background (see Running the calls).

## Who can use which tool

`MetaTask` is a chat turn, `Worker` a job's worker (the `Controller` itself runs no tools), `TaskJob` a task pass and `CompanionJob` a companion pass: each pass's lookup is a `Worker` too (`lookup`). An agent's tools are fixed when its worker starts, see `agents.md`.

| Tool | `MetaTask` | `Worker` | `TaskJob` | `CompanionJob` |
| --- | :---: | :---: | :---: | :---: |
| `websearch` | ✓ | ✓ | ✓ | ✓ |
| `generate_image` | ✓ | ✓ |  |  |
| `take_photo` | ✓¹ |  |  | ✓² |
| `convert` | ✓ | ✓ | ✓ | ✓ |
| `calculate` | ✓ | ✓ | ✓ | ✓ |
| `current_time` | ✓ | ✓ | ✓ | ✓ |
| `date_calc` | ✓ | ✓ | ✓ | ✓ |
| `weather` | ✓ | ✓ | ✓ | ✓ |
| `fetch_url` | ✓ | ✓ | ✓ | ✓ |
| `remember` | ✓¹ |  |  |  |
| `search_memory` | ✓ | ✓ | ✓ | ✓ |
| `spawn_job` | ✓ |  | ✓ |  |
| `poll` | ✓ |  | ✓ | ✓ |
| `show_map` | ✓ |  | ✓ | ✓ |
| `price_finder` | ✓ | ✓ | ✓ | ✓ |
| `bash` | ✓ | ✓ |  |  |
| `read_file` |  | ✓ |  |  |
| `edit_file` |  | ✓ |  |  |
| `project` |  | ✓ |  |  |
| `write_file` | ✓ | ✓ |  |  |
| `share_file` | ✓ |  |  | ✓ |
| `find_tools` | ✓ |  |  |  |
| `task` | ✓ |  |  |  |
| `text_to_speech` | ✓ | ✓ |  |  |
| `join_files` | ✓ | ✓ |  |  |
| `make_pdf` | ✓ | ✓ |  |  |

¹ Not in the tool setup: the chat reply calls it itself at its end (`REPLY_TOOLS`).
² Only when the contact's settings allow photos.

Each kind of agent has one fixed list (`JOB_TOOLS`, `TaskJob.ALWAYS_TOOLS`, the companion's `ALWAYS_TOOLS`), of the tools the registry can use now. A companion pass also drops the tools the user's settings exclude (`take_photo` when photos are not allowed). A chat turn's exclusions are `CHAT_EXCLUDED_TOOLS` and `REPLY_TOOLS` (`MetaTask`). `read_file`, `edit_file` and `project` (`LOOP_TOOLS`) are only for a job's worker. Every tool still needs its capabilities (Needs above).

# Choosing tools

Chat turns choose their tools this way. Agents (a job's workers, the lookups of task and companion passes) do not run tool detection: each kind has a fixed list, then calls those tools in a loop, see Workers in `agents.md`:

1. A `ToolDetectionTask` scores the candidate tools and puts them into a mandatory and a recommended band.
2. A `ToolExecutionTask` runs tool setup rounds: in each round the LLM writes the calls for that round's tools, and the calls run.

The rules for the two priority tools, `task` and `spawn_job`, are part of this one path and do not depend on how the tools were detected.

## Detection

`ToolDetectionTask` (`tasks/tool_detection_task.py`) scores every candidate tool. The candidates are the tools that can be used now, minus the excluded ones and minus the optional ones (prompt tools, and companions that have no questions of their own). A companion with questions (`share_file`) is a candidate, so Laya and the LLM classifier can choose it; it is still offered with `bash` when the detection did not pick it.

Each tool has a detection group (`Tool.detection`, set by hand in the tool's code):

| Group | Laya | LLM classifier | The tool's score |
| --- | --- | --- | --- |
| `laya` (default) | its questions | not asked | Laya's combined score (`Tool.combine_scores`) |
| `both` | its questions | judges it | the classifier leads (`ToolDetectionTask.both_score`): its no is no and its recommended is recommended whatever Laya says; its mandatory stays mandatory when Laya at least recommends, else it is recommended. Without a verdict (the classifier failed) Laya's score stays |
| `llm` | no questions | judges it | the verdict as a score (`verdict_floor`) |

In every group the text score is max'd in afterwards, so a strong `text_score` (a link for `fetch_url`) still wins. The source of the decision is recorded (`source()`):

| Source | When | How the scores come about |
| --- | --- | --- |
| `laya` | Laya answers | one `decide_whole` batch with every question of the `laya` and `both` tools (`Tool.question`, `question_and`, `question_not`, or one made from the description; `text_only` and `llm` tools get none). A `whole_message` tool (`spawn_job`) is also judged on the whole message. At the same time, in parallel, one classifier call judges all `both` and `llm` tools; there is no call when no candidate is in those groups |
| `llm` | Laya is down (`decision` not available, or `decide_whole` returns `None`) and the classifier answers | every candidate is treated as an `llm` tool: the classifier judges them all, one call per tool (when `decide_whole` failed after the parallel calls, only the tools not judged yet get a call) |
| `text` | Laya is down and the classifier failed | only the text scores |

So the order is Laya, then the instruct LLM, then the general LLM: the classifier asks `Infrastructure.chat(..., llm="instruct_llm")`, which uses the general LLM when the instruct LLM is not available (`Infrastructure.pick_llm`).

The LLM classifier makes one call per tool (`ToolDetectionTask._classify_tool`, `TOOL_CLASSIFY_PROMPT` in `tasks/prompts.py`, temperature 0, a JSON schema with one `{"verdict", "reason"}` object; the reason first gave more false positives), all at the same time (the instruct llama-server queues the calls beyond its `--parallel` slots): the small instruct model judged each tool far worse with all of them in one prompt, and a tool tuned alone then behaves the same in the hub. Each tool comes with its full description and its criteria: `Tool.question_llm` (plain text for the classifier only, Laya never asks it), or the texts of its Laya questions (`Tool.question`) when it has none, its question with the three verdict lines (`Tool.classify_judge`, else `TOOL_CLASSIFY_JUDGE`), and a line about whether the contact's files already hold a project (`TOOL_CLASSIFY_PROJECT_HINT` or `TOOL_CLASSIFY_NO_PROJECT_HINT`; none without a volume). It sees the message (or the `find_tools` task) only, not the conversation history, like Laya. A mandatory verdict puts the tool at its mandatory threshold (recommended for a tool never forced), recommended at its recommended threshold, also for a `PRIORITY_TOOLS` tool, so an uncertain priority tool is only offered (`ToolDetectionTask.verdict_floor`), none at 0. The verdicts and their reasons go into the scores (`<tool>__llm`) and the trace (`verdicts`).

A tool is mandatory when its score reaches its mandatory threshold and recommended when it reaches its recommended threshold. The defaults are 0.55 and 0.9 (`RECOMMENDED_THRESHOLD`, `MANDATORY_THRESHOLD`). Most tools set their own in their code (`Tool.thresholds`).

The text scores:

- `fetch_url` scores 1.0 when the message holds a link (`URL_PATTERN`), so it is mandatory.
- `spawn_job` scores its mandatory threshold when the message names a git repository (`REPO_REF`: a github.com, gitlab.com or codeberg.org `owner/repo` URL, `git@host:path.git`, or a path ending in `.git`), so it outranks `fetch_url` (a priority tool is the only mandatory one, `ToolRegistry.bands`). A message of several steps (`MessageShape(prompt).complexity()` at least 0.35, `JOB_COMPLEXITY`) scores only its recommended threshold: the model decides. A plain article link still makes only `fetch_url` mandatory.
- `bash` scores its recommended threshold (0.75) when the message asks to write or create a script or program and also to run or execute it. A text score never makes it mandatory. It does not fire on writing a script alone, or on running code the user already gave.
When a tool's text_score reaches recommended, the tools in its `caps` list stay recommended at most (`ToolDetectionTask._cap`). `bash` caps `generate_image`, so a write-and-run script does not force image generation.
- `show_map` scores 0.8 (`WHERE_SCORE`, its mandatory threshold) for a short question like "where is ..." (`SHORT_WHERE`), unless the place is a word like "the" without a name after it.

In a chat turn the detection also gets the contact's `SandboxVolume`, and Laya is asked the `PROJECT_QUESTIONS` too: does the user report a bug in a program, or ask for a fix or change to something made earlier? If that score reaches 0.55 (`RECOMMENDED_THRESHOLD`) and the contact's files hold a project (`SandboxVolume.has_project`), the `PROJECT_TOOLS` (`spawn_job`, `bash`, `write_file`) get that score. If the conversation already has a job with a folder (`ChatDB.conversation_folder`), `spawn_job` is always recommended for that turn, scores aside; `bash` and `write_file` are not added this way. The chat prompt and the tool setup then get a short line naming that folder: changes go through `spawn_job`, thanks and questions are answered normally.

## Bands

`ToolRegistry.bands(mandatory, recommended)` turns the scores into the final bands. This is the one place where the priority rules for a detection live, whatever its source:

- `PRIORITY_TOOLS = ("task", "spawn_job")`, highest first.
- Before that a priority tool that would outrank a mandatory priority tool but does not take over for this message (`Tool.takes_over`) is dropped from both bands (`ToolRegistry.yielding`, called by `ToolDetectionTask._bands`): `task` takes over from `spawn_job` only when the message says when to act (`user_tasks.SCHEDULE`: in 2 hours, every morning, daily, tomorrow, at 7pm, on Friday, a date). A build request that ends with "tell me when it works" or "share it with me" is a job, not a task.
- A mandatory priority tool becomes the only mandatory tool. Of the recommended tools only the ones that outrank it stay (`task` over `spawn_job`).
- Otherwise a tool that another one overrides (`Tool.overrides`, only `price_finder` over `websearch`) is dropped: by a mandatory tool from both bands, by a recommended one only from the recommended band.

`ToolExecutionTask` then adds the `PROMPT_TOOLS` to the mandatory band, drops the excluded tools and the ones that cannot be used now, and adds the companions of the offered tools: companion-only tools (`reset_sandbox` with `bash`) join the mandatory band and the setup lists them as optional (`split_tools`); a companion that is also a detection candidate (`share_file`) joins only when it was not already picked, and stays optional, so it is not mandatory just because `bash` is. The setup prompt lists three kinds of tools (`split_tools`): mandatory (detected, must be called), recommended (the model decides), and optional (prompt tools, companion-only tools, and undetected companions).

## Rounds

`ToolRegistry.rounds(mandatory, recommended)` groups the tools into setup rounds in `TOOL_ORDER`:

```
1  spawn_job, current_time, task
2  date_calc
3  search_memory, find_tools, websearch, fetch_url, weather, price_finder
4  convert
5  calculate, bash, project, read_file, edit_file, share_file
6  show_map, poll, write_file, generate_image, take_photo, remember
7  text_to_speech, make_pdf
8  join_files
```

Only groups with a tool in them become rounds. A setup with nothing but prompt tools is one round.

A recommended priority tool gets a round of its own:

- It comes first when it outranks every sure tool. A sure tool is a mandatory tool that is not optional, so the prompt tools and the companion-only tools never count (a detected `share_file` can).
- Otherwise it comes last, so an uncertain priority tool does not take over from a sure tool (for example a mandatory `bash` or `fetch_url`).
- A mandatory priority tool is alone in its band anyway (see Bands).

After each round `ToolRegistry.ends_setup` looks at the calls of that round. If a priority tool was called, nothing runs after that round. So when `spawn_job` is called, the turn does not also write files or run commands.

## A setup round

Each round is one LLM call (`ToolExecutionTask._round`, temperature 0, seed 1337, `max_new_tokens` from `Infrastructure.long_reply_tokens()`). The prompt (`ToolPromptCompiler`) holds the task, the results so far, the offered tools with their prompts, the notes on tools used together (`TOOL_NOTES`, for example that `spawn_job` is for work now and `task` for anything later), the user's timezone and, in a chat turn, the last two messages before this one.

Then:

- Calls of tools that were not offered in this round are dropped.
- A recommended tool's call whose values do not come from the message or the results so far is dropped as made up (`ToolRegistry.grounded`). A plain `ls` of the conversation's work folder counts as grounded (`BashTool.looks_around`).
- A reply that was cut off (an unclosed last call, or the LLM hit its token limit) gets a note for the tool whose calls are missing (`cut_off_result`), so later rounds and the reply know it did not run.

`find_tools` calls start a new detection on the task they name. Newly found tools that were not offered yet get extra rounds, with `find_tools` offered again, at most twice in a row (`FIND_TOOLS_STEPS`).

## Running the calls

`ToolRegistry.execute` runs the calls of a round together, each on its own thread (not on the task queue's workers, so they cannot block each other). The calls of `sequential` tools (`bash`, `project`, `read_file`, `edit_file`, `share_file`, `reset_sandbox`) share one lane and run one after another in their order, because they work on the same files. Calls of excluded tools are dropped, also when the LLM wrote them without being offered the tool.

Detached calls: in a chat turn, a call of a `DETACHED_TOOLS` tool (`show_map`, `poll`, `write_file`, `generate_image`, `take_photo`, `remember`, `text_to_speech`) for a stored message starts in the background and is not waited for. The reply gets the tool's planned result instead (made from the call alone), and the tool attaches its file or data to the message when it is done. If the turn is already gone, those calls are dropped.

Background calls: the calls of an agent's `Worker` (a job's worker, a pass's lookup) are marked `background` (`Tool.background`), with `JOB_LLM_TIMEOUT` for tools that call the LLM (`Worker._run`). A chat turn's setup drops both keys from the calls the LLM writes (`ToolExecutionTask._call`). Nobody waits for them. These calls have no stored message, so tools that would attach a file or show data hold it in their result instead (`attachments`, `held_data`). Whoever posts the agent's message attaches or shows it there (`ToolRegistry.attach_held`, `show_held`).

## Results

The results of all rounds are merged per tool (`Tool.merge`: texts on separate lines, lists added up). For the reply they become a `TOOL_RESULTS` block, one line per tool. A failed tool keeps its text, or shows `failed: <error>`, so the reply does not claim it worked. The pages that `websearch` and `fetch_url` used are stored as the message's sources and shown as links under the answer.

## Reply tools

A chat reply can call `remember` and `take_photo` itself (`REPLY_TOOLS`): they are JSON lines at the end of the reply. `split_reply` keeps them out of the text the user sees, and `MetaTask` runs them after the reply, for the reply's message.

# Laya tuning

Laya itself is not trained in this repository. What is tuned are the tools' Laya questions (`Tool.question`) and their thresholds (`Tool.thresholds`). Both are edited by hand in the tools' code; the thresholds' comments say they come from `laya_tune/tune.sh`. The tuning lives in `rueckgrat/hub/laya_tune/` (`DEVELOPMENT.md`, "Laya tuning"):

- `dataset.jsonl`: one example per line, `{"lang": "en", "text": "Quiz me on capitals", "labels": {"poll": "M"}}`. `"M"` means the tool should be mandatory, `"r"` that recommended or mandatory are both fine. A tool not in `labels` should stay below its recommended threshold. It has 534 examples, all in English, 82 of them without any label.
- `tune.sh`: runs `tune.py` in the `rueckgrat-hub` image (host network) with the current `hub/app` and the shared `app/common` (`client_common/rueckgrat_client/common`) mounted, so edited questions count without a rebuild. `LAYA_DECIDE=host:port` picks the `text_to_decision` node.
- `tune.py`: scores every example the way the hub does. It runs the real `ToolDetectionTask` on the text (without the chat-excluded tools) and takes each tool's Laya score (the best of its questions, also on the whole message for a `whole_message` tool) and its text score from one `decide_whole` batch. Only `decide` is used: the `Infrastructure` has no config and no node connections, and no contact files, so the project questions are not asked. An `llm` group tool has no Laya questions, so it is not in the Laya table and never counts as a Laya miss. With `LAYA_INSTRUCT=host:port` (the node with the instruct LLM) the classifier also judges the `both` and `llm` tools, in parallel as in the hub, one call per tool and row.
- `band_tuning.py` (`BandTuning`): the threshold search. A pair sorts each tool on each row as ok, a forced false positive (3), an offered false positive (1), a wanted tool that is only recommended (0.5) or a miss (2).

For each language and each tool with questions, `tune.py` prints:

- the tally of the current thresholds (forced+offered false positives, wanted tools only recommended, misses, the labelled rows that are ok) and of the recommended (recommended, mandatory) pair, from a grid of 0.20 to 0.95 in steps of 0.05, mandatory also 1.0 (never forced), the cheapest pair, the one nearest the current pair on a tie. `websearch` (set by hand) and a tool with fewer than 3 labelled examples keep their pair;
- with `LAYA_INSTRUCT`, a second table for the `both` and `llm` tools: the same tally at the current thresholds, from the scores the hub would band (Laya and the verdicts combined by the tool's group).

Stack mode (`--stack`) runs the whole detection, the classifier included for the `both` and `llm` tools, and prints the seconds per row by source.

The same dataset was used to measure `MessageShape` (`utils/message_shape.py`), whose complexity gives `spawn_job` its text score.

# The tools

## websearch

Searches the web (DDGS search engines) and the offline library (Project NOMAD) for a `query`, the library in parallel with the web. The pages are read, and the answers found in them compete by quality for the best three (`GOOD_ANSWERS`). If a top hit is a Wikipedia article, its clean summary is added as well (from Wikipedia online, or from the offline library's copy when the internet is not there or Wikipedia does not answer). If the web finds nothing useful, it tries once more with only the key words. Without internet only the library is searched; a Wikipedia article among those hits still contributes its lead summary. The pages used become the answer's sources. Laya's recommended threshold is 0.2 so the model is often offered the tool and can decide; mandatory is 1.0, so it is never forced. A worker gets `websearch` in any case, unless its detection found a build tool; an empty search does not fail the worker.

## generate_image

Makes a new picture (art, a photo, an illustration) from a `positive_prompt` on the image node. It is for a picture invented from a description, including a logo, a poster or an icon, not for an image file a program is asked to write. When `bash`'s write-and-run text score fires, `generate_image` stays recommended at most. With a stored message the planned file is attached at once and filled when the image is done (it is detached in a chat turn). Without one (agents) the file is held in the result's `attachments` and attached to the message the agent posts later.

## take_photo

Takes a photo of the contact (`subject: "self"`), the user (`"user"`) or both (`"both"`) in the current situation, through the image node (`AssistantImageTask`). A single person is portrait (768×1024), both together landscape. In a chat turn it is a reply tool. A companion pass may take one if the contact's settings allow photos; it is sent with the companion's message.

## convert

Converts an `amount` `from` one unit `to` another. Physical units (length, weight, temperature and more) are fixed in the code and work offline. Currencies, crypto and the prices of gold, silver and platinum need exchange rates from the web (a free currency API), or the saved rates when the internet is down.

## calculate

Evaluates an arithmetic `expression` exactly, with a safe evaluator of the Python syntax tree: the usual operators, functions like `sqrt`, `log`, `sin`, `factorial` and the constants `pi`, `e`, `tau`. The expression is at most 200 characters, exponents at most 1000.

## current_time

Returns the current date, time and weekday in a `timezone` (a city or a zone name). Without one, or with a word like "here" or "my", it uses the user's timezone.

## date_calc

Counts the days between a `start` and an `end` date, or adds `days` to a start date, and gives the weekdays. Dates are `YYYY-MM-DD` or `today`, in the user's timezone unless the call names one.

## weather

The current weather and a 3-day forecast for a `location`, from open-meteo (geocoding and forecast, no API key).

## fetch_url

Reads the web page of a `url` the user gave and returns a condensed summary, optionally about a `focus`. It tries plain HTTP first and a headless browser when that comes back thin or blocked (20 s per page). It needs no capability: a link in the local network works without the internet. It has no Laya questions; a link in the message makes it mandatory.

## remember

Saves one short lasting fact (`text`, at least 2 words, at most 200 characters) about the user, their life, the people around them, their preferences, or something they named or own, as a memory of the contact, as an embedding. A fact that means nearly the same as one the contact already has is not saved again, and neither is a record of what they asked for this turn. A chat reply calls it itself at its end. Agents cannot use it.

## search_memory

Searches what the user told the contact before, for a `query`: the 5 nearest memories of the contact, and up to 3 summaries of its other conversations that Laya judges to be about the question (without Laya, all of them). It is a prompt tool, so every setup offers it.

## spawn_job

Hands a `prompt` to a background job: one worker agent works on it in a loop in a project folder, then the contact reports in a new message. Optional `project` (a folder name: an existing project continues, a new name starts one), `continue_job` (an earlier job's id) and `repo` (#263: a public git repository on any host, `https://<host>/<path>`, that the job clones into a project folder named after it and works on). By default a job continues the folder of the conversation's last job; the tool's prompt lists the conversation's newest jobs with their ids and folders, and its result names the job id and folder. It is also how code is run: a program to write and run, or code from the user's message to run (word for word), becomes a job whose worker writes and runs it in the sandbox with `bash`. There is at most one job per conversation. It is the second priority tool: when it is called, nothing runs after its round. See `agents.md`.

## poll

Shows a poll bubble with a `question`, `options` and a `mode` (one choice or several). The client shows it under the message (the message's `poll` data). The user's answer comes back as a chat message with `poll_answer`, which locks the poll. A quiz goes on poll by poll: the setup of the next turn sees the last answer and the message before it.

## show_map

Shows a map bubble of an `address` with a `label`. The address is geocoded online (Nominatim, Photon, open-meteo) or, without internet, with the offline library's coordinates. The client gets the map as the message's `map` data, and its tiles come through the hub.

## price_finder

Searches shops on the web for a product (`query`, with "price" added) and ranks the finds by price or by how well they match (`rank`). It reads up to 10 pages, 5 at a time. One LLM call per page reads its offers (`FindOfferTask`), and only offers whose price is really on the page are kept. The best three are shown on a podium under the answer, with more finds in a list (the message's `prices` data). When it is detected, `websearch` is dropped (`overrides`).

## bash

Runs one `command` in the contact's sandbox container (`SandboxContainer`, image `rueckgrat-sandbox`: Debian with Python and numpy, pandas, matplotlib, scipy, scikit-learn, scikit-image, seaborn, pillow and plotly, git, curl, gcc, g++, make, cmake, ninja and SDL2) with network, in the contact's persistent files, as the sandbox user with sudo (`sudo apt-get install` works, the installs stay while the container lives). Each call has its own timeout (120 s) and result; a failing command does not stop the next, what it left running is killed. Like an open terminal per conversation, the folder, exported variables and functions carry over between calls, running processes do not. The prompt names the container's CPUs and memory. This is where projects are made and changed. A job's worker gets its loop rules instead of the one-turn rules of a tool setup (`BASH_LOOP_PART`, `BASH_ONE_TURN_PART`).

## reset_sandbox

Starts the contact's sandbox over (`what`, `system` by default): a fresh container from the clean image, when the agent broke the system or the user asks for a clean one (installs, their record and processes go, nothing is installed again, the files stay). Only when the user explicitly asks: `files` brings the files back to the backup made before the last worker that changed them (the replaced files are kept in the backup's safety copy, the agent cannot bring them back), `all` both. It has no question of its own: it is offered whenever `bash` is, and a job's worker always has it (`JOB_TOOLS`). The lookups of task and companion passes never get it.

## read_file

A worker's loop tool. Reads a text file of the contact's files (`path`, up to 1 MB) from line `start`, `lines` lines (200, at most 400), numbered, long lines cut at 500 characters.

## project

A worker's loop tool (#263). Finds its way in a project folder through its index (`ProjectIndex`, see "The project index" in `agents.md`) instead of reading everything: `action` `overview` returns `.rueckgrat/index.md`, `folder` (`path`) the files and folders of a folder with their summaries, `file` (`path`) the symbols of a file with their lines, signatures and first doc lines, `find` (`name`) where a name is defined (the exact name, else names that hold it, any case, at most 40), `uses` (`name`) where it is called, used or imported and in which function (at most 60 and how many there are), then what the function itself calls (`ProjectIndex.calls`: the calls whose scope it is, at most 60), `read` the lines of a file like `read_file` (`path`, `start`, `lines`). The project is the one of `path` (full, or relative to the folder the conversation's bash is in), else the one bash is in. The index is from the job's start: a file changed since may differ, a new one is not in it yet.

## edit_file

A worker's loop tool. Changes a text file of the contact's files: `old` (must be in the file exactly once) becomes `new`. An empty `old` writes the whole file with `new`. The result names the saved file.

## write_file

Writes one text file (`path`, `content`) into the contact's files and offers it to the user. A plain name is kept under `data/documents/<hash>/`, so it never overwrites another file. A full path (`~/projects/x/a.md`) is written there, and a file that is there is only replaced when the call says `overwrite`. Audio, image and archive names are refused: text only. In a chat turn it is detached (the file is checked first, written in the background).

## share_file

Offers files that are already in the contact's files to the user as download cards, without writing anything. A `path` (or a list) is a file or a folder: all its files up to 50, without `.git`, caches and packages. Relative paths start at the conversation's bash folder, or at the contact's sandbox files for a companion pass (it has no bash of its own). It has its own Laya question (thresholds (0.55, 0.95)): does the user ask to attach or send them a file that is already in the files? A follow-up that asks for such a file can pick it directly. It is still offered whenever `bash` is, and runs after their calls in the same round. For a job, a task pass or a companion pass the files are held and attached to the message the agent posts later.

## find_tools

Asks for the tools of a `task` that the offered tools cannot do (for example the next quiz question as a poll). Call it when the user asks for work no offered tool can do, instead of claiming that work will be done in the reply. The call only notes the task. `ToolExecutionTask` runs a detection on it and offers what it finds in extra rounds.

## task

Manages the user's tasks with this contact: `create` (`task`, `when`, `repeat`, `alarm`), `list`, `edit` and `cancel` (by `id`). Its prompt lists the contact's open tasks with their ids. It is the first priority tool: it outranks `spawn_job` when the message says when to act (`TaskTool.takes_over`, see Bands), and nothing runs after its round. When a task is due, `CompanionScheduler` runs it as a `TaskJob`. See `agents.md`.

## text_to_speech

Speaks a short `text`, or text files of the contact's files in their order, into one audio file `name`, with the user's chosen voice or else the contact's, in a `language`. It works chunk by chunk, so a long text never goes through the LLM. The file is `.wav`, `.ogg` when it is large, or the format the name asks for (`.wav`, `.ogg`, `.mp3`). A plain name is kept under `data/tts/<hash>/`, a full path is written there (replaced only with `overwrite`). The file is offered to the user unless it is too large; then it stays in the files. It needs the TTS node. In a chat turn it is detached, since speaking a chapter takes minutes.

## join_files

Joins `files` of the contact's files in their order into one new file `name`. An audio name (`.wav`, `.ogg`, `.mp3`) joins audio files, with a pause between them and converted to the first file's format; any other name joins text files, with a blank line between them (at most 10 MB). The file is kept and offered like `write_file`'s. A chat turn can use it after `text_to_speech` (several chapters or episodes into one file), and a job's workers can too.

## make_pdf

Makes one PDF `name` from `markdown` written into the call, or from markdown or text `files` of the contact's files in their order (a blank line between them, at most 2 MB each). `.pdf` is added to the name. A plain name is kept under `data/documents/<hash>/`, a full path is written there (replaced only with `overwrite`), and the file is offered like `write_file`'s. `utils/document_render.py` (`Document`) reads the markdown as CommonMark with GitHub's tables and strikethrough (`markdown-it-py`; raw HTML is shown as text) and prints it in the hub's headless Chromium (`page_render.chromium`, the same browser slots as the `websearch` page fallback): A4, page numbers, no network (remote images stay empty). A fenced block with the language `mermaid` is drawn by mermaid.js (`/hub/assets/mermaid.min.js`, a pinned release added by the hub's Dockerfile): flowchart, sequence, class, state, ER, gantt, pie, xychart (bar and line), mindmap, timeline and the rest of mermaid. A diagram mermaid can not parse stays its code, and the result names its error so the reply can fix the diagram or tell the user. Laya thresholds (0.6, 0.9), not tuned yet. It is not detached: the reply waits a few seconds for the result. A chat turn can use it after `write_file` or `bash`, and a job's workers can too.

The chat draws the ` ```mermaid ` blocks of its bubbles the same way: it posts each complete block to the hub's `POST /diagrams` (`Diagram`, a PNG at twice the size, the last 64 kept), and shows the PNG in place of the code block. A block that is still streamed, one mermaid can not read (422) and a hub that can not draw it (503) stay code.
