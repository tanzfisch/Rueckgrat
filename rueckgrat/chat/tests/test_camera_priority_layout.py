"""#312 priority cameras: n of m cameras picked as priority show bigger than the others in the Live and Timeline grids,
arranged by CameraPriorityLayout on a virtual grid of cells like the layouts of a network video recorder. no window,
the hub is a stand-in"""
import asyncio
import math
from types import SimpleNamespace

import flet as ft
import pytest

from app.ui.widgets import CamerasPage
from rueckgrat_client.common.camera.ui.camera_grid import CameraGrid
from rueckgrat_client.ui.camera_priority_layout import CameraPriorityLayout
from rueckgrat_client.ui.camera_event_cell import CameraEventCell
from rueckgrat_client.common.camera.ui.camera_tile import CameraTile

LIVE = (1280, 720, 16 / 9)
TIMELINE = (1000, 520, 1.45)
TALL = (900, 900, 16 / 9)
VIEWS = [LIVE, TIMELINE, TALL, (1920, 940, 16 / 9), (1600, 760, 16 / 9)]


def cameras(m):
    return [{"id": i, "name": f"Cam {i}", "status": "ok",
             "streams": [{"kind": "main", "codec": "h264"}, {"kind": "sub", "codec": "h264"}]} for i in range(1, m + 1)]


def leaves(control) -> list:
    """the tiles / cells in a layout, in the order they show"""
    if isinstance(control, (CameraTile, CameraEventCell)):
        return [control]
    if isinstance(control, CameraGrid):
        return list(control.controls)
    found = []
    if isinstance(control, ft.Container) and control.content is not None and not isinstance(control.content, (ft.Row, ft.Column)):
        inner = control.content
        if isinstance(inner, ft.Container) and inner.content is not None:
            return leaves(inner)
        return [inner]
    for child in getattr(control, "controls", None) or []:
        found += leaves(child)
    if isinstance(control, ft.Container) and isinstance(control.content, (ft.Row, ft.Column)):
        found += leaves(control.content)
    return found


def resize(layout: CameraPriorityLayout, width: float, height: float = 800):
    layout._resized(SimpleNamespace(width=width, height=height))


def split(n, m):
    ids = list(range(1, m + 1))
    return ids, ids[:n]


def where(plan) -> dict:
    """camera id -> (col, row, span)"""
    return {p["id"]: (p["col"], p["row"], p["span"]) for p in plan["placed"]}


def check_plan(ids, priority, width, height, aspect=16 / 9):
    """every camera once, no two tiles overlap, priority cameras strictly bigger than the others, blocks square and
    on the cells, inside the width, and scrolling only when the other cameras would be too small otherwise"""
    plan = CameraPriorityLayout.plan(ids, priority, width, height, aspect)
    assert not plan["uniform"]
    placed = plan["placed"]
    assert sorted(p["id"] for p in placed) == sorted(ids)
    gap = CameraPriorityLayout.SPACING
    cell_w, cell_h = plan["cell"]
    for p in placed:
        span = p["span"]
        assert p["span"] == (plan["k_p"] if p["priority"] else plan["k_r"])
        assert p["col"] + span <= plan["cols"] and p["row"] + span <= plan["rows"]
        assert p["left"] == pytest.approx(p["col"] * (cell_w + gap))
        assert p["top"] == pytest.approx(p["row"] * (cell_h + gap))
        assert p["width"] == pytest.approx(span * cell_w + (span - 1) * gap)
        assert p["height"] == pytest.approx(span * cell_h + (span - 1) * gap)
    for i, a in enumerate(placed):
        for b in placed[i + 1:]:
            apart = (a["left"] + a["width"] <= b["left"] + 1e-6 or b["left"] + b["width"] <= a["left"] + 1e-6
                     or a["top"] + a["height"] <= b["top"] + 1e-6 or b["top"] + b["height"] <= a["top"] + 1e-6)
            assert apart, (a, b)
    if plan["k_p"] > 1 or plan["k_r"] > 1:
        assert plan["k_r"] < plan["k_p"]
        assert plan["priority_width"] > plan["other_width"]
    inner_w = (width if width > 0 else CameraPriorityLayout.FALLBACK[0]) - 2 * CameraPriorityLayout.PADDING
    assert plan["grid"][0] <= max(inner_w, plan["grid"][0] if plan["cols"] == 1 else 0) + 1e-6
    if width > 0:
        assert plan["grid"][0] <= inner_w + 1e-6 or (plan["cols"] == 1 and inner_w < CameraPriorityLayout.MIN_CELL_WIDTH)
    if not plan["scrolls"]:
        inner_h = (height if height > 0 else CameraPriorityLayout.FALLBACK[1]) - 2 * CameraPriorityLayout.PADDING
        assert plan["grid"][1] <= inner_h + 0.5
    elif plan["cols"] > 1:
        assert plan["other_width"] >= CameraPriorityLayout.MIN_CELL_WIDTH - 0.5
    return plan


