from .task_queue import Task
from . import prompts
from typing import Dict, Any
import re
import copy
import json
import random

from app.common import get_logger, ChatRequest, Utils, MessageQueue
from app.utils.contact_model import Profile, NO_CIRCUMSTANCE
logger = get_logger()

_PERSON_SCHEMA = {
    "type": "object",
    "properties": {key: {"type": "string"} for key in ("action", "emotion", "head", "upper_body", "body")},
    "required": ["action", "emotion", "head", "upper_body", "body"],     # #253 emotion: what the person feels, free text
}

class UpdateContextTask(Task):
    # the reply's shape, llama.cpp only lets the model write json like this (compact, no indentation)
    CONTEXT_SCHEMA = {
        "type": "object",
        "properties": {
            "location": {"type": "string"},
            "topic": {"type": "string"},
            "user": _PERSON_SCHEMA,
            "assistant": _PERSON_SCHEMA,
        },
        "required": ["location", "topic", "user", "assistant"],
    }
    MAX_NEW_TOKENS = 360    # twelve short fields and the circumstance
    # where a conversation starts: nothing known yet, the first update fills in what the messages show
    EMPTY_CONTEXT = {
        "location": "", "topic": "",
        "user": {"action": "", "emotion": "", "head": "", "upper_body": "", "body": ""},
        "assistant": {"action": "", "emotion": "", "head": "", "upper_body": "", "body": ""},
    }

    def __init__(self, request: ChatRequest, db, infrastructure):
        super().__init__()
        self.request = request
        self.db = db
        self.infrastructure = infrastructure
        self.updated_context = None

    def execute(self) -> None:
        """runs after the reply: updates the conversation's context from the last exchange and stores it with
        its topic as title, the next turn uses it. nobody waits for this"""
        try:
            conversation = self.db.get_conversation(self.request.conversation_id)
            context = Utils.get_nested_value(conversation, ["context"], "") or self.EMPTY_CONTEXT
            messages = self.db.get_messages_by_conversation(self.request.conversation_id, 2)
            contact = self.db.get_contact_by_id(self.request.contact_id) or {}
            profile = Profile.stored(contact.get("profile"))
            self.updated_context = self._update_context(context, messages, profile)
            if self.updated_context:
                old_title = Utils.get_nested_value(conversation, ["title"], "...")
                title = self.updated_context["topic"] or old_title
                if self.db.update_conversation(self.request.conversation_id, title, json.dumps(self.updated_context)) and title != old_title:
                    MessageQueue().send_data({"conversation_title": {"conversation_id": self.request.conversation_id, "title": title}},
                                             user_id=conversation["user_id"], session=None)     # #244 the apps' lists show it at once
        except Exception as e:
            logger.error(f"failed to update context {repr(e)}")

    def get_result(self) -> Dict[str, Any]:
        return self.updated_context
    
    def _remove_code(self, text):
        # Remove triple backtick code blocks
        text = re.sub(r"```.*?```", "", text, flags=re.DOTALL)
        # Remove inline backtick code
        text = re.sub(r"`.*?`", "", text)
        return text.strip()
    
    @classmethod
    def schema(cls, options: dict) -> dict:
        """#253 the reply's shape, with the circumstance to pick (its keys or "none") only for a contact that has some"""
        if not options:
            return cls.CONTEXT_SCHEMA
        schema = copy.deepcopy(cls.CONTEXT_SCHEMA)
        schema["properties"]["circumstance"] = {"type": "string", "enum": [*options, NO_CIRCUMSTANCE]}
        schema["required"].append("circumstance")
        return schema

    @staticmethod
    def circumstances_part(options: dict, current) -> str:
        """#253 the rule for picking the circumstance, "" for a contact without circumstances (the prompt as before)"""
        if not options:
            return ""
        return prompts.UPDATE_CONTEXT_CIRCUMSTANCE_PART.format(
            options="\n".join(f"  - {key}: {description}" for key, description in options.items()),
            none=NO_CIRCUMSTANCE, current=current or NO_CIRCUMSTANCE)

    def _update_context(self, context: str, messages: list, profile: Profile):
        options = profile.circumstance_options()
        current = context.get("circumstance") if isinstance(context, dict) else None
        try:
            messages_block = "\n".join([
                f'- "{self._remove_code(m["content"])}" (role: {m["role"]})'
                for m in messages
            ])

            messages = []

            # stable rules first, the changing parts last, so llama.cpp can reuse the cached prefix
            query = prompts.UPDATE_CONTEXT_PROMPT.format(circumstances=self.circumstances_part(options, current),
                                                         context=json.dumps(context, ensure_ascii=False), messages=messages_block)
            messages.append({"role": "user", "content": query})
        except Exception as e:
            logger.error(f"failed to build query {repr(e)}")            
                
        response_content = self.infrastructure.chat(
            messages=messages,
            temperature=0.4,
            seed=random.randint(0, 100000),
            max_new_tokens=self.MAX_NEW_TOKENS,
            json_schema=self.schema(options)
        )
        if not response_content:
            logger.warning("failed to update context")
            return None

        reply = Utils.json_loads(response_content)
        if not reply:
            logger.error(f"failed to generate new context from:\n{response_content}")
            return None

        # making sure we can guarantee a certain json structure
        new_context = {
            "location": Utils.get_nested_value(reply, ["location"], "unknown"),
            "topic": Utils.get_nested_value(reply, ["topic"], "unknown"),

            "user": {
                "action": Utils.get_nested_value(reply, ["user", "action"], ""),
                "emotion": Utils.get_nested_value(reply, ["user", "emotion"], ""),
                "head": Utils.get_nested_value(reply, ["user", "head"], ""),
                "upper_body": Utils.get_nested_value(reply, ["user", "upper_body"], "casual t-shirt"),
                "body": Utils.get_nested_value(reply, ["user", "body"], "jeans and comfortable shoes"),
            },

            "assistant": {
                "action": Utils.get_nested_value(reply, ["assistant", "action"], ""),
                "emotion": Utils.get_nested_value(reply, ["assistant", "emotion"], ""),
                "head": Utils.get_nested_value(reply, ["assistant", "head"], ""),
                "upper_body": Utils.get_nested_value(reply, ["assistant", "upper_body"], "casual t-shirt"),
                "body": Utils.get_nested_value(reply, ["assistant", "body"], "jeans and comfortable shoes"),
            }
        }

        if options:     # #253 sticky: a new one only when the reply picks another of the contact's
            circumstance = profile.next_circumstance(reply.get("circumstance"), current)
            if circumstance:
                new_context["circumstance"] = circumstance
            if circumstance != current:
                logger.info(f"conversation {self.request.conversation_id}: circumstance {current or NO_CIRCUMSTANCE} -> {circumstance or NO_CIRCUMSTANCE}")

        #logger.debug(f"new context:\n{Utils.pretty_print(new_context)}")

        return new_context

    