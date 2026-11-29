from .task_queue import Task
from . import prompts
from typing import List, Optional, Dict, Any, Tuple

from app.common import get_logger, Utils
from app.utils.trace import Trace
logger = get_logger()

# a laya score below recommended is no, at mandatory laya is trusted, in between the llm classifier decides (_classify).
# a text score counts as before: at recommended it is recommended, at mandatory mandatory
MANDATORY_THRESHOLD = 0.9
RECOMMENDED_THRESHOLD = 0.55
PROJECT_KEY = "project"    # the ids of the ToolRegistry.PROJECT_QUESTIONS: "project__<i>"
WHOLE_SUFFIX = " (whole)"  # a question's score on the whole message in the trace, the plain id is its best part
TEXT_SUFFIX = "__text"     # a tool's Tool.text_score in the trace
LLM_SUFFIX = "__llm"       # a tool's llm classifier verdict in the trace (_classify)
VERDICTS = ("mandatory", "recommended", "none")     # the llm classifier's answer per tool
CLASSIFY_TOKENS_PER_TOOL = 60   # the classifier's reply: one verdict and a one-line reason per tool
CLASSIFY_TIMEOUT = 120     # seconds for that llm call
CLASSIFY_TEXT_CHARS = 4000     # the text it judges is cut after this
# how a detection decided (source): laya's questions, the llm classifier without laya, only the text scores (no laya
# and no classifier), the chat/scene/work gate (per-tool questions skipped), a follow-up (the latest message refers back,
# the classifier ran), laya unclear (some tools between their thresholds, the classifier decided those). None: nothing
SOURCE_LAYA, SOURCE_LLM, SOURCE_TEXT, SOURCE_GATE, SOURCE_FOLLOWUP, SOURCE_UNCLEAR = (
    "laya", "llm", "text", "gate", "followup", "unclear")

GATE_KEY = "gate"           # ids gate__0, gate__1, ... one choice question per option_order rotation
GATE_THRESHOLD = 0.8        # skip the per-tool questions when P(chat)+P(scene) is at least this
GATE_INSTRUCTIONS = "What is the user's latest message mainly asking for?"
GATE_CRITERIA = {
    "chat": "casual conversation, small talk, or feelings, with no tool needed",
    "scene": "first-person acted or roleplay scene, even if it describes going somewhere or doing something, with no tool, lookup, or job requested",
    "work": "the user wants something done or looked up: a search, fact, link, file, code, map, image, audio, calculation, or a job to run",
}

FOLLOWUP_KEY = "followup"   # id followup__0, kept out of the tool probabilities like PROJECT_KEY
FOLLOWUP_RECOMMENDED_THRESHOLD = 0.4
FOLLOWUP_MANDATORY_THRESHOLD = 0.65
# short: a long example list made Laya treat complete new tasks as follow-ups and miss short ones
FOLLOWUP_QUESTION = (
    "Is the user continuing, changing, or stopping something from an earlier turn, rather than starting a new task?"
)


