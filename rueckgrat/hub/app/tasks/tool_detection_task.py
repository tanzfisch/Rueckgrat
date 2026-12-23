from .task_queue import Task
from . import prompts
from concurrent.futures import ThreadPoolExecutor
from typing import List, Optional, Dict, Any, Tuple

from app.common import get_logger, Utils
from app.utils.trace import Trace
logger = get_logger()

# a tool's score (Tool.combine_scores of its laya questions, its text_score) below recommended is no, from recommended
# the model decides, at mandatory it is called
MANDATORY_THRESHOLD = 0.9
RECOMMENDED_THRESHOLD = 0.55
PROJECT_KEY = "project"    # the ids of the ToolRegistry.PROJECT_QUESTIONS: "project__<i>"
WHOLE_SUFFIX = " (whole)"  # a question's score on the whole message in the trace, the plain id is its best part
TEXT_SUFFIX = "__text"     # a tool's Tool.text_score in the trace
# how a detection decided (source): laya's questions (the classifier judged its Tool.detection "both" and "llm" tools at the
# same time), the llm classifier alone (laya is down), only the text scores (laya and the classifier are down). None: nothing
SOURCE_LAYA, SOURCE_LLM, SOURCE_TEXT = "laya", "llm", "text"
LLM_SUFFIX = "__llm"       # a tool's classifier verdict in the trace (_classify)
VERDICTS = ("mandatory", "recommended", "none")     # the classifier's answer per tool
CLASSIFY_TOKENS_PER_TOOL = 100  # the classifier's reply: one verdict and a one-line reason per tool
CLASSIFY_REASON_CHARS = 200     # the schema caps each reason, so the json always closes within the token budget
CLASSIFY_TIMEOUT = 120     # seconds for that llm call
CLASSIFY_TEXT_CHARS = 4000     # the text it judges is cut after this
CLASSIFY_LLM = "instruct_llm"  # the llm the classifier asks, the general one when it is not available (Infrastructure.pick_llm)
JUDGED = ("both", "llm")       # the Tool.detection groups the classifier judges


