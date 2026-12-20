"""#310 alarm situations, persistence, two-stage escalation, known-person delay, per-camera cooldown,
unified We're-safe/false-alarm/global-snooze, .py/.sh script runner, warning clip player, and deterrence dispatch"""
import io
import json
import struct
import time
import wave
from pathlib import Path

from test_camera_access import client, hub, GUARD, WATCHER      # noqa: F401
from test_camera_face_groups import broker, pull                # noqa: F401
from test_camera_detection_settings import event_of
from app.utils import camera_broker
from app.utils.alarm_script_runner import AlarmScriptRunner
from app.utils.warning_clip_player import WarningClipPlayer


class Sent:
    messages = []

    def send_data(self, data, user_id=None, session=None):
        Sent.messages.append((user_id, data))


def capture_messages(monkeypatch):
    Sent.messages = []
    monkeypatch.setattr(camera_broker, "MessageQueue", Sent)
    return Sent.messages


def _make_wav(path: Path, rate: int = 16000, samples: int = 1600) -> None:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(struct.pack(f"<{samples}h", *([1000] * samples)))
    path.write_bytes(buf.getvalue())


def test_default_situations_seeded_and_crud_endpoints(client):
    client.db.create_user("viewer", "x", surveillance_allowed=True)
    res = client.get("/cameras/alarms/situations")
    assert res.status_code == 200
    data = res.json()
    names = [s["name"] for s in data["situations"]]
    assert names == ["Home", "Away", "Night"]
    home = next(s for s in data["situations"] if s["name"] == "Home")
    assert home["is_active"] is True and data["active_id"] == home["id"]

    # manager creates a custom situation
    created = client.post("/cameras/alarms/situations", json={"name": "Vacation", "controls": {"snooze_minutes": 30}})
    assert created.status_code == 200
    vac = created.json()
    assert vac["name"] == "Vacation" and vac["controls"]["snooze_minutes"] == 30

    # duplicate name rejected
    assert client.post("/cameras/alarms/situations", json={"name": "vacation"}).status_code == 400

    # update controls & categories
    updated = client.patch(f"/cameras/alarms/situations/{vac['id']}", json={
        "name": "Holiday",
        "controls": {"persistence_seconds": 5, "persistence_count": 2},
        "categories": {"critical": {"sound": "siren", "sound_loop": True, "camera_spotlight": True}},
    })
    assert updated.status_code == 200
    assert updated.json()["name"] == "Holiday"
    assert updated.json()["controls"]["persistence_seconds"] == 5.0
    assert updated.json()["categories"]["critical"]["camera_spotlight"] is True

    # viewer can activate a situation and press We're safe, but cannot create/edit/delete situations
    client.user["name"] = "viewer"
    assert client.post(f"/cameras/alarms/situations/{vac['id']}/activate").status_code == 200
    assert client.post("/cameras/alarms/situations", json={"name": "Nope"}).status_code == 403
    assert client.patch(f"/cameras/alarms/situations/{vac['id']}", json={"name": "Nope"}).status_code == 403
    assert client.delete(f"/cameras/alarms/situations/{vac['id']}").status_code == 403
    assert client.post("/cameras/alarms/safe", json={"snooze_minutes": 10}).status_code == 200
    assert client.delete("/cameras/alarms/snooze").status_code == 200

    # manager deletes custom situation
    client.user["name"] = GUARD
    assert client.delete(f"/cameras/alarms/situations/{vac['id']}").status_code == 200

    # watcher has no surveillance access
    client.user["name"] = WATCHER
    assert client.get("/cameras/alarms/status").status_code == 403


def test_persistence_requires_count_and_duration(broker, monkeypatch):
    sent = capture_messages(monkeypatch)
    home = broker.db.get_active_alarm_situation()
    broker.update_alarm_situation(home["id"], controls={
        "persistence_seconds": 5.0,
        "persistence_count": 2,
        "escalation_delay_seconds": 0.0,
        "known_person_delay_seconds": 0.0,
        "camera_cooldown_seconds": 0.0,
    })
    t0 = time.time()
    pull(broker, event_of("p1", broker.cam, "fire", started=t0))
    # only 1 detection so far -> persisting, no alert sent
    assert sent == []

    # second event after 6 seconds satisfies both count=2 and duration>=5s
    ev2 = event_of("p2", broker.cam, "fire", started=t0 + 6.0, revision=2)
    pull(broker, ev2)
    # _store_event uses time.time(); let's test AlarmEngine directly with deterministic timestamps for exactness
    e1 = broker.db.get_camera_event(broker.list_events(0, 10 ** 10)[0]["id"])
    e2 = broker.db.get_camera_event(broker.list_events(0, 10 ** 10)[1]["id"])
    broker.alarm_engine()._persistence.clear()
    broker.db.get_connection().execute("UPDATE camera_events SET alerted = 0").connection.commit()
    sent.clear()

    assert broker.alarm_engine().evaluate(e1, "critical", now=1000.0) == "persisting"
    assert sent == []
    assert broker.alarm_engine().evaluate(e2, "critical", now=1003.0) == "persisting"  # count=2, elapsed=3s < 5s
    assert sent == []
    assert broker.alarm_engine().evaluate(e2, "critical", now=1006.0) == "fired"       # count=2, elapsed=6s >= 5s
    assert len(sent) == 1 and sent[0][1]["camera_alert"]["stage"] == "active"


