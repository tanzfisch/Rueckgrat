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
LAYA = os.environ.get("LAYA_DECIDE", "192.168.2.239:7346")
INSTRUCT = os.environ.get("LAYA_INSTRUCT", "192.168.2.158:7346")
MIN_POSITIVES = 3


def tool_scores(text: str, registry: ToolRegistry, infrastructure: Infrastructure, tools: tuple = (),
                classify: bool = False) -> dict:
    """one row's scores from the per-tool questions (ToolDetectionTask.score_tool_questions): the laya score of each tool
    (the best of its questions, also on the whole message for a Tool.whole_message one) and its Tool.text_score.
    tools: only these candidates, empty: all of them. scores: the per-question values (the single-tool report).
    classify: also the classifier's verdicts on the "both" and "llm" tools, detected: the scores the hub would band,
    verdicts: tool -> (verdict, reason) of the classifier, dropped: the tools with a score the hub's bands drop
    (ToolDetectionTask._bands: a priority tool overrules them)"""
    task = ToolDetectionTask(text, registry, infrastructure, excluded_tools=registry.CHAT_EXCLUDED_TOOLS, tools=tools)
    detected = task.score_tool_questions(classify=classify)
    kept = set(sum(task._bands(detected), []))
    dropped = [name for name, p in detected.items() if p >= task.thresholds(name)[0] and name not in kept]
    return {"laya": task.laya_scores(), "text": task.text_score_values(), "scores": dict(task.scores), "detected": detected,
            "verdicts": task.verdicts(), "dropped": dropped}


def _laya_outcome(row: dict) -> str:
    """the highest per-tool scores of a row, for the progress line"""
    best = {name: max(p, row["text"].get(name, 0.0)) for name, p in row["laya"].items()}
    top = [(name, p) for name, p in sorted(best.items(), key=lambda item: -item[1]) if p > 0][:3]
    return " ".join(f"{name}={p:.2f}" for name, p in top) or "—"


def _counts(counts: Dict[str, int]) -> str:
    """a tool's tally for a pair: forced+offered false positives, wanted tools only recommended, misses, and how many of
    the rows labelled for the tool are ok"""
    ok = counts["wanted"] - counts["weak"] - counts["miss"]
    overruled = f" (+{counts['overruled']} overruled)" if counts.get("overruled") else ""
    return (f"fp {counts['forced_fp']}+{counts['offer_fp']}{overruled} weak {counts['weak']} miss {counts['miss']} "
            f"ok {ok}/{counts['wanted']}")


# single-tool report: BandTuning.outcome names, listed in this order (problems first)
_KIND = {"miss": "miss", "forced_fp": "fp", "offer_fp": "fp", "weak": "weak", "overruled": "ovr", "ok": "ok"}
_ORDER = {"miss": 0, "forced_fp": 1, "offer_fp": 2, "weak": 3, "overruled": 4, "ok": 5}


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
        # only the winner: the best plain question or the text score, not the and/not questions
        candidates = {key: value for key, value in values.items()
                      if key.endswith(TEXT_SUFFIX) or (kind_of(key) or (None,))[0] == ""}
        winner = max(candidates, key=candidates.get) if candidates else None
        scores_s = f"{winner} {candidates[winner]:.3f}" if winner else ""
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


def _print_classified(tool: str, examples: list, scores: list, pair: Tuple[float, float]) -> None:
    """each example of one classifier tool as the hub bands it (detected): outcome, label, score, the classifier's verdict
    and reason, and the text. miss, false positives and weak first, then overruled (a false positive the bands drop: a priority tool overrules
    it) and labelled ok. unlabelled ok rows are only counted"""
    rows = []
    for example, row in zip(examples, scores):
        label = (example["labels"] or {}).get(tool, "")
        score = (row["detected"] or {}).get(tool, 0.0)
        kind = BandTuning.outcome(label, score, (row["text"] or {}).get(tool, 0.0), pair)
        if kind in ("forced_fp", "offer_fp") and tool in (row.get("dropped") or ()):
            kind = "overruled"
        verdict, reason = (row.get("verdicts") or {}).get(tool, ("-", "no answer"))
        rows.append((_ORDER[kind], kind, label or "-", score, verdict, reason, example["text"]))
    rows.sort(key=lambda row: row[0])
    print(f"\n{tool} with the classifier, thresholds {pair}")
    shown, hidden = None, 0
    for _, kind, label, score, verdict, reason, text in rows:
        tag = _KIND[kind]
        if tag == "ok" and label == "-":
            hidden += 1
            continue
        if kind != shown:
            print(f"\n{kind}:")
            shown = kind
        print(f"{tag:<4} {label}  {score:.3f}  {verdict:<11} {short_label(text, 80)}\n       {reason}")
    if hidden:
        print(f"ok -: {hidden} rows not listed")


