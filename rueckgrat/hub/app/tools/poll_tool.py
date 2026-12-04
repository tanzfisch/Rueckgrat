from typing import Dict, Any, Optional
from .tool import Tool
from . import prompts

from app.common import get_logger, MessageQueue
logger = get_logger()

MAX_OPTIONS = 8
MAX_QUESTION_LENGTH = 200
MAX_OPTION_LENGTH = 80

class PollTool(Tool):
    description = prompts.POLL_DESCRIPTION
    # #256 tune tries (dataset of 460 rows, the classifier's table): 0. baseline (0.61, 0.95), criteria from the laya questions: fp 0+3 weak 4 miss 18 ok 6/28
    # 1. question_llm: quizzes, tests, questions to help decide, multiple choice, polls: fp 0+3 weak 9 miss 9 ok 10/28 (kept)
    # 2. 1 with thresholds (0.5, 0.6), the recommended pair (laya alone 3/28 -> 20/28): fp 0+3 weak 7 miss 10 ok 11/28 (kept)
    # 3. 2 plus own classify_judge "answer by tapping, even when you could write the questions": fp 0+12 weak 11 miss 1 ok 16/28 (too many fp, reverted)
    # 4. 3 with recommended "help choosing between named things": fp 0+18 (+1 overruled) weak 15 miss 0 ok 13/28 (reverted)
    # 5. 2 plus "every quiz is asked with this tool, one question at a time": fp 0+4 weak 4 miss 7 ok 17/28 (kept)
    thresholds = (0.5, 0.6)    # (recommended, mandatory), #254: from recommended offered, from mandatory called
    detection = "both"    # "laya", "both" or "llm" (Tool.detection), #256: first pass, tuned by hand
    question_llm = [     # #256 the classifier took it for votes only and said no to every quiz
        "The user wants to answer questions or pick from options by tapping: a quiz, a test of their knowledge, a personality test, "
        "questions you ask to help them decide or to find what suits them, multiple choice options, or a poll or vote. "
        "Every quiz is asked with this tool, one question at a time with options to tap, also when the user asks for questions with the answers. "
        "No for a plain question you answer with facts or advice, without asking the user anything back."
    ]
    question = [
        "Does the user ask you to create a quiz or a questionnaire for them?",
        "Does the user ask you to make a poll or a vote?",
    ]

    def __init__(self, db, infrastructure, user_id: int, contact_id: int, conversation_id: int, tool_call: Dict[str, Any]):
        super().__init__(db, infrastructure, user_id, contact_id, conversation_id, tool_call)

    @classmethod
    def name(cls) -> str:
        return "poll"

    def _make_poll(self, tool_call: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """the poll of a tool call: {"question", "options", "mode": "single"|"multi"}, None if the call is invalid.
        options are trimmed, duplicates dropped, a poll needs 2 to MAX_OPTIONS of them"""
        question = " ".join(str(tool_call.get("question") or "").split())
        options = tool_call.get("options")
        if not question or len(question) > MAX_QUESTION_LENGTH or not isinstance(options, list):
            return None
        cleaned = []
        for option in options:
            option = " ".join(str(option).split()) if isinstance(option, (str, int, float)) else ""
            if option and len(option) <= MAX_OPTION_LENGTH and option.lower() not in (o.lower() for o in cleaned):
                cleaned.append(option)
        if not 2 <= len(cleaned) <= MAX_OPTIONS:
            return None
        mode = "multi" if str(tool_call.get("mode") or "").lower() == "multi" else "single"
        return {"question": question, "options": cleaned, "mode": mode}

    def execute(self) -> None:
        poll = self._make_poll(self.tool_call)
        if poll is None:
            logger.error(f"invalid poll: {self.tool_call}")
            return
        
        MessageQueue().send_status_message("making a poll")
        self.show_data("poll", poll)
        self.add_result({"tool": self.name(), "text": self._text(poll), "form": poll})

    def planned_text(self) -> str:
        poll = self._make_poll(self.tool_call)
        return self._text(poll) if poll else prompts.POLL_INVALID_PART

    @staticmethod
    def _text(poll: Dict[str, Any]) -> str:
        return prompts.POLL_SHOWN_PART.format(
            question=poll['question'],
            choices=prompts.POLL_ONE_CHOICE_PART if poll['mode'] == 'single' else prompts.POLL_SEVERAL_CHOICES_PART,
            options=' | '.join(poll['options']))

    @classmethod
    def prompt(cls) -> str:
        return prompts.POLL_PROMPT