class ToolDetectionTask(Task):
    """detecting possible tools requests so we can offer the tools to the AI to use"""
    def __init__(self, prompt: str, tool_registry, infrastructure, excluded_tools: tuple = (), volume=None,
                 db=None, conversation_id: Optional[int] = None):
        """volume: the contact's files (SandboxVolume), the PROJECT_QUESTIONS are asked. None: they are not.
        db and conversation_id: given, _classify sees the same conversation history a chat reply sees (ChatTask).
        None: only the text (find_tools)"""
        super().__init__()
        self.prompt = prompt
        self.excluded_tools = excluded_tools
        self.volume = volume
        self.project = None     # whether the files hold a project, None: not checked (no project question scored high enough)
        self.infrastructure = infrastructure
        self.tool_registry = tool_registry
        self.db = db
        self.conversation_id = conversation_id
        self.tool_names = None
        self.recommended = []
        self.scores = {}    # question id -> (its score, the question), for the trace
        self._source: Optional[str] = None     # how it decided (SOURCE_*), None: nothing decided
        self._tool_scores: Dict[str, float] = {}    # tool -> its score: the best of its questions, the whole message's and its text_score
        self._followup: float = 0.0
        self._gate_probs: Dict[str, float] = {}    # P(chat), P(scene), P(work) of the last gate, {} when it was not used
        self._project_score: float = 0.0    # best project noul, 0 when the project questions were not asked
        self._laya_scores: Dict[str, float] = {}    # tool -> best laya noul, without verdict floors or the project boost
        self._text: Dict[str, float] = {}    # Tool.text_score values above 0
        self._verdicts: Optional[Dict[str, Tuple[str, str]]] = None    # tool -> (verdict, reason) of the last _classify, None: it did not run

    def get_db(self):
        return self.db

    def get_conversation_id(self) -> Optional[int]:
        return self.conversation_id

    def followup_score(self) -> float:
        """the follow-up noul of the last detection, 0 when it was not asked"""
        return self._followup

    def gate_probabilities(self) -> Dict[str, float]:
        """P(chat), P(scene), P(work) of the last gate, {} when the gate was not used"""
        return dict(self._gate_probs)

    def project_score(self) -> float:
        """the best project question noul of the last detection, 0 when the project questions were not asked"""
        return self._project_score

    def laya_scores(self) -> Dict[str, float]:
        """each tool's best laya noul of the last detection, without the verdict floors or the project boost,
        {} when the per-tool questions were not asked"""
        return dict(self._laya_scores)

    def text_score_values(self) -> Dict[str, float]:
        """the Tool.text_score values of the last detection, only the ones above 0"""
        return dict(self._text)

    def verdicts(self) -> Dict[str, Tuple[str, str]]:
        """tool -> (verdict, reason) of the last _classify, {} when it did not run"""
        return dict(self._verdicts or {})

    def verdict_labels(self) -> Optional[Dict[str, str]]:
        """tool -> its verdict of the last _classify (laya_tune), None when it did not run"""
        return None if self._verdicts is None else {name: verdict for name, (verdict, _) in self._verdicts.items()}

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
        """how the last detection decided (SOURCE_*), None when nothing was decided (no laya, no classifier verdicts and
        no text score: get_result's tool_names is None)"""
        return self._source

    def tool_scores(self) -> Dict[str, float]:
        """each tool's score of the last detection (laya_tune): the best of its questions, also on the whole message for a
        Tool.whole_message one, and its Tool.text_score"""
        return dict(self._tool_scores)

    def score_tool_questions(self) -> Dict[str, float]:
        """the tools' laya and text scores, always from the per-tool questions (laya_tune), with the follow-up noul in the
        same batch (followup_score). the chat/scene/work gate and the follow-up path are not used, so a follow-up row is
        still scored per tool"""
        text_scores = self._text_scores()
        questions = self._questions()
        if self.infrastructure is None or not questions:
            self._tool_scores = dict(text_scores)
            return self.tool_scores()
        questions.update(self._followup_questions())
        decided = self.infrastructure.decide_whole(self.prompt, questions, self._whole_ids(questions))
        if decided is None:
            self._tool_scores = dict(text_scores)
            return self.tool_scores()
        answers, whole_answers = decided
        self._followup_score(answers)
        self._source = SOURCE_LAYA
        self._tool_scores = self._laya_probabilities(questions, answers, whole_answers, text_scores)
        return self.tool_scores()

    def classify_all(self) -> Dict[str, Tuple[str, str]]:
        """the classifier's verdict and reason for every candidate whatever route the detection took (laya_tune), {} without
        verdicts. it replaces the verdicts of the last _classify"""
        return dict(self._classify(list(self._candidates())) or {})

    def _candidates(self) -> Dict[str, Any]:
        """name -> class of the tools a detection picks from. the optional ones (PROMPT_TOOLS, companions with no
        questions of their own) are offered without one, the excluded ones never"""
        return {name: cls for name, cls in self.tool_registry.tools.items()
                if not self.tool_registry.optional(name) and name not in self.excluded_tools}

    def _questions(self) -> dict:
        """one laya question per id "<tool>__<i>", a tool without questions gets one from its description, a Tool.text_only
        one none"""
        questions = {}
        for name, cls in self._candidates().items():
            if cls.text_only:
                continue

            tool_questions = cls.question or [f"Does answering the user's latest message need the tool '{name}': {cls.get_description()}?"]

            for i, question in enumerate(tool_questions):
                questions[f"{name}__{i}"] = {
                    "type": "noul",
                    "instructions": question
                }

        if self.volume is not None and self.tool_registry.project_tools(self.excluded_tools):
            for i, question in enumerate(self.tool_registry.PROJECT_QUESTIONS):
                questions[f"{PROJECT_KEY}__{i}"] = {"type": "noul", "instructions": question}

        return questions

    def _followup_questions(self) -> dict:
        """the one follow-up noul, same wording in the gate batch and in the per-tool batch when the gate is not used"""
        return {f"{FOLLOWUP_KEY}__0": {"type": "noul", "instructions": FOLLOWUP_QUESTION}}

    def _followup_score(self, answers: dict) -> float:
        """the follow-up noul from a decide batch, 0 when the answer is missing or not a noul"""
        self._followup = float((answers.get(f"{FOLLOWUP_KEY}__0") or {}).get("noul", 0.0) or 0.0)
        self.scores[f"{FOLLOWUP_KEY}__0"] = (self._followup, FOLLOWUP_QUESTION)
        return self._followup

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

    def _gate_questions(self) -> dict:
        """the chat/scene/work choice once per option_order rotation, and the follow-up noul, all in one decide call.
        every label sits in every slot equally often, so the position of a label does not decide the average"""
        labels = list(GATE_CRITERIA)
        k = len(labels)
        questions = {f"{GATE_KEY}__{r}": {
            "type": "choice",
            "instructions": GATE_INSTRUCTIONS,
            "criteria": GATE_CRITERIA,
            "option_order": [(i + r) % k for i in range(k)],
        } for r in range(k)}
        questions.update(self._followup_questions())
        return questions

    def _gate_probabilities(self, answers: dict) -> Dict[str, float]:
        """P(chat), P(scene), P(work) averaged over the rotations. missing labels count as 0"""
        totals = {label: 0.0 for label in GATE_CRITERIA}
        n = 0
        for key, answer in answers.items():
            if not str(key).startswith(f"{GATE_KEY}__"):
                continue
            probs = answer.get("probabilities") or {}
            for label in totals:
                totals[label] += float(probs.get(label, 0.0))
            n += 1
        if n:
            for label in totals:
                totals[label] /= n
        for label, p in totals.items():
            self.scores[f"{GATE_KEY}__{label}"] = (p, GATE_CRITERIA[label])
        self.scores[GATE_KEY] = (totals["chat"] + totals["scene"], GATE_INSTRUCTIONS)
        self._gate_probs = dict(totals)
        return totals

    def _text_blocks_gate(self, text_scores: Dict[str, float]) -> bool:
        """a text_score already at its recommended threshold (a link: fetch_url is mandatory): the gate must not skip"""
        return any(score >= self.thresholds(name)[0] for name, score in text_scores.items())

    def _gate(self) -> Tuple[Optional[dict], bool]:
        """(the decide answers, whether to skip the per-tool questions for chat or a scene). answers are None when
        Laya is down or the call is unusable; skip is then False, the message may be work"""
        if self.infrastructure is None:
            return None, False
        decided = self.infrastructure.decide(self.prompt, self._gate_questions())
        if not decided:
            return None, False
        probs = self._gate_probabilities(decided)
        skip = probs["chat"] + probs["scene"] >= GATE_THRESHOLD
        logger.debug(f"tool detection gate: chat={probs['chat']:.4f} scene={probs['scene']:.4f} work={probs['work']:.4f} "
                     f"threshold={GATE_THRESHOLD} skip={skip}")
        return decided, skip

    def _detect(self) -> Tuple[Optional[List[str]], List[str]]:
        text_scores = self._text_scores()

        followup = None     # None: the follow-up question has not been scored yet
        gate_skip = False
        if self._text_blocks_gate(text_scores):
            logger.debug("tool detection gate not used, a text_score already reaches recommended")
        else:
            decided, gate_skip = self._gate()
            if decided is not None:
                followup = self._followup_score(decided)

        if followup is not None and followup >= FOLLOWUP_MANDATORY_THRESHOLD:
            return self._from_followup()

        if gate_skip and (followup is None or followup < FOLLOWUP_RECOMMENDED_THRESHOLD):
            self._source = SOURCE_GATE
            return self._bands(text_scores)

        questions = self._questions()
        if followup is None:
            questions.update(self._followup_questions())
        decided = self.infrastructure.decide_whole(self.prompt, questions, self._whole_ids(questions))
        if decided is None:
            return self._without_laya()

        answers, whole_answers = decided
        if followup is None:
            followup = self._followup_score(answers)

        if followup >= FOLLOWUP_MANDATORY_THRESHOLD:
            self._record_laya(questions, answers, whole_answers)    # the per-tool scores stay in the trace only
            return self._from_followup()

        self._source = SOURCE_LAYA
        probabilities = self._laya_probabilities(questions, answers, whole_answers, text_scores)
        if followup >= FOLLOWUP_RECOMMENDED_THRESHOLD:
            return self._refine(SOURCE_FOLLOWUP, probabilities, list(self._candidates()), f"follow-up {followup:.4f} (mid)")
        uncertain = self._uncertain(probabilities)
        if uncertain:
            return self._refine(SOURCE_UNCLEAR, probabilities, uncertain, f"laya unclear ({', '.join(uncertain)})")
        return self._bands(probabilities)

    def _record_laya(self, questions: dict, answers: dict, whole_answers: dict) -> None:
        """the per-tool noul scores into the trace, including project, without changing the bands"""
        for suffix, scored in (("", answers), (WHOLE_SUFFIX, whole_answers)):
            for key, answer in scored.items():
                name = key.rsplit("__", 1)[0]
                noul = answer.get("noul", 0.0)
                if name == PROJECT_KEY:
                    self._project_score = max(self._project_score, noul)
                    if not suffix:
                        self.scores[key] = (noul, questions.get(key, {}).get("instructions", ""))
                    continue
                if name == FOLLOWUP_KEY:
                    if not suffix:
                        self.scores[key] = (noul, questions.get(key, {}).get("instructions", ""))
                    continue
                self._laya_scores[name] = max(self._laya_scores.get(name, 0.0), noul)
                self.scores[f"{key}{suffix}"] = (noul, questions.get(key, {}).get("instructions", ""))

    def _laya_probabilities(self, questions: dict, answers: dict, whole_answers: dict,
                            text_scores: Dict[str, float]) -> Dict[str, float]:
        """tool -> its best laya noul and text_score, project applied like a tool score when the files hold one.
        FOLLOWUP_KEY stays out of the result, the way PROJECT_KEY is popped"""
        probabilities = {}
        for suffix, scored in (("", answers), (WHOLE_SUFFIX, whole_answers)):
            for key, answer in scored.items():
                name = key.rsplit("__", 1)[0]
                probabilities[name] = max(probabilities.get(name, 0.0), answer.get("noul", 0.0))
                self.scores[f"{key}{suffix}"] = (answer.get("noul", 0.0), questions.get(key, {}).get("instructions", ""))

        self._project_score = probabilities.get(PROJECT_KEY, 0.0)
        self._laya_scores = {name: p for name, p in probabilities.items()
                             if name not in (PROJECT_KEY, FOLLOWUP_KEY)}
        project = probabilities.pop(PROJECT_KEY, 0.0)
        probabilities.pop(FOLLOWUP_KEY, None)
        if project >= RECOMMENDED_THRESHOLD and self._has_project():
            for name in self.tool_registry.project_tools(self.excluded_tools):
                probabilities[name] = max(probabilities.get(name, 0.0), project)

        for name, score in text_scores.items():
            probabilities[name] = max(probabilities.get(name, 0.0), score)

        logger.debug("tool probabilities:\n" + Utils.pretty_scores({
            name: {"value": p, "recommended_threshold": self.thresholds(name)[0], "mandatory_threshold": self.thresholds(name)[1]}
            for name, p in probabilities.items()}, 20))
        return probabilities

    def _uncertain(self, probabilities: Dict[str, float]) -> List[str]:
        """the tools laya is unsure of (unclear_tools)"""
        return self.unclear_tools(self._laya_scores, probabilities, self._text, self.thresholds)

    @staticmethod
    def unclear_tools(laya: Dict[str, float], probabilities: Dict[str, float], text: Dict[str, float], thresholds) -> List[str]:
        """the tools laya is unsure of: a laya score from recommended up to mandatory that no text score already reaches
        recommended. a tool that is never forced (mandatory 1.0) is not sent, the reply decides it anyway.
        thresholds: tool name -> (recommended, mandatory)"""
        unclear = []
        for name in laya:
            low, high = thresholds(name)
            if high < 1.0 and low <= probabilities.get(name, 0.0) < high and text.get(name, 0.0) < low:
                unclear.append(name)
        return unclear

    @staticmethod
    def verdict_floor(verdict: str, thresholds: Tuple[float, float], priority: bool) -> float:
        """a verdict as a score: mandatory at the tool's mandatory threshold (at recommended when it is never forced,
        mandatory 1.0), recommended at its recommended threshold, a PRIORITY_TOOLS one at mandatory either way (as when
        laya is sure of it), none 0"""
        low, high = thresholds
        if verdict == "none":
            return 0.0
        return high if priority or (verdict == "mandatory" and high < 1.0) else low

    @staticmethod
    def with_floors(probabilities: Dict[str, float], floors: Dict[str, float], decided: List[str], thresholds,
                    priority) -> Dict[str, float]:
        """laya's scores with the verdict floors: a decided tool (laya unsure of it) gets its floor, also 0, another one
        is only raised and at most to recommended (a priority tool to mandatory), so laya's strong tools stay.
        thresholds: tool name -> (recommended, mandatory), priority: the PRIORITY_TOOLS"""
        probabilities = dict(probabilities)
        for name, floor in floors.items():
            if name in decided:
                probabilities[name] = floor
            elif floor > 0.0:
                if name not in priority:
                    floor = min(floor, thresholds(name)[0])
                probabilities[name] = max(probabilities.get(name, 0.0), floor)
        return probabilities

    def _floors(self, verdicts: Dict[str, Tuple[str, str]]) -> Dict[str, float]:
        """the classifier's verdicts as scores (verdict_floor), each with its reason in the trace"""
        floors = {}
        for name, (verdict, reason) in verdicts.items():
            floors[name] = self.verdict_floor(verdict, self.thresholds(name), name in self.tool_registry.PRIORITY_TOOLS)
            self.scores[f"{name}{LLM_SUFFIX}"] = (floors[name], f"llm {verdict}: {reason}")
        return floors

    def _classified(self) -> Optional[Dict[str, float]]:
        """every candidate judged by the classifier alone, the text scores max'd in. None when it gave no verdicts"""
        verdicts = self._classify(list(self._candidates()))
        if verdicts is None:
            return None
        probabilities = {name: floor for name, floor in self._floors(verdicts).items() if floor > 0.0}
        for name, score in self._text.items():
            probabilities[name] = max(probabilities.get(name, 0.0), score)
        return probabilities

    def _alone(self, source: str, why: str) -> Optional[Tuple[List[str], List[str]]]:
        """the classifier decides alone (laya is down or the message is a follow-up). None without verdicts, the source
        is then left as it was"""
        probabilities = self._classified()
        if probabilities is None:
            return None
        self._source = source
        logger.info(f"tool detection {why}, the classifier decided: {self._verdict_line(self._verdicts)}")
        return self._bands(probabilities)

    def _refine(self, source: str, probabilities: Dict[str, float], names: List[str], why: str) -> Tuple[List[str], List[str]]:
        """laya answered: the classifier judges names, the tools laya is unsure of get their verdict, laya's strong
        tools stay. no verdicts: laya's bands stay, the unsure tools recommended as before"""
        self._source = source
        verdicts = self._classify(names)
        if verdicts is None:
            logger.info(f"tool detection {why}, no classifier verdicts, laya's bands kept")
            return self._bands(probabilities)
        logger.info(f"tool detection {why}, the classifier decided: {self._verdict_line(verdicts)}")
        floors = self._floors(verdicts)
        return self._bands(self.with_floors(probabilities, floors, self._uncertain(probabilities), self.thresholds,
                                            self.tool_registry.PRIORITY_TOOLS))

    def _from_followup(self) -> Tuple[Optional[List[str]], List[str]]:
        """the follow-up score is at least FOLLOWUP_MANDATORY_THRESHOLD: the classifier decides alone, laya's per-tool
        scores stay in the trace only. no verdicts: the text scores"""
        self._source = SOURCE_FOLLOWUP
        return self._alone(SOURCE_FOLLOWUP, f"follow-up {self._followup:.4f}") or self._bands(dict(self._text))

    def _without_laya(self) -> Tuple[Optional[List[str]], List[str]]:
        """laya is down: the classifier judges every candidate (a PRIORITY_TOOLS one it wants is mandatory, ToolRegistry.bands:
        it runs alone). no verdicts: the text scores alone (a link: fetch_url), without any (None, [])"""
        decided = self._alone(SOURCE_LLM, "without laya")
        if decided is not None:
            return decided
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

    def _classify_messages(self, tools: str, text: str) -> list:
        """the messages _classify sends: the same conversation history a chat reply sees (ChatTask.conversation_messages),
        then the classifier prompt with the project hint. without a db or conversation, only the prompt (find_tools)"""
        db, conversation_id = self.get_db(), self.get_conversation_id()
        history, note = [], ""
        hint = ""
        if db is not None and conversation_id is not None:
            from .chat_task import ChatTask     # chat_task imports the execution task, which imports this
            history, note = ChatTask.conversation_messages(db, conversation_id)
            hint = prompts.TOOL_CLASSIFY_HISTORY_HINT
        prompt = prompts.TOOL_CLASSIFY_PROMPT.format(history=hint, project=self._project_hint(), tools=tools, text=text)
        if note:
            prompt = f"{note}\n\n{prompt}"
        return list(history) + [{"role": "user", "content": prompt}]

    @staticmethod
    def _tool_entry(name: str, cls) -> str:
        """one tool for the classifier: its full description and its laya questions as the criteria"""
        entry = f"- {name}: {' '.join(cls.get_description().split())}"
        criteria = [" ".join(question.split()) for question in (cls.question or [])]
        return entry + (f"\n  criteria: {' / '.join(criteria)}" if criteria else "")

    def _classify(self, names: List[str]) -> Optional[Dict[str, Tuple[str, str]]]:
        """one llm call (TOOL_CLASSIFY_PROMPT, temperature 0, a json schema) judges each of the named candidates from its
        full description and laya questions: mandatory, recommended or none, with a one-line reason. it sees the same
        conversation history a chat reply sees when db and conversation_id were given, and the project hint.
        tool -> (verdict, reason), None without an llm or a usable json reply"""
        candidates = {name: cls for name, cls in self._candidates().items() if name in names and not cls.text_only}
        if self.infrastructure is None or not candidates:
            return None
        tools = "\n".join(self._tool_entry(name, cls) for name, cls in candidates.items())
        text = self.prompt.strip()
        if len(text) > CLASSIFY_TEXT_CHARS:
            text = text[:CLASSIFY_TEXT_CHARS] + " ..."
        verdict = {"type": "object", "properties": {"verdict": {"type": "string", "enum": list(VERDICTS)},
                                                    "reason": {"type": "string"}}, "required": ["verdict", "reason"]}
        schema = {"type": "object", "properties": {name: verdict for name in candidates}, "required": list(candidates)}
        try:
            reply = self.infrastructure.chat(messages=self._classify_messages(tools, text), temperature=0, seed=0,
                                             max_new_tokens=CLASSIFY_TOKENS_PER_TOOL * len(candidates) + 50,
                                             timeout=CLASSIFY_TIMEOUT, json_schema=schema)
        except Exception as e:     # the text scores still count (_without_laya, _from_followup), laya's bands stay
            logger.error(f"tool detection classifier failed {repr(e)}")
            return None
        data = Utils.json_loads(reply) if reply else None
        verdicts = {}
        for name in candidates:
            item = data.get(name) if isinstance(data, dict) else None
            if isinstance(item, dict) and item.get("verdict") in VERDICTS:
                verdicts[name] = (item["verdict"], " ".join(str(item.get("reason") or "").split()))
        if not verdicts:
            logger.warning(f"tool detection classifier: no usable json reply: {str(reply)[:200]}")
            return None
        self._verdicts = verdicts
        return verdicts

    def trace(self, conversation_id: int, who: str) -> None:
        """the detection into the decision trace: the text it judged, each question's score and what it chose"""
        lines = [f"{score:.4f}  {key}  {question}" for key, (score, question) in sorted(self.scores.items(), key=lambda item: -item[1][0])]
        Trace.write(conversation_id, f"tool detection, {who}", f"TEXT:\n{self.prompt}\nSCORES (per question, best first):\n" + "\n".join(lines),
                    mandatory=self.tool_names, recommended=self.recommended, thresholds=[RECOMMENDED_THRESHOLD, MANDATORY_THRESHOLD],
                    excluded=list(self.excluded_tools), project_files=self.project, source=self._source,
                    verdicts={name: f"{verdict}: {reason}" for name, (verdict, reason) in self.verdicts().items()})
