"""
The threshold search of tune.py. A tool has a (recommended, mandatory) pair: a score below recommended is no, from
recommended the tool is offered, from mandatory it is forced. A pair is judged by what it costs: a forced or offered false
positive, a wanted tool that is only recommended and a miss (a labelled tool that is never offered).
"""
from typing import Callable, Dict, List, Sequence, Tuple

LOW_GRID = [round(x * 0.05, 2) for x in range(4, 20)]      # 0.20 .. 0.95
HIGH_GRID = LOW_GRID + [1.0]                                # 1.0: never forced
FORCED_FP_COST = 3.0    # a tool laya forces that the row did not want (the unwanted image)
OFFER_FP_COST = 1.0     # a tool offered as recommended that the row did not want
WEAK_COST = 0.5         # a wanted tool that is only offered as recommended (the model may skip it)
MISS_COST = 2.0         # a wanted tool that is not offered
COSTS = {"forced_fp": FORCED_FP_COST, "offer_fp": OFFER_FP_COST, "weak": WEAK_COST, "miss": MISS_COST}


class BandTuning:
    """rows: {"labels": {tool: M|r}, "laya": {tool: score}, "text": {tool: score}}, optional "dropped": the tools the
    hub's bands drop (ToolRegistry.bands, a priority tool overrules them): their false positive is "overruled", no cost"""

    def __init__(self, rows: Sequence[dict]):
        self.rows = list(rows)
        self._tallies: Dict[Tuple[str, Tuple[float, float]], Dict[str, int]] = {}    # (tool, pair) -> counts, the search asks again

    @staticmethod
    def outcome(label: str, laya: float, text: float, pair: Tuple[float, float]) -> str:
        """how a pair sorts one tool on one row: "forced_fp", "offer_fp", "weak", "miss" or "ok", by the higher of the
        laya and the text score as in the hub"""
        low, high = pair
        forced = max(laya, text) >= high
        offered = max(laya, text) >= low
        if label in ("M", "r"):
            if not offered:
                return "miss"
            return "weak" if label == "M" and not forced else "ok"
        if not offered:
            return "ok"
        return "forced_fp" if forced else "offer_fp"

    def tally(self, tool: str, pair: Tuple[float, float]) -> Dict[str, int]:
        if (tool, pair) not in self._tallies:
            counts = {kind: 0 for kind in (*COSTS, "overruled", "ok", "wanted")}    # wanted: rows labelled M or r for the tool
            for row in self.rows:
                label = (row["labels"] or {}).get(tool, "")
                kind = self.outcome(label, (row["laya"] or {}).get(tool, 0.0), (row["text"] or {}).get(tool, 0.0), pair)
                if kind in ("forced_fp", "offer_fp") and tool in (row.get("dropped") or ()):
                    kind = "overruled"
                counts[kind] += 1
                counts["wanted"] += label in ("M", "r")
            self._tallies[(tool, pair)] = counts
        return dict(self._tallies[(tool, pair)])

    def cost(self, tool: str, pair: Tuple[float, float]) -> float:
        counts = self.tally(tool, pair)
        return sum(price * counts[kind] for kind, price in COSTS.items())

    def best(self, tool: str, current: Tuple[float, float]) -> Tuple[float, float]:
        """the cheapest (recommended, mandatory) pair of the grid, the one nearest the current pair on a tie"""
        pairs = self._pairs()
        distance = lambda pair: abs(pair[0] - current[0]) + abs(pair[1] - current[1])
        return min(pairs, key=lambda pair: (round(self.cost(tool, pair), 6), distance(pair)))

    @staticmethod
    def _pairs() -> List[Tuple[float, float]]:
        return [(low, high) for high in HIGH_GRID if high >= 0.5 for low in LOW_GRID if low < high]

    def fit(self, tools: Sequence[str], current_of: Callable[[str], Tuple[float, float]],
            fixed: Sequence[str] = ()) -> Dict[str, Tuple[float, float]]:
        """the best pair per tool, fixed tools keep theirs"""
        return {tool: current_of(tool) if tool in fixed else self.best(tool, current_of(tool)) for tool in tools}

    @classmethod
    def of_dataset(cls, examples: Sequence[dict], scores: Sequence[dict]) -> "BandTuning":
        """tune.py rows: scores per example from ToolDetectionTask (laya_scores, text_score_values)"""
        return cls([{"labels": e["labels"], "laya": s["laya"], "text": s["text"]}
                    for e, s in zip(examples, scores)])

    @classmethod
    def of_stack(cls, rows: Sequence[dict]) -> "BandTuning":
        """stack-mode rows, as scores.jsonl records them"""
        return cls([{"labels": r.get("labels"), "laya": r.get("laya_scores"), "text": r.get("text_scores")} for r in rows])