def test_two_stage_escalation_and_cancel_with_mark_safe(broker, monkeypatch):
    sent = capture_messages(monkeypatch)
    deterrence_calls = []
    monkeypatch.setattr(broker, "trigger_deterrence",
                        lambda cid, spotlight=False, siren=False, active=True: deterrence_calls.append((cid, spotlight, siren, active)))
    # rebind engine callback to patched method
    broker.alarm_engine()._trigger_deterrence = broker.trigger_deterrence

    home = broker.db.get_active_alarm_situation()
    broker.update_alarm_situation(home["id"], controls={
        "persistence_seconds": 0.0,
        "persistence_count": 1,
        "escalation_delay_seconds": 15.0,
        "known_person_delay_seconds": 0.0,
        "camera_cooldown_seconds": 0.0,
        "snooze_minutes": 10,
    }, categories={
        "critical": {"notify": True, "sound": "siren", "camera_spotlight": True, "camera_siren": True},
    })

    t0 = 2000.0
    pull(broker, event_of("esc1", broker.cam, "fire", started=t0))
    broker.db.get_connection().execute("UPDATE camera_events SET alerted = 0").connection.commit()
    ev = broker.db.get_camera_event(broker.list_events(0, 10 ** 10)[-1]["id"])
    broker.alarm_engine()._pending.clear()
    sent.clear()

    outcome = broker.alarm_engine().evaluate(ev, "critical", now=t0)
    assert outcome == "pre_alarm"
    assert len(sent) == 1 and sent[0][1]["camera_alert"]["stage"] == "pre_alarm"
    assert sent[0][1]["camera_alert"]["escalate_in"] == 15.0
    assert deterrence_calls == []

    # Before delay expires: tick fires nothing
    assert broker.tick_alarms(now=t0 + 10.0) == 0
    # After delay expires: escalates to active
    assert broker.tick_alarms(now=t0 + 16.0) == 1
    assert any(m[1].get("camera_alert", {}).get("stage") == "active" for m in sent)

    # Give background deterrence thread a moment
    time.sleep(0.05)
    assert any(call[3] is True for call in deterrence_calls)

    # Now test We're safe: marks false alarm, stops deterrence, snoozes, broadcasts camera_alarm_cleared
    sent.clear()
    state = broker.mark_alarm_safe(user_id=1, event_id=ev["id"], snooze_minutes=15, now=t0 + 20.0)
    assert state["snoozed_until"] == t0 + 20.0 + 15 * 60
    assert any("camera_alarm_cleared" in m[1] for m in sent)
    row = broker.db.get_connection().execute("SELECT false_alarm FROM camera_events WHERE id = ?", (ev["id"],)).fetchone()
    assert row["false_alarm"] == 1
    time.sleep(0.05)
    assert any(call[3] is False for call in deterrence_calls)

    # While snoozed, new events are suppressed
    broker.db.get_connection().execute("UPDATE camera_events SET alerted = 0").connection.commit()
    ev = broker.db.get_camera_event(ev["id"])
    assert broker.alarm_engine().evaluate(ev, "critical", now=t0 + 30.0) == "snoozed"


def test_known_person_delay_delays_instead_of_suppressing(broker, monkeypatch):
    sent = capture_messages(monkeypatch)
    home = broker.db.get_active_alarm_situation()
    broker.update_alarm_situation(home["id"], controls={
        "persistence_seconds": 0.0,
        "persistence_count": 1,
        "escalation_delay_seconds": 0.0,
        "known_person_delay_seconds": 25.0,
        "camera_cooldown_seconds": 0.0,
    })
    t0 = 3000.0
    pull(broker, event_of("kp1", broker.cam, "fire", started=t0))
    broker.db.get_connection().execute("UPDATE camera_events SET alerted = 0").connection.commit()
    ev = broker.db.get_camera_event(broker.list_events(0, 10 ** 10)[-1]["id"])
    ev["faces"] = [{"id": 1, "name": "Martin"}]
    sent.clear()

    outcome = broker.alarm_engine().evaluate(ev, "critical", now=t0)
    assert outcome == "delayed_known_person"
    assert sent[0][1]["camera_alert"]["stage"] == "pre_alarm"
    assert sent[0][1]["camera_alert"]["reason"] == "known_person_delay"
    assert sent[0][1]["camera_alert"]["escalate_in"] == 25.0

    # If user does not hit We're safe, alarm still fires after delay
    assert broker.tick_alarms(now=t0 + 26.0) == 1
    assert any(m[1].get("camera_alert", {}).get("stage") == "active" for m in sent)


