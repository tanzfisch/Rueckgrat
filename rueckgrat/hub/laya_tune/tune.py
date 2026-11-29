"""
Tests the scenarios in dataset.jsonl. The default mode scores Laya's per-tool questions and prints a threshold
recommendation per tool (band_tuning.py: forced and offered false positives, misses and classifier calls, held to a
call budget) and the share of rows that go to the classifier. --stack runs MetaTask detection and the tool setup rounds (the model decides which tools
to call; the tools are recorded and not executed). Run ./laya_tune/tune.sh from hub/ (see README.md).
"""
import json
import logging
import os
from collections import defaultdict
from pathlib import Path
from types import SimpleNamespace
from typing import Dict, List, Sequence, Tuple

from .band_tuning import CALL_BUDGET, BandTuning
from .progress import Progress, short_label

from app.tasks.tool_detection_task import (     # imports the task package first, like the hub
    ToolDetectionTask, FOLLOWUP_QUESTION, FOLLOWUP_RECOMMENDED_THRESHOLD as FOLLOWUP_RECOMMENDED,
    FOLLOWUP_MANDATORY_THRESHOLD as FOLLOWUP_MANDATORY,
)
from app.tools.tool_registry import ToolRegistry
from app.utils.infrastructure import Infrastructure

DATASET = Path(__file__).parent / "dataset.jsonl"
FOLLOWUP_DATASET = Path(__file__).parent / "followup.jsonl"
LAYA = os.environ.get("LAYA_DECIDE", "192.168.2.158:7346")     # host:port of the text_to_decision node
MIN_POSITIVES = 3       # fewer labelled examples of a tool: no threshold recommendation
# thresholds set by hand, not proposed by this tuner (websearch: offered often, never forced)
MANUAL_THRESHOLDS = frozenset({"websearch"})


def tool_scores(text: str, registry: ToolRegistry, infrastructure: Infrastructure) -> dict:
    """one row's scores from the per-tool questions (ToolDetectionTask.score_tool_questions): the laya score of each tool
    (the best of its questions, also on the whole message for a Tool.whole_message one), its Tool.text_score and the
    follow-up noul, asked in the same batch. the hub's follow-up path is not used, so a follow-up row is still scored per tool"""
    task = ToolDetectionTask(text, registry, infrastructure, excluded_tools=registry.CHAT_EXCLUDED_TOOLS)
    task.score_tool_questions()
    return {"laya": task.laya_scores(), "text": task.text_score_values(), "followup": task.followup_score()}


def _laya_outcome(row: dict) -> str:
    """the highest per-tool scores of a row, for the progress line"""
    best = {name: max(p, row["text"].get(name, 0.0)) for name, p in row["laya"].items()}
    top = [(name, p) for name, p in sorted(best.items(), key=lambda item: -item[1]) if p > 0][:3]
    return " ".join(f"{name}={p:.2f}" for name, p in top) or "—"


def _counts(counts: Dict[str, int]) -> str:
    """a tool's tally for a pair: forced+offered false positives, wanted tools only recommended, misses, classifier calls"""
    return f"fp {counts['forced_fp']}+{counts['offer_fp']} weak {counts['weak']} miss {counts['miss']} call {counts['call']}"


def run_laya():
    logging.disable(logging.INFO)    # the hub's debug and info logs, warnings and errors still show
    host, port = LAYA.rsplit(":", 1)
    infrastructure = Infrastructure.__new__(Infrastructure)     # no config, no node connections: only decide is used
    infrastructure.node_by_type = {"text_to_decision": SimpleNamespace(addr=host, port=int(port))}
    registry = ToolRegistry(None, None, None)
    detection = ToolDetectionTask("", registry, None, excluded_tools=registry.CHAT_EXCLUDED_TOOLS)
    tools = sorted({key.rsplit("__", 1)[0] for key in detection._questions()})

    by_lang = defaultdict(list)
    for line in DATASET.read_text(encoding="utf-8").splitlines():
        if line.strip():
            example = json.loads(line)
            by_lang[example["lang"]].append(example)

    followups = []
    for lang, examples in sorted(by_lang.items()):
        print(f"\n{lang}: {len(examples)} examples, thresholds are (recommended, mandatory)")
        print("a laya score below recommended is no, from mandatory up the tool is forced, in between the LLM classifier decides")
        progress = Progress()
        progress.start(f"scoring {lang}: {len(examples)} examples")
        scores = []
        for n, example in enumerate(examples, 1):
            row = tool_scores(example["text"], registry, infrastructure)
            scores.append(row)
            progress.row(n, len(examples), short_label(example["text"]), _laya_outcome(row))
        progress.done()
        followups.extend(row["followup"] for row in scores)
        tuning = BandTuning.of_dataset(examples, scores)
        current = detection.thresholds
        fixed = [tool for tool in tools if tool in MANUAL_THRESHOLDS or sum(tool in e["labels"] for e in examples) < MIN_POSITIVES]
        pairs, share = tuning.fit(tools, current, fixed=fixed)
        print(f"{'tool':<16}{'current':<14}{'now':<44}recommended")
        for tool in tools:
            line = f"{tool:<16}{str(current(tool)):<14}{_counts(tuning.tally(tool, current(tool))):<44}"
            if tool in MANUAL_THRESHOLDS:
                line += f"{current(tool)} (manual{', recommended-only' if current(tool)[1] >= 1.0 else ''})"
            elif tool in fixed:
                line += f"{current(tool)} (fewer than {MIN_POSITIVES} labelled examples)"
            else:
                line += f"{pairs[tool]} -> {_counts(tuning.tally(tool, pairs[tool]))}"
            print(line)
        n_rows = len(examples)
        now_rows = tuning.classified_rows(current)
        print(f"classifier share: {now_rows}/{n_rows} rows = {100 * now_rows / n_rows:.1f}% now, "
              f"{100 * share:.1f}% with the recommended pairs (budget {100 * CALL_BUDGET:.0f}%; "
              f"a follow-up score from {FOLLOWUP_RECOMMENDED} counts, the chat/scene/work gate is not simulated)")

    report_followup(infrastructure, followups)


