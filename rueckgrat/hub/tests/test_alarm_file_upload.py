"""#310 warning clips and scripts uploaded from the Alarms dialog are stored in the hub's alarm folders"""
import pytest

from app.utils.alarm_script_runner import AlarmScriptRunner
from app.utils.warning_clip_player import WarningClipPlayer


def test_scripts_are_stored_and_listed_and_only_py_or_sh_are_accepted(tmp_path):
    runner = AlarmScriptRunner(tmp_path / "scripts")
    assert runner.store("lights.sh", b"echo on") == {"name": "lights.sh"}
    assert runner.list_scripts() == ["lights.sh"]
    assert (tmp_path / "scripts" / "lights.sh").read_bytes() == b"echo on"
    for bad in ("evil.txt", "../x.py", ".hidden.py", ""):
        with pytest.raises(ValueError):
            runner.store(bad, b"x")
    with pytest.raises(ValueError):
        runner.store("empty.py", b"")


def test_an_existing_name_is_not_overwritten_unless_asked_and_keep_both_adds_a_number(tmp_path):
    runner = AlarmScriptRunner(tmp_path / "scripts")
    runner.store("a.py", b"one")
    assert runner.store("a.py", b"two") == {"exists": True, "name": "a.py"}
    assert (tmp_path / "scripts" / "a.py").read_bytes() == b"one"
    assert runner.store("a.py", b"two", keep_both=True) == {"name": "a-2.py"}
    assert runner.store("a.py", b"three", keep_both=True) == {"name": "a-3.py"}
    assert runner.store("a.py", b"four", overwrite=True) == {"name": "a.py"}
    assert (tmp_path / "scripts" / "a.py").read_bytes() == b"four"
    assert runner.list_scripts() == ["a-2.py", "a-3.py", "a.py"]


def test_warning_clips_accept_audio_only(tmp_path):
    player = WarningClipPlayer(lambda cid: (None, 0), lambda *a, **k: None, clips_dir=tmp_path / "clips")
    assert player.store("bark.wav", b"RIFF") == {"name": "bark.wav"}
    assert player.list_clips() == ["bark.wav"]
    with pytest.raises(ValueError):
        player.store("bark.py", b"x")
    assert player.store("bark.wav", b"RIF2") == {"exists": True, "name": "bark.wav"}
