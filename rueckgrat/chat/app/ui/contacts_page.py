import json
import asyncio
import flet as ft
from rueckgrat_client.common.i18n import t
from pathlib import Path
from app.ui import theme

from app.ui import BasePage
from app.ui.widgets import OneLineBubble, ContactCard, ContactInfo, Header, MessageBox, SideMenu, CenteredBody
from app.utils import Hub, Contact, Paths
from rueckgrat_client.common import get_logger, Utils

logger = get_logger()


class ContactList(ft.ListView):
    """the user's contacts as cards with info, edit and delete, a tap opens the contact's conversations. the contacts page
    shows it as its content (after its new / import row), the conversations page as its menu (ContactsPage.menu, #249)
    with its contact framed and the cards in the wrap layout. a new contact loads it again. a reply of another contact while the list is shown marks that
    contact with the number of replies that came meanwhile (live only, the list is made again on every page)"""

    def __init__(self, navigator, selected: int | None = None, leading: list[ft.Control] | None = None, on_deleted=None,
                 wrap: bool = False):
        """selected: the contact that is open (framed, never marked). leading: rows above the contacts.
        on_deleted(contact_id): after a contact was deleted. wrap: the contact cards of the menu (#249), a little
        smaller image on the right and the text around it"""
        super().__init__(expand=True, spacing=8, padding=8)
        self._navigator = navigator
        self._selected = selected
        self._leading = leading or []
        self._on_deleted = on_deleted
        self._wrap = wrap
        self._cards: dict[int, ContactCard] = {}       # contact id -> its card, for its mark
        self._new: dict[int, int] = {}                  # contact id -> replies that came while the list is shown
        self._contact_of: dict[int, int] = {}           # conversation id -> its contact id, asked once per conversation
        self._prev_resize = None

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

    def attach(self) -> None:
        """the contacts page shows: the cards' images follow the window's width (chained to the resize listeners before,
        like SideMenu)"""
        page = self._page()
        if page and page.on_resize != self._on_resize:
            self._prev_resize = page.on_resize
            page.on_resize = self._on_resize
        self._fit_images()

    def detach(self) -> None:
        """the contacts page leaves: the resize listener before it is given back"""
        page = self._page()
        if page and page.on_resize == self._on_resize:
            page.on_resize = self._prev_resize

    def _page_width(self) -> float | None:
        page = self._page()
        return page.width if page else None

    def _fit_images(self) -> None:
        """the images of the cards for the window's width, smaller on a narrow screen (ContactCard.image_size)"""
        size = ContactCard.image_size(self._page_width())
        if any([card.set_image_size(size) for card in self._cards.values()]):
            self._update()

    def _on_resize(self, e) -> None:
        if self._page():
            self._fit_images()
        if self._prev_resize:
            self._prev_resize(e)

    def new_count(self, contact_id: int) -> int:
        return self._new.get(contact_id, 0)

    def on_incomming_message(self, msg: dict):
        if self._page() is None:    # not on a page any more
            Hub.unregister_incomming_message(self.on_incomming_message)
            return
        try:
            if "new_contact" in msg:
                self.load()
            chat = msg.get("chat")
            if chat and chat.get("role") == "assistant" and chat.get("conversation_id") is not None:
                self.page.run_task(self._mark_reply, chat["conversation_id"])
        except Exception as e:
            logger.error(f"failed to handle incomming message: {e}")

    async def _mark_reply(self, conversation_id: int):
        """the reply's contact, from its conversation (the chat message has no contact id)"""
        contact_id = self._contact_of.get(conversation_id)
        if contact_id is None:
            conversation = await asyncio.to_thread(Hub.get_conversation, conversation_id) or {}
            contact_id = conversation.get("contact_id")
            if contact_id is None:
                return
            self._contact_of[conversation_id] = contact_id
        self.mark(contact_id)

    def mark(self, contact_id: int) -> None:
        """one more reply of this contact, the open one is not marked"""
        if contact_id == self._selected:
            return
        self._new[contact_id] = self._new.get(contact_id, 0) + 1
        card = self._cards.get(contact_id)
        if card is not None:
            card.badge = self._badge(contact_id)
            self._update()

    def _badge(self, contact_id: int) -> ft.Badge | None:
        count = self._new.get(contact_id)
        return ft.Badge(label=str(count), bgcolor=theme.ACCENT, text_color=theme.ON_ACCENT) if count else None

    def load(self) -> bool:
        """the contacts from the hub, False if the session has expired (the page logs out)"""
        contacts = Hub.get_contacts()
        if contacts is None:
            if not Hub.access_token:
                return False
            contacts = []  # hub unreachable: the connection banner shows it
        self._cards = {}
        self.controls = list(self._leading) + [self._row(Contact(contact_dict)) for contact_dict in contacts]
        self._update()
        return True

    def _row(self, contact: Contact) -> ft.Control:
        profile_image_name = contact.get_latest_profile_image_name()
        if profile_image_name:
            profile_image_path = Paths.get_image_path() / profile_image_name
            if not profile_image_path.exists():
                Hub.download_file(f"images/{profile_image_name}", Paths.get_image_path(), 0)

        cid = contact.get_id()
        card = ContactCard(contact, wrap=self._wrap, image_size=None if self._wrap else ContactCard.image_size(self._page_width()))
        card.on_clicked = lambda e, i=cid: self._navigator("conversations", contact_id=i)
        if cid == self._selected:
            card.border = ft.Border.all(2, theme.ACCENT)
            card.border_radius = theme.RADIUS
        card.badge = self._badge(cid)
        self._cards[cid] = card

        return ft.Row(
            vertical_alignment=ft.CrossAxisAlignment.START,
            controls=[
                ft.Container(content=card, expand=True),
                ft.Column(
                    spacing=0,
                    controls=[
                        ft.IconButton(
                            icon=ft.Icons.INFO_OUTLINE,
                            width=40,
                            height=40,
                            on_click=lambda e, c=contact: ContactInfo.show(self.page, c),
                            style=theme.STYLES["icon_button"]["style"],
                        ),
                        ft.IconButton(
                            icon=ft.Icons.EDIT,
                            width=40,
                            height=40,
                            on_click=lambda e, i=cid: self._navigator("profile", contact_id=i),
                            style=theme.STYLES["icon_button"]["style"],
                        ),
                        ft.IconButton(
                            icon=ft.Icons.DELETE,
                            width=40,
                            height=40,
                            on_click=lambda e, i=cid: self.delete(i),
                            style=theme.STYLES["icon_button"]["style"],
                        ),
                    ],
                ),
            ],
        )

    def delete(self, contact_id: int):
        def delete():
            Paths.remove_cached_images(Hub.delete_contact(contact_id))
            self.load()
            if self._on_deleted:
                self._on_deleted(contact_id)

        MessageBox.confirm(
            self.page,
            t("contacts.delete_confirm"),
            on_confirm=delete,
            title=t("contacts.delete_contact"),
            ok_text=t("common.delete"),
        )


