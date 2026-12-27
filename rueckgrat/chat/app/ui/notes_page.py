import asyncio

import flet as ft
from rueckgrat_client.common.i18n import t
from app.ui import theme

from app.ui import BasePage
from app.ui.widgets import Header, MessageBox, SideMenu
from app.utils import Hub
from rueckgrat_client.common import get_logger

logger = get_logger()

SAVE_DELAY = 0.8        # seconds after the last change of a text before it is saved (no Save button)
SEARCH_DELAY = 0.4
ALL = "all"
KINDS = ("note", "list", "bookmark")


def _update(control: ft.Control):
    try:
        control.update()
    except RuntimeError:
        pass  # not on the page (anymore)


class NotesPage(BasePage):
    """#289 the Notes panel: the user's notes, checklists and bookmarks of all contacts (the notes tool, /notes).
    filter by kind and contact, search, make a note or a list, edit titles, texts and tags, add, tick, rename and remove
    checklist items, delete entries. every change saves itself shortly after it was made"""

    def __init__(self, navigator):
        super().__init__(navigator)
        self._header = Header(navigator, selected_contact=False)
        self._header.on_go_back = self.on_go_back
        self._kind = ALL
        self._contact_id = None
        self._contacts: list[dict] = []
        self._entries: list[dict] = []
        self._pending: dict[tuple, tuple] = {}      # (note id, item id or None, field) -> (entry, value): changed, not saved yet
        self._save_gen = 0
        self._search_gen = 0
        self._search = ft.TextField(hint_text=t("notes.search"), prefix_icon=ft.Icons.SEARCH, dense=True, expand=True,
                                    on_change=self._search_changed, **theme.STYLES["field"])
        self._kinds = ft.SegmentedButton(
            segments=[ft.Segment(ALL, label=t("notes.all")), ft.Segment("note", label=t("notes.notes")),
                      ft.Segment("list", label=t("notes.lists")), ft.Segment("bookmark", label=t("notes.bookmarks"))],
            selected=[ALL], show_selected_icon=False, on_change=self._kind_changed)
        self._contact = ft.Dropdown(label=t("notes.contact"), dense=True, width=200, on_select=self._contact_changed,
                                    **{k: v for k, v in theme.STYLES["field"].items() if k not in ("dense",)})
        self._status = ft.Text("", color=theme.TEXT_DIM, size=12)
        self._list_view = ft.ListView(expand=True, spacing=8)
        filters = ft.Row([self._search, self._contact], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        buttons = ft.Row([
            ft.TextButton(t("notes.new_note"), icon=ft.Icons.NOTE_ADD_OUTLINED, on_click=lambda e: self.create("note"),
                          style=theme.STYLES["button"]["style"]),
            ft.TextButton(t("notes.new_list"), icon=ft.Icons.CHECKLIST, on_click=lambda e: self.create("list"),
                          style=theme.STYLES["button"]["style"]),
            ft.Container(expand=True),
            ft.IconButton(icon=ft.Icons.REFRESH, tooltip=t("common.refresh"), on_click=lambda e: self.load()),
        ], spacing=8)
        self._side_menu = SideMenu(ft.Container(
            expand=True,
            margin=20,
            content=ft.Column(expand=True, spacing=8, controls=[
                self._header, filters, ft.Row([self._kinds], scroll=ft.ScrollMode.AUTO), buttons, self._status, self._list_view]),
        ), build=lambda: self._header.tools_menu("notes"), on_shown=lambda shown: self._header.show_tools_button(not shown))
        self.controls = [self._side_menu]

    def on_go_back(self, e=None):
        self.navigator.back()

    def on_enter(self, **kwargs):
        self._side_menu.attach()
        self._load_contacts()
        self.load()

    def on_leave(self):
        self._side_menu.detach()
        self.flush()

    # ------------------------------------------------------------ loading

    def _load_contacts(self):
        self._contacts = Hub.get_contacts() or []
        self._contact.options = [ft.DropdownOption(key="", text=t("notes.all_contacts"))] + [
            ft.DropdownOption(key=str(c["id"]), text=c["name"]) for c in self._contacts]
        self._contact.value = str(self._contact_id) if self._contact_id else ""
        _update(self._contact)

    def load(self):
        kind = None if self._kind == ALL else self._kind
        entries, error = Hub.get_notes(self._contact_id, kind, (self._search.value or "").strip() or None)
        if entries is None:
            self._status.value = error or t("notes.load_error")
            entries = []
        else:
            self._status.value = t("notes.count", count=len(entries)) if entries else t("notes.empty")
        self._entries = entries
        self._list_view.controls = [self._card(entry) for entry in entries]
        _update(self._status)
        _update(self._list_view)

    def _kind_changed(self, e):
        selected = list(self._kinds.selected or [ALL])
        self._kind = selected[0] if selected else ALL
        self.flush()
        self.load()

    def _contact_changed(self, e):
        value = self._contact.value
        self._contact_id = int(value) if value else None
        self.flush()
        self.load()

    def _search_changed(self, e):
        self._search_gen += 1
        self.page.run_task(self._search_later, self._search_gen)

    async def _search_later(self, gen: int):
        await asyncio.sleep(SEARCH_DELAY)
        if gen == self._search_gen:
            self.load()

    # ------------------------------------------------------------ saving

    def _changed(self, entry: dict, field: str, value, item_id: int | None = None):
        """a text changed: saved SAVE_DELAY after the last change"""
        self._pending[(entry["id"], item_id, field)] = (entry, value)
        self._save_gen += 1
        self.page.run_task(self._save_later, self._save_gen)

    async def _save_later(self, gen: int):
        await asyncio.sleep(SAVE_DELAY)
        if gen == self._save_gen:
            self.flush()

    def flush(self):
        """saves every changed text now"""
        pending, self._pending = self._pending, {}
        notes: dict[int, dict] = {}
        for (note_id, item_id, field), (entry, value) in pending.items():
            if item_id is None:
                notes.setdefault(note_id, {})[field] = value
            elif str(value or "").strip():
                _, error = Hub.edit_note_item(note_id, item_id, text=str(value).strip())
                if error:
                    self._failed(error)
        for note_id, changes in notes.items():
            _, error = Hub.edit_note(note_id, **changes)
            if error:
                self._failed(error)

    def _failed(self, error: str):
        self._status.value = t("notes.not_saved", error=error)
        _update(self._status)

    # ------------------------------------------------------------ creating and deleting

    def _new_contact_id(self) -> int | None:
        if self._contact_id:
            return self._contact_id
        return self._contacts[0]["id"] if self._contacts else None

    def create(self, kind: str):
        self.flush()
        contact_id = self._new_contact_id()
        if contact_id is None:
            self._status.value = t("notes.no_contact")
            _update(self._status)
            return
        title = t("notes.untitled_list") if kind == "list" else t("notes.untitled_note")
        created, error = Hub.create_note(contact_id, kind, title=title)
        if created is None:
            self._failed(error or "")
            return
        if self._kind not in (ALL, kind):
            self._kind = kind
            self._kinds.selected = [kind]
            _update(self._kinds)
        self._search.value = ""
        self.load()

    def confirm_delete(self, entry: dict):
        def delete():
            self._pending = {key: value for key, value in self._pending.items() if key[0] != entry["id"]}
            error = Hub.delete_note(entry["id"])
            if error:
                MessageBox.error(self.page, error, title=t("notes.not_deleted"))
            self.load()

        name = entry["title"] or (entry["content"] or "")[:40] or t(f"notes.kind_{entry['kind']}")
        MessageBox.confirm(self.page, t("notes.delete_entry", name=name), delete,
                           title=t("notes.delete"), ok_text=t("common.delete"))

    # ------------------------------------------------------------ the cards

    def _card(self, entry: dict) -> ft.Control:
        kind = entry["kind"]
        head = ft.Row([
            ft.Icon({"note": ft.Icons.STICKY_NOTE_2_OUTLINED, "list": ft.Icons.CHECKLIST,
                     "bookmark": ft.Icons.BOOKMARK_BORDER}.get(kind, ft.Icons.NOTES), color=theme.TEXT_DIM, size=18),
            ft.TextField(value=entry["title"], hint_text=t("notes.title"), dense=True, expand=True,
                         text_style=ft.TextStyle(weight=ft.FontWeight.BOLD), border=ft.NoInputBorder(),
                         on_change=lambda e, n=entry: self._changed(n, "title", e.control.value or "")),
            ft.Text(f"{t('notes.kind_' + kind)}  ·  {entry.get('contact_name') or '?'}", color=theme.TEXT_DIM, size=11),
            ft.IconButton(icon=ft.Icons.DELETE_OUTLINE, tooltip=t("common.delete"),
                          on_click=lambda e, n=entry: self.confirm_delete(n)),
        ], spacing=6, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        body: list[ft.Control] = [head]
        if kind == "list":
            body += [self._item_row(entry, item) for item in entry["items"]]
            body.append(ft.TextField(hint_text=t("notes.add_item"), dense=True, prefix_icon=ft.Icons.ADD,
                                     border=ft.NoInputBorder(),
                                     on_submit=lambda e, n=entry: self._add_item(n, e.control)))
        else:
            body.append(ft.TextField(value=entry["content"], hint_text=t("notes.content"), multiline=True, min_lines=2,
                                     max_lines=12, dense=True, border=ft.NoInputBorder(),
                                     on_change=lambda e, n=entry: self._changed(n, "content", e.control.value or "")))
            if kind == "bookmark" and entry.get("source"):
                body.append(ft.Text(entry["source"], color=theme.TEXT_DIM, size=11, italic=True))
        body.append(ft.TextField(value=entry["tags"], hint_text=t("notes.tags"), dense=True, border=ft.NoInputBorder(),
                                 text_style=ft.TextStyle(size=12), prefix_icon=ft.Icons.SELL_OUTLINED,
                                 on_change=lambda e, n=entry: self._changed(n, "tags", e.control.value or "")))
        return ft.Container(
            bgcolor=theme.SURFACE_3,
            border_radius=theme.RADIUS,
            padding=ft.Padding.only(left=12, top=4, right=4, bottom=6),
            content=ft.Column(body, spacing=2),
        )

    def _item_row(self, entry: dict, item: dict) -> ft.Control:
        return ft.Row([
            ft.Checkbox(value=item["checked"], active_color=theme.ACCENT,
                        on_change=lambda e, n=entry, i=item: self._tick(n, i, bool(e.control.value))),
            ft.TextField(value=item["text"], dense=True, expand=True, border=ft.NoInputBorder(),
                         text_style=ft.TextStyle(
                             decoration=ft.TextDecoration.LINE_THROUGH if item["checked"] else None,
                             color=theme.TEXT_DIM if item["checked"] else theme.TEXT),
                         on_change=lambda e, n=entry, i=item: self._changed(n, "text", e.control.value or "", i["id"])),
            ft.IconButton(icon=ft.Icons.CLOSE, icon_size=16, tooltip=t("notes.remove_item"),
                          on_click=lambda e, n=entry, i=item: self._remove_item(n, i)),
        ], spacing=4, vertical_alignment=ft.CrossAxisAlignment.CENTER)

    def _tick(self, entry: dict, item: dict, checked: bool):
        self.flush()
        _, error = Hub.edit_note_item(entry["id"], item["id"], checked=checked)
        if error:
            self._failed(error)
        self.load()

    def _remove_item(self, entry: dict, item: dict):
        self._pending.pop((entry["id"], item["id"], "text"), None)
        self.flush()
        _, error = Hub.delete_note_item(entry["id"], item["id"])
        if error:
            self._failed(error)
        self.load()

    def _add_item(self, entry: dict, field: ft.TextField):
        text = (field.value or "").strip()
        if not text:
            return
        self.flush()
        _, error = Hub.add_note_items(entry["id"], [text])
        if error:
            self._failed(error)
        self.load()
