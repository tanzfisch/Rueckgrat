"""#249 wide view mode: the parent menus on the left, the second breakpoint, the tools button, the image details and
their hub client. small tests of the parts, no window: flet controls are made but never put on a page, the page a
control would be on is a stand-in"""
from types import SimpleNamespace
from pathlib import Path

import flet as ft
import pytest

from app.utils import Hub, Capabilities, Contact
import rueckgrat_client.utils.hub as hub_module
from app.ui.widgets import SideMenu, SideDock, FilesDock, ImageDetailsPanel, OneLineBubble, ContactCard, CenteredBody, CONTENT_MAX_WIDTH
from app.ui.widgets.files_dock import WIDE_MIN_WIDTH, MENU_MIN_WIDTH, MENU_WIDTH, PANEL_MIN_WIDTH, side_width, SIDE_MAX_WIDTH
from app.ui.widgets.files_panel import FilesPanel
from app.ui.widgets.header import Header, ToolsMenu, TOOLS
from app.ui.contacts_page import ContactsPage, ContactList
from app.ui.conversations_page import ConversationsPage, ConversationList
from app.ui.gallery_page import GalleryPage
from app.ui.image_page import ImagePage
from app.ui.widgets.image import Image


class Navigator:
    """records what a page or menu opened"""
    def __init__(self):
        self.opened = []
        self.backs = 0

    def __call__(self, page_name, **kwargs):
        self.opened.append((page_name, kwargs))

    def back(self):
        self.backs += 1
        return True


@pytest.fixture
def window(monkeypatch):
    """the window the controls are on: its width can be changed, update() draws nothing"""
    page = SimpleNamespace(width=600, on_resize=None, run_task=lambda *a, **k: None)
    for cls in (SideMenu, SideDock):
        monkeypatch.setattr(cls, "_page", lambda self: page)
        monkeypatch.setattr(cls, "update", lambda self: None)
    return page


@pytest.fixture
def hub(monkeypatch):
    """a hub with two contacts, conversations 11, 12 of contact 1 and 21 of contact 2, nothing downloaded"""
    conversations = {1: [{"id": 12, "title": "second"}, {"id": 11, "title": "first"}], 2: [{"id": 21, "title": "other"}]}
    monkeypatch.setattr(Hub, "access_token", "token")
    monkeypatch.setattr(Hub, "get_contacts", classmethod(lambda cls: [{"id": 1, "name": "Ada"}, {"id": 2, "name": "Bob"}]))
    monkeypatch.setattr(Hub, "get_conversations", classmethod(lambda cls, contact_id: list(conversations.get(contact_id, []))))
    monkeypatch.setattr(Hub, "download_file", classmethod(lambda cls, *a, **k: None))
    return conversations


def resize(window, width):
    window.width = width
    window.on_resize(SimpleNamespace(width=width))


########### the second breakpoint
def test_menu_breakpoint_leaves_a_wide_window_beside_the_menu():
    assert WIDE_MIN_WIDTH == 840
    assert MENU_WIDTH == FilesPanel.WIDTH
    assert MENU_MIN_WIDTH == WIDE_MIN_WIDTH + MENU_WIDTH == 1200


def test_side_menu_shows_only_from_the_second_breakpoint(window):
    built, shown = [], []
    menu = SideMenu(ft.Container(expand=True), build=lambda: built.append(1) or ft.Text("menu"), on_shown=shown.append)
    menu.attach()                       # the default window, 600 wide
    assert not menu.is_shown and built == [] and shown == []     # not even built on a narrow window
    resize(window, 1000)                # the files dock is wide already, the menu is not
    assert not menu.is_shown and built == []
    resize(window, MENU_MIN_WIDTH)
    assert menu.is_shown and built == [1] and shown == [True]
    resize(window, 1199)
    assert not menu.is_shown and shown == [True, False]
    resize(window, 1600)
    assert menu.is_shown and built == [1]    # built once
    menu.detach()
    assert window.on_resize is None


def test_side_menu_without_a_parent_never_shows(window):
    window.width = 2000
    menu = SideMenu(ft.Container(expand=True))
    menu.attach()
    assert not menu.is_shown


