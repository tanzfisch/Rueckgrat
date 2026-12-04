# laya_tune

Tests the scenarios in `dataset.jsonl` with the questions currently in the tools' code. A tool has a (recommended, mandatory) pair:
a score (the tool's combined Laya questions and its text score) below recommended is no, from recommended the tool is
offered, from mandatory it is forced. It prints, per tool, what the current pair costs and a recommended pair
(`band_tuning.py`): forced and offered false positives, wanted tools that are only recommended and misses (a labelled tool
that is never offered). The grid is 0.20 to 0.95, mandatory also 1.0 (never forced). `websearch` is set by hand to (0.2, 1.0):
offered often, never forced. The tuner reports its tally at those thresholds and does not propose a new pair.

```sh
hub/laya_tune/tune.sh
hub/laya_tune/tune.sh --tool task
```
`--tool task` scores only that tool's Laya questions (faster) and prints each dataset example: the label (`M`, `r` or `-`),
the outcome (`miss`, `fp`, `weak`, `ok`), each question's score, the combined parts, the combined score, and the text, cut
short. The questions are listed in groups (`question`, `and-group N`, `not`). In each row the strongest score in the main
`question` list is green, and the combined parts are shown (`q=0.98 and=0.80 not=0.10 -> 0.90`). Misses, false
positives and weak offers come first, then correctly offered labelled rows. Unlabelled ok rows (correct negatives) are
only counted, not listed. The usual summary line (the current pair and a recommended one) is still printed for that
tool. `--tool` is for the default mode, not `--stack`.

Needs the `rueckgrat-hub` image and the laya node (default `192.168.2.158:7346`, change with `LAYA_DECIDE=host:port`). Stack mode also uses `LLM_CHAT`, `IMAGE_NODE`, and `TTS_NODE` (default: the laya node, so `text_to_speech` is scored and can be offered).
It uses the code in `hub/app`, so edited questions count without a rebuild.

## detection groups
Each tool has a group (`Tool.detection`, set by hand in its code): `laya` (default) is judged by its Laya questions alone,
`both` by Laya and the LLM classifier (the classifier leads: no is no, recommended is recommended, mandatory stays mandatory only when Laya at least recommends, else recommended), `llm` by the
classifier alone. An `llm` tool has no Laya questions, so it is not in the main table and never counts as a Laya miss; a
`both` tool's row in the main table is its Laya side. With `LAYA_INSTRUCT=host:port` (the node with the instruct LLM, the
general one when that node has none) the classifier also judges the `both` and `llm` tools, one call per tool and row in parallel
with Laya as in the hub, and a second table, `with the classifier`, shows their tally at the current thresholds from the
scores the hub would band. `--tool` also takes a `both` or `llm` tool; it then lists each example as the hub bands it,
with the classifier's verdict and reason (misses, false positives and weak first), and scores the priority tools
(`task`, `spawn_job`) too. A false positive the hub's bands drop because a priority tool overrules it is counted as
`overruled` (`fp 0+2 (+5 overruled)`, listed as `ovr`) and costs nothing. Without `LAYA_INSTRUCT` the tuner says which tools
it left to the classifier.

Progress is written to stderr, one line per row, and shows live when you run `tune.sh` in a terminal
(python `-u`, `PYTHONUNBUFFERED=1`, and docker `-t` when stdout is a tty). A phase start and end is
logged for each language, a stack dataset, and the lever advisor, for example
`[12/539] 22.6s/row ETA 3h 2m  What's the capital of Australia  websearch=0.21`. The tables stay on
stdout and in `--out`.

## dataset.jsonl
One example per line: `{"lang": "en", "text": "Quiz me on capitals", "labels": {"poll": "M"}}`
- `"M"`: the tool should be mandatory. `"r"`: recommended or mandatory are both fine.
- A tool that isn't in `labels` should stay below the recommended threshold.
- Results are printed per `lang`.

## question forms
A tool question (`Tool.question`, and the same forms in `question_and` and `question_not`) is a noul string, a noul with
criteria (`{"noul": ..., "criteria": {"true": ..., "false": ...}}`)
or a two-option choice with neutral keys (`{"choice": ..., "criteria": {"A": yes, "B": no}}`), asked once per `option_order`
rotation; its score is the mean probability of the first key (`ToolDetectionTask.question_items`, `question_scores`).
Laya keeps a choice's answer of the first chunk of a longer message only (the node keeps the best chunk for nouls), so a
choice suits short requests.

The tool's Laya score is the better of the best `question` and the weakest `question_and` group (each group is its best
question), then capped at one minus the best `question_not` (`Tool.combine_scores`). A missing list is ignored, so a tool
with only `question` still scores as its best question. The text score is still the higher of that and `text_score`.

## followup.jsonl
A separate file of follow-up and standalone messages. `--stack --followup` runs them through detect_and_setup with a
matching earlier turn when the phrase has a clear antecedent. `dataset.jsonl` is not changed: those rows are labelled by
tool, not by whether the text refers back. One example per line:
`{"lang": "en", "text": "Tell me when the file is ready.", "followup": "M"}`

## stack mode
The default run above scores only Laya's per-tool questions. `--stack` measures the whole chat-turn stack: each
row goes through `MetaTask.detect_and_setup` (Laya and the text scores) and
`ToolExecutionTask`'s setup rounds (the model decides which offered tools to call). The tools are recorded and
not executed: no web, no sandbox, no jobs. Laya and the LLM are the live nodes, over the same HTTP APIs the hub
uses (`LAYA_DECIDE`, `LLM_CHAT`, or `infrastructure.json`).

A mock in-memory db holds a short earlier exchange (a neutral hello for `dataset.jsonl`; for `followup.jsonl`,
a matching earlier turn when the phrase has a clear antecedent). Nothing is written to the real database.

```sh
hub/laya_tune/tune.sh --stack --out laya_tune/out/run
hub/laya_tune/tune.sh --stack --out laya_tune/out/run --followup
hub/laya_tune/tune.sh --stack --out laya_tune/out/run --limit 20
```
`--out` receives `tune.out`, `scores.jsonl`, `summary.json` and `levers.json`. `tune.sh` runs in a container that is removed afterwards and
only `laya_tune/` is mounted from the host, so give a path under it (`laya_tune/out/...`, which git ignores) to keep the files. The first table is per tool: recall
and precision of the tools the model actually called, against the labels (`M` and `r` both mean the tool should be
called; `M` is also reported on its own), plus the detection source and the time per row. The report also shows the seconds per row by source. `--limit N` runs
only the first N rows.

After the score table, stack mode prints a recommendation for every configurable detection or setup lever
(per-tool thresholds, the project question threshold, `JOB_COMPLEXITY`, `WHERE_SCORE`, and the setup constants). Each
line has the current value, the recommended value, the expected gain, the rows that would change, and a confidence. The
recommendation is simulated offline from the recorded per-row scores, without another LLM call. Newly offered recommended tools are
not assumed called. The same report is written as machine-readable `levers.json` so a chosen set can be applied
in one step later. Nothing is applied by the tuner. Per-tool levers need tool labels (`followup.jsonl` skips them). Manual thresholds (`websearch`) are reported as fixed, not proposed. A host run (outside the hub image) needs pydantic and json-repair; the test venv stubs them and ChatRequest will not construct.