def test_per_camera_cooldown(broker, monkeypatch):
    sent = capture_messages(monkeypatch)
    home = broker.db.get_active_alarm_situation()
    broker.update_alarm_situation(home["id"], controls={
        "persistence_seconds": 0.0,
        "persistence_count": 1,
        "escalation_delay_seconds": 0.0,
        "known_person_delay_seconds": 0.0,
        "camera_cooldown_seconds": 60.0,
    })
    t0 = 4000.0
    pull(broker, event_of("cd1", broker.cam, "fire", started=t0))
    pull(broker, event_of("cd2", broker.cam, "fire", started=t0 + 5.0, revision=2))
    evs = broker.list_events(0, 10 ** 10)
    broker.db.get_connection().execute("UPDATE camera_events SET alerted = 0").connection.commit()
    e1, e2 = broker.db.get_camera_event(evs[-2]["id"]), broker.db.get_camera_event(evs[-1]["id"])
    broker.alarm_engine()._cooldowns.clear()
    sent.clear()

    assert broker.alarm_engine().evaluate(e1, "critical", now=t0) == "fired"
    assert broker.alarm_engine().evaluate(e2, "critical", now=t0 + 20.0) == "cooldown"
    assert broker.alarm_engine().evaluate(e2, "critical", now=t0 + 65.0) == "fired"


def test_script_runner_executes_py_and_sh_and_rejects_traversal(tmp_path):
    out_py = tmp_path / "py_out.json"
    out_sh = tmp_path / "sh_out.txt"
    py_script = tmp_path / "notify_alarm.py"
    py_script.write_text(
        "import json, os, sys\n"
        "data = json.load(sys.stdin)\n"
        f"with open({str(out_py)!r}, 'w') as f:\n"
        "    json.dump({'stdin': data, 'cam_env': os.environ.get('RUECKGRAT_ALARM_CAMERA')}, f)\n",
        encoding="utf-8",
    )
    sh_script = tmp_path / "notify_alarm.sh"
    sh_script.write_text(
        "#!/usr/bin/env bash\n"
        f"cat > {str(out_sh)!r}\n"
        f'echo "::$RUECKGRAT_ALARM_CATEGORY::$RUECKGRAT_ALARM_SITUATION" >> {str(out_sh)!r}\n',
        encoding="utf-8",
    )
    (tmp_path / "ignored.txt").write_text("nope", encoding="utf-8")

    runner = AlarmScriptRunner(scripts_dir=tmp_path, timeout=10.0)
    assert runner.list_scripts() == ["notify_alarm.py", "notify_alarm.sh"]
    assert runner.resolve("../evil.py") is None
    assert runner.resolve("ignored.txt") is None

    payload = {"event_id": 7, "camera_id": 2, "camera": "Garage", "kind": "fire",
               "category": "critical", "message": "smoke detected", "situation": "Away", "stage": "active"}
    assert runner.run("notify_alarm.py", payload, async_run=False) is True
    written = json.loads(out_py.read_text(encoding="utf-8"))
    assert written["stdin"]["camera"] == "Garage" and written["cam_env"] == "Garage"

    assert runner.run("notify_alarm.sh", payload, async_run=False) is True
    sh_text = out_sh.read_text(encoding="utf-8")
    assert '"camera": "Garage"' in sh_text and "::critical::Away" in sh_text


def test_warning_clip_player_lists_and_streams_wav(tmp_path):
    clip = tmp_path / "dog_bark.wav"
    _make_wav(clip)
    (tmp_path / "notes.txt").write_text("not audio", encoding="utf-8")

    started = []
    streamed = []

    def talk_start(cam_id):
        started.append(cam_id)
        return "tok-123", 200

    def talk_send(token, chunks):
        streamed.append((token, b"".join(chunks)))
        return True

    player = WarningClipPlayer(talk_start=talk_start, talk_send=talk_send, clips_dir=tmp_path)
    assert player.list_clips() == ["dog_bark.wav"]
    assert player.resolve("../dog_bark.wav") is None
    assert player.play(3, "dog_bark.wav", async_run=False) is True
    assert started == [3]
    assert streamed and streamed[0][0] == "tok-123" and len(streamed[0][1]) == 3200


# ---------------------------------------------------------------- #310 test alarm plays the warning clip on the camera
def _tone_clip(path: Path, fmt: str, rate: int = 44100, seconds: float = 0.5) -> None:
    import numpy as np
    import soundfile as sf
    t = np.arange(int(rate * seconds)) / rate
    stereo = np.stack([0.3 * np.sin(2 * np.pi * 440 * t)] * 2, axis=1)
    sf.write(str(path), stereo, rate, format=fmt)