def test_side_menu_and_files_dock_chain_and_give_back_the_resize_listener(window):
    def earlier(e):
        earlier.calls += 1
    earlier.calls = 0
    window.on_resize = earlier
    dock = FilesDock(ft.Container())
    menu = SideMenu(dock, build=lambda: ft.Text("menu"))
    dock.attach()
    menu.attach()
    resize(window, 1300)
    assert menu.is_shown and dock.is_wide and earlier.calls == 1
    menu.detach()
    dock.detach()
    assert window.on_resize is earlier


########### the right panel: one dock-or-cover rule
def test_side_dock_docks_on_a_wide_window_and_covers_on_a_narrow_one(window):
    panel = ImageDetailsPanel(on_close=lambda: None)
    dock = SideDock(ft.Container(), panel)
    dock.attach()
    dock.open_panel()
    assert dock.is_open and panel.left == 0 and panel.width is None          # narrow: over all of the content
    resize(window, WIDE_MIN_WIDTH)
    assert panel.left is None and panel.width == FilesPanel.WIDTH             # wide: a column at the right edge
    dock.toggle_panel()
    assert not dock.is_open


########### the parents' menus
def test_conversations_menu_frames_the_open_conversation_and_opens_rows(hub):
    navigator = Navigator()
    menu = ConversationsPage.menu(navigator, 1, 11)
    assert isinstance(menu, ConversationList)
    bubbles = [row.controls[0].content for row in menu.controls[1:]]
    assert [b.data for b in bubbles] == [12, 11]
    assert bubbles[1].border is not None and bubbles[0].border is None
    bubbles[0].on_click(None)
    assert navigator.opened == [("chat", {"contact_id": 1, "conversation_id": 12})]
    assert isinstance(menu.controls[0], OneLineBubble)     # "+" like on the conversations page


def test_conversations_page_and_menu_share_the_list(hub):
    page = ConversationsPage(Navigator())
    assert isinstance(page.list_view, ConversationList)
    assert isinstance(page.controls[0], SideMenu)


def test_conversations_menu_marks_replies_in_other_conversations(hub, monkeypatch):
    monkeypatch.setattr(ConversationList, "_page", lambda self: object())
    monkeypatch.setattr(ConversationList, "update", lambda self: None)
    menu = ConversationsPage.menu(Navigator(), 1, 11)
    menu.on_incomming_message({"chat": {"conversation_id": 12, "role": "assistant", "content": "hi"}})
    menu.on_incomming_message({"chat": {"conversation_id": 12, "role": "assistant", "content": "again"}})
    menu.on_incomming_message({"chat": {"conversation_id": 11, "role": "assistant", "content": "open one"}})
    assert menu.new_count(12) == 2 and menu.new_count(11) == 0
    bubble = next(row.controls[0].content for row in menu.controls[1:] if row.controls[0].content.data == 12)
    assert bubble.badge.label == "2"


def test_conversations_menu_loads_again_for_a_new_conversation(hub, monkeypatch):
    monkeypatch.setattr(ConversationList, "_page", lambda self: object())
    monkeypatch.setattr(ConversationList, "update", lambda self: None)
    menu = ConversationsPage.menu(Navigator(), 1, 11)
    hub[1].insert(0, {"id": 13, "title": "a task wrote"})
    menu.on_incomming_message({"chat": {"conversation_id": 13, "role": "assistant", "content": "done"}})
    assert menu.has(13) and menu.new_count(13) == 1


def test_conversations_menu_shows_a_new_title_at_once(hub, monkeypatch):
    """#244 the hub's conversation_title (the first sentence, later the topic) renames the row without a reload"""
    monkeypatch.setattr(ConversationList, "_page", lambda self: object())
    monkeypatch.setattr(ConversationList, "update", lambda self: None)
    menu = ConversationsPage.menu(Navigator(), 1, 11)
    menu.on_incomming_message({"conversation_title": {"conversation_id": 11, "title": "Create an audiobook for me"}})
    menu.on_incomming_message({"conversation_title": {"conversation_id": 21, "title": "another contact's"}})    # not listed
    menu.on_incomming_message({"conversation_title": {"conversation_id": 12, "title": ""}})                    # no title: kept
    titles = {row.controls[0].content.data: row.controls[0].content.label.value for row in menu.controls[1:]}
    assert titles == {12: "second", 11: "Create an audiobook for me"}
    assert not menu.has(21)


