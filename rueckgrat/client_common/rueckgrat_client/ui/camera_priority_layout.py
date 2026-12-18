import math

import flet as ft

from rueckgrat_client.common.camera.ui.camera_grid import CameraGrid


class CameraPriorityLayout(ft.Container):
    """#312 the cameras in a grid in which some of them (the priority cameras, picked by the user) show bigger than the
    others, like the layouts of a network video recorder (one big picture and smaller ones around it). none or all of
    the shown cameras priority: the plain grid (CameraGrid), as before. otherwise:
    - the view is a virtual grid of cols x rows uniform cells, each cell with the camera's aspect ratio (16:9 in Live,
      the timeline's cell with its caption in Timeline)
    - a priority camera takes a square block of k_p x k_p cells, another camera a block of k_r x k_r cells with
      1 <= k_r < k_p: it can be bigger than one cell, but never as big as a priority camera. blocks line up with the
      cells, gaps included
    - the priority cameras are placed first, top left first fit, then the others fill the gaps in the same way, row by
      row. the priority cameras keep their order, and so do the others
    - of all (cols, k_p, k_r) the layout takes the one that shows all cameras without scrolling if one can, keeping the
      other cameras at least MIN_CELL_WIDTH wide. among those it takes the one whose cameras cover most of the view,
      then the bigger priority camera, then the bigger other camera. if none fits, the one that shows most cameras on
      the first screen, and the grid scrolls
    the tiles are the caller's and are only moved and resized, so a resize or a change of the priority does not start
    their streams anew"""

    SPACING = 8
    PADDING = 8
    MIN_CELL_WIDTH = 210        # another camera is at least this wide
    MAX_COLS = 12
    MAX_SPAN = 4                # the biggest block of a priority camera, 4x4 cells
    FALLBACK = (1280.0, 720.0)  # the view's size until it is laid out

    def __init__(self, aspect_ratio: float = 16 / 9, **kwargs):
        self._aspect_ratio = aspect_ratio
        self._priority: set[int] = set()
        self._items: list[tuple[int, ft.Control]] = []
        self._size = (0.0, 0.0)
        self._holders: dict[int, ft.Container] = {}
        self._stack = ft.Stack([])   # no left/top: the stack sits in a Row, and only a child of a Stack may be positioned
        self._uniform: CameraGrid | None = None
        self._scroll = ft.Column([ft.Row([self._stack], alignment=ft.MainAxisAlignment.CENTER)],
                                 scroll=ft.ScrollMode.AUTO, expand=True, spacing=0)
        super().__init__(expand=True, alignment=ft.Alignment.TOP_CENTER, padding=self.PADDING,
                         on_size_change=self._resized, **kwargs)

    # ---- what is shown

    def show(self, items: list[tuple[int, ft.Control]], priority) -> None:
        """the cameras (id, tile or cell) in their order, and the ids of the priority cameras"""
        self._items = list(items)
        self._priority = {int(p) for p in priority}
        self._arrange()

    def priority(self) -> set[int]:
        return set(self._priority)

    def is_uniform(self) -> bool:
        """the plain grid shows (none or all of the shown cameras are priority)"""
        return self._uniform is not None

    def uniform_grid(self) -> CameraGrid | None:
        return self._uniform

    def _resized(self, e) -> None:
        width = float(getattr(e, "width", 0) or 0)
        height = float(getattr(e, "height", 0) or 0)
        if width > 0 and height > 0 and (abs(width - self._size[0]) >= 1 or abs(height - self._size[1]) >= 1):
            self._size = (width, height)
            self._arrange()

    # ---- the plan

    @classmethod
    def plan(cls, ids: list[int], priority, width: float, height: float = 0, aspect_ratio: float = 16 / 9) -> dict:
        """how the cameras are arranged: {"uniform": True} for the plain grid, otherwise
        {"uniform": False, "cols", "rows", "k_p", "k_r", "cell": (w, h), "grid": (w, h), "scrolls", "fill",
         "placed": [{"id", "priority", "col", "row", "span", "left", "top", "width", "height"}],
         "priority": [ids], "others": [ids], "priority_width", "other_width"}.
        width or height 0: not laid out yet, taken as FALLBACK"""
        chosen = {int(p) for p in priority}
        big = [i for i in ids if i in chosen]
        small = [i for i in ids if i not in chosen]
        if not big or not small:
            return {"uniform": True, "placed": []}
        width = (width if width > 0 else cls.FALLBACK[0]) - 2 * cls.PADDING
        height = (height if height > 0 else cls.FALLBACK[1]) - 2 * cls.PADDING
        # a cell of the virtual grid is at least MIN_CELL_WIDTH wide (a block of k cells is then at least that wide).
        # only a view too narrow for that takes the best it can: smaller cells, or one column of equal cameras
        best = cls._search(big, small, width, height, aspect_ratio, strict=True, min_cell=True)
        if best is None:    # too narrow for a bigger priority block: equal cameras, cells still at their minimum
            best = cls._search(big, small, width, height, aspect_ratio, strict=False, min_cell=True)
        if best is None:    # narrower than one cell: as is
            best = cls._search(big, small, width, height, aspect_ratio, strict=False, min_cell=False)
        plan = best[1]
        plan.update({"uniform": False, "priority": big, "others": small})
        return plan

    @classmethod
    def _search(cls, big, small, width, height, aspect_ratio, strict: bool, min_cell: bool) -> tuple | None:
        """the best (score, plan) over all (cols, k_p, k_r). strict: cells at least MIN_CELL_WIDTH wide and another
        camera smaller than a priority camera. otherwise (a very narrow view) smaller cells and equal cameras too"""
        best = None
        for cols in range(1, cls.MAX_COLS + 1):
            full_w = (width - (cols - 1) * cls.SPACING) / cols
            if full_w <= 0:
                break
            if min_cell and cols > 1 and full_w < cls.MIN_CELL_WIDTH - 0.5:
                continue
            for k_p in range(1, min(cols, cls.MAX_SPAN) + 1):
                sizes = range(1, k_p) if strict else range(1, k_p + 1)
                for k_r in sizes:     # another camera is smaller than a priority camera
                    candidate = cls._candidate(cols, k_p, k_r, big, small, full_w, width, height, aspect_ratio)
                    if min_cell and cols > 1 and candidate is not None \
                            and candidate[1]["cell"][0] < cls.MIN_CELL_WIDTH - 0.5:
                        candidate = None    # the cells were shrunk to fit the height: a cell stays at least that wide
                    if candidate is not None and (best is None or candidate[0] > best[0]):
                        best = candidate
        return best

    @classmethod
    def _candidate(cls, cols, k_p, k_r, big, small, full_w, width, height, aspect) -> tuple | None:
        placed, rows = cls._place(cols, [(i, k_p, True) for i in big] + [(i, k_r, False) for i in small])
        gap = cls.SPACING
        # the cells as wide as the width allows, or smaller when the rows then fit the height
        cell_w = full_w
        fit_h = ((height - (rows - 1) * gap) / rows) * aspect
        if fit_h < cell_w:
            cell_w = fit_h
        scrolls = False
        if k_r * cell_w + (k_r - 1) * gap < cls.MIN_CELL_WIDTH:
            # the other cameras would be too small: keep them at their minimum width and scroll
            cell_w = (cls.MIN_CELL_WIDTH - (k_r - 1) * gap) / k_r
            if cell_w > full_w:
                return None         # not even at the full width
            scrolls = True
        cell_h = cell_w / aspect
        grid_h = rows * cell_h + (rows - 1) * gap
        if grid_h > height + 0.5:
            scrolls = True
        grid_w = cols * cell_w + (cols - 1) * gap
        visible_area, visible_count = 0.0, 0
        for p in placed:
            left = p["col"] * (cell_w + gap)
            top = p["row"] * (cell_h + gap)
            w = p["span"] * cell_w + (p["span"] - 1) * gap
            h = p["span"] * cell_h + (p["span"] - 1) * gap
            p.update({"left": left, "top": top, "width": w, "height": h})
            shown_h = max(0.0, min(top + h, height) - top)
            visible_area += w * shown_h
            if shown_h >= h - 0.5:
                visible_count += 1
        fill = visible_area / (width * height) if width > 0 and height > 0 else 0.0
        p_w = k_p * cell_w + (k_p - 1) * gap
        r_w = k_r * cell_w + (k_r - 1) * gap
        all_visible = not scrolls
        score = (1 if all_visible else 0, visible_count if not all_visible else 0, round(fill, 4),
                 round(p_w, 2), round(r_w, 2))
        plan = {"cols": cols, "rows": rows, "k_p": k_p, "k_r": k_r, "cell": (cell_w, cell_h),
                "grid": (grid_w, grid_h), "scrolls": scrolls, "fill": fill, "placed": placed,
                "priority_width": p_w, "other_width": r_w}
        return score, plan

    @staticmethod
    def _place(cols: int, blocks: list[tuple[int, int, bool]]) -> tuple[list[dict], int]:
        """first fit, top left first: each block (id, span, priority) at the first free place, scanning rows from the
        top and columns from the left"""
        occupied: set[tuple[int, int]] = set()
        placed = []
        rows = 0
        for camera_id, span, is_priority in blocks:
            row = 0
            while True:
                done = False
                for col in range(0, cols - span + 1):
                    if all((row + dr, col + dc) not in occupied for dr in range(span) for dc in range(span)):
                        for dr in range(span):
                            for dc in range(span):
                                occupied.add((row + dr, col + dc))
                        placed.append({"id": camera_id, "priority": is_priority, "col": col, "row": row, "span": span})
                        rows = max(rows, row + span)
                        done = True
                        break
                if done:
                    break
                row += 1
        return placed, rows

    @classmethod
    def widths(cls, ids: list[int], priority, width: float, height: float = 0, aspect_ratio: float = 16 / 9) -> tuple[float, float]:
        """(width of a priority camera, width of another camera) for the plan"""
        plan = cls.plan(ids, priority, width, height, aspect_ratio)
        if plan["uniform"]:
            return 0.0, 0.0
        return plan["priority_width"], plan["other_width"]

    # ---- building

    def _arrange(self) -> None:
        ids = [i for i, _ in self._items]
        plan = self.plan(ids, self._priority, *self._size, self._aspect_ratio)
        if plan["uniform"]:
            self._uniform = CameraGrid(aspect_ratio=self._aspect_ratio)
            self._uniform.controls = [c for _, c in self._items]
            self._holders = {}
            self.content = self._uniform
            self.padding = 0
        else:
            self._uniform = None
            self.padding = self.PADDING
            by_id = dict(self._items)
            holders = {}
            for p in plan["placed"]:
                holder = self._holders.get(p["id"])
                if holder is None or holder.content is not by_id[p["id"]]:
                    holder = ft.Container(by_id[p["id"]])
                holder.left, holder.top, holder.width, holder.height = p["left"], p["top"], p["width"], p["height"]
                holders[p["id"]] = holder
            self._holders = holders
            self._stack.controls = [holders[p["id"]] for p in plan["placed"]]
            self._stack.width, self._stack.height = plan["grid"]
            self.content = self._scroll
        try:
            self.update()
        except RuntimeError:
            pass    # not on a page yet
