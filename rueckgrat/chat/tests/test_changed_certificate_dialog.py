"""#326 the shared startup checks (chat and surveillance) ask on a changed hub certificate to forget the old one, like the surveillance app, and then asks to
trust the new one. no window: the dialogs are answered by the test"""
import asyncio

import pytest

from rueckgrat_client.utils.hub_startup_checks import HubStartupChecks
from rueckgrat_client.ui.message_box import MessageBox
from rueckgrat_client.utils.hub import Hub
from rueckgrat_client.utils.hub_trust import HubTrust


class FakeTrust:
    def key(self):
        return "rueckgrat.hub:443"

    def fingerprint(self):
        return "NEW"

    def pinned_fingerprint(self):
        return "OLD"

    def error(self):
        return ""


class FakePage:
    pass


def run_check(monkeypatch, answers):
    """the hub shows a changed certificate, then (once forgotten) an unknown one. answers: the dialog answers"""
    state = {"state": HubTrust.CHANGED, "forgotten": 0, "trusted": 0, "declined": 0}
    dialogs = []
    answers = list(answers)

    async def open_box(page, message="", title=None, kind="question", ok_text="Ok"):
        dialogs.append((title, ok_text, message))
        return answers.pop(0)

    def forget():
        state["forgotten"] += 1
        state["state"] = HubTrust.UNKNOWN
        return True

    monkeypatch.setattr(MessageBox, "open", open_box)
    monkeypatch.setattr(MessageBox, "error", classmethod(lambda cls, page, message, title="Error": dialogs.append((title, "error", message))))
    monkeypatch.setattr(Hub, "check_trust", classmethod(lambda cls: state["state"]))
    monkeypatch.setattr(Hub, "hub_trust", classmethod(lambda cls: FakeTrust()))
    monkeypatch.setattr(Hub, "forget_certificate", classmethod(lambda cls: forget()))
    monkeypatch.setattr(Hub, "trust_certificate", classmethod(lambda cls: state.__setitem__("trusted", state["trusted"] + 1) or True))
    monkeypatch.setattr(Hub, "decline_certificate", classmethod(lambda cls: state.__setitem__("declined", state["declined"] + 1)))

    checks = HubStartupChecks(FakePage(), None, lambda: "0.0.0")
    asyncio.run(checks.check_trust())
    return state, dialogs


def test_changed_certificate_can_be_forgotten_and_the_new_one_trusted(monkeypatch):
    state, dialogs = run_check(monkeypatch, [True, True])
    assert [d[0] for d in dialogs] == ["Hub certificate changed", "New hub certificate"]
    assert dialogs[0][1] == "Forget the old one"
    assert "trusted: SHA-256 OLD" in dialogs[0][2] and "shown now: SHA-256 NEW" in dialogs[0][2]
    assert state["forgotten"] == 1 and state["trusted"] == 1


def test_changed_certificate_forgotten_but_the_new_one_declined(monkeypatch):
    state, dialogs = run_check(monkeypatch, [True, False])
    assert [d[0] for d in dialogs] == ["Hub certificate changed", "New hub certificate"]
    assert state["forgotten"] == 1 and state["trusted"] == 0 and state["declined"] == 1


def test_changed_certificate_not_forgotten_stays_refused(monkeypatch):
    state, dialogs = run_check(monkeypatch, [False])
    assert [d[0] for d in dialogs] == ["Hub certificate changed"]
    assert state["forgotten"] == 0 and state["trusted"] == 0 and state["state"] == HubTrust.CHANGED