def test_contacts_menu_frames_the_current_contact_without_the_new_and_import_row(hub, monkeypatch):
    monkeypatch.setattr(Hub, "get_conversation", classmethod(lambda cls, cid: {"id": cid, "contact_id": 2}))
    navigator = Navigator()
    menu = ContactsPage.menu(navigator, 1)
    assert isinstance(menu, ContactList)
    cards = [row.controls[0].content for row in menu.controls]
    assert all(isinstance(card, ContactCard) for card in cards)       # no new / import row in the menu
    assert cards[0].border is not None and cards[1].border is None
    cards[1].on_clicked(None)
    assert navigator.opened == [("conversations", {"contact_id": 2})]
    menu.mark(2)
    menu.mark(1)        # the open contact is not marked
    assert menu.new_count(2) == 1 and menu.new_count(1) == 0 and cards[1].badge.label == "1"


########### the tools menu of the tool pages
def test_tools_menu_is_a_vertical_list_of_the_offered_tools_and_frames_the_current_one(monkeypatch):
    monkeypatch.setattr(Hub, "cameras_allowed", True)
    monkeypatch.setattr(Capabilities, "has", classmethod(lambda cls, *names: "image" not in names))
    navigator = Navigator()
    menu = ToolsMenu(navigator, "gallery")
    assert isinstance(menu, ft.ListView)
    routes = [row.data for row in menu.controls]
    assert routes == [route for route, _, _, needs in TOOLS if "image" not in needs]
    assert not any(isinstance(row.content, ft.Column) for row in menu.controls)   # rows, not the dialog's tiles
    framed = [row.data for row in menu.controls if row.border is not None]
    assert framed == ["gallery"]
    menu.controls[0].on_click(None)
    assert navigator.opened == [(routes[0], {})]


def test_contacts_page_shows_the_tools_menu_like_the_other_tool_pages(monkeypatch, window):
    monkeypatch.setattr(Hub, "access_token", "token")
    monkeypatch.setattr(Hub, "get_contacts", classmethod(lambda cls: []))
    page = ContactsPage(Navigator())
    assert isinstance(page.controls[0], SideMenu)
    page.side_menu.attach()
    assert not page.side_menu.is_shown and page.header.tools_button_shown
    resize(window, MENU_MIN_WIDTH)
    assert page.side_menu.is_shown and isinstance(page.side_menu._menu, ToolsMenu)
    assert [row.data for row in page.side_menu._menu.controls][0:2] == ["translate", "contacts"]
    assert page.side_menu._menu._current == "contacts"
    assert not page.header.tools_button_shown
    page.on_leave()
    assert window.on_resize is None


def test_tools_button_hides_while_the_tools_menu_shows(monkeypatch, window):
    monkeypatch.setattr(Hub, "access_token", "token")
    header = Header(Navigator(), selected_contact=False)
    tools_menu = header.tools_menu("translate")
    assert isinstance(tools_menu, ToolsMenu)
    side = SideMenu(ft.Container(expand=True), build=lambda: tools_menu,
                    on_shown=lambda shown: header.show_tools_button(not shown))
    side.attach()
    assert header.tools_button_shown
    resize(window, MENU_MIN_WIDTH)
    assert not header.tools_button_shown
    resize(window, 900)
    assert header.tools_button_shown


########### image details
class Response:
    def __init__(self, status_code, data=None):
        self.status_code, self._data, self.reason = status_code, data, "reason"

    def json(self):
        return self._data


def test_image_generation_client(monkeypatch):
    generation = {"positive_prompt": "a cat", "negative_prompt": "blurry", "seed": 7, "width": 1024, "height": 768,
                  "steps": 40, "cfg": 11.0, "model": "m"}
    asked = []
    def get(url, **kwargs):
        asked.append(url)
        return {"ok": Response(200, {"file_key": "ok", "generation": generation}), "none": Response(404, {"detail": "x"})}.get(
            url.split("/")[-2], Response(500))
    monkeypatch.setattr(hub_module.requests, "get", get)
    monkeypatch.setattr(Hub, "url", "https://hub", raising=False)          # set by Hub.init from the config
    monkeypatch.setattr(Hub, "server_cert", None, raising=False)
    assert Hub.get_image_generation("ok") == generation
    assert asked[0] == "https://hub/images/ok/generation"
    assert Hub.get_image_generation("none") == {}       # no generation info: calm, not an error
    assert Hub.get_image_generation("broken") is None   # the hub could not be asked
    def fail(url, **kwargs):
        raise ConnectionError("down")
    monkeypatch.setattr(hub_module.requests, "get", fail)
    assert Hub.get_image_generation("ok") is None