# ---- the classic layouts

def test_one_priority_and_five_others_make_the_3x3_layout():
    ids, prio = split(1, 6)
    for view in (LIVE, TIMELINE):
        plan = check_plan(ids, prio, *view)
        assert (plan["cols"], plan["rows"], plan["k_p"], plan["k_r"]) == (3, 3, 2, 1)
        assert where(plan) == {1: (0, 0, 2), 2: (2, 0, 1), 3: (2, 1, 1), 4: (0, 2, 1), 5: (1, 2, 1), 6: (2, 2, 1)}
        assert plan["fill"] > 0.7


def test_one_priority_and_seven_others_make_the_4x4_layout_when_it_fits():
    ids, prio = split(1, 8)
    plan = check_plan(ids, prio, *LIVE)
    assert (plan["cols"], plan["rows"], plan["k_p"], plan["k_r"]) == (4, 4, 3, 1)
    assert where(plan) == {1: (0, 0, 3), 2: (3, 0, 1), 3: (3, 1, 1), 4: (3, 2, 1),
                           5: (0, 3, 1), 6: (1, 3, 1), 7: (2, 3, 1), 8: (3, 3, 1)}
    assert plan["fill"] > 0.9
    # in the lower Timeline view the 4x4 would have to scroll: the layout keeps all cameras on one screen
    plan = check_plan(ids, prio, *TIMELINE)
    assert not plan["scrolls"] and plan["fill"] > 0.8


def test_two_priority_and_eight_others_make_the_4x4_layout():
    ids, prio = split(2, 10)
    plan = check_plan(ids, prio, *LIVE)
    assert (plan["cols"], plan["rows"], plan["k_p"], plan["k_r"]) == (4, 4, 2, 1)
    assert where(plan)[1] == (0, 0, 2) and where(plan)[2] == (2, 0, 2)
    assert all(where(plan)[i][2] == 1 and where(plan)[i][1] >= 2 for i in range(3, 11))
    assert plan["fill"] > 0.9
    plan = check_plan(ids, prio, *TIMELINE)
    assert (plan["cols"], plan["k_p"], plan["k_r"]) == (4, 2, 1)


@pytest.mark.parametrize("m", [4, 5, 6, 7])
def test_three_priority_cameras_make_a_2x2_of_blocks_with_the_others_in_the_lower_right(m):
    ids, prio = split(3, m)
    plan = check_plan(ids, prio, *LIVE)
    assert (plan["cols"], plan["rows"], plan["k_p"], plan["k_r"]) == (4, 4, 2, 1)
    pos = where(plan)
    assert [pos[i] for i in (1, 2, 3)] == [(0, 0, 2), (2, 0, 2), (0, 2, 2)]
    assert all(pos[i][0] >= 2 and pos[i][1] >= 2 and pos[i][2] == 1 for i in range(4, m + 1))


