"""
The threshold search of tune.py and the lever advisor. A tool has a (recommended, mandatory) pair: a laya score below
recommended is no, from mandatory up it is trusted and the tool is forced, in between the LLM classifier decides
(ToolDetectionTask.unclear_tools). A pair is judged by what it costs: a forced or offered false positive, a wanted tool that is only recommended, a miss
(a labelled tool laya never offers) and the classifier calls. The calls are held to CALL_BUDGET of the rows by narrowing the
bands that save the most calls for the fewest new errors.
"""
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from app.tasks.tool_detection_task import FOLLOWUP_RECOMMENDED_THRESHOLD, ToolDetectionTask

LOW_GRID = [round(x * 0.05, 2) for x in range(4, 20)]      # 0.20 .. 0.95
HIGH_GRID = LOW_GRID + [1.0]                                # 1.0: never forced
FORCED_FP_COST = 3.0    # a tool laya forces that the row did not want (the unwanted image)
OFFER_FP_COST = 1.0     # a tool offered as recommended without the classifier that the row did not want
WEAK_COST = 0.5         # a wanted tool that is only offered as recommended without the classifier (the model may skip it)
MISS_COST = 2.0         # a wanted tool laya does not offer, so no classifier ever sees it
CALL_COST = 0.25        # one classifier call for the tool
CALL_BUDGET = 0.6       # the share of rows that may go to the classifier (the agreed ~60%)
COSTS = {"forced_fp": FORCED_FP_COST, "offer_fp": OFFER_FP_COST, "weak": WEAK_COST, "miss": MISS_COST}


class BandTuning:
    """rows: {"labels": {tool: M|r}, "laya": {tool: score}, "text": {tool: score}, "followup": score or None}"""

    def __init__(self, rows: Sequence[dict]):
        self.rows = list(rows)
        self._tallies: Dict[Tuple[str, Tuple[float, float]], Dict[str, int]] = {}    # (tool, pair) -> counts, the search asks again

    @staticmethod
    def outcome(label: str, laya: float, text: float, pair: Tuple[float, float]) -> str:
        """how a pair sorts one tool on one row: "call" (the classifier decides), "forced_fp", "offer_fp", "weak", "miss"
        or "ok". a text score counts as in the hub: at recommended it offers the tool without the classifier"""
        low, high = pair
        if ToolDetectionTask.unclear_tools({"x": laya}, {"x": max(laya, text)}, {"x": text}, lambda name: pair):
            return "call"
        forced = max(laya, text) >= high
        offered = forced or text >= low or laya >= low     # laya from low up is only left here when high is 1.0
        if label in ("M", "r"):
            if not offered:
                return "miss"
            return "weak" if label == "M" and not forced else "ok"
        if not offered:
            return "ok"
        return "forced_fp" if forced else "offer_fp"

    def tally(self, tool: str, pair: Tuple[float, float]) -> Dict[str, int]:
        if (tool, pair) not in self._tallies:
            counts = {kind: 0 for kind in (*COSTS, "call", "ok")}
            for row in self.rows:
                counts[self.outcome((row["labels"] or {}).get(tool, ""), (row["laya"] or {}).get(tool, 0.0),
                                    (row["text"] or {}).get(tool, 0.0), pair)] += 1
            self._tallies[(tool, pair)] = counts
        return dict(self._tallies[(tool, pair)])

    def errors(self, tool: str, pair: Tuple[float, float]) -> float:
        """what a pair costs without the classifier calls"""
        counts = self.tally(tool, pair)
        return sum(price * counts[kind] for kind, price in COSTS.items())

    def cost(self, tool: str, pair: Tuple[float, float], call_cost: float = CALL_COST) -> float:
        return self.errors(tool, pair) + call_cost * self.tally(tool, pair)["call"]

    def best(self, tool: str, current: Tuple[float, float], call_cost: float) -> Tuple[float, float]:
        """the cheapest (recommended, mandatory) pair of the grid, the one nearest the current pair on a tie"""
        pairs = self._pairs()
        distance = lambda pair: abs(pair[0] - current[0]) + abs(pair[1] - current[1])
        return min(pairs, key=lambda pair: (round(self.cost(tool, pair, call_cost), 6), distance(pair)))

    def classified_rows(self, pair_of: Callable[[str], Tuple[float, float]], followup_low: float = FOLLOWUP_RECOMMENDED_THRESHOLD) -> int:
        """the rows that would go to the classifier: a follow-up score from followup_low, or a tool laya is unsure of
        (the chat/scene/work gate is not simulated, it skips about 2% of the dataset)"""
        count = 0
        for row in self.rows:
            if (row.get("followup") or 0.0) >= followup_low:
                count += 1
                continue
            laya, text = row["laya"] or {}, row["text"] or {}
            scores = {name: max(p, text.get(name, 0.0)) for name, p in laya.items()}
            count += bool(ToolDetectionTask.unclear_tools(laya, scores, text, pair_of))
        return count

    @staticmethod
    def _pairs() -> List[Tuple[float, float]]:
        return [(low, high) for high in HIGH_GRID if high >= 0.5 for low in LOW_GRID if low < high]

    def _narrowest(self, tools: Sequence[str], pairs: Dict[str, Tuple[float, float]]) -> Optional[Tuple[str, Tuple[float, float]]]:
        """the (tool, pair) that saves classifier calls for the fewest new errors per call saved, None when no pair of
        any tool has fewer calls"""
        best, best_ratio = None, None
        for tool in tools:
            now, now_calls = self.errors(tool, pairs[tool]), self.tally(tool, pairs[tool])["call"]
            for pair in self._pairs():
                saved = now_calls - self.tally(tool, pair)["call"]
                if saved <= 0:
                    continue
                ratio = (self.errors(tool, pair) - now) / saved
                if best_ratio is None or ratio < best_ratio:
                    best, best_ratio = (tool, pair), ratio
        return best

    def fit(self, tools: Sequence[str], current_of: Callable[[str], Tuple[float, float]], fixed: Sequence[str] = (),
            budget: float = CALL_BUDGET) -> Tuple[Dict[str, Tuple[float, float]], float]:
        """(the best pair per tool, the share of rows for the classifier). fixed tools keep their pair. while the share
        is over the budget, the band that saves the most calls per new error is narrowed (_narrowest)"""
        free = [tool for tool in tools if tool not in fixed]
        pairs = {tool: current_of(tool) if tool in fixed else self.best(tool, current_of(tool), CALL_COST) for tool in tools}
        share = lambda: self.classified_rows(lambda name: pairs.get(name, current_of(name))) / max(1, len(self.rows))
        while share() > budget:
            step = self._narrowest(free, pairs)
            if step is None:
                break
            pairs[step[0]] = step[1]
        return pairs, share()

    @classmethod
    def of_dataset(cls, examples: Sequence[dict], scores: Sequence[dict]) -> "BandTuning":
        """tune.py rows: scores per example from ToolDetectionTask (laya_scores, text_score_values, followup_score)"""
        return cls([{"labels": e["labels"], "laya": s["laya"], "text": s["text"], "followup": s.get("followup")}
                    for e, s in zip(examples, scores)])

    @classmethod
    def of_stack(cls, rows: Sequence[dict]) -> "BandTuning":
        """stack-mode rows, as scores.jsonl records them"""
        return cls([{"labels": r.get("labels"), "laya": r.get("laya_scores"), "text": r.get("text_scores"),
                     "followup": r.get("followup_score")} for r in rows])
