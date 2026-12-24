import flet as ft
from rueckgrat_client.common.i18n import t
from rueckgrat_client.ui.app_dialog import AppDialog
from app.ui import theme

from app.ui import BasePage
from app.ui.contacts_page import ContactsPage
from app.ui.widgets import OneLineBubble, Header, FilesDock, SideMenu, CenteredBody
from app.utils import Hub, Contact, Paths, ContactFiles
from rueckgrat_client.common import get_logger

logger = get_logger()


class ConversationList(ft.ListView):
    """a contact's conversations: "+" starts one, a row opens it, its bin deletes it. the conversations page shows it as
    its content, the chat page as its menu (ConversationsPage.menu, #249) with the open conversation framed.
    a message in a conversation that is not listed loads it again (the hub made it: a task or the companion wrote while
    the contact had no conversation; one of another contact's only costs a reload). a reply in another listed
    conversation marks it with the number of replies that came while the list is shown (live only, the list is made
    again on every page)"""

    def __init__(self, navigator, contact_id: int | None, selected: int | None = None, on_loaded=None, on_deleted=None):
        """selected: the conversation that is open (framed, never marked). on_loaded(conversations): after every load.
        on_deleted(conversation_id): after a conversation was deleted"""
        super().__init__(expand=True, spacing=8, padding=8)
        self._navigator = navigator
        self._contact_id = contact_id
        self._selected = selected
        self._on_loaded = on_loaded
        self._on_deleted = on_deleted
        self._conversation_ids: set[int] = set()        # the listed ones
        self._bubbles: dict[int, OneLineBubble] = {}    # conversation id -> its row's bubble, for its mark
        self._new: dict[int, int] = {}                  # conversation id -> replies that came while the list is shown

    def did_mount(self):
        Hub.register_incomming_message(self.on_incomming_message)

    def will_unmount(self):
        Hub.unregister_incomming_message(self.on_incomming_message)

    def _page(self):
        try:
            return self.page
        except RuntimeError:
            return None

    def _update(self) -> None:
        if self._page():
            self.update()

    def set_contact(self, contact_id: int) -> None:
        """the contact whose conversations are listed (the conversations page knows it on enter), load() lists them"""
        self._contact_id = contact_id

    def has(self, conversation_id) -> bool:
        return conversation_id in self._conversation_ids

    def new_count(self, conversation_id: int) -> int:
        return self._new.get(conversation_id, 0)

    def on_incomming_message(self, msg: dict):
        if self._page() is None:    # not on a page any more
            Hub.unregister_incomming_message(self.on_incomming_message)
            return
        try:
            if "conversation_title" in msg:     # #244 the hub named a conversation: its row at once
                self.set_title(msg["conversation_title"].get("conversation_id"), msg["conversation_title"].get("title"))
            chat = msg.get("chat")
            if not chat or self._contact_id is None:
                return
            conversation_id = chat.get("conversation_id")
            if conversation_id not in self._conversation_ids:
                self.load()
            if chat.get("role") == "assistant" and conversation_id in self._conversation_ids:
                self.mark(conversation_id)
        except Exception as e:
            logger.error(f"failed to handle incomming message: {e}")

    def set_title(self, conversation_id, title) -> None:
        """#244 a listed conversation's new title, one that is not listed waits for the next load"""
        bubble = self._bubbles.get(conversation_id)
        if bubble is None or not title:
            return
        bubble.set(title, bubble.data)
        self._update()

    def mark(self, conversation_id: int) -> None:
        """one more reply in this conversation, the open one is not marked"""
        if conversation_id == self._selected:
            return
        self._new[conversation_id] = self._new.get(conversation_id, 0) + 1
        bubble = self._bubbles.get(conversation_id)
        if bubble is not None:
            bubble.badge = self._badge(conversation_id)
            self._update()

    def _badge(self, conversation_id: int) -> ft.Badge | None:
        count = self._new.get(conversation_id)
        return ft.Badge(label=str(count), bgcolor=theme.ACCENT, text_color=theme.ON_ACCENT) if count else None

    def load(self) -> list[dict]:
        """the conversations from the hub, newest first"""
        conversations = Hub.get_conversations(self._contact_id)
        self._conversation_ids = {conversation["id"] for conversation in conversations}
        start_bubble = OneLineBubble("+")
        start_bubble.height = 40
        start_bubble.on_click = self.create

        self._bubbles = {}
        self.controls = [start_bubble] + [self._row(conversation) for conversation in conversations]
        self._update()
        if self._on_loaded:
            self._on_loaded(conversations)
        return conversations

    def _row(self, conversation: dict) -> ft.Control:
        title = conversation["title"]
        cid = conversation["id"]
        bubble = OneLineBubble(title, cid)
        bubble.on_click = lambda e, i=cid: self._open(i)
        if cid == self._selected:
            bubble.border = ft.Border.all(2, theme.ACCENT)
        bubble.badge = self._badge(cid)
        self._bubbles[cid] = bubble
        return ft.Row(
            controls=[
                ft.Container(content=bubble, expand=True),
                ft.IconButton(
                    icon=ft.Icons.DELETE,
                    icon_size=24,
                    width=40,
                    height=40,
                    on_click=lambda e, i=cid: self.delete(i),
                ),
            ]
        )

    def _open(self, conversation_id: int):
        self._navigator("chat", contact_id=self._contact_id, conversation_id=conversation_id)

    def create(self, e=None):
        self._open(Hub.create_conversation(self._contact_id))

    def delete(self, conversation_id: int):
        def confirm(e):
            self.page.pop_dialog()
            Paths.remove_cached_images(Hub.delete_conversation(conversation_id))
            self.load()
            if self._on_deleted:
                self._on_deleted(conversation_id)

        self.page.show_dialog(
            AppDialog(fit_width=False,
                modal=False,
                title=ft.Text(t("conversations.delete_title")),
                content=ft.Text(t("conversations.delete_confirm")),
                actions=[
                    ft.TextButton(t("common.cancel"), on_click=lambda e: self.page.pop_dialog(), style=theme.STYLES["button"]["style"]),
                    ft.TextButton(t("common.delete"), on_click=confirm, style=theme.STYLES["button"]["style"]),
                ],
            )
        )