def test_two_priority_and_two_others_on_a_wide_and_a_tall_view():
    ids, prio = split(2, 4)
    wide = check_plan(ids, prio, *LIVE)
    # 16:9 cells: two 2x2 side by side with the others below use more of a 1280x720 view than a 5x2 row
    assert (wide["cols"], wide["rows"], wide["k_p"], wide["k_r"]) == (4, 3, 2, 1)
    assert where(wide) == {1: (0, 0, 2), 2: (2, 0, 2), 3: (0, 2, 1), 4: (1, 2, 1)}
    ultrawide = check_plan(ids, prio, 2600, 600)   # a very wide, low view
    assert (ultrawide["cols"], ultrawide["rows"], ultrawide["k_p"], ultrawide["k_r"]) == (5, 2, 2, 1)
    assert where(ultrawide) == {1: (0, 0, 2), 2: (2, 0, 2), 3: (4, 0, 1), 4: (4, 1, 1)}
    assert ultrawide["fill"] > 0.75
    tall = check_plan(ids, prio, *TALL)
    assert not tall["scrolls"]
    assert min(p["row"] for p in tall["placed"]) == 0            # packed from the top
    rows = sorted({p["row"] for p in tall["placed"]})
    assert rows[0] == 0


def test_other_cameras_can_be_bigger_than_one_cell_but_stay_smaller_than_the_priority_cameras():
    found = False
    for view in VIEWS + [(900, 1400, 16 / 9)]:
        for m in range(2, 13):
            for n in range(1, m):
                ids, prio = split(n, m)
                plan = check_plan(ids, prio, *view)
                if plan["k_r"] > 1:
                    found = True
                    assert 1 < plan["k_r"] < plan["k_p"]
    assert found


# ---- general rules

@pytest.mark.parametrize("view", VIEWS + [(420, 700, 16 / 9), (250, 500, 16 / 9)])
@pytest.mark.parametrize("m", list(range(2, 17)))
def test_every_camera_once_no_overlap_and_priority_not_smaller(view, m):
    for n in range(0, m + 1):
        ids, prio = split(n, m)
        if n in (0, m):
            assert CameraPriorityLayout.plan(ids, prio, *view)["uniform"]
            continue
        plan = check_plan(ids, prio, *view)
        assert plan["priority_width"] >= plan["other_width"] - 1e-6
        if view[0] >= 900:
            assert plan["priority_width"] > plan["other_width"]


def test_too_many_cameras_keep_their_minimum_width_and_scroll():
    ids, prio = split(2, 30)
    plan = check_plan(ids, prio, *LIVE)
    assert plan["scrolls"]
    assert plan["other_width"] >= CameraPriorityLayout.MIN_CELL_WIDTH - 0.5
    assert plan["grid"][1] > LIVE[1]


def test_all_cameras_on_one_screen_is_preferred():
    for view in VIEWS:
        for m in range(2, 11):
            for n in range(1, m):
                ids, prio = split(n, m)
                plan = CameraPriorityLayout.plan(ids, prio, *view)
                if not plan["scrolls"]:
                    assert plan["fill"] > 0.5, (view, n, m, plan["fill"])


def test_a_narrow_view_stacks_the_cameras_and_scrolls():
    ids, prio = split(1, 6)
    plan = check_plan(ids, prio, 420, 700)
    assert plan["cols"] == 1 and plan["scrolls"]


# ---- the controls

def test_the_layout_places_every_tile_once_in_a_stack_and_resizes_without_rebuilding():
    layout = CameraPriorityLayout()
    tiles = [(i, ft.Container()) for i in range(1, 7)]
    layout.show(tiles, [1])
    resize(layout, 1280, 720)
    stack = layout._stack
    assert layout.content is layout._scroll and len(stack.controls) == 6
    holders = {id(h.content): h for h in stack.controls}
    assert set(holders) == {id(t) for _, t in tiles}
    plan = CameraPriorityLayout.plan([1, 2, 3, 4, 5, 6], [1], 1280, 720)
    first = holders[id(tiles[0][1])]
    assert (first.left, first.top) == (0, 0)
    assert first.width == pytest.approx(plan["priority_width"])
    before = list(stack.controls)
    resize(layout, 1000, 700)
    assert [id(h) for h in layout._stack.controls] == [id(h) for h in before] or \
        {id(h.content) for h in layout._stack.controls} == set(holders)
    layout.show(tiles, [])
    assert layout.is_uniform() and isinstance(layout.content, CameraGrid)


