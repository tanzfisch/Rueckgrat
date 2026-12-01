from .task_queue import Task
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
# how a detection decided (source): laya's questions, only the text scores (laya is down). None: nothing
SOURCE_LAYA, SOURCE_TEXT = "laya", "text"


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

    def score_tool_questions(self) -> Dict[str, float]:
        """the tools' laya and text scores from the per-tool questions (laya_tune)"""
        text_scores = self._text_scores()
        questions = self._questions()
        if self.infrastructure is None or not questions:
            self._tool_scores = dict(text_scores)
            return self.tool_scores()
        decided = self.infrastructure.decide_whole(self.prompt, questions, self._whole_ids(questions))
        if decided is None:
            self._tool_scores = dict(text_scores)
            return self.tool_scores()
        answers, whole_answers = decided
        self._source = SOURCE_LAYA
        self._tool_scores = self._laya_probabilities(questions, answers, whole_answers, text_scores)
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
        a Tool.text_only one none"""
        questions = {}
        for name, cls in self._candidates().items():
            if cls.text_only:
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
        """laya's per-tool scores with the text scores decide by the bands (offered from recommended, called from mandatory)"""
        text_scores = self._text_scores()
        questions = self._questions()
        decided = None if self.infrastructure is None else self.infrastructure.decide_whole(
            self.prompt, questions, self._whole_ids(questions))
        if decided is None:
            return self._without_laya()

        answers, whole_answers = decided
        self._source = SOURCE_LAYA
        return self._bands(self._laya_probabilities(questions, answers, whole_answers, text_scores))

    def _laya_probabilities(self, questions: dict, answers: dict, whole_answers: dict,
                            text_scores: Dict[str, float]) -> Dict[str, float]:
        """tool -> its combined laya question score (Tool.combine_scores) and text_score, project applied like a tool
        score when the files hold one. PROJECT_KEY stays out of the result"""
        question_scores = {}
        for suffix, scored in (("", answers), (WHOLE_SUFFIX, whole_answers)):
            for key, score in self.question_scores(questions, scored).items():
                name = key.rsplit("__", 1)[0]
                self.scores[f"{key}{suffix}"] = (score, (questions.get(key) or questions.get(f"{key}.0") or {}).get("instructions", ""))
                question_scores[key] = max(question_scores.get(key, 0.0), score)

        probabilities = {}
        for name, cls in self._candidates().items():
            if cls.text_only:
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

        for name, score in text_scores.items():
            probabilities[name] = max(probabilities.get(name, 0.0), score)

        logger.debug("tool probabilities:\n" + Utils.pretty_scores({
            name: {"value": p, "recommended_threshold": self.thresholds(name)[0], "mandatory_threshold": self.thresholds(name)[1]}
            for name, p in probabilities.items()}, 20))
        return probabilities

    def _without_laya(self) -> Tuple[Optional[List[str]], List[str]]:
        """laya is down: the text scores alone (a link: fetch_url), without any (None, [])"""
        self._source = SOURCE_TEXT if self._text else None
        logger.info(f"tool detection without laya: {'the text scores' if self._text else 'nothing decided'}")
        return self._bands(dict(self._text)) if self._text else (None, [])

    def trace(self, conversation_id: int, who: str) -> None:
        """the detection into the decision trace: the text it judged, each question's score and what it chose"""
        lines = [f"{score:.4f}  {key}  {question}" for key, (score, question) in sorted(self.scores.items(), key=lambda item: -item[1][0])]
        Trace.write(conversation_id, f"tool detection, {who}", f"TEXT:\n{self.prompt}\nSCORES (per question, best first):\n" + "\n".join(lines),
                    mandatory=self.tool_names, recommended=self.recommended, thresholds=[RECOMMENDED_THRESHOLD, MANDATORY_THRESHOLD],
                    excluded=list(self.excluded_tools), project_files=self.project, source=self._source)
