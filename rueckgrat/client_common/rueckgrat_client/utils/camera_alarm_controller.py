"""#310 shared client-side alarm controller (used by both surveillance and chat):
coordinates system notifications, alarm sound playback, flashing red border overlay, bring-to-front,
auto-switching to the triggering camera, spoken TTS announcements, and the unified We're-safe / Snooze button"""
from __future__ import annotations

import queue
import threading
from typing import Callable

import flet as ft

from ..common import get_logger
from ..ui.alarm_overlay import AlarmOverlay
from .alarm_sound_player import AlarmSoundPlayer
from .alarm_tts import AlarmTts
from .notifier import Notifier

logger = get_logger()


class CameraAlarmController:
    """singleton-style client controller attached to the app's Flet Page"""

    _page: ft.Page | None = None
    _sound = AlarmSoundPlayer()
    _tts = AlarmTts()
    _overlay: AlarmOverlay | None = None
    _switch_camera: Callable[[int], bool] | None = None
    _state_listeners: list[Callable[[], None]] = []
    _last_event_id: int | None = None
    _snoozed_until: float = 0.0
    _lock = threading.Lock()
    _test_alarm = False                 # #310 the alarm shown now is a test from the Alarms dialog
    _test_category: str | None = None   # #310 the category of that test
    # #310 the hub calls for the test warning clip, in the order they were asked (play, stop, play ...)
    _test_clip_jobs: queue.Queue = queue.Queue()
    _test_clip_worker = False
    _test_clip_on_hub = False           # a test asked the hub to play a warning clip that was not stopped since
    # #310 the same for the test's camera spotlight and siren
    _test_deterrence_jobs: queue.Queue = queue.Queue()
    _test_deterrence_worker = False
    _test_deterrence_on_hub = False

    @classmethod
    def attach(cls, page: ft.Page) -> None:
        cls._page = page
        cls._overlay = AlarmOverlay(on_safe=cls.mark_safe)
        cls._overlay.attach(page)

    @classmethod
    def register_camera_switcher(cls, callback: Callable[[int], bool] | None) -> None:
        """registered by CamerasPage while mounted so auto_switch_camera can open the triggering camera"""
        cls._switch_camera = callback

    @classmethod
    def register_state_listener(cls, callback: Callable[[], None]) -> None:
        if callback not in cls._state_listeners:
            cls._state_listeners.append(callback)

    @classmethod
    def unregister_state_listener(cls, callback: Callable[[], None]) -> None:
        if callback in cls._state_listeners:
            cls._state_listeners.remove(callback)

    @classmethod
    def snoozed_until(cls) -> float:
        return cls._snoozed_until

    @classmethod
    def last_event_id(cls) -> int | None:
        return cls._last_event_id

    @classmethod
    def handle_test(cls, category: str, actions: dict, camera_id: int | None = None,
                    camera_name: str = "test camera") -> None:
        """#310 a test alarm of a category from the Alarms dialog, labelled as a test: the category's client actions
        (sound, red border, bring to front, auto-switch, TTS, notification), its warning clip played by the hub on
        camera_id's speaker and its camera spotlight and siren switched on by the hub, as for a real alarm. the script
        is not run, no event is stored, and "We're safe" stops it without marking a false alarm or snoozing"""
        actions = actions or {}
        alert = {"test": True, "camera": camera_name, "category": category, "stage": "active",
                 "message": "This is a test alarm, not a real event",
                 "actions": {**actions, "camera_spotlight": False, "camera_siren": False,
                              "warning_clip": "", "script": ""}}
        if camera_id is not None:
            alert["camera_id"] = camera_id
        with cls._lock:
            cls._test_alarm = True
            cls._test_category = category
        cls.handle_alert(alert)
        clip = str(actions.get("warning_clip") or "")
        if clip and camera_id is not None:
            with cls._lock:
                cls._test_clip_on_hub = True
            cls._queue_test_clip(("play", int(camera_id), clip))
        else:
            cls._stop_test_clip()
        spotlight, siren = bool(actions.get("camera_spotlight")), bool(actions.get("camera_siren"))
        if (spotlight or siren) and camera_id is not None:
            with cls._lock:
                cls._test_deterrence_on_hub = True
            cls._queue_test_deterrence(("start", int(camera_id), spotlight, siren))
        else:
            cls._stop_test_deterrence()

    @classmethod
    def _queue_test_deterrence(cls, job: tuple) -> None:
        """runs the hub calls for the test's camera spotlight and siren one after another, in order, off the UI thread"""
        with cls._lock:
            cls._test_deterrence_jobs.put(job)
            if cls._test_deterrence_worker:
                return
            cls._test_deterrence_worker = True
        threading.Thread(target=cls._run_test_deterrence_jobs, daemon=True, name="alarm-test-deterrence").start()

    @classmethod
    def _run_test_deterrence_jobs(cls) -> None:
        from .hub import Hub
        while True:
            with cls._lock:
                try:
                    job = cls._test_deterrence_jobs.get_nowait()
                except queue.Empty:
                    cls._test_deterrence_worker = False
                    return
            try:
                if job[0] == "start":
                    Hub.start_camera_alarm_test_deterrence(job[1], job[2], job[3])
                else:
                    Hub.stop_camera_alarm_test_deterrence()
            except Exception as e:
                logger.debug(f"test camera spotlight/siren {job[0]} failed: {e!r}")

    @classmethod
    def _stop_test_deterrence(cls) -> None:
        """asks the hub to switch off the test's camera spotlight and siren, if a test switched them on"""
        with cls._lock:
            if not cls._test_deterrence_on_hub:
                return
            cls._test_deterrence_on_hub = False
        cls._queue_test_deterrence(("stop",))

    @classmethod
    def _queue_test_clip(cls, job: tuple) -> None:
        """runs the hub calls for test warning clips one after another, in order, off the UI thread"""
        with cls._lock:
            cls._test_clip_jobs.put(job)
            if cls._test_clip_worker:
                return
            cls._test_clip_worker = True
        threading.Thread(target=cls._run_test_clip_jobs, daemon=True, name="alarm-test-clip").start()

    @classmethod
    def _run_test_clip_jobs(cls) -> None:
        from .hub import Hub
        while True:
            with cls._lock:
                try:
                    job = cls._test_clip_jobs.get_nowait()
                except queue.Empty:
                    cls._test_clip_worker = False
                    return
            try:
                if job[0] == "play":
                    Hub.play_camera_alarm_test_clip(job[1], job[2])
                else:
                    Hub.stop_camera_alarm_test_clip()
            except Exception as e:
                logger.debug(f"test warning clip {job[0]} failed: {e!r}")

    @classmethod
    def _stop_test_clip(cls) -> None:
        """asks the hub to end the test warning clip, if a test started one"""
        with cls._lock:
            if not cls._test_clip_on_hub:
                return
            cls._test_clip_on_hub = False
        cls._queue_test_clip(("stop",))

    @classmethod
    def test_alarm_active(cls) -> bool:
        return cls._test_alarm

    @classmethod
    def test_alarm_category(cls) -> str | None:
        """the category of the test alarm shown now, None when none is"""
        return cls._test_category if cls._test_alarm else None

    @classmethod
    def stop_test(cls) -> None:
        """#310 stops a test alarm on this app only (sound, TTS, overlay). the hub is not told: nothing is marked as a
        false alarm and alarms are not snoozed. a real alarm is left alone"""
        with cls._lock:
            if not cls._test_alarm:
                return
            cls._test_alarm = False
            cls._test_category = None
        cls.stop_local()
        cls._stop_test_clip()
        cls._stop_test_deterrence()
        cls._notify_listeners()

    @classmethod
    def handle_alert(cls, alert: dict) -> None:
        """handles an incoming hub camera_alert message (both pre_alarm and active, plus legacy alerts without actions)"""
        if not isinstance(alert, dict):
            return
        with cls._lock:
            if alert.get("event_id") is not None:
                cls._last_event_id = int(alert["event_id"])

        stage = str(alert.get("stage") or "active")
        actions = alert.get("actions")
        test = bool(alert.get("test"))
        if not test:
            with cls._lock:
                was_test = cls._test_alarm
                cls._test_alarm = False     # a real alarm takes over
                cls._test_category = None
            if was_test:
                cls._stop_test_clip()
                cls._stop_test_deterrence()

        # Backwards-compatible: legacy alert without actions dict still notifies via Notifier
        if not isinstance(actions, dict):
            Notifier.camera_alert(alert)
            return

        if actions.get("notify"):
            Notifier.camera_alert(alert)

        camera_name = str(alert.get("camera") or "camera")
        category = str(alert.get("category") or "alarm").replace("_", " ").capitalize()
        message = str(alert.get("message") or "")

        if stage == "pre_alarm":
            delay = int(round(float(alert.get("escalate_in") or 0)))
            reason = "Known person delay" if alert.get("reason") == "known_person_delay" else "Pre-alarm"
            title = f"{reason}: {camera_name}"
            detail = f"{message} — escalating in {delay}s" if delay > 0 else message
            if cls._overlay is not None:
                cls._overlay.show(title, detail, flash=False, pre_alarm=True)
            cls._notify_listeners()
            return

        # Active alarm stage
        sound = str(actions.get("sound") or "")
        if sound:
            cls._sound.play(sound, volume=float(actions.get("sound_volume", 0.8)), loop=bool(actions.get("sound_loop", False)))

        if actions.get("tts_announcement"):
            cls._tts.speak(cls._tts.announcement_text(alert))

        flash = bool(actions.get("flash_overlay"))
        if flash or actions.get("sound_loop") or test:     # a test always shows the banner with "We're safe"
            if cls._overlay is not None:
                title = f"TEST {category} alarm: {camera_name}" if test else f"{category} alarm: {camera_name}"
                cls._overlay.show(title, message, flash=flash, pre_alarm=False)

        if actions.get("bring_to_front"):
            cls._bring_window_to_front()

        if actions.get("auto_switch_camera") and alert.get("camera_id") is not None and cls._switch_camera is not None:
            cam_id = int(alert["camera_id"])
            try:
                if cls._page is not None:
                    cls._page.run_task(cls._run_switch_camera, cam_id)
                else:
                    cls._switch_camera(cam_id)
            except Exception as e:
                logger.debug(f"auto_switch_camera failed: {e!r}")

        cls._notify_listeners()

    @classmethod
    def handle_cleared(cls, data: dict | None = None) -> None:
        """handles hub camera_alarm_cleared broadcast: immediately stops local sound, TTS, and overlay"""
        if isinstance(data, dict) and "snoozed_until" in data:
            cls._snoozed_until = float(data.get("snoozed_until") or 0.0)
        with cls._lock:
            was_test = cls._test_alarm
            cls._test_alarm = False
            cls._test_category = None
        cls.stop_local()
        if was_test:
            cls._stop_test_clip()
            cls._stop_test_deterrence()
        cls._notify_listeners()

    @classmethod
    def stop_local(cls) -> None:
        cls._sound.stop()
        cls._tts.stop()
        if cls._overlay is not None:
            cls._overlay.hide()

    @classmethod
    def mark_safe(cls, snooze_minutes: int | None = None) -> None:
        """unified We're-safe / False-alarm / Global-snooze action: stops local alarm immediately and notifies hub"""
        from .hub import Hub
        event_id = cls._last_event_id
        cls.stop_local()
        with cls._lock:
            test, cls._test_alarm = cls._test_alarm, False
            cls._test_category = None
        if test:
            # #310 a test alarm: stopped here, the hub only ends the test warning clip (no false alarm, no snooze)
            cls._stop_test_clip()
            cls._stop_test_deterrence()
            cls._notify_listeners()
            return

        def _send():
            res = Hub.mark_camera_alarm_safe(event_id=event_id, snooze_minutes=snooze_minutes)
            if isinstance(res, dict) and "snoozed_until" in res:
                cls._snoozed_until = float(res.get("snoozed_until") or 0.0)
            cls._notify_listeners()

        threading.Thread(target=_send, daemon=True, name="alarm-mark-safe").start()

    @classmethod
    def _bring_window_to_front(cls) -> None:
        if cls._page is None:
            return
        try:
            win = getattr(cls._page, "window", None)
            if win is None:
                return
            if getattr(win, "minimized", False):
                win.minimized = False
            to_front = getattr(win, "to_front", None)
            if callable(to_front):
                cls._page.run_task(to_front)
            else:
                cls._page.update()
        except Exception as e:
            logger.debug(f"bring_to_front failed: {e!r}")

    @classmethod
    async def _run_switch_camera(cls, camera_id: int) -> None:
        if cls._switch_camera is not None:
            cls._switch_camera(camera_id)

    @classmethod
    def _notify_listeners(cls) -> None:
        for cb in list(cls._state_listeners):
            try:
                cb()
            except Exception:
                pass