class ToolDetectionTask(Task):
    """detecting possible tools requests so we can offer the tools to the AI to use"""
    def __init__(self, prompt: str, tool_registry, infrastructure, excluded_tools: tuple = (), volume=None,
                 tools: tuple = ()):
        """volume: the contact's files (SandboxVolume), the PROJECT_QUESTIONS are asked. None: they are not.
        tools: only these candidates, empty: all of them"""
        super().__init__()
        self.prompt = prompt
        self.excluded_tools = excluded_tools
        self._tools = tuple(tools)
        self.volume = volume
        self.project = None     # whether the files hold a project, None: not checked (no project question scored high enough)
        self.infrastructure = infrastructure
        self.tool_registry = tool_registry
        self.tool_names = None
        self.recommended = []
        self.scores = {}    # question id -> (its score, the question), for the trace
        self._source: Optional[str] = None     # how it decided (SOURCE_*), None: nothing decided
        self._tool_scores: Dict[str, float] = {}    # tool -> its score: Tool.combine_scores of its questions (parts and the whole message) and its text_score
        self._project_score: float = 0.0    # best project noul, 0 when the project questions were not asked
        self._laya_scores: Dict[str, float] = {}    # tool -> Tool.combine_scores of its laya questions, without the project boost
        self._text: Dict[str, float] = {}    # Tool.text_score values above 0
        self._verdicts: Optional[Dict[str, Tuple[str, str]]] = None    # tool -> (verdict, reason) of the classifier, None: it did not answer

    def project_score(self) -> float:
        """the best project question noul of the last detection, 0 when the project questions were not asked"""
        return self._project_score

    def laya_scores(self) -> Dict[str, float]:
        """each tool's best laya question score of the last detection, without the project boost,
        {} when the per-tool questions were not asked"""
        return dict(self._laya_scores)

    def text_score_values(self) -> Dict[str, float]:
        """the Tool.text_score values of the last detection, only the ones above 0"""
        return dict(self._text)

    def verdicts(self) -> Dict[str, Tuple[str, str]]:
        """tool -> (verdict, reason) of the classifier in the last detection, {} when it did not run or answer"""
        return dict(self._verdicts or {})

    def execute(self) -> None:
        try:
            if not (self.prompt or "").strip():
                return
                        
            self.tool_names, self.recommended = self._detect()
        except Exception as e:
            logger.error(f"failed to detect tools {repr(e)}")

    def get_result(self) -> Dict[str, Any]:
        """tool_names must be called, recommended the model decides about (see ToolRegistry.bands)"""
        return {
            "tool_names": self.tool_names,
            "recommended": self.recommended
        }

    def source(self) -> Optional[str]:
        """how the last detection decided (SOURCE_*), None when nothing was decided (no laya and no text score:
        get_result's tool_names is None)"""
        return self._source

    def tool_scores(self) -> Dict[str, float]:
        """each tool's score of the last detection (laya_tune): the best of its questions, also on the whole message for a
        Tool.whole_message one, and its Tool.text_score"""
        return dict(self._tool_scores)

    def score_tool_questions(self, classify: bool = False) -> Dict[str, float]:
        """the tools' laya and text scores from the per-tool questions (laya_tune). classify: the classifier also judges
        the "both" and "llm" tools, in parallel as in a detection, and the scores are the ones the detection bands"""
        text_scores = self._text_scores()
        probabilities = None if self.infrastructure is None else self._score(text_scores, self._judged() if classify else [])
        if probabilities is None:
            self._tool_scores = dict(text_scores)
            return self.tool_scores()
        self._source = SOURCE_LAYA
        self._tool_scores = probabilities
        return self.tool_scores()

    def _candidates(self) -> Dict[str, Any]:
        """name -> class of the tools a detection picks from. the optional ones (PROMPT_TOOLS, companions with no
        questions of their own) are offered without one, the excluded ones never"""
        tools = {name: cls for name, cls in self.tool_registry.tools.items()
                 if not self.tool_registry.optional(name) and name not in self.excluded_tools}
        if self._tools:
            tools = {name: cls for name, cls in tools.items() if name in self._tools}
        return tools

    def _questions(self) -> dict:
        """the laya questions of the candidates: "<tool>__<i>" per Tool.question, "<tool>__and{g}_{i}" per question_and,
        "<tool>__not{i}" per question_not (question_items). a tool without any of those gets one from its description,
        a Tool.text_only one and a Tool.detection "llm" one none"""
        questions = {}
        for name, cls in self._candidates().items():
            if cls.text_only or cls.detection == "llm":
                continue
            if cls.has_questions():
                for i, question in enumerate(cls.question or []):
                    questions.update(self.question_items(cls.question_id("", i), question))
                for g, group in enumerate(cls.question_and or []):
                    for i, question in enumerate(group):
                        questions.update(self.question_items(cls.question_id("and", i, g), question))
                for i, question in enumerate(cls.question_not or []):
                    questions.update(self.question_items(cls.question_id("not", i), question))
            else:
                questions.update(self.question_items(cls.question_id("", 0),
                    f"Does answering the user's latest message need the tool '{name}': {cls.get_description()}?"))

        if self.volume is not None and self.tool_registry.project_tools(self.excluded_tools):
            for i, question in enumerate(self.tool_registry.PROJECT_QUESTIONS):
                questions[f"{PROJECT_KEY}__{i}"] = {"type": "noul", "instructions": question}

        return questions

    @staticmethod
    def question_items(key: str, question) -> dict:
        """the laya questions of one Tool.question (and of question_and / question_not): a str is a noul,
        {"noul": text, "criteria": {"true": ..., "false": ...}} a noul with criteria,
        {"choice": text, "criteria": {"A": yes, "B": no}} a choice asked once per option_order
        rotation ("<key>.<r>"), every label in every slot equally often, its score the first label's mean (question_scores)"""
        if isinstance(question, str):
            return {key: {"type": "noul", "instructions": question}}
        if "noul" in question:
            return {key: {"type": "noul", "instructions": question["noul"], "criteria": dict(question["criteria"])}}
        k = len(question["criteria"])
        return {f"{key}.{r}": {"type": "choice", "instructions": question["choice"], "criteria": dict(question["criteria"]),
                               "option_order": [(i + r) % k for i in range(k)]} for r in range(k)}

    @staticmethod
    def question_scores(questions: dict, answers: dict) -> Dict[str, float]:
        """question id -> score of decide answers: a noul its P(true), a choice the mean probability of its first label
        over its rotations, under the id without ".<r>". a missing label counts as 0"""
        values = {}
        for key, answer in answers.items():
            question = questions.get(key) or {}
            if question.get("type") == "choice":
                label = next(iter(question["criteria"]))
                values.setdefault(key.rsplit(".", 1)[0], []).append(float((answer.get("probabilities") or {}).get(label, 0.0)))
            else:
                values.setdefault(key, []).append(float(answer.get("noul", 0.0) or 0.0))
        return {key: sum(v) / len(v) for key, v in values.items()}

    def thresholds(self, name: str) -> Tuple[float, float]:
        """the (recommended, mandatory) thresholds of a tool: its own (Tool.thresholds) or the global ones"""
        cls = self.tool_registry.tools.get(name)
        return getattr(cls, "thresholds", None) or (RECOMMENDED_THRESHOLD, MANDATORY_THRESHOLD)

    def _has_project(self) -> bool:
        """whether the contact's files hold a project (SandboxVolume.has_project). False when there is no volume,
        the files can't be read, or they hold none. self.project stays None when there was no volume to check"""
        if self.volume is None:
            return False
        try:
            self.project = self.volume.has_project()
        except Exception as e:
            logger.error(f"files of the contact not checked for a project {repr(e)}")
            self.project = False
        return self.project

    def _whole_ids(self, questions: dict) -> tuple:
        """the ids of the questions of the Tool.whole_message tools, judged on the whole message too"""
        whole = {name for name, cls in self._candidates().items() if cls.whole_message}
        return tuple(key for key in questions if key.rsplit("__", 1)[0] in whole)

    def _text_scores(self) -> Dict[str, float]:
        """the tools' scores from code (Tool.text_score), only the ones above 0"""
        scores = {name: cls.text_score(self.prompt) for name, cls in self._candidates().items()}
        for name, score in scores.items():
            if score > 0:
                self.scores[f"{name}{TEXT_SUFFIX}"] = (score, "text_score")
        self._text = {name: score for name, score in scores.items() if score > 0}
        return dict(self._text)

    def _bands(self, probabilities: Dict[str, float]) -> Tuple[List[str], List[str]]:
        """(mandatory, recommended) of the tools by their scores and thresholds, ranked by the ToolRegistry, without a
        priority tool that does not take over for this message (ToolRegistry.yielding), then Tool.caps"""
        self._tool_scores = dict(probabilities)
        mandatory = [name for name, p in probabilities.items() if p >= self.thresholds(name)[1]]
        recommended = [name for name, p in probabilities.items() if self.thresholds(name)[0] <= p < self.thresholds(name)[1]]
        return self._cap(*self.tool_registry.bands(*self.tool_registry.yielding(mandatory, recommended, self.prompt)))

    def _cap(self, mandatory: List[str], recommended: List[str]) -> Tuple[List[str], List[str]]:
        """a tool whose text_score reaches recommended demotes the tools in its Tool.caps from mandatory to recommended"""
        mandatory, recommended = list(mandatory or []), list(recommended or [])
        for name, cls in self.tool_registry.tools.items():
            others = getattr(cls, "caps", ())
            if not others or cls.text_score(self.prompt or "") < self.thresholds(name)[0]:
                continue
            for other in others:
                if other in mandatory:
                    mandatory = [n for n in mandatory if n != other]
                    if other not in recommended:
                        recommended.append(other)
        return mandatory, recommended

    def _detect(self) -> Tuple[Optional[List[str]], List[str]]:
        """laya's per-tool scores, the classifier's verdicts on the "both" and "llm" tools (one llm call at the same time)
        and the text scores decide by the bands (offered from recommended, called from mandatory). laya down: every tool
        is an "llm" one (_without_laya)"""
        text_scores = self._text_scores()
        if self.infrastructure is None or not self.infrastructure.available("decision"):
            return self._without_laya()
        probabilities = self._score(text_scores, self._judged())
        if probabilities is None:
            return self._without_laya()
        self._source = SOURCE_LAYA
        return self._bands(probabilities)

    def _judged(self) -> List[str]:
        """the candidates the classifier judges next to laya: Tool.detection "both" or "llm", not a Tool.text_only one"""
        return [name for name, cls in self._candidates().items() if cls.detection in JUDGED and not cls.text_only]

    def _score(self, text_scores: Dict[str, float], judged: List[str]) -> Optional[Dict[str, float]]:
        """laya's per-tool questions and, at the same time, one classifier call on judged (none when it is empty), merged
        by _laya_probabilities. None when laya did not answer, the verdicts stay for _without_laya"""
        questions = self._questions()
        with ThreadPoolExecutor(max_workers=1, thread_name_prefix="tool-classify") as pool:
            classified = pool.submit(self._classify, judged) if judged else None
            decided = self.infrastructure.decide_whole(self.prompt, questions, self._whole_ids(questions)) if questions else ({}, {})
            verdicts = classified.result() if classified else None
        if decided is None:
            return None
        answers, whole_answers = decided
        return self._laya_probabilities(questions, answers, whole_answers, text_scores, verdicts)

    def _laya_probabilities(self, questions: dict, answers: dict, whole_answers: dict,
                            text_scores: Dict[str, float], verdicts: Optional[Dict[str, Tuple[str, str]]] = None) -> Dict[str, float]:
        """tool -> its combined laya question score (Tool.combine_scores), project applied like a tool score when the files
        hold one, the classifier's verdicts (_with_verdicts), then its text_score max'd in. PROJECT_KEY stays out of the result"""
        question_scores = {}
        for suffix, scored in (("", answers), (WHOLE_SUFFIX, whole_answers)):
            for key, score in self.question_scores(questions, scored).items():
                name = key.rsplit("__", 1)[0]
                self.scores[f"{key}{suffix}"] = (score, (questions.get(key) or questions.get(f"{key}.0") or {}).get("instructions", ""))
                question_scores[key] = max(question_scores.get(key, 0.0), score)

        probabilities = {}
        for name, cls in self._candidates().items():
            if cls.text_only or cls.detection == "llm":
                continue
            scores = {key: value for key, value in question_scores.items() if key.rsplit("__", 1)[0] == name}
            probabilities[name] = cls.combine_scores(scores)
        project_scores = [value for key, value in question_scores.items() if key.rsplit("__", 1)[0] == PROJECT_KEY]
        self._project_score = max(project_scores) if project_scores else 0.0
        self._laya_scores = dict(probabilities)
        project = self._project_score
        if project >= RECOMMENDED_THRESHOLD and self._has_project():
            for name in self.tool_registry.project_tools(self.excluded_tools):
                probabilities[name] = max(probabilities.get(name, 0.0), project)
        probabilities = self._with_verdicts(probabilities, verdicts or {})

        for name, score in text_scores.items():
            probabilities[name] = max(probabilities.get(name, 0.0), score)

        logger.debug("tool probabilities:\n" + Utils.pretty_scores({
            name: {"value": p, "recommended_threshold": self.thresholds(name)[0], "mandatory_threshold": self.thresholds(name)[1]}
            for name, p in probabilities.items()}, 20) + f"\nproject {self.project_score():.4f}")
        return probabilities

    @staticmethod
    def verdict_floor(verdict: str, thresholds: Tuple[float, float]) -> float:
        """a verdict as a score: mandatory at the tool's mandatory threshold (at recommended when it is never forced,
        mandatory 1.0), recommended at its recommended threshold, also for a PRIORITY_TOOLS one, none 0"""
        low, high = thresholds
        if verdict == "none":
            return 0.0
        return high if verdict == "mandatory" and high < 1.0 else low

    @staticmethod
    def both_score(laya: float, floor: float, thresholds: Tuple[float, float]) -> float:
        """a "both" tool's score from laya's and the classifier's (verdict_floor). the classifier leads: its "no" is no,
        its "recommended" is recommended, its "mandatory" stays mandatory only when laya at least recommends, else it is
        recommended"""
        low, high = thresholds
        if floor < low:
            return floor
        if floor >= high and laya >= low:
            return floor
        return low

    def _floors(self, verdicts: Dict[str, Tuple[str, str]]) -> Dict[str, float]:
        """the classifier's verdicts as scores (verdict_floor), each with its reason in the trace"""
        floors = {}
        for name, (verdict, reason) in verdicts.items():
            floors[name] = self.verdict_floor(verdict, self.thresholds(name))
            self.scores[f"{name}{LLM_SUFFIX}"] = (floors[name], f"llm {verdict}: {reason}")
        return floors

    def _with_verdicts(self, probabilities: Dict[str, float], verdicts: Dict[str, Tuple[str, str]]) -> Dict[str, float]:
        """laya's scores with the verdicts: a "both" tool gets both_score, an "llm" one its verdict_floor. a tool without a
        verdict (the classifier failed) keeps laya's score"""
        probabilities = dict(probabilities)
        for name, floor in self._floors(verdicts).items():
            cls = self.tool_registry.tools.get(name)
            if cls is not None and cls.detection == "both":
                probabilities[name] = self.both_score(probabilities.get(name, 0.0), floor, self.thresholds(name))
            else:
                probabilities[name] = floor
        return probabilities

    def _without_laya(self) -> Tuple[Optional[List[str]], List[str]]:
        """laya is down: every candidate is an "llm" tool, the classifier judges the ones it has not judged yet in this
        detection (one call), the text scores max'd in. no verdicts: the text scores alone (a link: fetch_url), without
        any (None, [])"""
        missing = [name for name in self._candidates() if name not in self.verdicts()]
        if missing:
            self._classify(missing)
        if self._verdicts:
            probabilities = {name: floor for name, floor in self._floors(self.verdicts()).items() if floor > 0.0}
            for name, score in self._text.items():
                probabilities[name] = max(probabilities.get(name, 0.0), score)
            self._source = SOURCE_LLM
            logger.info(f"tool detection without laya, the classifier decided: {self._verdict_line(self.verdicts())}")
            return self._bands(probabilities)
        self._source = SOURCE_TEXT if self._text else None
        logger.info(f"tool detection without laya and classifier: {'the text scores' if self._text else 'nothing decided'}")
        return self._bands(dict(self._text)) if self._text else (None, [])

    @staticmethod
    def _verdict_line(verdicts: Dict[str, Tuple[str, str]]) -> str:
        """the tools the classifier wants, "name verdict" each, for the log"""
        return ", ".join(f"{name} {verdict}" for name, (verdict, _) in verdicts.items() if verdict != "none") or "nothing"

    def _project_hint(self) -> str:
        """a line about whether the contact's files already hold a project. empty when the files were not checked (no
        volume)"""
        if self.volume is None:
            return ""
        return prompts.TOOL_CLASSIFY_PROJECT_HINT if self._has_project() else prompts.TOOL_CLASSIFY_NO_PROJECT_HINT

    @staticmethod
    def _tool_entry(name: str, cls) -> str:
        """one tool for the classifier: its full description and its criteria, Tool.question_llm or, when it has none, the
        texts of its laya questions (Tool.question)"""
        entry = f"- {name}: {' '.join(cls.get_description().split())}"
        texts = [question if isinstance(question, str) else question.get("noul") or question.get("choice") or ""
                 for question in (cls.question_llm or cls.question or [])]
        criteria = [" ".join(text.split()) for text in texts if text]
        return entry + (f"\n  criteria: {' / '.join(criteria)}" if criteria else "")

    def _classify(self, names: List[str]) -> Optional[Dict[str, Tuple[str, str]]]:
        """the classifier judges each of the named candidates in a call of its own (_classify_tool), up to
        all at the same time (the llama-server queues what its slots can not take yet): a small model judges one tool far better than all of them in one prompt.
        its verdicts join the ones of this detection (verdicts). tool -> (verdict, reason), None without an llm or a
        usable json reply"""
        candidates = {name: cls for name, cls in self._candidates().items() if name in names and not cls.text_only}
        if self.infrastructure is None or not candidates:
            return None
        text = self.prompt.strip()
        if len(text) > CLASSIFY_TEXT_CHARS:
            text = text[:CLASSIFY_TEXT_CHARS] + " ..."
        with ThreadPoolExecutor(max_workers=len(candidates), thread_name_prefix="tool-classify-one") as pool:
            replies = list(pool.map(lambda item: (item[0], self._classify_tool(item[0], item[1], text)), candidates.items()))
        verdicts = {name: verdict for name, verdict in replies if verdict}
        if not verdicts:
            return None
        self._verdicts = {**(self._verdicts or {}), **verdicts}
        return verdicts

    def _classify_tool(self, name: str, cls, text: str) -> Optional[Tuple[str, str]]:
        """one llm call (TOOL_CLASSIFY_PROMPT on CLASSIFY_LLM, temperature 0, a json schema) judges one candidate from its
        full description and criteria (_tool_entry) and its question (Tool.classify_judge or TOOL_CLASSIFY_JUDGE), with the project hint: mandatory, recommended or none, with a
        one-line reason. (verdict, reason), None when the call failed or the reply is not usable"""
        verdict = {"type": "object", "properties": {"verdict": {"type": "string", "enum": list(VERDICTS)},
                                                    "reason": {"type": "string", "maxLength": CLASSIFY_REASON_CHARS}}, "required": ["verdict", "reason"]}
        schema = {"type": "object", "properties": {name: verdict}, "required": [name]}
        prompt = prompts.TOOL_CLASSIFY_PROMPT.format(project=self._project_hint(), tool=self._tool_entry(name, cls),
                                                    judge=cls.classify_judge or prompts.TOOL_CLASSIFY_JUDGE, name=name, text=text)
        try:
            reply = self.infrastructure.chat(messages=[{"role": "user", "content": prompt}], temperature=0, seed=0,
                                             conversation_id=self.get_conversation_id() or -1,
                                             user_id=self.get_user_id(),
                                             max_new_tokens=CLASSIFY_TOKENS_PER_TOOL + 50,
                                             timeout=CLASSIFY_TIMEOUT, json_schema=schema, llm=CLASSIFY_LLM)
        except Exception as e:     # laya's scores and the text scores still count
            logger.error(f"tool detection classifier failed for {name} {repr(e)}")
            return None
        data = Utils.json_loads(reply) if reply else None
        item = data.get(name) if isinstance(data, dict) else None
        if not isinstance(item, dict) or item.get("verdict") not in VERDICTS:
            logger.warning(f"tool detection classifier: no usable json reply for {name}: {str(reply)[:200]}")
            return None
        return item["verdict"], " ".join(str(item.get("reason") or "").split())

    def trace(self, conversation_id: int, who: str) -> None:
        """the detection into the decision trace: the text it judged, each question's score and what it chose"""
        lines = [f"{score:.4f}  {key}  {question}" for key, (score, question) in sorted(self.scores.items(), key=lambda item: -item[1][0])]
        Trace.write(conversation_id, f"tool detection, {who}", f"TEXT:\n{self.prompt}\nSCORES (per question, best first):\n" + "\n".join(lines),
                    mandatory=self.tool_names, recommended=self.recommended, thresholds=[RECOMMENDED_THRESHOLD, MANDATORY_THRESHOLD],
                    excluded=list(self.excluded_tools), project_files=self.project, source=self._source,
                    verdicts={name: f"{verdict}: {reason}" for name, (verdict, reason) in self.verdicts().items()})
