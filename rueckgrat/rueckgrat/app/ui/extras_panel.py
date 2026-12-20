"""Editor panel for top-level installer options: Cloudflare tunnel, default users, Hugging Face token, Android APK.

#311 every setting is a DescribedSettingRow: the key and its value on the left, a description on the right, like the
alarm settings of the surveillance app.
"""

from typing import Callable

import flet as ft

from rueckgrat_client.ui import theme
from rueckgrat_client.ui.settings_section import SettingsSection

from app.model.default_user_config import DefaultUserConfig
from app.model.install_config import InstallConfig
from app.ui.described_setting_row import DescribedSettingRow


class ExtrasPanel(ft.Column):
    """Form controls for global options outside individual hosts."""

    def __init__(self, config: InstallConfig, on_change: Callable[[], None]):
        self._config = config
        self._on_change = on_change
        self._new_user_name: ft.TextField | None = None
        self._new_user_email: ft.TextField | None = None
        super().__init__(spacing=16, expand=True, scroll=ft.ScrollMode.AUTO)
        self._rebuild()

    @staticmethod
    def _parse_int(value: str, fallback: int) -> int:
        try:
            return int(value.strip())
        except ValueError:
            return fallback

    def _emit_change(self, rebuild: bool = False) -> None:
        if rebuild:
            self._rebuild()
            if self.page is not None:
                self.update()
        self._on_change()

    def _card(self, *controls: ft.Control) -> ft.Container:
        return ft.Container(
            content=ft.Column(list(controls), spacing=10, horizontal_alignment=ft.CrossAxisAlignment.STRETCH),
            bgcolor=theme.SURFACE,
            border_radius=12,
            padding=16,
        )

    def _rebuild(self) -> None:
        self.controls = [
            self._build_cloudflare_section(),
            self._build_users_section(),
            self._build_tokens_and_apk_section(),
        ]

    def _build_cloudflare_section(self) -> ft.Control:
        cf = self._config.get_cloudflare()

        def on_toggle(e):
            enabled = bool(e.control.value)
            cf.set_enabled(enabled)
            if enabled and not cf.get_hub_addr():
                cf.sync_from_hosts(self._config.get_hosts())
            self._emit_change(rebuild=True)

        toggle = ft.Switch(
            label="Cloudflare tunnel",
            value=cf.is_enabled(),
            on_change=on_toggle,
        )
        items: list[ft.Control] = [
            DescribedSettingRow(toggle, "Reach the hub from outside your network through a Cloudflare tunnel (cloudflared), requires no open ports (cloudflare.enabled)."),
        ]
        if cf.is_enabled():
            def sync_hub(_e):
                cf.sync_from_hosts(self._config.get_hosts())
                self._emit_change(rebuild=True)

            items.append(DescribedSettingRow(
                ft.TextField(
                    label="Cloudflare node IPv4 address",
                    hint_text="e.g. 192.168.2.177",
                    value=cf.get_addr(),
                    on_change=lambda e: (cf.set_addr(e.control.value or ""), self._emit_change()),
                ),
                "The machine cloudflared runs on, meant to be its own machine, not the hub (cloudflare.addr).",
            ))
            items.append(DescribedSettingRow(
                ft.TextField(
                    label="Target Hub IPv4 address",
                    value=cf.get_hub_addr(),
                    on_change=lambda e: (cf.set_hub_addr(e.control.value or ""), self._emit_change()),
                ),
                "The hub the tunnel leads to (cloudflare.hub_addr). Use Hub host takes the first hub of the hosts.",
                ft.OutlinedButton("Use Hub host", icon=ft.Icons.SYNC, on_click=sync_hub),
            ))
            items.append(DescribedSettingRow(
                ft.TextField(
                    label="Target Hub port",
                    value=str(cf.get_hub_port()),
                    on_change=lambda e: (cf.set_hub_port(self._parse_int(e.control.value or "", cf.get_hub_port())), self._emit_change()),
                ),
                "Port of the hub the tunnel leads to (cloudflare.hub_port).",
            ))
            items.append(DescribedSettingRow(
                ft.TextField(
                    label="Cloudflare tunnel token",
                    value=cf.get_token(),
                    password=True,
                    can_reveal_password=True,
                    on_change=lambda e: (cf.set_token(e.control.value or ""), self._emit_change()),
                ),
                "The token of your Cloudflare tunnel, saved in the configuration (cloudflare.token).",
            ))

        return self._card(SettingsSection("Cloudflare Tunnel", *items))

    def _build_users_section(self) -> ft.Control:
        self._new_user_name = ft.TextField(label="User name", hint_text="e.g. martin")
        self._new_user_email = ft.TextField(label="Email (optional)", hint_text="optional")

        def add_user(_e):
            if self._new_user_name is None or self._new_user_email is None:
                return
            name = (self._new_user_name.value or "").strip()
            email = (self._new_user_email.value or "").strip() or None
            if not name:
                return
            self._config.add_user(DefaultUserConfig(name=name, email=email))
            self._emit_change(rebuild=True)

        rows: list[ft.Control] = [
            DescribedSettingRow(self._new_user_name, "Create some default users on the hub right with the installation (users[].name)."),
            DescribedSettingRow(
                self._new_user_email,
                "The new user's email, may stay empty (users[].email).",
                ft.FilledButton("Add user", icon=ft.Icons.PERSON_ADD_OUTLINED, on_click=add_user),
            ),
        ]

        users = self._config.get_users()
        if not users:
            rows.append(ft.Text("No default users configured.", color=theme.TEXT_DIM))
        else:
            for idx, user in enumerate(users):
                label = user.get_name()
                if user.get_email():
                    label = f"{label}  <{user.get_email()}>"
                rows.append(
                    ft.Container(
                        content=ft.Row(
                            [
                                ft.Icon(ft.Icons.PERSON_OUTLINE, size=18, color=theme.TEXT_LABEL),
                                ft.Text(label, expand=True),
                                ft.IconButton(
                                    icon=ft.Icons.DELETE_OUTLINE,
                                    tooltip="Remove user",
                                    on_click=lambda e, i=idx: (self._config.remove_user(i), self._emit_change(rebuild=True)),
                                ),
                            ],
                            spacing=8,
                            vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        ),
                        bgcolor=theme.SURFACE_2,
                        border_radius=8,
                        padding=ft.Padding(left=12, top=4, right=4, bottom=4),
                    )
                )

        return self._card(SettingsSection("Default Hub Users", *rows))

    def _build_tokens_and_apk_section(self) -> ft.Control:
        hf_field = ft.TextField(
            label="Hugging Face token",
            hint_text="optional",
            value=self._config.get_hf_token(),
            password=True,
            can_reveal_password=True,
            on_change=lambda e: (self._config.set_hf_token(e.control.value or ""), self._emit_change()),
        )
        apk_switch = ft.Switch(
            label="Android APK",
            value=self._config.is_chat_apk_enabled(),
            on_change=lambda e: (self._config.set_chat_apk_enabled(bool(e.control.value)), self._emit_change()),
        )
        return self._card(SettingsSection(
            "Models & Mobile Build",
            DescribedSettingRow(hf_field, "Optional. Some models on Hugging Face (gated ones) can only be downloaded with your access token. Empty: not saved, an existing token in .env stays (hf_token)."),
            DescribedSettingRow(apk_switch, "The chat app for Android phones, built at the end of the install (chat_apk)."),
        ))
