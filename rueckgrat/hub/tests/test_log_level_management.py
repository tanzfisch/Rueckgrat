"""#281 the log level of the hub and its nodes is set by hub management (docker exec), stored as a hub setting the running
hub reads every few seconds, not by a chat user"""
import logging
from types import SimpleNamespace

import sys

import pytest

import app.hub_management as management
from app.utils import infrastructure
from app.utils.hub_settings import HubSettings
from app.utils.infrastructure import Infrastructure, LOG_LEVEL


@pytest.fixture
def settings(tmp_path):
    return HubSettings(tmp_path / "hub_settings.json")


def test_hub_management_stores_the_log_level(settings, capsys):
    management.log_level_command(SimpleNamespace(level=None), settings)
    assert "not set" in capsys.readouterr().out
    management.log_level_command(SimpleNamespace(level="debug"), settings)
    assert settings.stored(LOG_LEVEL) == "DEBUG"
    management.log_level_command(SimpleNamespace(level=None), settings)
    assert "DEBUG" in capsys.readouterr().out


def test_the_command_line_takes_a_level_name_only(monkeypatch):
    monkeypatch.setattr(management, "log_level_command", lambda args: print(f"level {args.level}"))
    monkeypatch.setattr(sys, "argv", ["hub_management", "log-level", "info"])
    management.main()
    monkeypatch.setattr(sys, "argv", ["hub_management", "log-level", "loud"])
    with pytest.raises(SystemExit):
        management.main()


@pytest.fixture
def hub(settings, monkeypatch):
    applied = []
    monkeypatch.setattr(infrastructure, "set_log_level", lambda level: applied.append(level) if level in ("DEBUG", "INFO") else logging._checkLevel(level))
    hub = Infrastructure.__new__(Infrastructure)
    hub._settings = settings
    hub._simulated_offline = False
    hub._log_level, hub._log_level_nodes = "", set()
    return hub, applied


def test_the_running_hub_applies_a_changed_log_level_once(hub, settings):
    hub, applied = hub
    hub.refresh_settings()
    settings.set(LOG_LEVEL, "debug")
    hub.refresh_settings()
    hub.refresh_settings()
    assert applied == ["DEBUG"] and hub._log_level == "DEBUG"


def test_a_connected_node_gets_the_level_once_and_again_after_a_reconnect(hub, monkeypatch):
    hub, _ = hub
    calls = []
    monkeypatch.setattr(infrastructure.requests, "put", lambda url, timeout: calls.append(url) or SimpleNamespace(status_code=200))
    node = SimpleNamespace(addr="node1", port=8000)
    hub.send_log_level(node)                       # none set yet
    hub._log_level = "DEBUG"
    hub.send_log_level(node)
    hub.send_log_level(node)
    assert calls == ["http://node1:8000/log-level/DEBUG"]
    hub._log_level_nodes.discard((node.addr, node.port))    # the node went away
    hub.send_log_level(node)
    assert len(calls) == 2


def test_a_node_that_did_not_answer_gets_the_level_again(hub, monkeypatch):
    hub, _ = hub
    calls = []
    monkeypatch.setattr(infrastructure.requests, "put", lambda url, timeout: calls.append(url) or SimpleNamespace(status_code=503))
    node = SimpleNamespace(addr="node1", port=8000)
    hub._log_level = "INFO"
    hub.send_log_level(node)
    hub.send_log_level(node)
    assert len(calls) == 2 and not hub._log_level_nodes