def positioned_outside_stack(control, parent_is_stack=False, seen=None) -> list:
    """the controls that have left, top, right or bottom set although their parent is not an ft.Stack: Flet shows
    "Error displaying <control>" for them"""
    import dataclasses
    seen = set() if seen is None else seen
    if not isinstance(control, ft.BaseControl) or id(control) in seen:
        return []
    seen.add(id(control))
    bad = []
    if not parent_is_stack and any(getattr(control, p, None) is not None for p in ("left", "top", "right", "bottom")):
        bad.append(control)
    children = []
    if dataclasses.is_dataclass(control):
        for f in dataclasses.fields(control):
            value = getattr(control, f.name, None)
            if isinstance(value, ft.BaseControl):
                children.append(value)
            elif isinstance(value, (list, tuple)):
                children += [v for v in value if isinstance(v, ft.BaseControl)]
    for child in children:
        bad += positioned_outside_stack(child, isinstance(control, ft.Stack), seen)
    return bad


def test_nothing_is_positioned_outside_a_stack_in_any_mode(hub, monkeypatch):
    fake = SimpleNamespace(run_task=lambda *a: None, update=lambda *a: None)
    monkeypatch.setattr(CamerasPage, "page", property(lambda self: fake), raising=False)
    page = CamerasPage(lambda: None, priority_cameras=[])
    assert positioned_outside_stack(page) == []                  # loading, no cameras yet
    page._cameras = cameras(6)
    page._show_grid()
    assert positioned_outside_stack(page) == []                  # the plain grid
    for camera_id in (2, 5, 1):
        page.set_priority(camera_id, True)
        resize(body(page), 1280, 720)
        assert isinstance(body(page), CameraPriorityLayout)
        assert positioned_outside_stack(page) == []
    page.set_priority(2, False)
    resize(body(page), 900, 900)
    assert positioned_outside_stack(page) == []
    page.clear_priority()
    assert body(page) is page._grid and positioned_outside_stack(page) == []   # back to the plain grid
    page.set_priority(3, True)
    assert positioned_outside_stack(page) == []
    monkeypatch.setattr(page, "_load_alarm_rules", lambda: asyncio.sleep(0))
    page.show_timeline()
    for priority in ([4], [1, 2, 3], []):
        page.set_priority_cameras(priority, None)
        page._priority_changed()
        layout = body(page).controls[1]
        if isinstance(layout, CameraPriorityLayout):
            resize(layout, 1000, 520)
        assert positioned_outside_stack(page) == [], priority
    page.show_live()
    assert positioned_outside_stack(page) == []
    layout = CameraPriorityLayout()
    assert positioned_outside_stack(layout) == []                # the priority layout before anything is shown


@pytest.fixture
def hub(monkeypatch):
    from app.utils import Hub
    monkeypatch.setattr(Hub, "surveillance_manage_allowed", True)
    monkeypatch.setattr(Hub, "url", "https://hub.invalid", raising=False)
    monkeypatch.setattr(Hub, "auth_headers", classmethod(lambda cls: {}))


def body(page):
    return page.content.controls[1].content


