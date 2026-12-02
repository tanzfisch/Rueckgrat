"""
Tests the scenarios in dataset.jsonl. The default mode scores Laya's per-tool questions and prints a threshold
recommendation per tool (band_tuning.py: forced and offered false positives, weak offers and misses). --stack runs MetaTask detection and the tool setup rounds (the model decides which tools
to call; the tools are recorded and not executed). Run ./laya_tune/tune.sh from hub/ (see README.md).
"""
import json
import logging
import os
from collections import defaultdict
from pathlib import Path
from types import SimpleNamespace
from typing import Dict, List, Tuple

from .band_tuning import BandTuning
from .progress import Progress, short_label

from app.tasks.tool_detection_task import (     # imports the task package first, like the hub
    ToolDetectionTask, WHOLE_SUFFIX, TEXT_SUFFIX,
)
from app.tools.tool_registry import ToolRegistry
from app.utils.infrastructure import Infrastructure

DATASET = Path(__file__).parent / "dataset.jsonl"
FOLLOWUP_DATASET = Path(__file__).parent / "followup.jsonl"
LAYA = os.environ.get("LAYA_DECIDE", "192.168.2.158:7346")     # host:port of the text_to_decision node
MIN_POSITIVES = 3       # fewer labelled examples of a tool: no threshold recommendation
# thresholds set by hand, not proposed by this tuner (websearch: offered often, never forced)
MANUAL_THRESHOLDS = frozenset({"websearch"})


def tool_scores(text: str, registry: ToolRegistry, infrastructure: Infrastructure, tools: tuple = ()) -> dict:
    """one row's scores from the per-tool questions (ToolDetectionTask.score_tool_questions): the laya score of each tool
    (the best of its questions, also on the whole message for a Tool.whole_message one) and its Tool.text_score.
    tools: only these candidates, empty: all of them. scores: the per-question values (the single-tool report)"""
    task = ToolDetectionTask(text, registry, infrastructure, excluded_tools=registry.CHAT_EXCLUDED_TOOLS, tools=tools)
    task.score_tool_questions()
    return {"laya": task.laya_scores(), "text": task.text_score_values(), "scores": dict(task.scores)}


def _laya_outcome(row: dict) -> str:
    """the highest per-tool scores of a row, for the progress line"""
    best = {name: max(p, row["text"].get(name, 0.0)) for name, p in row["laya"].items()}
    top = [(name, p) for name, p in sorted(best.items(), key=lambda item: -item[1]) if p > 0][:3]
    return " ".join(f"{name}={p:.2f}" for name, p in top) or "—"


def _counts(counts: Dict[str, int]) -> str:
    """a tool's tally for a pair: forced+offered false positives, wanted tools only recommended, misses"""
    return f"fp {counts['forced_fp']}+{counts['offer_fp']} weak {counts['weak']} miss {counts['miss']}"


# single-tool report: BandTuning.outcome names, listed in this order (problems first)
_KIND = {"miss": "miss", "forced_fp": "fp", "offer_fp": "fp", "weak": "weak", "ok": "ok"}
_ORDER = {"miss": 0, "forced_fp": 1, "offer_fp": 2, "weak": 3, "ok": 4}


def _print_tool(tool: str, examples: list, scores: list, pair: Tuple[float, float], detection: ToolDetectionTask) -> None:
    """each example of one tool: label, outcome, each question's score, the combined parts, the combined score, and the
    text. questions are listed in groups (question, and-group N, not). the strongest score in the main question list is
    green. miss, false positives and weak first, then labelled ok. unlabelled ok rows are only counted. a choice's
    rotations are one id (question_scores)"""
    cls = detection.tool_registry.tools[tool]
    keys, wording = [], {}
    def add(key, text):
        if key not in wording:
            wording[key] = text
            keys.append(key)
    for key, question in detection._questions().items():
        ident = key.rsplit(".", 1)[0] if question.get("type") == "choice" else key
        add(ident, question.get("instructions", ""))
    for row in scores:
        for key, (_, text) in (row.get("scores") or {}).items():
            add(key, text)

    def kind_of(key):
        base = key[:-len(WHOLE_SUFFIX)] if key.endswith(WHOLE_SUFFIX) else key
        return cls.question_kind(base)

    def group_keys(keys):
        q, ands, nots, other = [], {}, [], []
        for key in keys:
            kind = kind_of(key)
            if not kind:
                other.append(key)
                continue
            if kind[0] == "and":
                ands.setdefault(kind[1], []).append(key)
            elif kind[0] == "not":
                nots.append(key)
            else:
                q.append(key)
        return q, ands, nots, other

    print(f"{tool} questions, thresholds {pair}")
    q_keys, and_keys, not_keys, other_keys = group_keys(keys)
    groups = [("question:", q_keys)]
    for g in sorted(and_keys):
        groups.append((f"and-group {g}:", and_keys[g]))
    groups += [("not:", not_keys), ("other:", other_keys)]
    for title, group in groups:
        if not group:
            continue
        print(f"  {title}")
        for key in group:
            print(f"    {key}  {wording[key]}")
    rows = []
    for example, row in zip(examples, scores):
        label = (example["labels"] or {}).get(tool, "")
        laya = (row["laya"] or {}).get(tool, 0.0)
        text = (row["text"] or {}).get(tool, 0.0)
        kind = BandTuning.outcome(label, laya, text, pair)
        # miss: lowest first, others: highest first
        rows.append((_ORDER[kind], max(laya, text) if kind == "miss" else -max(laya, text),
                     kind, label or "-", max(laya, text), row.get("scores") or {}, example["text"]))
    rows.sort(key=lambda row: row[:2])
    shown, hidden = None, 0
    for _, _, kind, label, score, per, text in rows:
        tag = _KIND[kind]
        if tag == "ok" and label == "-":
            hidden += 1
            continue
        if tag != shown:
            print()
            print(f"{tag}:")
            shown = tag
        values = {key: (per.get(key) or (0.0, ''))[0] for key in keys}
        q_values = {key: value for key, value in values.items() if (kind_of(key) or (None,))[0] == ""}
        best = max(q_values, key=q_values.get) if q_values else None
        scores_s = "  ".join(f"\033[32m{key} {value:.3f}\033[0m" if key == best else f"{key} {value:.3f}"
                             for key, value in values.items())
        per_ids = {}
        for key, value in values.items():
            base = key[:-len(WHOLE_SUFFIX)] if key.endswith(WHOLE_SUFFIX) else key
            if base.endswith(TEXT_SUFFIX) or not cls.question_kind(base):
                continue
            per_ids[base] = max(per_ids.get(base, 0.0), value)
        parts = cls.score_parts(per_ids)
        part_s = " ".join(f"{name}={parts[name]:.2f}" for name in ("q", "and", "not") if name in parts)
        if "and" in parts or "not" in parts:
            part_s += f" -> {parts['score']:.2f}"
        if part_s:
            part_s += "  "
        print(f"{tag:<4} {label}  {score:.3f}  {part_s}{scores_s}  {short_label(text, 80)}")
    if hidden:
        print(f"ok -: {hidden} rows not listed")