def run_laya(tool: str = None):
    logging.disable(logging.INFO)    # the hub's debug and info logs, warnings and errors still show
    host, port = LAYA.rsplit(":", 1)
    infrastructure = Infrastructure.__new__(Infrastructure)     # no config, no node connections: only decide is used
    infrastructure.node_by_type = {"text_to_decision": SimpleNamespace(addr=host, port=int(port))}
    if INSTRUCT:
        instruct_host, instruct_port = INSTRUCT.rsplit(":", 1)
        infrastructure.node_by_type["text_to_instruct"] = SimpleNamespace(addr=instruct_host, port=int(instruct_port))
    registry = ToolRegistry(None, None, None)
    detection = ToolDetectionTask("", registry, None, excluded_tools=registry.CHAT_EXCLUDED_TOOLS)
    # an "llm" tool has no laya questions, so it is not in tools and never counts as a laya miss
    tools = sorted({key.rsplit("__", 1)[0] for key in detection._questions()})
    judged = sorted(name for name in detection._judged() if not tool or name == tool)
    if judged:
        print("judged by the classifier too: " + ", ".join(f"{name} ({registry.tools[name].detection})" for name in judged)
              + ("" if INSTRUCT else ". LAYA_INSTRUCT is not set: \"both\" tools are scored by laya alone, \"llm\" ones not at all"))
    only = ()
    if tool:
        if tool not in tools + judged:
            raise SystemExit(f"unknown tool {tool!r}, choose one of: {', '.join(sorted(tools + judged))}")
        # a classifier tool: the PRIORITY_TOOLS are scored too, so they overrule it in the bands as in the hub
        candidates = set(tools) | set(detection._judged())
        only = (tool,) + (tuple(name for name in registry.PRIORITY_TOOLS if name != tool and name in candidates)
                          if tool in judged else ())
        tools = [tool] if tool in tools else []     # an "llm" tool: only the classifier's table
        detection = ToolDetectionTask("", registry, None, excluded_tools=registry.CHAT_EXCLUDED_TOOLS, tools=(tool,))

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
            row = tool_scores(example["text"], registry, infrastructure, tools=only, classify=bool(INSTRUCT and judged))
            scores.append(row)
            progress.row(n, len(examples), short_label(example["text"]), _laya_outcome(row))
        progress.done()
        tuning = BandTuning.of_dataset(examples, scores)
        current = detection.thresholds
        fixed = [tool for tool in tools if sum(tool in e["labels"] for e in examples) < MIN_POSITIVES]
        pairs = tuning.fit(tools, current, fixed=fixed)
        if only and tools:
            _print_tool(tools[0], examples, scores, current(tools[0]), detection)
            print()
        print(f"{'tool':<16}{'current':<14}{'now':<44}recommended")
        for name in tools:
            line = f"{name:<16}{str(current(name)):<14}{_counts(tuning.tally(name, current(name))):<44}"
            if name in fixed:
                line += f"{current(name)} (fewer than {MIN_POSITIVES} labelled examples)"
            else:
                line += f"{pairs[name]} -> {_counts(tuning.tally(name, pairs[name]))}"
            print(line)
        if INSTRUCT and judged:
            # the classifier's tools as the hub bands them: "both" laya and the classifier, "llm" the classifier alone
            combined = BandTuning([{"labels": e["labels"], "laya": s["detected"], "text": s["text"], "dropped": s["dropped"]}
                                   for e, s in zip(examples, scores)])
            if only:
                _print_classified(tool, examples, scores, current(tool))
            print(f"\nwith the classifier\n{'tool':<16}{'group':<8}{'current':<14}now")
            for name in judged:
                print(f"{name:<16}{registry.tools[name].detection:<8}{str(current(name)):<14}{_counts(combined.tally(name, current(name)))}")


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