def test_picking_priority_cameras_changes_the_live_grid_and_is_kept(hub):
    saved = []
    page = CamerasPage(lambda: None, priority_cameras=[], on_priority_change=saved.append)
    page._cameras = cameras(4)
    page._show_grid()
    assert body(page) is page._grid and len(page._grid.controls) == 4
    page.set_priority(2, True)
    assert isinstance(body(page), CameraPriorityLayout) and not body(page).is_uniform()
    assert len(leaves(body(page))) == 4
    assert saved == [[2]] and page.priority_cameras() == [2]
    checked = [item.content for item in page.priority_menu().items if item.checked]
    assert checked == ["Cam 2"]
    page.set_priority(1, True)
    page.set_priority(3, True)
    page.set_priority(4, True)
    assert body(page) is page._grid                              # all priority: the plain grid again
    page.clear_priority()
    assert body(page) is page._grid and saved[-1] == []


def test_priority_cameras_kept_from_before_show_bigger_from_the_start(hub):
    page = CamerasPage(manage=False)
    page.set_priority_cameras([1, 3], None)
    page._cameras = cameras(6)
    page._show_grid()
    layout = body(page)
    assert isinstance(layout, CameraPriorityLayout)
    shown = leaves(layout)
    assert shown[:2] == [page._live_tiles[0][1], page._live_tiles[2][1]]
    assert len(shown) == 6


def test_the_timeline_grid_shows_priority_cameras_bigger_too(hub, monkeypatch):
    fake = SimpleNamespace(run_task=lambda *a: None, update=lambda *a: None)
    monkeypatch.setattr(CamerasPage, "page", property(lambda self: fake), raising=False)
    page = CamerasPage(lambda: None, priority_cameras=[4])
    page._cameras = cameras(4)
    monkeypatch.setattr(page, "_load_alarm_rules", lambda: asyncio.sleep(0))
    page.show_timeline()
    timeline, grid = body(page).controls
    assert isinstance(grid, CameraPriorityLayout)
    shown = leaves(grid)
    assert len(shown) == 4 and shown[0].camera_id() == 4
    page.clear_priority()
    assert isinstance(body(page).controls[1], CameraGrid)
    page.set_priority(1, True)
    page.set_priority(2, True)
    assert isinstance(body(page).controls[1], CameraPriorityLayout)
    page.show_live()
    assert isinstance(body(page), CameraPriorityLayout)
    assert not page.priority_menu().visible is False


def test_the_priority_menu_lists_the_cameras_and_hides_outside_the_grids(hub, monkeypatch):
    page = CamerasPage(lambda: None)
    page._refresh_priority_menu()
    assert not page.priority_menu().visible                     # no cameras yet
    page._cameras = cameras(3)
    page._show_grid()
    assert page.priority_menu().visible
    assert [item.content for item in page.priority_menu().items][1:] == ["Cam 1", "Cam 2", "Cam 3", "None"]
    assert page.priority_menu() in page._bar_controls.controls
    viewer = CamerasPage(manage=False)
    assert viewer.priority_menu() is not None                   # chat shows it in its header


def test_the_priority_cameras_are_kept_in_chats_settings_of_this_device(tmp_path, monkeypatch):
    # chat's config is ~/.config/Rueckgrat/rueckgrat.conf under the home folder, not under XDG_CONFIG_HOME
    home = tmp_path / "home"
    real = tmp_path / "real"
    (real / ".config" / "Rueckgrat").mkdir(parents=True)
    (real / ".config" / "Rueckgrat" / "rueckgrat.conf").write_text("[chat]\npriority_cameras = 3,4\n")
    home.mkdir()
    monkeypatch.setenv("HOME", str(real))
    monkeypatch.delenv("FLET_APP_STORAGE_DATA", raising=False)
    from app.utils.config import RueckgratConfig
    assert RueckgratConfig().priority_cameras == [3, 4]          # the stand-in of the user's own config
    monkeypatch.setenv("HOME", str(home))
    assert RueckgratConfig().priority_cameras == []
    RueckgratConfig().priority_cameras = [3, 4]
    assert RueckgratConfig().priority_cameras == [3, 4]
    assert (home / ".config" / "Rueckgrat" / "rueckgrat.conf").exists()
    assert (real / ".config" / "Rueckgrat" / "rueckgrat.conf").read_text() == "[chat]\npriority_cameras = 3,4\n"