def run_laya(tool: str = None):
    logging.disable(logging.INFO)    # the hub's debug and info logs, warnings and errors still show
    host, port = LAYA.rsplit(":", 1)
    infrastructure = Infrastructure.__new__(Infrastructure)     # no config, no node connections: only decide is used
    infrastructure.node_by_type = {"text_to_decision": SimpleNamespace(addr=host, port=int(port))}
    registry = ToolRegistry(None, None, None)
    detection = ToolDetectionTask("", registry, None, excluded_tools=registry.CHAT_EXCLUDED_TOOLS)
    tools = sorted({key.rsplit("__", 1)[0] for key in detection._questions()})
    only = ()
    if tool:
        if tool not in tools:
            raise SystemExit(f"unknown tool {tool!r}, choose one of: {', '.join(tools)}")
        only = (tool,)
        tools = [tool]
        detection = ToolDetectionTask("", registry, None, excluded_tools=registry.CHAT_EXCLUDED_TOOLS, tools=only)

    by_lang = defaultdict(list)
    for line in DATASET.read_text(encoding="utf-8").splitlines():
        if line.strip():
            example = json.loads(line)
            by_lang[example["lang"]].append(example)

    for lang, examples in sorted(by_lang.items()):
        print(f"\n{lang}: {len(examples)} examples, thresholds are (recommended, mandatory)")
        print("a score below recommended is no, from recommended the tool is offered, from mandatory it is forced")
        progress = Progress()
        progress.start(f"scoring {lang}: {len(examples)} examples")
        scores = []
        for n, example in enumerate(examples, 1):
            row = tool_scores(example["text"], registry, infrastructure, tools=only)
            scores.append(row)
            progress.row(n, len(examples), short_label(example["text"]), _laya_outcome(row))
        progress.done()
        tuning = BandTuning.of_dataset(examples, scores)
        current = detection.thresholds
        fixed = [tool for tool in tools if tool in MANUAL_THRESHOLDS or sum(tool in e["labels"] for e in examples) < MIN_POSITIVES]
        pairs = tuning.fit(tools, current, fixed=fixed)
        if only:
            _print_tool(tools[0], examples, scores, current(tools[0]), detection)
            print()
        print(f"{'tool':<16}{'current':<14}{'now':<36}recommended")
        for name in tools:
            line = f"{name:<16}{str(current(name)):<14}{_counts(tuning.tally(name, current(name))):<36}"
            if name in MANUAL_THRESHOLDS:
                line += f"{current(name)} (manual{', recommended-only' if current(name)[1] >= 1.0 else ''})"
            elif name in fixed:
                line += f"{current(name)} (fewer than {MIN_POSITIVES} labelled examples)"
            else:
                line += f"{pairs[name]} -> {_counts(tuning.tally(name, pairs[name]))}"
            print(line)


def main(argv=None) -> None:
    import argparse
    parser = argparse.ArgumentParser(description="laya_tune: Laya questions (default) or the whole tool stack (--stack)")
    parser.add_argument("--stack", action="store_true",
                        help="measure detection plus setup rounds, not Laya scores alone")
    parser.add_argument("--out", type=Path, default=None,
                        help="folder for tune.out, scores.jsonl, summary.json and levers.json (required for --stack)")
    parser.add_argument("--followup", action="store_true",
                        help="with --stack, also run followup.jsonl")
    parser.add_argument("--limit", type=int, default=None,
                        help="only the first N rows of each file (a short run)")
    parser.add_argument("--tool", default=None,
                        help="only this tool's questions (default mode), with a score bar per example")
    args = parser.parse_args(argv)
    if args.stack:
        if args.out is None:
            parser.error("--stack needs --out DIR")
        if args.tool:
            parser.error("--tool is for the default mode, not --stack")
        from .stack_tune import run
        run(args.out, dataset=DATASET, followup=FOLLOWUP_DATASET if args.followup else None, limit=args.limit)
        return
    if args.out or args.followup or args.limit:
        parser.error("--out, --followup and --limit are for --stack")
    run_laya(tool=args.tool)


if __name__ == "__main__":
    main()
