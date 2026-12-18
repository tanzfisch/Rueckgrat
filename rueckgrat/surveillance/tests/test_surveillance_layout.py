"""COD-95 the surveillance app's cameras page for a user who may only look at the surveillance (no Scan): its top bar
must hold only controls. a None in a Row's controls reaches Flutter, which fails to build the page and shows a grey box
for the whole window. the page is serialized the way Flet sends it to the client (ObjectPatch, MessagePack). no window"""
import msgpack

from flet.controls.base_control import BaseControl
from flet.controls.object_patch import ObjectPatch
from flet.messaging.protocol import configure_encode_object_for_msgpack

from app.ui import CamerasPage
from rueckgrat_client.ui.camera_dialog import CameraDialog
from rueckgrat_client.ui.camera_people_dialog import CameraPeopleDialog
from rueckgrat_client.ui.camera_zone_dialog import CameraZoneDialog
from rueckgrat_client.utils.hub import Hub

SETTINGS = {"feed_interrupted_enabled": True, "feed_interrupted_grace_seconds": 300, "feed_interrupted_black_threshold": 16,
            "log_mode": "images", "motion_enabled": True, "person_enabled": True, "face_enabled": True, "animal_enabled": True,
            "fire_enabled": True, "audio_enabled": False, "glass_break_enabled": True, "alarm_enabled": True,
            "barking_enabled": True, "baby_cry_enabled": True,
            "ignore_zones": [{"name": "road", "box": [0, 0, 0.3, 0.2], "scope": "motion", "mask_snapshot": False}]}


async def nothing(*a):
    pass


def sent(control):
    """what the client receives for the control tree, decoded"""
    patch, _, _ = ObjectPatch.from_diff(None, control, control_cls=BaseControl)
    data = msgpack.packb(patch.to_message(), default=configure_encode_object_for_msgpack(BaseControl))
    return msgpack.unpackb(data, raw=False, strict_map_key=False)


def holes(tree, path="") -> list[str]:
    """where a list of child controls holds None"""
    found = []
    if isinstance(tree, dict):
        for key, value in tree.items():
            if key in ("controls", "actions", "segments") and isinstance(value, list):
                found += [f"{path}.{key}[{i}]" for i, c in enumerate(value) if c is None]
            found += holes(value, f"{path}.{key}")
    elif isinstance(tree, list):
        for i, value in enumerate(tree):
            found += holes(value, f"{path}[{i}]")
    return found


def test_the_top_bar_of_a_user_who_may_only_look_holds_no_empty_place(monkeypatch):
    for allowed in (False, True):
        monkeypatch.setattr(Hub, "surveillance_manage_allowed", allowed)
        cameras = CamerasPage(lambda: None)
        bar = cameras._bar_controls          # the top bar's controls, which wrap in a narrow window
        assert None not in bar.controls and None not in cameras.content.controls[0].controls
        items = cameras._menu.items
        assert (any(item.content == "Scan" for item in items)) == allowed
        assert cameras._menu in bar.controls and any(item.content == "People" for item in items)
        assert holes(sent(cameras)) == []


def test_the_dialogs_of_the_surveillance_app_serialize_without_empty_places():
    camera = {"id": 1, "name": "Master", "label": "", "settings": dict(SETTINGS)}
    for dialog in (CameraDialog(camera, nothing, snapshot=lambda: None), CameraZoneDialog(nothing),
                   CameraPeopleDialog(Hub), CameraPeopleDialog(Hub, read_only=True)):
        assert holes(sent(dialog)) == []