def test_image_details_fields():
    fields = ImageDetailsPanel.fields({"positive_prompt": "a cat", "negative_prompt": "blurry", "seed": 7, "width": 1024,
                                       "height": 768, "steps": 40, "cfg": 11.0, "model": "m",
                                       "reference_image_key": "face.png", "sampler": "euler"})
    assert fields == [("Prompt", "a cat"), ("Negative prompt", "blurry"), ("Model", "m"), ("Resolution", "1024 × 768"),
                      ("Seed", "7"), ("Steps", "40"), ("CFG", "11.0"), ("Sampler", "euler")]


def test_image_details_without_generation_info(monkeypatch):
    monkeypatch.setattr(Hub, "download_file", classmethod(lambda cls, *a, **k: None))
    panel = ImageDetailsPanel(on_close=lambda: None)
    texts = lambda controls: [c.value for c in controls if isinstance(c, ft.Text)]
    assert "There is no generation info for this image." in texts(panel.controls_for("x.png", {}, {}))
    assert any("could not ask the hub" in t for t in texts(panel.controls_for("x.png", {}, None)))


def test_gallery_details_and_menu_but_not_in_the_picker(monkeypatch):
    monkeypatch.setattr(Hub, "access_token", "token")
    picker = GalleryPage(None, on_select=lambda key: None)
    assert picker.details is None and picker.side_menu is None and picker.header is None
    assert not isinstance(picker.controls[0], SideMenu)
    gallery = GalleryPage(Navigator())
    assert isinstance(gallery.details, ImageDetailsPanel)
    assert isinstance(gallery.controls[0], SideMenu)


########### the info button on each listed image
def _info_button(image: Image):
    return next((c for c in image.controls if isinstance(c, ft.Container) and isinstance(c.content, ft.IconButton)), None)


def test_image_has_an_info_button_only_when_asked():
    plain = Image(Path("x.png"), size=(80, 80))
    assert _info_button(plain) is None
    assert plain.on_tap == plain._open          # a tap still opens it full screen
    chosen = []
    info = Image(Path("x.png"), size=(80, 80), on_info=lambda: chosen.append(1))
    button = _info_button(info)
    assert button is not None and button.content.icon == ft.Icons.INFO_OUTLINE
    button.content.on_click(None)
    assert chosen == [1]
    assert info.on_tap == info._open            # the button does not replace the tap


def test_gallery_tile_info_button_selects_and_opens_the_details(monkeypatch):
    monkeypatch.setattr(Hub, "access_token", "token")
    monkeypatch.setattr(Hub, "download_file", classmethod(lambda cls, *a, **k: None))
    page = SimpleNamespace(run_task=lambda *a, **k: None)
    gallery = GalleryPage(Navigator())
    monkeypatch.setattr(type(gallery), "page", property(lambda self: page))
    item = {"file_key": "a.png", "contact_name": "Ada", "created_at": "2026-11-30 00:00:00"}
    tile = gallery._tile(item)
    button = _info_button(tile.controls[0].content)
    assert button is not None
    assert not gallery.details_dock.is_open and gallery.details.file_key is None
    button.content.on_click(None)
    assert gallery.details.file_key == "a.png" and gallery.details_dock.is_open
    button.content.on_click(None)
    assert gallery.details_dock.is_open          # already open: stays open, does not toggle
    picker = GalleryPage(None, on_select=lambda key: None)
    assert _info_button(picker._tile({"file_key": "p.png"}).controls[0].content) is None