class ConversationsPage(BasePage):
    def __init__(self, navigator):
        super().__init__(navigator)
        self.contact_id = None
        self._contact = None
        self._files_conversation_id = None  # one of the listed conversations: the hub serves the contact's files by a conversation
        self.files_btn = ft.IconButton(
            icon=ft.Icons.FOLDER_OPEN,
            tooltip=t("chat.files"),
            width=40,
            height=40,
            style=theme.STYLES["icon_button"]["style"],
            disabled=True,
            on_click=lambda e: self.toggle_files(),
        )
        self.header = Header(navigator, actions=[self.files_btn])
        self.header.on_go_back = self.on_go_back
        self.list_view = ConversationList(navigator, None, on_loaded=self._on_conversations_loaded)
        self.files_dock = FilesDock(source=self._files, content=ft.Container(
            margin=20,
            content=ft.Column(
                expand=True,
                controls=[self.header, CenteredBody(self.list_view, left=lambda: self.side_menu.content_left() + 20)],
            ),
        ))
        self.side_menu = SideMenu(self.files_dock)      # #249 the contacts on the left of a very wide window
        self.controls = [self.side_menu]

    @staticmethod
    def menu(navigator, contact_id: int, conversation_id: int | None = None, on_deleted=None) -> ConversationList:
        """#249 the contact's conversations as the menu of a child page (the chat page, SideMenu), conversation_id
        framed. only the list: no header, no files"""
        menu = ConversationList(navigator, contact_id, selected=conversation_id, on_deleted=on_deleted)
        menu.load()
        return menu

    def on_go_back(self, e=None):
        self.navigator.back()

    def on_enter(self, **kwargs):
        contact_id = kwargs.get("contact_id")
        if contact_id != self.contact_id and self.files_dock.is_open:
            self.files_dock.close()     # another contact's files are not left open
        self.contact_id = contact_id
        self._contact = Contact(Hub.get_contact(self.contact_id))
        self.header.set_contact(self._contact)
        self.list_view.set_contact(self.contact_id)
        self.list_view.load()
        self.files_dock.attach()
        # the parent's list on the left: the contacts, this one framed. a deleted open contact leaves for the contacts
        self.side_menu.set_build(lambda: ContactsPage.menu(self.navigator, self.contact_id, on_deleted=self._on_contact_deleted))
        self.side_menu.attach()
        Hub.register_incomming_message(self.on_incomming_message)

    def on_leave(self):
        self.side_menu.detach()     # attached last: given back first
        self.files_dock.detach()
        Hub.unregister_incomming_message(self.on_incomming_message)

    def _on_contact_deleted(self, contact_id: int):
        if contact_id == self.contact_id:
            self.navigator("contacts")

    def toggle_files(self):
        files = self._files()
        if files is not None:
            self.files_dock.toggle(files)

    def _files(self) -> ContactFiles | None:
        """the contact's files: the same for all its conversations, reached through one of them (none yet: None)"""
        if self._files_conversation_id is None:
            return None
        return ContactFiles(self.contact_id, self._files_conversation_id, self._contact.get_name())

    def on_incomming_message(self, msg: dict):
        """a reply in a listed conversation may have written files (the list itself loads again for a new one)"""
        try:
            chat = msg.get("chat")
            if chat and self.list_view.has(chat.get("conversation_id")):
                self.files_dock.refresh()   # only when the panel is open
        except Exception as e:
            logger.error(f"failed to handle incomming message: {e}")

    def _on_conversations_loaded(self, conversations: list[dict]):
        # the files need a conversation of the contact to be reached: no conversation, no files button
        self._files_conversation_id = conversations[0]["id"] if conversations else None
        self.files_btn.disabled = self._files_conversation_id is None
        self.files_btn.tooltip = "files" if conversations else "files (start a conversation first)"
        if self._files_conversation_id is None and self.files_dock.is_open:
            self.files_dock.close()
        try:
            self.files_btn.update()
        except RuntimeError:
            pass    # not on the page yet: drawn with it
