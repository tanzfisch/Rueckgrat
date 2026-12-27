import flet as ft
from ..common.camera.tapo_camera_privacy import TapoCameraPrivacy
from ..common.i18n import t

from .app_dialog import AppDialog
from .camera_zone_dialog import CameraZoneDialog


class CameraDialog(AppDialog):
    """#273 a camera's name and login. the password is never shown: left empty it stays as it is. under the title only
    what it does not say already (vendor and model, or the host), and the status only when the camera is not ok.
    on_save(changes) (changes(): label always, the login only when typed), on_delete(). on_resolve is kept for callers
    that pass it, there is no button for it any more: Save looks the streams up.
    a camera that has settings (the hub's feed interruption settings, only for the surveillance tool) gets a card for
    them below its login: whether a lost stream or a black or flat colour screen is an event at all, after how many
    minutes it becomes a camera down event and how dark black is. changes() has the ones that were changed under the
    key settings.
    #273 a hub with the detection settings gets two more cards: Detection (what the camera's events keep: snapshots, text
    only or nothing; which detectors run; whether its sound is listened to and for what) and Ignore zones (the parts of
    the picture a detector or all of them leave alone: listed with what they ignore and whether they black out the
    snapshots, removed with their button, a new one drawn on the camera's picture in CameraZoneDialog: snapshot() gives
    it). no importance numbers: what matters is the companion's business"""

    WIDTH = 440
    MAX_GRACE_MINUTES = 7 * 24 * 60
    MAX_BLACK_LEVEL = 50
    SMOKE_RANGE = (45, 95)      # the smoke threshold slider's percentages: smoke scores go from about 48% to 95%
    FPS_RANGE = (1, 15)         # #302 the recording fps slider (the hub takes 1 to 15)
    DETECT_RANGE = (0.5, 10.0)  # #302 the detection interval slider's seconds (the hub takes 0.2 to 10)
    FEED = "feed_interrupted_"      # what the settings' names start with
    LOG_MODES = {"images": "Snapshots", "text": "Text only", "none": "Nothing"}
    DETECTORS = {"motion": "Motion", "person": "People", "face": "Faces", "animal": "Animals", "fire": "Fire & smoke"}
    SOUNDS = {"glass_break": "Breaking glass", "alarm": "Alarms", "barking": "Barking", "baby_cry": "Baby crying"}
    CARD_BORDER = ft.Colors.GREY_700

    def __init__(self, camera: dict, on_save, on_resolve=None, on_delete=None, snapshot=None, on_flip=None, read_flip=None):
        """on_flip(flipped): async, keeps the upside down flip as soon as its switch changes (no Save needed), False if
        the hub did not take it or the camera cannot turn its picture itself. None: the flip is saved with Save like the
        other settings. read_flip(): async, whether the camera turns its picture by 180 degrees itself right now (True or
        False), None if it cannot be read: the switch shows it once the dialog is shown"""
        self._on_save, self._on_delete = on_save, on_delete
        self._on_flip = on_flip
        self._read_flip = read_flip
        self._flip_touched = False                            # the switch was changed: a late read does not overwrite it
        self._flip: ft.Switch | None = None                    # the upside down flip, None for a hub without it
        self._snapshot = snapshot
        self._settings = dict(camera.get("settings") or {})
        self._log_mode: ft.SegmentedButton | None = None       # the detection card's, None for a hub without them
        self._detectors: dict[str, ft.Checkbox] = {}
        self._sounds: dict[str, ft.Checkbox] = {}
        self._smoke: ft.Slider | None = None                   # the smoke threshold, None for a hub without it
        self._fps: ft.Slider | None = None                     # #302 the recording fps, None for a hub without it
        self._detect: ft.Slider | None = None                  # #302 the detection interval, None for a hub without it
        self._smoke_label = ft.Text("", size=12, color=ft.Colors.GREY_500)
        self._zones: list[dict] = [dict(zone) for zone in self._settings.get("ignore_zones") or []]
        self._zone_list = ft.Column([], spacing=0, tight=True)
        title = camera.get("name", "Camera")
        self._was_enabled = bool(camera.get("enabled", True))
        self._enabled = ft.Switch(label=t("alarms.enabled"), value=self._was_enabled)
        self._label = ft.TextField(label=t("cameras.name"), value=camera.get("label") or title, max_length=100, counter="")
        self._username = ft.TextField(label=t("camera_dialog.user"), max_length=200, counter="",
                                      hint_text="unchanged" if camera.get("has_login") else "")
        self._password = ft.TextField(label=t("camera_dialog.password"), password=True, max_length=200, counter="",
                                      hint_text="unchanged" if camera.get("has_login") else "")
        # a Tapo camera's privacy mode follows the enabled switch, and newer Tapo firmware wants the TP-Link cloud
        # account password for it: only Tapo cameras get the field
        self._cloud_password: ft.TextField | None = None
        if TapoCameraPrivacy.matches(camera, camera.get("info") or {}) or camera.get("has_cloud_password"):
            self._cloud_password = ft.TextField(label=t("camera_dialog.cloud_password"), password=True, max_length=200,
                                                counter="",
                                                hint_text="unchanged" if camera.get("has_cloud_password") else "")
        rows: list[ft.Control] = []
        subtitle = self._subtitle(camera, title)
        details = self._details(camera.get("info") or {})
        if subtitle and details:
            # what the camera tells about itself, folded away behind an info button next to its vendor and model
            self._details_box = ft.Container(ft.Column(details, tight=True, spacing=2), visible=False, padding=ft.Padding.only(left=4))
            rows.append(ft.Row([ft.Text(subtitle, size=12, color=ft.Colors.GREY_500, expand=True),
                                ft.IconButton(ft.Icons.INFO_OUTLINE, icon_size=18, tooltip=t("camera_dialog.details"),
                                              on_click=self._toggle_details)],
                               spacing=4, vertical_alignment=ft.CrossAxisAlignment.CENTER))
            rows.append(self._details_box)
        elif subtitle:
            rows.append(ft.Text(subtitle, size=12, color=ft.Colors.GREY_500))
        elif details:
            rows += details
        status = camera.get("status", "")
        if status and status != "ok":
            rows.append(ft.Text(status, size=12, color=ft.Colors.ORANGE_400))
        rows += [self._enabled, self._label, self._username, self._password]
        if self._cloud_password is not None:
            rows.append(self._cloud_password)
        if "flip_upside_down" in self._settings:
            self._flip = ft.Switch(label=t("camera_dialog.flip_upside_down"), value=bool(self._settings["flip_upside_down"]),
                                   on_change=self._flip_changed if on_flip is not None else None)
            rows.append(self._flip)
        if self._settings:
            rows.append(self._feed_card())
        if "log_mode" in self._settings:
            rows += [self._detection_card(), self._zones_card()]
        super().__init__(
            modal=False,
            title=ft.Text(title),
            content=ft.Column(rows, tight=True, spacing=12, width=self.WIDTH, scroll=ft.ScrollMode.AUTO),
            actions=[
                ft.TextButton(t("common.delete"), on_click=self._delete, style=ft.ButtonStyle(color=ft.Colors.RED_400)),
                ft.TextButton(t("common.cancel"), on_click=lambda e: self._close()),
                ft.Button(t("common.save"), on_click=self._save),
            ],
            actions_alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
        )

    @staticmethod
    def _subtitle(camera: dict, title: str) -> str:
        """vendor and model, else the host, without what the title already says"""
        details = " ".join(part for part in (camera.get("vendor"), camera.get("model")) if part)
        for text in (details, camera.get("host", "")):
            if text and text.strip().lower() != title.strip().lower() and text.strip().lower() not in title.lower().split():
                return text
        return ""

    def _toggle_details(self, e) -> None:
        self._details_box.visible = not self._details_box.visible
        self._refresh()

    @staticmethod
    def _details(info: dict) -> list[ft.Control]:
        """what the camera tells about itself (the hub's camera "info"), one small grey line each, only what it told:
        firmware, serial, hardware id, MAC, sensor, lens, the ONVIF services, its streams and profiles"""
        lines: list[tuple[str, str]] = []
        for key, label in (("firmware", "Firmware"), ("serial", "Serial"), ("hardware_id", "Hardware ID"), ("mac", "MAC")):
            if info.get(key):
                lines.append((label, str(info[key])))
        for source in info.get("sources") or []:
            size = CameraDialog._size(source)
            if size or source.get("fps"):
                lines.append(("Sensor", ", ".join(part for part in (size, f"{source['fps']:g} fps" if source.get("fps") else "") if part)))
            if source.get("lens"):
                lines.append(("Lens", ", ".join(f"{focal:g} mm" for focal in source["lens"])))
        if info.get("capabilities"):
            lines.append(("ONVIF", ", ".join(str(name) for name in info["capabilities"])))
        for stream in info.get("streams") or []:
            lines.append((str(stream.get("kind", "stream")).capitalize(), CameraDialog._stream_text(stream)))
        for profile in info.get("profiles") or []:
            extra = [f"{profile['fps']:g} fps" if profile.get("fps") else "",
                     f"{profile['bitrate']} kbit/s" if profile.get("bitrate") else "",
                     f"audio {profile['audio']}" if profile.get("audio") else "",
                     "audio out" if profile.get("audio_output") else "", "PTZ" if profile.get("ptz") else ""]
            text = ", ".join(part for part in (CameraDialog._stream_text(profile, audio=False), *extra) if part)
            if text:
                lines.append((f"Profile {profile.get('name', '')}".strip(), text))
        grey = dict(size=12, color=ft.Colors.GREY_500)
        return [ft.Row([ft.Text(label, width=110, **grey), ft.Text(value, expand=True, selectable=True, **grey)],
                       spacing=8, vertical_alignment=ft.CrossAxisAlignment.START) for label, value in lines if value]

    @staticmethod
    def _size(stream: dict) -> str:
        return f"{stream['width']}x{stream['height']}" if stream.get("width") and stream.get("height") else ""

    @staticmethod
    def _stream_text(stream: dict, audio: bool = True) -> str:
        parts = [str(stream.get("codec", "")), CameraDialog._size(stream)]
        if audio and stream.get("audio"):
            parts.append(f"audio {stream['audio']}")
        return " ".join(part for part in parts if part)

    def _feed_card(self) -> ft.Container:
        """the feed interruption settings in a card as wide as the dialog: the switch, then two fields of the same width in a row"""
        settings = self._settings
        def field(label: str, value: str, hint: str) -> ft.TextField:
            return ft.TextField(label=label, value=value, helper=hint, dense=True, expand=True, max_length=8, counter="",
                                keyboard_type=ft.KeyboardType.NUMBER)
        self._feed_enabled = ft.Switch(label=t("camera_dialog.alert_picture_lost"), value=bool(settings[self.FEED + "enabled"]))
        self._feed_grace = field("Escalate after (min)", f"{settings[self.FEED + 'grace_seconds'] / 60:g}", "becomes camera down")
        self._feed_black = field("Black level (0-50)", str(settings[self.FEED + "black_threshold"]), "0: only a lost stream")
        return ft.Container(
            ft.Column([ft.Text(t("camera_dialog.feed_interruption"), weight=ft.FontWeight.BOLD),
                       ft.Text(t("camera_dialog.feed_interruption_hint"), size=12, color=ft.Colors.GREY_500),
                       self._feed_enabled,
                       ft.Row([self._feed_grace, self._feed_black], spacing=12, vertical_alignment=ft.CrossAxisAlignment.START)],
                      tight=True, spacing=10),
            padding=12, border=ft.Border.all(1, ft.Colors.GREY_700), border_radius=8)

    def _detection_card(self) -> ft.Container:
        """what the events keep, the detectors and the sound, in a card as wide as the dialog"""
        settings = self._settings
        self._log_mode = ft.SegmentedButton(segments=[ft.Segment(key, label=text) for key, text in self.LOG_MODES.items()],
                                            selected=[settings["log_mode"]], show_selected_icon=False)
        self._detectors = {name: ft.Checkbox(label=label, value=bool(settings[f"{name}_enabled"]), on_change=self._detectors_changed)
                           for name, label in self.DETECTORS.items()}
        self._audio = ft.Switch(label=t("camera_dialog.listen_sounds"), value=bool(settings["audio_enabled"]), on_change=self._audio_changed)
        self._sounds = {name: ft.Checkbox(label=label, value=bool(settings[f"{name}_enabled"]))
                        for name, label in self.SOUNDS.items()}
        self._detectors_changed(None)
        self._audio_changed(None)
        grey = dict(size=12, color=ft.Colors.GREY_500)
        return ft.Container(
            ft.Column([ft.Text(t("camera_dialog.detection"), weight=ft.FontWeight.BOLD),
                       ft.Text(t("camera_dialog.events_keep"), **grey), self._log_mode,
                       ft.Text(t("camera_dialog.looks_for"), **grey),
                       ft.Row(list(self._detectors.values()), wrap=True, spacing=4, run_spacing=0),
                       *([self._smoke_slider(settings)] if "smoke_threshold" in settings else []),
                       *([self._fps_slider(settings)] if "recording_fps" in settings else []),
                       *([self._detect_slider(settings)] if "detection_ms" in settings else []),
                       self._audio,
                       ft.Row(list(self._sounds.values()), wrap=True, spacing=4, run_spacing=0)],
                      tight=True, spacing=8),
            padding=12, border=ft.Border.all(1, self.CARD_BORDER), border_radius=8)

    def _smoke_slider(self, settings: dict) -> ft.Row:
        """from which percentage smoke is an event: a slider from SMOKE_RANGE, the percentage beside it. a value stored
        outside the range (the hub takes 0 to 100) widens it, so it stays as it is"""
        value = int(settings["smoke_threshold"])
        low, high = min(self.SMOKE_RANGE[0], value), max(self.SMOKE_RANGE[1], value)
        self._smoke = ft.Slider(min=low, max=high, divisions=high - low, value=value, label="{value}%", expand=True,
                                round=0, on_change=self._smoke_changed)
        self._smoke_changed(None)
        return ft.Row([self._smoke_label, self._smoke], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER)

    def _fps_slider(self, settings: dict) -> ft.Row:
        """#302 how many frames a second its clips keep: a slider from FPS_RANGE"""
        value = int(settings["recording_fps"])
        low, high = min(self.FPS_RANGE[0], value), max(self.FPS_RANGE[1], value)
        self._fps = ft.Slider(min=low, max=high, divisions=high - low, value=value, label="{value} fps", expand=True,
                              round=0, on_change=self._fps_changed)
        self._fps_label = ft.Text("", size=12, color=ft.Colors.GREY_500)
        self._fps_changed(None)
        return ft.Row([self._fps_label, self._fps], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER)

    def _detect_slider(self, settings: dict) -> ft.Row:
        """#302 every how many seconds people and fire are looked for: a slider from DETECT_RANGE, in half seconds"""
        value = int(settings["detection_ms"]) / 1000
        low, high = min(self.DETECT_RANGE[0], value), max(self.DETECT_RANGE[1], value)
        self._detect = ft.Slider(min=low, max=high, divisions=round((high - low) * 2), value=value, label="{value} s",
                                 expand=True, on_change=self._detect_changed)
        self._detect_label = ft.Text("", size=12, color=ft.Colors.GREY_500)
        self._detect_changed(None)
        return ft.Row([self._detect_label, self._detect], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER)

    def _fps_changed(self, e) -> None:
        self._fps_label.value = t("camera_dialog.record_fps", fps=round(self._fps.value))
        self._refresh()

    def _detect_changed(self, e) -> None:
        seconds = round(self._detect.value * 2) / 2
        self._detect_label.value = t("camera_dialog.detect_every", sec=f"{seconds:g}")
        self._refresh()

    def recording_fps_slider(self) -> ft.Slider | None:
        return self._fps

    def detection_slider(self) -> ft.Slider | None:
        return self._detect

    def _zones_card(self) -> ft.Container:
        self._fill_zones()
        return ft.Container(
            ft.Column([ft.Row([ft.Text(t("camera_dialog.ignore_zones"), weight=ft.FontWeight.BOLD), ft.Container(expand=True),
                               ft.TextButton(t("camera_dialog.add_zone"), icon=ft.Icons.ADD, on_click=self._add_zone_clicked)]),
                       ft.Text(t("camera_dialog.ignore_zones_hint"), size=12, color=ft.Colors.GREY_500),
                       self._zone_list], tight=True, spacing=6),
            padding=12, border=ft.Border.all(1, self.CARD_BORDER), border_radius=8)

    def zones(self) -> list[dict]:
        return [dict(zone) for zone in self._zones]

    def zone_rows(self) -> list[ft.Control]:
        return list(self._zone_list.controls)

    def add_zone(self, zone: dict) -> None:
        """a new zone (CameraZoneDialog), kept with Save"""
        self._zones.append(dict(zone))
        self._fill_zones()
        self._refresh()

    def remove_zone(self, index: int) -> None:
        if 0 <= index < len(self._zones):
            self._zones.pop(index)
            self._fill_zones()
            self._refresh()

    def _fill_zones(self) -> None:
        """one row per zone: privacy (an eye crossed out) or not, its name, what it ignores, its remove button"""
        rows: list[ft.Control] = []
        for index, zone in enumerate(self._zones):
            privacy = bool(zone.get("mask_snapshot"))
            rows.append(ft.Row([
                ft.Icon(ft.Icons.VISIBILITY_OFF if privacy else ft.Icons.CROP_FREE, size=18,
                        tooltip=t("camera_dialog.blacked_out") if privacy else None),
                ft.Text(zone.get("name") or f"Zone {index + 1}", expand=True, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                ft.Text(CameraZoneDialog.SCOPES.get(zone.get("scope", "all"), zone.get("scope", "")), size=12, color=ft.Colors.GREY_500),
                ft.IconButton(ft.Icons.DELETE_OUTLINE, tooltip=t("camera_dialog.remove_zone"), icon_size=18,
                              on_click=lambda e, i=index: self.remove_zone(i)),
            ], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER))
        self._zone_list.controls = rows or [ft.Text(t("camera_dialog.none_yet"), size=12, color=ft.Colors.GREY_500)]

    def _smoke_changed(self, e) -> None:
        self._smoke_label.value = t("camera_dialog.smoke_from", pct=round(self._smoke.value))
        self._refresh()

    def smoke_slider(self) -> ft.Slider | None:
        return self._smoke

    def _detectors_changed(self, e) -> None:
        """faces are looked for in the people only, the smoke threshold matters while fire is looked for"""
        self._detectors["face"].disabled = not self._detectors["person"].value
        if self._smoke is not None:
            self._smoke.disabled = not self._detectors["fire"].value
        self._refresh()

    def _audio_changed(self, e) -> None:
        for box in self._sounds.values():
            box.disabled = not self._audio.value
        self._refresh()

    async def _zone_added(self, zone: dict) -> None:
        self.add_zone(zone)

    def _add_zone_clicked(self, e) -> None:
        self.page.show_dialog(CameraZoneDialog(self._zone_added, self._snapshot))

    def flip_switch(self) -> ft.Switch | None:
        return self._flip

    def did_mount(self):
        super().did_mount()
        if self._flip is not None and self._read_flip is not None:
            self.page.run_task(self._show_camera_flip)

    async def _show_camera_flip(self) -> None:
        """the switch shows whether the camera turns its picture by 180 degrees itself, as the camera says"""
        flipped = await self._read_flip()
        if flipped is not None and self._flip is not None and not self._flip_touched:
            self._settings["flip_upside_down"] = bool(flipped)
            self._flip.value = bool(flipped)
            self._refresh()

    async def _flip_changed(self, e) -> None:
        """the upside down flip is kept at once. not taken: the switch goes back"""
        self._flip_touched = True
        flipped = bool(self._flip.value)
        if await self._on_flip(flipped):
            self._settings["flip_upside_down"] = flipped
        else:
            self._flip.value = bool(self._settings["flip_upside_down"])
            self._refresh()

    def _refresh(self) -> None:
        try:
            self.update()
        except (RuntimeError, AttributeError):
            pass        # not shown (yet)

    @staticmethod
    def _number(field: ft.TextField, low: float, high: float) -> float | None:
        """what the field says (a comma is a decimal point), None when it is no number or outside low and high: then the
        field shows why"""
        try:
            value = float(field.value.strip().replace(",", "."))
        except ValueError:
            field.error_text = t("camera_dialog.not_a_number")
            return None
        if not low <= value <= high:
            field.error_text = t("camera_dialog.range_error", low=f"{low:g}", high=f"{high:g}")
            return None
        field.error_text = None
        return value

    def _numbers(self) -> tuple[float | None, float | None]:
        """the feed card's escalate (minutes) and black level, None for one that is not valid (shown on the field).
        (None, None) for a camera without settings"""
        if not self._settings:
            return None, None
        return (self._number(self._feed_grace, 0, self.MAX_GRACE_MINUTES),
                self._number(self._feed_black, 0, self.MAX_BLACK_LEVEL))

    def valid(self) -> bool:
        """whether every field can be saved: the numbers of the feed card. a field that is not shows why"""
        if not self._settings:
            return True
        grace, black = self._numbers()
        return grace is not None and black is not None

    def settings(self) -> dict:
        """the settings as they stand in the card (the hub's names), {} for a camera without any"""
        if not self._settings:
            return {}
        old, feed = self._settings, self.FEED
        grace, black = self._numbers()      # not valid: as it was, Save does not get here then (valid())
        settings = {feed + "enabled": bool(self._feed_enabled.value),
                    feed + "grace_seconds": old[feed + "grace_seconds"] if grace is None else round(grace * 60),
                    feed + "black_threshold": old[feed + "black_threshold"] if black is None else round(black)}
        if self._flip is not None:
            settings["flip_upside_down"] = bool(self._flip.value)
        if self._log_mode is not None:
            settings["log_mode"] = (list(self._log_mode.selected or []) or [old["log_mode"]])[0]
            settings.update({f"{name}_enabled": bool(box.value) for name, box in {**self._detectors, **self._sounds}.items()})
            settings["audio_enabled"] = bool(self._audio.value)
            settings["ignore_zones"] = self.zones()
            if self._smoke is not None:
                settings["smoke_threshold"] = round(self._smoke.value)
            if self._fps is not None:
                settings["recording_fps"] = round(self._fps.value)
            if self._detect is not None:
                settings["detection_ms"] = round(round(self._detect.value * 2) / 2 * 1000)
        return settings

    def changes(self) -> dict:
        """what the user changed: label always, enabled when toggled, the login only when typed, the settings that differ"""
        changes = {"label": self._label.value.strip()}
        if bool(self._enabled.value) != self._was_enabled:
            changes["enabled"] = bool(self._enabled.value)
        if self._username.value or self._password.value:
            changes.update(username=self._username.value, password=self._password.value)
        if self._cloud_password is not None and self._cloud_password.value:
            changes["cloud_password"] = self._cloud_password.value
        settings = {key: value for key, value in self.settings().items() if value != self._settings[key]}
        if settings:
            changes["settings"] = settings
        return changes

    def _close(self):
        self.open = False
        self.update()

    async def _save(self, e):
        if not self.valid():        # stays open, sends nothing: the field says why
            self._refresh()
            return
        changes = self.changes()
        self._close()
        await self._on_save(changes)

    async def _delete(self, e):
        self._close()
        await self._on_delete()
