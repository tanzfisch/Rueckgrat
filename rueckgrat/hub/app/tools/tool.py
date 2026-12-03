from app.tasks.task_queue import Task
from . import prompts
from typing import Dict, Any, Optional

from app.common import get_logger, MessageQueue
logger = get_logger()

class Tool(Task):
    description = ""    # one line for the tool index, every tool sets its own
    question = []       # laya questions, does the request involve this tool's purpose: a str (noul),
    # {"noul": text, "criteria": {"true": ..., "false": ...}} or {"choice": text, "criteria": {"A": yes, "B": no}} (ToolDetectionTask.question_items)
    question_llm = []   # plain-text criteria for the llm classifier ("both" and "llm" tools), laya never asks them. empty: the
    # classifier gets the texts of question instead
    classify_judge = ""     # the classifier's question and its mandatory / recommended / none lines for this tool. empty:
    # TOOL_CLASSIFY_JUDGE (does doing what the text asks need this tool)
    question_and = []   # groups (lists of the same forms): the tool also passes when every group has a strong score
    question_not = []   # of the same forms, must not hold: the best one caps the score at 1 minus that
    thresholds = None   # (recommended, mandatory): a score below recommended is no, from it offered, from mandatory called. None: ToolDetectionTask's RECOMMENDED_THRESHOLD and MANDATORY_THRESHOLD
    whole_message = False   # its questions are also judged on the whole message, not only part by part (a plan of several steps)
    text_only = False   # no laya questions: text_score alone detects it (fetch_url: a link in the message)
    detection = "laya"  # who judges it (ToolDetectionTask): "laya" its questions alone, "both" laya and the llm classifier
    # (the classifier leads, laya only confirms its mandatory: ToolDetectionTask.both_score), "llm" the classifier alone (no laya questions)
    sequential = False  # the calls of sequential tools in one round run one after another in their order (they share the sandbox files)
    offered_with = ()   # names of tools this one is also offered with as an optional companion (ToolRegistry.companions).
    # a companion with no questions of its own is not a detection candidate (reset_sandbox)
    requires = ()       # the capabilities it needs (Infrastructure.available: "image", "embedding", "internet" ...), without one it is not offered
    requires_any = ()   # of these capabilities at least one (an online and an offline way, e.g. "internet" or "library"), () no such need
    overrides = ()      # names of tools this one makes needless when both are detected (ToolRegistry.overridden), e.g. price_finder: websearch
    caps = ()           # names this tool's text_score, once it reaches recommended, demotes to recommended (ToolDetectionTask._cap)
    HELD_DATA = "held_data"     # result key: {kind: value} show_data held without a stored message (ToolRegistry.show_held)

    def __init__(self, db, infrastructure, user_id: int, contact_id: int, conversation_id: int, tool_call: Dict[str, Any]):
        super().__init__(user_id=user_id, conversation_id=conversation_id)
        self.db = db
        self.infrastructure = infrastructure
        self.contact_id=contact_id
        self.tool_call=tool_call
        self._response: Dict[str, Any] = {}
        self.message_id: Optional[int] = None

    @classmethod
    def text_score(cls, prompt: str) -> float:
        """a score of the message from code (a pattern, its shape), on the scale of the laya scores: ToolDetectionTask takes
        the higher one. 0.0: none"""
        return 0.0

    @classmethod
    def has_questions(cls) -> bool:
        """this tool is a detection candidate by its laya questions (question, question_and or question_not)"""
        return bool(cls.question or cls.question_and or cls.question_not)

    @classmethod
    def question_id(cls, kind: str, i: int, group: int = 0) -> str:
        """the id of one question in the decide batch: kind "" is question (name__i), "and" is name__and{group}_{i},
        "not" is name__not{i}"""
        name = cls.name()
        if kind == "and":
            return f"{name}__and{group}_{i}"
        if kind == "not":
            return f"{name}__not{i}"
        return f"{name}__{i}"

    @classmethod
    def question_kind(cls, key: str):
        """("", i) for question, ("and", group, i) for question_and, ("not", i) for question_not, None if not this tool's"""
        prefix = cls.name() + "__"
        if not str(key).startswith(prefix):
            return None
        rest = str(key)[len(prefix):]
        if rest.startswith("and"):
            g, _, i = rest[3:].partition("_")
            if g.isdigit() and i.isdigit():
                return ("and", int(g), int(i))
            return None
        if rest.startswith("not") and rest[3:].isdigit():
            return ("not", int(rest[3:]))
        if rest.isdigit():
            return ("", int(rest))
        return None

    @classmethod
    def score_parts(cls, scores: Dict[str, float]) -> dict:
        """q, and, not, score from the per-question scores: best of question, the weakest question_and group, best of
        question_not, and the combined score min(max(q, and), 1 - not). a missing list is omitted (not in the dict)"""
        q, groups, nots = [], {}, []
        for key, value in scores.items():
            kind = cls.question_kind(key)
            if not kind:
                continue
            if kind[0] == "and":
                groups.setdefault(kind[1], []).append(value)
            elif kind[0] == "not":
                nots.append(value)
            else:
                q.append(value)
        parts = {}
        if q:
            parts["q"] = max(q)
        if groups:
            parts["and"] = min(max(values) for values in groups.values())
        if nots:
            parts["not"] = max(nots)
        if "q" in parts and "and" in parts:
            score = max(parts["q"], parts["and"])
        elif "q" in parts:
            score = parts["q"]
        elif "and" in parts:
            score = parts["and"]
        else:
            score = 0.0
        if "not" in parts:
            score = min(score, 1.0 - parts["not"])
        parts["score"] = score
        return parts

    @classmethod
    def combine_scores(cls, scores: Dict[str, float]) -> float:
        """the tool's laya score from its per-question scores (score_parts)"""
        return cls.score_parts(scores)["score"]

    @classmethod
    def takes_over(cls, prompt: str) -> bool:
        """a PRIORITY_TOOLS one (ToolRegistry): it may take over from the detected ones after it there for this message
        (ToolRegistry.yielding). True: always"""
        return True

    def get_result(self) -> Dict[str, Any]:
        return dict(self._response)

    def add_result(self, result: Dict[str, Any]) -> None:
        self._response.setdefault(self.name(), {}).update(result)

    def add_source(self, url: str, title: str = ""):
        data = self._response.setdefault(self.name(), {})
        sources = data.setdefault("sources", [])
        if url and all(source["url"] != url for source in sources):
            sources.append({"url": url, "title": title})

    def has_message(self) -> bool:
        """the call is for a stored assistant message (not an agent job's worker or a companion that holds its result)"""
        return self.message_id is not None and self.message_id >= 0

    def show_data(self, kind: str, value) -> None:
        """stores value as the data of kind of this call's message and sends it to the chat, e.g. show_data("poll", {...}).
        the client shows it under the bubble by its kind. without a stored message (a task's, companion's or worker's call)
        the result holds it (HELD_DATA): whoever posts a message with the result shows it there (ToolRegistry.show_held)"""
        if not self.has_message():
            self._response.setdefault(self.name(), {}).setdefault(self.HELD_DATA, {})[kind] = value
            return
        self.send_data(self.db, self.get_user_id(), self.get_conversation_id(), self.message_id, kind, value)

    @staticmethod
    def send_data(db, user_id: int, conversation_id: int, message_id: int, kind: str, value, push: bool = True) -> None:
        """stores value as the data of kind of message_id (a reload shows it) and, push: sends it to the user's chat"""
        db.set_message_data(message_id, kind, value)
        if push:
            MessageQueue().send_data({"data": {"conversation_id": conversation_id, "message_id": message_id, "kind": kind, "value": value}},
                                     user_id=user_id)

    def background(self) -> bool:
        """the call runs for an agent job, a task or a companion pass: no one waits for it (ToolExecutionTask background)"""
        return self.tool_call.get("background") is True

    def runs_detached(self) -> bool:
        """a call of a DETACHED_TOOLS tool runs in the background. False keeps this call in its round"""
        return True

    def planned_result(self) -> Dict[str, Any]:
        """the result the reply gets while this call runs detached (ToolRegistry.DETACHED_TOOLS), made from the call alone"""
        return {self.name(): {"tool": self.name(), "text": self.planned_text()}}

    def planned_text(self) -> str:
        return prompts.TOOL_PLANNED_PART.format(name=self.name())

    @classmethod
    def attach_held(cls, db, user_id: int, conversation_id: int, message_id: int, held: Dict[str, Any], push: bool) -> None:
        """attaches one file this tool held without a message (an item of its result's "attachments": {"tool", "name", ...})
        to message_id. only tools that hold files have it"""
        raise NotImplementedError(f"{cls.__name__} holds no attachments")

    @classmethod
    def looks_around(cls, call: Dict[str, Any], conversation_id: int) -> bool:
        """whether call only reads where the conversation's work is (e.g. lists its folder): a recommended call like that
        needs no value from the message (ToolRegistry.grounded). most tools: False"""
        return False

    @classmethod
    def merge(cls, known: Dict[str, Any], result: Dict[str, Any]) -> Dict[str, Any]:
        """combines two results of this tool from one message: the texts on separate lines, lists added up,
        every other key of the later result replaces the earlier one"""
        combined = {**known, **result}
        if known.get("text") and result.get("text"):
            combined["text"] = f"{known['text']}\n{result['text']}"
        for key, value in known.items():
            if isinstance(value, list) and isinstance(result.get(key), list):
                combined[key] = value + result[key]
        return combined

    @classmethod
    def name(cls) -> str:
        raise NotImplementedError

    @classmethod
    def prompt(cls) -> str:
        raise NotImplementedError

    @classmethod
    def prompt_for(cls, user_id: int, contact_id: int, conversation_id: int, loop: bool = False) -> str:
        """the prompt for one conversation's tool setup (ToolRegistry.get_tools_prompt with a scope), e.g. with what
        the contact's files hold. loop: for an agent job's worker, which sees each result before its next call (Worker),
        not for a setup that writes all its calls at once. most tools have one prompt for all: prompt()"""
        return cls.prompt()

    @classmethod
    def get_description(cls) -> str:
        """the one line for the tool index. fallback: first prompt line that is not a "HEADER:" line"""
        if cls.description:
            return cls.description
        for line in cls.prompt().splitlines():
            line = line.strip()
            if line and not line.endswith(":"):
                return line
        return cls.name()
    
    def has_response(self) -> bool:
        return False    