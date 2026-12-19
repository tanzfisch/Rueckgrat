"""the answer finding (FindAnswerTask, also used by FindOfferTask of the price finder) tells the llm "today" in the user's
timezone (clock.user_timezone), not in the container's UTC: at 12:30 UTC it is already the next day in New Zealand"""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import app.tasks  # noqa: F401 (import order: app.tools imported first hits a circular import)
from app.tasks.find_answer_task import FindAnswerTask
from app.tools.websearch_tool import WebsearchTool
from app.utils import clock

# 19 December 2026 12:30 UTC is 20 December 2026 01:30 in Pacific/Auckland (NZDT)
MOMENT = datetime(2026, 12, 19, 12, 30, tzinfo=timezone.utc)


class _Infrastructure:
    """keeps the prompt of the llm call and answers with a valid json reply"""
    def __init__(self):
        self.prompt = None

    def chat(self, messages, **kwargs):
        self.prompt = messages[0]["content"]
        return '{"answer": "x", "quality": 7, "offers": []}'


def _prompt(task_class, tz, monkeypatch):
    monkeypatch.setattr(clock, "now", lambda: MOMENT)
    infrastructure = _Infrastructure()
    task_class(question="q", information="text", infrastructure=infrastructure, timezone=tz).execute()
    return infrastructure.prompt


def test_today_is_the_users_day(monkeypatch):
    assert "Today is Sunday, 20 December 2026." in _prompt(FindAnswerTask, ZoneInfo("Pacific/Auckland"), monkeypatch)
    assert "Today is Saturday, 19 December 2026." in _prompt(FindAnswerTask, ZoneInfo("UTC"), monkeypatch)


def test_without_a_timezone_today_is_in_the_default_timezone(monkeypatch):
    monkeypatch.setattr(clock, "DEFAULT_TIMEZONE", "Pacific/Auckland")
    assert "Today is Sunday, 20 December 2026." in _prompt(FindAnswerTask, None, monkeypatch)
    monkeypatch.setattr(clock, "DEFAULT_TIMEZONE", "not/a-zone")
    assert "Today is Saturday, 19 December 2026." in _prompt(FindAnswerTask, None, monkeypatch)


class _DB:
    def __init__(self, device):
        self._device = device

    def get_user_timezone(self, user_id):
        return None

    def get_device_timezone(self, user_id):
        return self._device


def test_the_websearch_gives_its_users_timezone(monkeypatch):
    monkeypatch.setattr(clock, "DEFAULT_TIMEZONE", "UTC")
    tool = WebsearchTool.__new__(WebsearchTool)
    tool.db = _DB("Pacific/Auckland")
    tool._user_id = 4
    assert tool._timezone() == ZoneInfo("Pacific/Auckland")
    tool.db = _DB(None)
    assert tool._timezone() == ZoneInfo("UTC")
    tool._user_id = None
    assert tool._timezone() is None