class ContactsPage(BasePage):
    """the characters tool: the contacts, with new and import. #249 on a very wide window the app tools are the menu on
    the left (SideMenu, Header.tools_menu), like the other tool pages, and the tools button hides meanwhile. the
    conversations page still has the contacts as its menu"""

    def __init__(self, navigator):
        super().__init__(navigator)
        self.header = Header(navigator, False, False)
        self.import_contact_picker = ft.FilePicker()
        self.list_view = ContactList(navigator, leading=[
            ft.Row(
                controls=[
                    OneLineBubble(t("common.new"), on_clicked=self._on_add_contact, expand=True),
                    OneLineBubble(t("common.import"), on_clicked=self._on_import_contact, expand=True),
                ]
            )
        ])
        self.side_menu = SideMenu(ft.Container(
            margin=20,
            expand=True,
            content=ft.Column(
                expand=True,
                controls=[self.header, CenteredBody(self.list_view, left=lambda: self.side_menu.content_left() + 20)],
            ),
        ), build=lambda: self.header.tools_menu("contacts"),
           on_shown=lambda shown: self.header.show_tools_button(not shown))
        self.controls = [self.side_menu]

    @staticmethod
    def menu(navigator, contact_id: int | None = None, on_deleted=None) -> ContactList:
        """#249 the contacts as the menu of a child page (the conversations page, SideMenu), contact_id framed. only the
        list: no header, no import picker"""
        menu = ContactList(navigator, selected=contact_id, on_deleted=on_deleted, wrap=True)
        menu.load()     # an expired session: the page it is on handles it
        return menu

    def did_mount(self):
        if self.import_contact_picker not in self.page.services:
            self.page.services.append(self.import_contact_picker)

    def on_enter(self, **kwargs):
        self.side_menu.attach()
        self.list_view.attach()     # after the side menu, detached before it
        self.load_contacts()

    def on_leave(self):
        self.list_view.detach()
        self.side_menu.detach()

    def _on_add_contact(self, text=None, data=None):
        self.navigator("contact_wizz")

    def _on_import_contact(self, text=None, data=None):
        self.page.run_task(self._pick_import)

    async def _pick_import(self):
        files = await self.import_contact_picker.pick_files(
            dialog_title=t("contacts.import_profile"),
            initial_directory=str((Path.cwd() / "../../characters").resolve()),
            file_type=ft.FilePickerFileType.CUSTOM,
            allowed_extensions=["json"],
        )
        if not files or not files[0].path:
            return
        try:
            with open(files[0].path, "r") as file:
                data = json.load(file)

            companion = Utils.get_nested_value(data, ["profile", "companion_settings", "companion"], False)
            contact_id = Hub.create_contact()

            Hub.update_contact(contact_id, data)
            # only its endpoint starts the companion
            if companion:
                Hub.set_contact_companion(contact_id, True)
            self.load_contacts()
        except Exception as ex:
            logger.error(f"failed to load profile: {repr(ex)}")        

    def load_contacts(self):
        if not self.list_view.load():
            self.page.run_task(self._session_expired)
            return
        if self.page:
            self.page.update()

    async def _session_expired(self):
        await Hub.logout()
        self.navigator("login")
        MessageBox.error(self.page, t("auth.session_expired"), title=t("auth.logged_out"))
