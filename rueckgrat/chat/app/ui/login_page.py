import flet as ft

from app.ui import BasePage
from app.ui.widgets import OneLineBubble, Header
from app.utils import Hub
from rueckgrat_client.common import get_logger, Debounce
from app.ui import theme

from rueckgrat_client.common.i18n import t

logger = get_logger()


class UserSelectionPage(ft.Column):
    def __init__(self, users, user_chosen, goto_create):
        super().__init__(expand=True, spacing=8, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        items = []
        for user in users:
            bubble = OneLineBubble(user["username"], user["id"])
            bubble.on_click = lambda e, u=user["username"], i=user["id"]: user_chosen(u, i)
            items.append(bubble)

        self.controls = [
            ft.Container(
                expand=True,
                margin=20,
                content=ft.Column(
                    expand=True,
                    scroll=ft.ScrollMode.AUTO,
                    alignment=ft.MainAxisAlignment.CENTER,
                    spacing=8,
                    controls=items,
                ),
            ),
            ft.Container(
                padding=10,
                margin=10,
                content=ft.Button(
                    t("auth.add_user"),
                    on_click=lambda e: goto_create(),
                    **theme.STYLES["button"],
                ),
            )
        ]


class PasswordPage(ft.Container):
    # ask_name: invite mode, the user types their name instead of picking it from a list
    def __init__(self, goto_select, check_login, ask_name=False):
        self.user_bubble = OneLineBubble()
        self.user_bubble.visible = not ask_name
        self.name_edit = ft.TextField(
            label=t("auth.name"),
            visible=ask_name,
            autofocus=ask_name,
            text_align=ft.TextAlign.CENTER,
            **theme.STYLES["field"],
        )
        self.password_edit = ft.TextField(
            label=t("auth.password") if ask_name else None,
            password=True,
            can_reveal_password=True,
            text_align=ft.TextAlign.CENTER,
            autofocus=not ask_name,
            on_submit=lambda e: check_login(),
            **theme.STYLES["field"],
        )
        self.error_text = ft.Text("", color=theme.ERROR, visible=False, text_align=ft.TextAlign.CENTER)
        super().__init__(
            expand=True,
            margin=20,
            content=ft.Column(
                expand=True,
                spacing=8,
                horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
                controls=[
                    ft.Container(expand=True),
                    self.user_bubble,
                    self.name_edit,
                    self.password_edit,
                    self.error_text,
                    ft.Container(expand=True),
                    ft.Row(
                        controls=[
                            ft.Button(t("auth.sign_up") if ask_name else t("auth.change_user"), expand=True, on_click=lambda e: goto_select(), **theme.STYLES["button"]),
                            ft.Button(t("auth.login"), expand=True, on_click=lambda e: check_login(), **theme.STYLES["button"]),
                        ]
                    ),
                ],
            ),
        )

    def show_error(self, message: str | None):
        self.error_text.value = message or ""
        self.error_text.visible = bool(message)
        self.update()

class AddUserPage(ft.Column):
    def __init__(self, create_user, goto_select, invite_required=False):
        super().__init__(expand=True, spacing=8)
        self.name_edit = ft.TextField(label=t("auth.name"), expand=True, **theme.STYLES["field"])
        self.pass_edit = ft.TextField(label=t("auth.password"), password=True, can_reveal_password=True, expand=True, **theme.STYLES["field"])
        # only shown when the hub runs in invite mode
        self.invite_edit = ft.TextField(label=t("auth.invite_code"), visible=invite_required, expand=True, **theme.STYLES["field"])
        self.email_edit = ft.TextField(label=t("auth.invite_email"), visible=invite_required, expand=True, **theme.STYLES["field"])
        self.error_text = ft.Text("", color=theme.ERROR, visible=False, text_align=ft.TextAlign.CENTER)

        self.controls = [
            ft.Container(
                expand=True,
                margin=20,
                content=ft.Column(
                    expand=True,
                    scroll=ft.ScrollMode.AUTO,
                    alignment=ft.MainAxisAlignment.CENTER,
                    spacing=8,
                    controls=[
                        self.name_edit,
                        self.pass_edit,
                        self.invite_edit,
                        self.email_edit,
                        self.error_text,
                    ]
                )
            ),
            ft.Container(
                padding=10,
                margin=10,
                content=ft.Row(
                    controls=[
                        ft.Button(t("common.cancel"), expand=True, on_click=lambda e: goto_select(), **theme.STYLES["button"]),
                        ft.Button(t("auth.create"), expand=True, on_click=lambda e: create_user(), **theme.STYLES["button"]),
                    ]
                ),                
            )
        ]

    def show_error(self, message: str | None):
        self.error_text.value = message or ""
        self.error_text.visible = bool(message)
        self.update()


class LoginPage(BasePage):
    def __init__(self, navigator):
        super().__init__(navigator)
        self.expand = True
        self.spacing = 0
        self.invite_required = Hub.get_signup_mode() == "invite"
        # invite mode: users must not see who else has an account, so the
        # roster is never fetched and the name is typed in on the login page
        self.users = [] if self.invite_required else Hub.get_users()
        self.selected_user = None
        self.user_name = None

        self.user_page = UserSelectionPage(self.users, self.user_chosen, self.goto_create_user)
        # #282 a fast double click or enter logs in or signs up once
        self.pass_page = PasswordPage(
            self.goto_create_user if self.invite_required else self.goto_select_user,
            Debounce(self.check_login),
            ask_name=self.invite_required,
        )
        self.add_page = AddUserPage(Debounce(self.create_user), self.goto_select_user, self.invite_required)

        if self.invite_required:
            start = self.pass_page
        elif not self.users:
            start = self.add_page
        elif len(self.users) == 1:
            start = self.pass_page
            u = self.users[0]
            self.user_name = u["username"]
            self.pass_page.user_bubble.set(u["username"], u["id"])
        else:
            start = self.user_page

        # only the menu button, so the network settings can be changed before logging in
        self.header = Header(navigator, False, False)
        self.slot = ft.Container(expand=True, content=start)
        # the wallpaper fills the page behind the form, dark or bright with the mode
        self.controls = [
            ft.Container(
                expand=True,
                image=ft.DecorationImage(src=theme.wallpaper(), fit=ft.BoxFit.COVER),
                content=ft.Column(
                    expand=True,
                    spacing=0,
                    controls=[
                        ft.Container(padding=ft.Padding.only(left=20, top=20, right=20), content=self.header),
                        self.slot,
                    ],
                ),
            )
        ]

    def _show(self, widget):
        self.slot.content = widget
        self.slot.update()

    def goto_create_user(self):
        self._show(self.add_page)

    def goto_select_user(self):
        self.pass_page.password_edit.value = ""
        self.pass_page.error_text.visible = False
        # invite mode has no user list, go back to the name + password login
        self._show(self.pass_page if self.invite_required else self.user_page)

    def user_chosen(self, name, uid):
        self.user_name = name
        self.pass_page.user_bubble.set(name, uid)
        self._show(self.pass_page)

    def create_user(self):
        name = (self.add_page.name_edit.value or "").strip()
        pwd = self.add_page.pass_edit.value or ""
        invite = None
        email = None

        if self.invite_required:
            invite = (self.add_page.invite_edit.value or "").strip()
            email = (self.add_page.email_edit.value or "").strip() or None
            if not invite:
                self.add_page.show_error(t("auth.invite_required"))
                return

        user_id, error = Hub.create_user(name, pwd, invite, email)
        if error:
            self.add_page.show_error(error)
            return

        self.add_page.show_error(None)
        error = Hub.login_user(name, pwd)
        if error:
            self.add_page.show_error(t("auth.created_login_failed", error=error))
        else:
            self.on_successful_login()

    def check_login(self):
        if self.invite_required:
            self.user_name = (self.pass_page.name_edit.value or "").strip()
        pwd = self.pass_page.password_edit.value or ""
        error = Hub.login_user(self.user_name, pwd)
        if error:
            self.pass_page.show_error(error)
        else:
            self.on_successful_login()

    def on_successful_login(self):
        if not (Hub.get_user_data() or {}).get("profile"):     # /users/me always carries profile_image_key
            self.navigator("user_profile_wizz", first_setup=True)
        else:
            self.navigator("contacts")