def followup_noul(text: str, infrastructure: Infrastructure) -> float:
    """the follow-up question alone (one decide call), the same wording the hub asks in the gate batch"""
    task = ToolDetectionTask(text, ToolRegistry(None, None, None), infrastructure)
    decided = infrastructure.decide(text, task._followup_questions())
    return task._followup_score(decided or {})


def followup_correct(label: str, score: float, recommended: float, mandatory: float) -> bool:
    """M: must reach mandatory. r: must reach recommended. no label: must stay below recommended"""
    if label == "M":
        return score >= mandatory
    if label == "r":
        return score >= recommended
    return score < recommended


def report_followup(infrastructure: Infrastructure, dataset_scores: Sequence[float] = ()) -> None:
    """each followup.jsonl example's noul, and how (0.4, 0.65) and a nearby pair classify them. dataset.jsonl is left
    alone: these messages are not tool-labelled rows, but its rows' follow-up scores (dataset_scores) show what a lower
    threshold costs: standalone rows the follow-up route would send to the classifier"""
    if not FOLLOWUP_DATASET.exists():
        return
    examples = [json.loads(line) for line in FOLLOWUP_DATASET.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not examples:
        return
    recommended, mandatory = FOLLOWUP_RECOMMENDED, FOLLOWUP_MANDATORY
    print()
    print(f"follow-up question, {len(examples)} examples, thresholds ({recommended}, {mandatory})")
    print(FOLLOWUP_QUESTION)
    progress = Progress()
    progress.start(f"scoring follow-up: {len(examples)} examples")
    scores = []
    hits_now = 0
    for n, example in enumerate(examples, 1):
        score = followup_noul(example["text"], infrastructure)
        scores.append(score)
        label = example.get("followup") or ""
        ok = followup_correct(label, score, recommended, mandatory)
        hits_now += ok
        mark = "ok" if ok else "miss"
        want = {"M": "mandatory", "r": "recommended"}.get(label, "below recommended")
        print(f"  {score:.4f}  {mark:4}  want {want:<18}  {example['text']}")
        progress.row(n, len(examples), short_label(example["text"]),
                     f"{score:.3f} {label or '-'} {mark}")
    progress.done(f"{hits_now}/{len(examples)}")

    # a nearby pair: the follow-ups it gets right against the dataset rows it sends to the classifier (every row at or
    # above the recommended threshold, and every row at or above the mandatory one where the classifier decides alone)
    for rec, man in [(recommended, mandatory), (0.45, 0.65), (0.45, 0.70), (0.40, 0.70), (0.50, 0.65), (0.50, 0.70)]:
        n = sum(followup_correct(e.get("followup") or "", s, rec, man) for e, s in zip(examples, scores))
        line = f"at ({rec}, {man}): {n}/{len(examples)} follow-ups right"
        if dataset_scores:
            sent = sum(score >= rec for score in dataset_scores)
            line += f", {sent}/{len(dataset_scores)} dataset rows go to the classifier ({100 * sent / len(dataset_scores):.1f}%)"
        print(line + ("  <- current" if (rec, man) == (recommended, mandatory) else ""))


def main(argv=None) -> None:
    import argparse
    parser = argparse.ArgumentParser(description="laya_tune: Laya questions (default) or the whole tool stack (--stack)")
    parser.add_argument("--stack", action="store_true",
                        help="measure detection plus setup rounds, not Laya scores alone")
    parser.add_argument("--out", type=Path, default=None,
                        help="folder for tune.out, scores.jsonl, summary.json and levers.json (required for --stack)")
    parser.add_argument("--followup", action="store_true",
                        help="with --stack, also run followup.jsonl")
    parser.add_argument("--judge-all", action="store_true",
                        help="with --stack, one more classifier call per row on every candidate: the advisor then "
                             "simulates changed thresholds with real verdicts, and the classifier is scored per tool")
    parser.add_argument("--limit", type=int, default=None,
                        help="only the first N rows of each file (a short run)")
    args = parser.parse_args(argv)
    if args.stack:
        if args.out is None:
            parser.error("--stack needs --out DIR")
        from .stack_tune import run
        run(args.out, dataset=DATASET, followup=FOLLOWUP_DATASET if args.followup else None, limit=args.limit,
            judge_all=args.judge_all)
        return
    if args.out or args.followup or args.limit or args.judge_all:
        parser.error("--out, --followup, --judge-all and --limit are for --stack")
    run_laya()


if __name__ == "__main__":
    main()