def test_warning_clips_mp3_and_flac_decode_without_ffmpeg(tmp_path, monkeypatch):
    import shutil as shutil_module
    monkeypatch.setattr(shutil_module, "which", lambda name: None)
    for name, fmt in (("dev.mp3", "MP3"), ("bell.flac", "FLAC"), ("note.ogg", "OGG")):
        clip = tmp_path / name
        _tone_clip(clip, fmt)
        pcm = WarningClipPlayer.decode_to_pcm16k(clip)
        seconds = len(pcm) / 2 / 16000
        assert 0.4 < seconds < 0.7, (name, seconds)


def test_test_warning_clip_plays_on_the_camera_and_stop_ends_it(tmp_path):
    import threading
    clip = tmp_path / "long.wav"
    _make_wav(clip, samples=16000 * 5)
    started, got, done = [], [], threading.Event()
    released = threading.Event()

    def talk_send(token, chunks):
        for chunk in chunks:        # the node takes the audio in real time: slow enough to stop it midway
            got.append(chunk)
            released.set()
            time.sleep(0.02)
        done.set()
        return True

    player = WarningClipPlayer(talk_start=lambda cid: (started.append(cid), ("tok", 200))[1],
                               talk_send=talk_send, clips_dir=tmp_path)
    assert player.play_test(7, "long.wav") is True
    assert released.wait(5)
    player.stop_test()
    assert done.wait(5)
    assert started == [7]
    assert len(got) < 5 * 10          # stopped before the whole 5 s clip was sent
    assert player.play_test(7, "missing.wav") is False


def test_test_warning_clip_endpoints_play_and_stop_without_storing_anything(client, monkeypatch, tmp_path):
    from app import main
    calls = []
    player = main.app.state.cameras.alarm_engine().clip_player()
    monkeypatch.setattr(player, "play_test", lambda cid, name: calls.append(("play", cid, name)) or name == "dev.mp3")
    monkeypatch.setattr(player, "stop_test", lambda: calls.append(("stop",)))
    before = main.app.state.db.get_alarm_state()
    res = client.post("/cameras/alarms/test-warning-clip", json={"camera_id": 4, "warning_clip": "dev.mp3"})
    assert res.status_code == 200 and res.json()["playing"] is True
    assert client.post("/cameras/alarms/test-warning-clip",
                       json={"camera_id": 4, "warning_clip": "nope.mp3"}).status_code == 404
    assert client.delete("/cameras/alarms/test-warning-clip").status_code == 200
    assert calls == [("play", 4, "dev.mp3"), ("play", 4, "nope.mp3"), ("stop",)]
    assert main.app.state.db.get_alarm_state() == before


def test_test_deterrence_endpoints_switch_the_camera_spotlight_and_siren_without_storing_anything(client, monkeypatch):
    from app import main
    cameras = main.app.state.cameras
    calls = []

    def fake_trigger(camera_id, spotlight=False, siren=False, active=True, test=False):
        calls.append((camera_id, spotlight, siren, active))
        return {"supported": True, "spotlight": spotlight, "siren": siren, "detail": ""}

    import types

    def fake_node(method, path, timeout=None, json=None):
        fake_trigger(1, json["spotlight"], json["siren"], json["active"])
        return types.SimpleNamespace(status_code=200, json=lambda: {"supported": True})

    monkeypatch.setattr(cameras._infrastructure, "cameras", fake_node)
    monkeypatch.setattr(cameras._db, "get_camera", lambda cid: {"id": cid, "enabled": True})
    monkeypatch.setattr(cameras._db, "camera_source", lambda cid: {"camera": {"onvif_url": "http://cam/onvif"}})
    before = main.app.state.db.get_alarm_state()
    res = client.post("/cameras/alarms/test-deterrence", json={"camera_id": 1, "spotlight": True, "siren": True})
    assert res.status_code == 200 and res.json()["supported"] is True
    assert client.delete("/cameras/alarms/test-deterrence").status_code == 200
    assert client.delete("/cameras/alarms/test-deterrence").status_code == 200     # nothing left to switch off
    assert calls == [(1, True, True, True), (1, True, True, False)]

    # a real alarm on the same camera takes the spotlight over: the test's stop leaves it to the real alarm
    client.post("/cameras/alarms/test-deterrence", json={"camera_id": 1, "spotlight": True})
    cameras.trigger_deterrence(1, True, False, True)
    client.delete("/cameras/alarms/test-deterrence")
    assert calls[2:] == [(1, True, False, True), (1, True, False, True)]
    assert main.app.state.db.get_alarm_state() == before
