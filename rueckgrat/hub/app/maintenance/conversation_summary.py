import random
import re
from datetime import datetime, timezone
from typing import Dict, Any
from app.tasks.task_queue import Task
from app.utils.embeddings import embed_text
from app.utils.clock import to_db
from .sweeper import MaintenanceTask
from .retention import RetentionMaintenanceTask
from . import prompts

from app.common import get_logger
logger = get_logger()

MAX_MESSAGES = 60           # the latest messages a summary is made from, older ones live on in the previous summary
MAX_MESSAGE_CHARS = 500
MAX_WORDS = 120             # bge-small reads 512 tokens, a longer summary would be cut for the vector

class ConversationSummaryMaintenanceTask(MaintenanceTask):
    """a summary and its vector per conversation, for finding old conversations by meaning (search_memory).
    pending: no summary yet (the backfill), messages newer than the summary, or no vector (the embedding node was away)"""
    name = "summaries"

    def __init__(self, db, infrastructure):
        self.db = db
        self.infrastructure = infrastructure

    def pending(self, user_id, limit):
        return self.db.conversations_to_summarize(user_id, limit)

    def get_task(self, item):
        return ConversationSummaryTask(item, self.db, self.infrastructure)

    def status(self):
        return self.db.summary_status()

def maintenance_tasks(db, infrastructure, storage_manager=None) -> list[MaintenanceTask]:
    """the hub's maintenance tasks in run order, for the nightly sweeper and Hub Management. a new task goes here"""
    if storage_manager is None:
        from app.utils.storage_retention import StorageManager
        storage_manager = StorageManager(db)
    return [
        ConversationSummaryMaintenanceTask(db, infrastructure),
        RetentionMaintenanceTask(storage_manager),
    ]

class ConversationSummaryTask(Task):
    """(re)makes the summary of one conversation if it is stale, then embeds it. result() is a short outcome"""

    def __init__(self, item: dict, db, infrastructure):
        super().__init__()
        self.item = item
        self.db = db
        self.infrastructure = infrastructure
        self.outcome = "not run"

    def execute(self) -> None:
        try:
            self.outcome = self._run()
        except Exception as e:
            self.outcome = f"failed {repr(e)}"
            raise

    def get_result(self) -> Dict[str, Any]:
        return {
            "summary": f"conversation {self.item['id']}: {self.outcome}"
        }

    def _run(self) -> str:
        conversation_id, summary = self.item["id"], self.item["summary"]
        if self.item["stale"]:
            started = to_db(datetime.now(timezone.utc))   # before reading: a message arriving meanwhile makes it stale again
            summary = self._summarize(summary)
            if not summary:
                return "no summary from the model, next night again"
            self.db.set_conversation_summary(conversation_id, summary, started)
        vector = embed_text(self.infrastructure, summary)
        if vector is None or not self.db.set_conversation_embedding(conversation_id, vector):
            return "summary stored, no vector (embedding node?)"
        return "summarized and embedded" if self.item["stale"] else "embedded"

    def _summarize(self, previous: str | None) -> str | None:
        messages = self.db.get_messages_by_conversation(self.item["id"], MAX_MESSAGES) or []
        lines = []
        for m in messages:
            if m["role"] not in ("user", "assistant"):
                continue
            text = " ".join(re.sub(r"```.*?```", "[code]", m["content"], flags=re.DOTALL).split())
            lines.append(f"- {m['role']}: {text[:MAX_MESSAGE_CHARS]}")
        if not lines:
            return None

        earlier = prompts.SUMMARY_EARLIER_PART.format(previous=previous) if previous else ""
        query = prompts.SUMMARY_PROMPT.format(earlier=earlier, messages=chr(10).join(lines), max_words=MAX_WORDS)
        content = self.infrastructure.chat(
            messages=[
                {"role": "system", "content": prompts.SUMMARY_SYSTEM_PROMPT},
                {"role": "user", "content": query},
            ],
            temperature=0.2,
            seed=random.randint(0, 100000),
            max_new_tokens=300,
        )
        return content.strip()[:2000] if content and content.strip() else None