def test_image_page_info_button_selects_and_opens_the_details(monkeypatch, tmp_path):
    monkeypatch.setattr(Hub, "access_token", "token")
    monkeypatch.setattr(Hub, "download_file", classmethod(lambda cls, *a, **k: None))
    monkeypatch.setattr("app.ui.image_page.Paths.get_image_path", lambda: tmp_path)
    page = SimpleNamespace(run_task=lambda *a, **k: None)
    image_page = ImagePage(Navigator())
    monkeypatch.setattr(type(image_page), "page", property(lambda self: page))
    (tmp_path / "b.png").write_bytes(b"")
    grid = image_page._image_slot(["b.png"], "2026-11-30 00:00:00").content     # #270 a slot takes the files of a batch
    image = grid.controls[0].content          # #270 a slot shows the chat's ImageGrid, one image here
    button = _info_button(image)
    assert button is not None and image.on_tap == image._open
    button.content.on_click(None)
    assert image_page.details.file_key == "b.png" and image_page.details_dock.is_open


########### the contact card in the contacts menu
def test_contacts_menu_cards_use_the_wrap_layout(hub):
    contact = Contact({"id": 1, "name": "Ada", "role": "Guide", "personality": "helpful, attentive and charming"})
    page_card = ContactCard(contact)
    assert not page_card._wrap
    assert page_card.content.controls[0].width == ContactCard.IMAGE                            # image on the left (#283 the placeholder)

    menu = ContactsPage.menu(Navigator(), 1)
    menu_card = [row.controls[0].content for row in menu.controls][0]
    assert menu_card._wrap and not page_card._wrap
    row = menu_card.content.controls[0]
    assert row.controls[-1].width == ContactCard.IMAGE_WRAP                                    # smaller, on the right
    assert row.controls[0] is menu_card._beside
    assert menu_card.content.controls[1] is menu_card._below                                   # the rest of the text under the image

    assert [c.value for c in menu_card._beside.controls][:1] == ["Ada"]                        # name and role beside it
    card = ContactCard(contact, wrap=True)
    assert card._below.visible and card._below.value                                          # the persona under both
    assert ContactCard.IMAGE_WRAP < 120
    assert card.padding == ContactCard.PADDING_WRAP and not page_card.padding                 # clear of the frame's corners


########### the body under the header: at most 1200, centred on the window
def _sized(body, window_width, space, left):
    body._left = lambda: left
    page = SimpleNamespace(width=window_width)
    body._window_width = lambda: page.width
    body._on_size(SimpleNamespace(width=space, height=900))


def test_centered_body_fills_a_narrow_space_and_centres_on_the_window():
    assert CONTENT_MAX_WIDTH == 1200
    body = CenteredBody(ft.Container())
    _sized(body, 600, 560, 20)                      # the default window: fills it
    assert body.body_width() is None and body.body_offset() == 0
    _sized(body, 3000, 2960, 20)                    # no menu, no panel: in the middle of the window
    assert body.body_width() == 1200 and body.body_offset() == 1500 - 600 - 20
    _sized(body, 3000, 3000 - 380 - 20 - 360, 380)  # the menu on the left and the files docked on the right
    assert body.body_width() == 1200 and body.body_offset() == 1500 - 600 - 380
    _sized(body, 1900, 1900 - 380 - 20, 380)        # the menu pushes it: as far left as the space lets it
    assert body.body_width() == 1200 and body.body_offset() == 0
    _sized(body, 1700, 1700 - 20 - 20 - 360, 20)    # a docked panel pushes it: as far right as the space lets it
    assert body.body_width() == 1200 and body.body_offset() == 1300 - 1200
    _sized(body, 2400, 2400 - 380 - 20, 380)
    assert body.body_offset() == 1200 - 600 - 380


def test_side_menu_content_left_is_its_width_while_it_shows(window):
    menu = SideMenu(ft.Container(expand=True), build=lambda: ft.Text("menu"))
    menu.attach()
    assert menu.content_left() == 0
    resize(window, MENU_MIN_WIDTH)
    assert menu.content_left() == MENU_WIDTH
    resize(window, MENU_MIN_WIDTH + 500)              # it grows a little with the window
    assert menu.content_left() == MENU_WIDTH + 50


def test_sides_grow_a_little_and_up_to_a_limit():
    assert side_width(0) == side_width(MENU_MIN_WIDTH) == MENU_WIDTH
    assert side_width(MENU_MIN_WIDTH + 1000) == MENU_WIDTH + 100
    assert side_width(10000) == SIDE_MAX_WIDTH


