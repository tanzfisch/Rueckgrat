"""#310 alarm evaluation & execution engine on the hub: situations, persistence/confirmation, two-stage escalation,
known-person delay, per-camera cooldown, unified We're-safe/false-alarm/global-snooze, camera deterrence, warning
clips, and user-defined .py/.sh scripts"""
from __future__ import annotations

import threading
import time
from typing import Callable, Optional

from app.common import get_logger
from app.common.alarm_situation import AlarmSituation
from app.utils.alarm_script_runner import AlarmScriptRunner
from app.utils.warning_clip_player import WarningClipPlayer

logger = get_logger()

KNOWN_PERSON_LOOKBACK_SECONDS = 120.0


class AlarmEngine:
    """owns alarm state and evaluates camera events against the active AlarmSituation"""

    def __init__(
        self,
        db,
        send_to_users: Callable[[dict], None],
        trigger_deterrence: Callable[[int, bool, bool, bool], Optional[dict]],
        talk_start: Callable[[int], tuple[Optional[str], int]],
        talk_send: Callable[[str, object], bool],
        alarm_seconds: float = 3600.0,
        script_runner: Optional[AlarmScriptRunner] = None,
        clip_player: Optional[WarningClipPlayer] = None,
        send_email_alert: Optional[Callable[[dict, dict], None]] = None,
    ):
        self._db = db
        self._send_to_users = send_to_users
        self._trigger_deterrence = trigger_deterrence
        self._alarm_seconds = float(alarm_seconds)
        self._scripts = script_runner or AlarmScriptRunner()
        self._clips = clip_player or WarningClipPlayer(talk_start, talk_send)
        self._send_email_alert = send_email_alert
        self._lock = threading.Lock()
        # (camera_id, category) -> {"first_seen": float, "last_seen": float, "event_ids": set[int]}
        self._persistence: dict[tuple[int, str], dict] = {}
        # event_id -> {"fire_at": float, "event": dict, "category": str, "situation": str, "actions": dict, "cooldown": float}
        self._pending: dict[int, dict] = {}
        # camera_id -> cooldown_until (unix seconds)
        self._cooldowns: dict[int, float] = {}
        # camera_ids that currently have active spotlight/siren deterrence triggered
        self._active_deterrence: set[int] = set()

    def script_runner(self) -> AlarmScriptRunner:
        return self._scripts

    def clip_player(self) -> WarningClipPlayer:
        return self._clips

    def status(self, now: Optional[float] = None) -> dict:
        at = float(now if now is not None else time.time())
        active = self._db.get_active_alarm_situation()
        state = self._db.get_alarm_state()
        snoozed_until = float(state.get("snoozed_until") or 0.0)
        remaining = max(0.0, snoozed_until - at)
        with self._lock:
            pending_count = len(self._pending)
        return {
            "active_situation": active,
            "snoozed_until": snoozed_until,
            "snooze_remaining_seconds": remaining,
            "pending_count": pending_count,
            "scripts": self._scripts.list_scripts(),
            "warning_clips": self._clips.list_clips(),
        }

    def evaluate(self, event: dict, category: str, now: Optional[float] = None) -> str:
        """evaluates one camera event against the active situation. returns one of:
        'ignored', 'snoozed', 'cooldown', 'persisting', 'pre_alarm', 'delayed_known_person', 'fired'"""
        at = float(now if now is not None else time.time())
        if event is None or event.get("alerted") or at - (event.get("ended_at") or at) > self._alarm_seconds:
            return "ignored"
        if self._db.get_alarm_snooze_until() > at:
            return "snoozed"

        situation = AlarmSituation.from_dict(self._db.get_active_alarm_situation())
        actions = situation.category_actions(category)
        if not AlarmSituation.category_has_action(actions):
            return "ignored"

        controls = situation.controls()
        camera_id = int(event["camera_id"])
        event_id = int(event["id"])

        with self._lock:
            if self._cooldowns.get(camera_id, 0.0) > at:
                return "cooldown"
            if event_id in self._pending:
                return "pre_alarm"

            if not self._check_persistence_locked(camera_id, category, event_id, controls, at):
                return "persisting"

            # passed persistence -> mark event alerted in DB
            if not self._db.set_camera_event_alerted(event_id):
                return "ignored"
            self._persistence.pop((camera_id, category), None)

            known_present = self._known_person_present(event, at)
            escalation_delay = float(controls["escalation_delay_seconds"])
            known_delay = float(controls["known_person_delay_seconds"]) if known_present else 0.0
            delay = max(escalation_delay, known_delay)

            if delay > 0.0:
                reason = "known_person_delay" if known_delay >= escalation_delay and known_delay > 0 else "escalation_delay"
                self._pending[event_id] = {
                    "fire_at": at + delay,
                    "event": dict(event),
                    "category": category,
                    "situation": situation.name(),
                    "actions": dict(actions),
                    "cooldown": float(controls["camera_cooldown_seconds"]),
                    "reason": reason,
                }
                self._dispatch_pre_alarm(event, category, situation.name(), delay, reason, at)
                return "delayed_known_person" if reason == "known_person_delay" else "pre_alarm"

            cooldown = float(controls["camera_cooldown_seconds"])
            if cooldown > 0.0:
                self._cooldowns[camera_id] = at + cooldown

        self._fire_active(event, category, situation.name(), actions, at)
        return "fired"

    def tick(self, now: Optional[float] = None) -> int:
        """escalates any pending pre-alarms whose delay elapsed; cancels them if snoozed meanwhile. returns count fired"""
        at = float(now if now is not None else time.time())
        if self._db.get_alarm_snooze_until() > at:
            with self._lock:
                self._pending.clear()
                self._persistence.clear()
            return 0

        due: list[dict] = []
        with self._lock:
            for event_id in list(self._pending.keys()):
                item = self._pending[event_id]
                if item["fire_at"] <= at:
                    due.append(self._pending.pop(event_id))
                    cooldown = item["cooldown"]
                    camera_id = int(item["event"]["camera_id"])
                    if cooldown > 0.0:
                        self._cooldowns[camera_id] = at + cooldown

        fired = 0
        for item in due:
            self._fire_active(item["event"], item["category"], item["situation"], item["actions"], at)
            fired += 1
        return fired

    def mark_safe(self, user_id: Optional[int] = None, event_id: Optional[int] = None,
                  snooze_minutes: Optional[int] = None, now: Optional[float] = None) -> dict:
        """unified We're-safe / False-alarm / Global-snooze action:
        stops pending escalations, marks event(s) as false alarm, stops active camera deterrence,
        activates global snooze, and broadcasts camera_alarm_cleared to all connected clients"""
        at = float(now if now is not None else time.time())
        active = AlarmSituation.from_dict(self._db.get_active_alarm_situation())
        minutes = active.controls()["snooze_minutes"] if snooze_minutes is None else max(1, min(1440, int(snooze_minutes)))
        snooze_until = at + minutes * 60.0

        with self._lock:
            pending_ids = list(self._pending.keys())
            self._pending.clear()
            self._persistence.clear()
            deterrence_cams = list(self._active_deterrence)
            self._active_deterrence.clear()

        if event_id is not None:
            self._db.mark_camera_event_false_alarm(int(event_id))
        for pid in pending_ids:
            self._db.mark_camera_event_false_alarm(pid)

        state = self._db.set_alarm_safe_snooze(snooze_until, user_id=user_id, event_id=event_id, now=at)

        for cam_id in deterrence_cams:
            threading.Thread(
                target=self._stop_deterrence_safe,
                args=(cam_id,),
                daemon=True,
                name=f"alarm-deterrence-stop-{cam_id}",
            ).start()

        self._send_to_users({
            "camera_alarm_cleared": {
                "snoozed_until": state["snoozed_until"],
                "snooze_minutes": minutes,
                "event_id": event_id,
                "by_user_id": user_id,
            }
        })
        return {**state, "snooze_minutes": minutes}

    def clear_snooze(self) -> dict:
        state = self._db.clear_alarm_snooze()
        self._send_to_users({"camera_alarm_cleared": {"snoozed_until": 0.0, "snooze_minutes": 0}})
        return state

    def _check_persistence_locked(self, camera_id: int, category: str, event_id: int, controls: dict, at: float) -> bool:
        min_seconds = float(controls["persistence_seconds"])
        min_count = int(controls["persistence_count"])
        if min_seconds <= 0.0 and min_count <= 1:
            return True
        key = (camera_id, category)
        window = max(min_seconds * 2.0, 30.0)
        entry = self._persistence.get(key)
        if entry is None or (at - entry["last_seen"]) > window:
            entry = {"first_seen": at, "last_seen": at, "event_ids": {event_id}}
            self._persistence[key] = entry
        else:
            entry["last_seen"] = at
            entry["event_ids"].add(event_id)
        elapsed = at - entry["first_seen"]
        return len(entry["event_ids"]) >= min_count and elapsed >= min_seconds

    def _known_person_present(self, event: dict, at: float) -> bool:
        faces = event.get("faces") or []
        if any(face.get("name") for face in faces):
            return True
        return self._db.recent_known_person_seen(at - KNOWN_PERSON_LOOKBACK_SECONDS)

    def _camera_name(self, camera_id: int) -> str:
        camera = self._db.get_camera(camera_id)
        return (camera or {}).get("name") or f"camera {camera_id}"

    def _build_alert_payload(self, event: dict, category: str, situation_name: str, actions: dict,
                             stage: str, escalate_in: float = 0.0, reason: str = "") -> dict:
        camera_id = int(event["camera_id"])
        return {
            "event_id": int(event["id"]),
            "camera_id": camera_id,
            "camera": self._camera_name(camera_id),
            "kind": event.get("kind", ""),
            "category": category,
            "message": event.get("message") or event.get("kind", "alarm"),
            "started_at": event.get("started_at"),
            "situation": situation_name,
            "stage": stage,
            "escalate_in": escalate_in,
            "reason": reason,
            "actions": dict(actions),
        }

    def _dispatch_pre_alarm(self, event: dict, category: str, situation_name: str, delay: float, reason: str, at: float) -> None:
        # quiet pre-alarm notification to clients so user can hit "We're safe" before escalation
        pre_actions = {
            **AlarmSituation.DEFAULT_CATEGORY_ACTIONS,
            "notify": True,
        }
        payload = self._build_alert_payload(event, category, situation_name, pre_actions,
                                            stage="pre_alarm", escalate_in=delay, reason=reason)
        self._send_to_users({"camera_alert": payload})

    def _fire_active(self, event: dict, category: str, situation_name: str, actions: dict, at: float) -> None:
        payload = self._build_alert_payload(event, category, situation_name, actions, stage="active")
        # 1. Client actions (notify, sound, flash overlay, bring to front, auto-switch camera, TTS)
        client_action = bool(
            actions.get("notify")
            or actions.get("sound")
            or actions.get("flash_overlay")
            or actions.get("bring_to_front")
            or actions.get("auto_switch_camera")
            or actions.get("tts_announcement")
        )
        if client_action:
            self._send_to_users({"camera_alert": payload})

        camera_id = int(event["camera_id"])
        # 2. On-site camera spotlight / siren
        spotlight = bool(actions.get("camera_spotlight"))
        siren = bool(actions.get("camera_siren"))
        if spotlight or siren:
            with self._lock:
                self._active_deterrence.add(camera_id)
            threading.Thread(
                target=self._trigger_deterrence_safe,
                args=(camera_id, spotlight, siren),
                daemon=True,
                name=f"alarm-deterrence-{camera_id}",
            ).start()

        # 3. Pre-recorded warning clip over camera's two-way speaker
        clip = actions.get("warning_clip") or ""
        if clip:
            self._clips.play(camera_id, clip)

        # 4. User-defined Python (.py) or bash (.sh) script
        script = actions.get("script") or ""
        if script:
            self._scripts.run(script, payload)

        # 5. #338 Hub-level email notification (when configured in Cluster Setup)
        if self._send_email_alert is not None:
            threading.Thread(
                target=self._send_email_alert_safe,
                args=(event, payload),
                daemon=True,
                name=f"alarm-email-{camera_id}",
            ).start()

    def _send_email_alert_safe(self, event: dict, payload: dict) -> None:
        try:
            self._send_email_alert(event, payload)
        except Exception as e:
            logger.warning(f"surveillance alarm email callback failed: {e!r}")

    def _trigger_deterrence_safe(self, camera_id: int, spotlight: bool, siren: bool) -> None:
        try:
            self._trigger_deterrence(camera_id, spotlight, siren, True)
        except Exception as e:
            logger.warning(f"camera {camera_id} deterrence trigger failed: {e!r}")

    def _stop_deterrence_safe(self, camera_id: int) -> None:
        try:
            self._trigger_deterrence(camera_id, True, True, False)
        except Exception as e:
            logger.warning(f"camera {camera_id} deterrence stop failed: {e!r}")