def test_docked_panel_grows_with_the_menu(window):
    panel = _Panel()
    dock = SideDock(ft.Container(), panel)
    dock._page = lambda: window
    dock.update = lambda: None
    window.width = MENU_MIN_WIDTH + 500
    panel.visible = True
    dock._layout()
    assert panel.width == dock._body.right == MENU_WIDTH + 50


def _body_under_the_header(column, header):
    controls = column.controls
    assert controls[0] is header                    # all the way across
    assert isinstance(controls[1], CenteredBody)
    return controls[1]


def test_chat_conversations_and_contacts_centre_their_body_under_the_header(monkeypatch, hub):
    from app.ui.chat_page import ChatPage
    chat = ChatPage(Navigator())
    body = _body_under_the_header(chat.conversation.content, chat.header)
    assert body._body.content.controls == [chat.history, chat.bubble]
    assert body._left() == 20                       # no menu shown: only the padding

    conversations = ConversationsPage(Navigator())
    column = conversations.files_dock._body.content.content
    assert _body_under_the_header(column, conversations.header)._body.content is conversations.list_view

    contacts = ContactsPage(Navigator())
    column = contacts.side_menu.controls[1].content
    assert _body_under_the_header(column, contacts.header)._body.content is contacts.list_view


########### the third stage: the panel on the right opens by itself
class _Panel(ft.Container):
    WIDTH = 360

    def __init__(self):
        super().__init__(visible=False)


def test_panel_threshold_has_room_for_menu_body_and_panel():
    assert PANEL_MIN_WIDTH == 2 * side_width(PANEL_MIN_WIDTH) + 40 + CONTENT_MAX_WIDTH == 2150     # both sides grown


def test_dock_opens_its_panel_from_the_third_threshold_and_closes_what_it_opened(window):
    opened = []
    panel = _Panel()
    dock = SideDock(ft.Container(), panel, auto_open=lambda: opened.append(1) or setattr(panel, "visible", True))
    dock.attach()
    assert not dock.is_open
    resize(window, MENU_MIN_WIDTH)
    assert not dock.is_open and opened == []
    resize(window, PANEL_MIN_WIDTH)
    assert dock.is_open and opened == [1]
    resize(window, PANEL_MIN_WIDTH + 100)                # still wide: not opened again
    assert opened == [1]
    resize(window, PANEL_MIN_WIDTH - 1)                  # it opened it: closes again
    assert not dock.is_open


def test_dock_keeps_what_the_user_chose(window):
    panel = _Panel()
    dock = SideDock(ft.Container(), panel, auto_open=lambda: setattr(panel, "visible", True))
    dock.attach()
    resize(window, PANEL_MIN_WIDTH)
    dock.close()                                         # the user closed it: stays closed while the window is wide
    resize(window, PANEL_MIN_WIDTH + 50)
    assert not dock.is_open
    resize(window, 1000)
    dock.open_panel()                                    # the user opened it: a narrower window does not close it
    resize(window, PANEL_MIN_WIDTH)
    resize(window, 1000)
    assert dock.is_open


def test_page_shown_on_a_very_wide_window_opens_the_panel(window):
    panel = _Panel()
    dock = SideDock(ft.Container(), panel, auto_open=lambda: setattr(panel, "visible", True))
    window.width = PANEL_MIN_WIDTH
    dock.attach()
    assert dock.is_open
    assert not SideDock(ft.Container(), _Panel()).is_open       # no auto_open: never by itself


def test_files_dock_opens_on_the_source_only_when_there_is_one(window, monkeypatch):
    shown = []
    monkeypatch.setattr(FilesPanel, "show", lambda self, source: shown.append(source) or setattr(self, "visible", True))
    source = [None]
    dock = FilesDock(ft.Container(), source=lambda: source[0])
    window.width = PANEL_MIN_WIDTH
    dock.attach()
    assert not dock.is_open and shown == []              # no conversation yet: no files to show
    source[0] = "files"
    resize(window, 1000)
    resize(window, PANEL_MIN_WIDTH)
    assert dock.is_open and shown == ["files"]
