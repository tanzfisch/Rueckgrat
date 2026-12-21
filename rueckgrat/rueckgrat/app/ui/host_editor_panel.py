"""Editor panel for a single HostConfig (address, models_dir, Hub, Node + services, Chat, Surveillance).

#311 every setting is a DescribedSettingRow: the key and its value on the left, a description on the right, like the
alarm settings of the surveillance app.
"""

from typing import Callable

import flet as ft

from rueckgrat_client.ui import theme
from rueckgrat_client.ui.settings_section import SettingsSection

from app.model.host_config import HostConfig
from app.model.hub_config import HubConfig
from app.model.model_registry import ModelRegistry
from app.model.node_config import NodeConfig
from app.model.node_service_config import NodeServiceConfig
from app.model.surveillance_client_config import SurveillanceClientConfig
from app.ui.described_setting_row import DescribedSettingRow


class HostEditorPanel(ft.Column):
    """Form controls for editing one target host and its enabled features."""

    SERVICE_DESCRIPTIONS = {
        NodeServiceConfig.TEXT_TO_TEXT: "The LLM writes every reply, plans background jobs and calls the tools. At least one is required.",
        NodeServiceConfig.TEXT_TO_INSTRUCT: "A small, fast instruct LLM that improves tool detection next to Laya.",
        NodeServiceConfig.TEXT_TO_IMAGE: "Image tools (pictures on request, contact photos) and contact profile pictures.",
        NodeServiceConfig.TEXT_TO_SPEECH: "Replies read aloud, text into audio files.",
        NodeServiceConfig.SPEECH_TO_TEXT: "Speak into the chat with the mic, record in the transcribe app.",
        NodeServiceConfig.TEXT_TO_EMBEDDING: "This is the long-term memory of your contacts.",
        NodeServiceConfig.TEXT_TO_DECISION: "Tool detection using Laya. Laya is less resource hungry but also less accurate.",
        NodeServiceConfig.CAMERA_RELAY: "Finds the IP cameras (ONVIF, mDNS, RTSP) in this machine's network and relays their live streams (go2rtc) through the hub to the surveillance app.",
    }

    def __init__(
        self,
        host: HostConfig,
        registry: ModelRegistry,
        on_change: Callable[[], None],
        on_remove: Callable[[], None],
        can_remove: bool = True,
    ):
        self._host = host
        self._registry = registry
        self._on_change = on_change
        self._on_remove = on_remove
        self._can_remove = can_remove
        super().__init__(spacing=16, expand=True, scroll=ft.ScrollMode.AUTO)
        self._rebuild()

    @staticmethod
    def _parse_int(value: str, fallback: int) -> int:
        try:
            return int(value.strip())
        except ValueError:
            return fallback

    @staticmethod
    def _parse_float(value: str, fallback: float) -> float:
        try:
            return float(value.strip())
        except ValueError:
            return fallback

    @staticmethod
    def _subheading(text: str) -> ft.Text:
        return ft.Text(text, color=theme.TEXT_LABEL, size=theme.scaled(13), weight=ft.FontWeight.W_600)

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
            self._build_general_section(),
            self._build_hub_section(),
            self._build_node_section(),
            self._build_clients_section(),
        ]

    def _build_general_section(self) -> ft.Control:
        addr_field = ft.TextField(
            label="Host IPv4 address",
            hint_text="e.g. 192.168.2.39",
            value=self._host.get_addr(),
            on_change=lambda e: (self._host.set_addr(e.control.value or ""), self._emit_change()),
        )
        models_field = ft.TextField(
            label="Models directory",
            hint_text=HostConfig.DEFAULT_MODELS_DIR,
            value=self._host.get_models_dir(),
            on_change=lambda e: (self._host.set_models_dir(e.control.value or ""), self._emit_change()),
        )
        header_row = ft.Row(
            [
                ft.Text("Target Host", style=theme.STYLES["section_heading"], expand=True),
                ft.OutlinedButton(
                    "Remove host",
                    icon=ft.Icons.DELETE_OUTLINE,
                    disabled=not self._can_remove,
                    on_click=lambda e: self._on_remove(),
                ),
            ],
            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
        )
        return self._card(
            header_row,
            DescribedSettingRow(addr_field, "IPv4 address of this target machine in your network (addr)."),
            DescribedSettingRow(models_field, "Folder on this host where the AI models are stored (models_dir), e.g. " + HostConfig.DEFAULT_MODELS_DIR + "."),
        )

    def _build_hub_section(self) -> ft.Control:
        hub = self._host.get_hub()
        toggle = ft.Switch(
            label="Run Rückgrat Hub",
            value=hub is not None,
            on_change=lambda e: (self._host.set_hub_enabled(bool(e.control.value)), self._emit_change(rebuild=True)),
        )
        items: list[ft.Control] = [
            DescribedSettingRow(toggle, "This is the server the apps log in to. Exactly one is required."),
        ]
        if hub is not None:
            items.append(DescribedSettingRow(
                ft.TextField(
                    label="Hub port",
                    value=str(hub.get_port()),
                    on_change=lambda e: (hub.set_port(self._parse_int(e.control.value or "", hub.get_port())), self._emit_change()),
                ),
                f"Port the hub listens on (hub.port). Default {HubConfig.DEFAULT_PORT}.",
            ))
            items.append(DescribedSettingRow(
                ft.Dropdown(
                    label="Signup mode",
                    value=hub.get_signup_mode(),
                    options=[
                        ft.dropdown.Option("invite", "invite (invite token required)"),
                        ft.dropdown.Option("open", "open (anyone can sign up)"),
                    ],
                    on_select=lambda e: (hub.set_signup_mode(e.control.value or HubConfig.DEFAULT_SIGNUP_MODE), self._emit_change()),
                ),
                "invite: signing up needs an invite token. open: anyone can sign up (hub.signup_mode).",
            ))

            secret_field = ft.TextField(
                label="Hub secret key",
                hint_text="optional, >= 32 chars",
                value=hub.get_secret_key(),
                password=True,
                can_reveal_password=True,
                on_change=lambda e: (hub.set_secret_key(e.control.value or ""), self._emit_change()),
            )

            def generate_secret(_e):
                new_key = HubConfig.generate_secret_key()
                hub.set_secret_key(new_key)
                secret_field.value = new_key
                if secret_field.page is not None:
                    secret_field.update()
                self._emit_change()

            items.append(DescribedSettingRow(
                secret_field,
                "Signs the hub's login tokens (hub.secret_key), at least 32 characters. Leave empty to let the hub use its fallback key, or click Generate.",
                ft.OutlinedButton("Generate", icon=ft.Icons.VPN_KEY_OUTLINED, on_click=generate_secret),
            ))

            nomad_field = ft.TextField(
                label="Project NOMAD URL",
                hint_text="e.g. http://192.168.2.158:8080",
                value=hub.get_nomad_url(),
                on_blur=lambda e: (
                    hub.set_nomad_url(e.control.value or ""),
                    setattr(e.control, "value", hub.get_nomad_url()),
                    e.control.update() if e.control.page is not None else None,
                    self._emit_change(),
                ),
                on_change=lambda e: (hub.set_nomad_url(e.control.value or ""), self._emit_change()),
            )
            items.append(DescribedSettingRow(
                nomad_field,
                "Optional. Where Project NOMAD runs in your network: your offline internet, which Rückgrat uses like the internet but offline (hub.nomad_url, http(s)://host[:port]).",
            ))
            meilisearch_field = ft.TextField(
                label="Meilisearch port",
                value=str(hub.get_meilisearch_port()),
                on_change=lambda e: (
                    hub.set_meilisearch_port(self._parse_int(e.control.value or "", hub.get_meilisearch_port())),
                    self._emit_change(),
                ),
            )
            items.append(DescribedSettingRow(
                meilisearch_field,
                f"Optional. Port of Meilisearch on the NOMAD host, which the hub's offline library search uses when it "
                f"runs there (hub.meilisearch_port). Default {HubConfig.DEFAULT_MEILISEARCH_PORT}.",
            ))
            items.append(DescribedSettingRow(
                ft.TextField(
                    label="Fetch allow",
                    hint_text="e.g. 192.168.2.0/24, nas.local",
                    value=hub.get_fetch_allow(),
                    on_change=lambda e: (hub.set_fetch_allow(e.control.value or ""), self._emit_change()),
                ),
                "Optional. Local addresses, CIDRs or host names the hub may fetch, comma separated (hub.fetch_allow). Empty: the hub fetches from the public internet only.",
            ))

            # File share
            items.append(DescribedSettingRow(
                ft.Dropdown(
                    label="Network file share",
                    value=hub.get_file_share_kind(),
                    options=[
                        ft.dropdown.Option("none", "none (disabled)"),
                        ft.dropdown.Option("webdav", "webdav"),
                        ft.dropdown.Option("smb", "smb"),
                    ],
                    on_select=lambda e: (hub.set_file_share_kind(e.control.value or "none"), self._emit_change(rebuild=True)),
                ),
                "Mount your contacts files (one folder per contact) as a network drive on your computers, log in with your hub user: none, webdav (served by the hub) or smb (the smb service next to it).",
            ))
            if hub.get_file_share_kind() == "smb":
                items.append(DescribedSettingRow(
                    ft.TextField(
                        label="SMB port",
                        value=str(hub.get_smb_port()),
                        on_change=lambda e: (hub.set_smb_port(self._parse_int(e.control.value or "", hub.get_smb_port())), self._emit_change()),
                    ),
                    f"Port the smb service listens on (hub.file_share.port). Default {HubConfig.DEFAULT_SMB_PORT}.",
                ))
            if hub.get_file_share_kind() != "none":
                items.append(DescribedSettingRow(
                    ft.TextField(
                        label="Excluded names",
                        value=hub.get_file_share_exclude(),
                        on_change=lambda e: (hub.set_file_share_exclude(e.control.value or ""), self._emit_change()),
                    ),
                    "File and folder names the share leaves out, comma separated (hub.file_share.exclude).",
                ))

            # Maintenance
            items.append(self._subheading("Maintenance schedule (user local time)"))
            items.append(DescribedSettingRow(
                ft.TextField(
                    label="Nightly start (HH:MM)",
                    value=hub.get_maintenance_start(),
                    on_change=lambda e: (hub.set_maintenance_start(e.control.value or ""), self._emit_change()),
                ),
                "Start of the nightly maintenance (conversation summaries), in each user's local time (hub.maintenance.start).",
            ))
            items.append(DescribedSettingRow(
                ft.TextField(
                    label="Nightly end (HH:MM)",
                    value=hub.get_maintenance_end(),
                    on_change=lambda e: (hub.set_maintenance_end(e.control.value or ""), self._emit_change()),
                ),
                "End of the nightly maintenance, in each user's local time (hub.maintenance.end).",
            ))
            items.append(DescribedSettingRow(
                ft.TextField(
                    label="Nightly batch",
                    value=str(hub.get_maintenance_batch()),
                    on_change=lambda e: (hub.set_maintenance_batch(self._parse_int(e.control.value or "", hub.get_maintenance_batch())), self._emit_change()),
                ),
                "Maintenance items per night (hub.maintenance.batch).",
            ))
            items.append(DescribedSettingRow(
                ft.TextField(
                    label="Day interval (min)",
                    value=str(hub.get_maintenance_interval()),
                    on_change=lambda e: (hub.set_maintenance_interval(self._parse_int(e.control.value or "", hub.get_maintenance_interval())), self._emit_change()),
                ),
                "Maintenance during the day runs every this many minutes. 0: never (hub.maintenance.interval).",
            ))
            items.append(DescribedSettingRow(
                ft.TextField(
                    label="Day batch",
                    value=str(hub.get_maintenance_small_batch()),
                    on_change=lambda e: (hub.set_maintenance_small_batch(self._parse_int(e.control.value or "", hub.get_maintenance_small_batch())), self._emit_change()),
                ),
                "Maintenance items per daytime run (hub.maintenance.small_batch).",
            ))

            # Tasks
            items.append(self._subheading("Scheduled tasks"))
            items.append(DescribedSettingRow(
                ft.TextField(
                    label="Max open tasks per user",
                    value=str(hub.get_tasks_max()),
                    on_change=lambda e: (hub.set_tasks_max(self._parse_int(e.control.value or "", hub.get_tasks_max())), self._emit_change()),
                ),
                "How many open tasks a user may have at most (hub.tasks.max).",
            ))
            items.append(DescribedSettingRow(
                ft.TextField(
                    label="Min repeat interval (min)",
                    value=str(hub.get_tasks_min_interval()),
                    on_change=lambda e: (hub.set_tasks_min_interval(self._parse_int(e.control.value or "", hub.get_tasks_min_interval())), self._emit_change()),
                ),
                "A task repeats at most every this many minutes (hub.tasks.min_interval).",
            ))

        return self._card(SettingsSection("Hub", *items))

    def _build_node_section(self) -> ft.Control:
        node = self._host.get_node()
        toggle = ft.Switch(
            label="Run Rückgrat Node",
            value=node is not None,
            on_change=lambda e: (self._host.set_node_enabled(bool(e.control.value)), self._emit_change(rebuild=True)),
        )
        items: list[ft.Control] = [
            DescribedSettingRow(toggle, "Runs the AI services. One or more machines can be nodes."),
        ]
        if node is not None:
            items.append(DescribedSettingRow(
                ft.TextField(
                    label="Node port",
                    value=str(node.get_port()),
                    on_change=lambda e: (node.set_port(self._parse_int(e.control.value or "", node.get_port())), self._emit_change()),
                ),
                f"Port the node listens on (node.port). Default {NodeConfig.DEFAULT_PORT}.",
            ))
            items.append(self._subheading("Node services"))

            for svc_type in NodeServiceConfig.ALL_TYPES:
                items.append(self._build_service_block(node, svc_type))

        return self._card(SettingsSection("Node", *items))

    def _build_service_block(self, node: NodeConfig, svc_type: str) -> ft.Control:
        svc = node.get_service(svc_type)
        label = NodeServiceConfig.LABELS.get(svc_type, svc_type)
        cb = ft.Checkbox(
            label=label,
            value=svc is not None,
            on_change=lambda e, st=svc_type: (
                node.set_service_enabled(st, bool(e.control.value), self._registry),
                self._emit_change(rebuild=True),
            ),
        )
        header = DescribedSettingRow(cb, self.SERVICE_DESCRIPTIONS.get(svc_type, ""))
        if svc is None:
            return header

        details: list[ft.Control] = []
        if svc.is_llm():
            known_models = self._registry.list_llm_models()
            current_model = svc.get_model()
            if current_model and current_model not in known_models:
                known_models = [current_model, *known_models]

            def on_model_selected(e, target_svc=svc):
                chosen = e.control.value or ""
                target_svc.set_model(chosen)
                if target_svc.get_type() == NodeServiceConfig.TEXT_TO_TEXT:
                    target_svc.apply_registry_defaults(self._registry)
                self._emit_change(rebuild=True)

            model_control: ft.Control
            if known_models:
                model_control = ft.Dropdown(
                    label="Model",
                    value=current_model,
                    options=[ft.dropdown.Option(m, m) for m in known_models],
                    on_select=on_model_selected,
                )
                model_note = "The model this llama-server loads, from registry.json."
            else:
                model_control = ft.TextField(
                    label="Model",
                    value=current_model,
                    on_change=lambda e, target_svc=svc: (target_svc.set_model(e.control.value or ""), self._emit_change()),
                )
                model_note = "The model this llama-server loads."
            if svc.get_type() == NodeServiceConfig.TEXT_TO_TEXT:
                model_note += " Choosing another model applies its defaults from the registry."

            details.append(DescribedSettingRow(model_control, model_note + " (model)"))
            details.append(DescribedSettingRow(
                ft.TextField(
                    label="Port",
                    value=str(svc.get_port()),
                    on_change=lambda e, target_svc=svc: (target_svc.set_port(self._parse_int(e.control.value or "", target_svc.get_port())), self._emit_change()),
                ),
                "Port this llama-server listens on (port).",
            ))
            details.append(DescribedSettingRow(
                ft.TextField(
                    label="max_context",
                    value=str(svc.get_max_context()),
                    on_change=lambda e, target_svc=svc: (target_svc.set_max_context(self._parse_int(e.control.value or "", target_svc.get_max_context())), self._emit_change()),
                ),
                "Context size in tokens given to llama-server (max_context).",
            ))
            details.append(DescribedSettingRow(
                ft.TextField(
                    label="gpu_layers",
                    value=str(svc.get_gpu_layers()),
                    on_change=lambda e, target_svc=svc: (target_svc.set_gpu_layers(self._parse_int(e.control.value or "", target_svc.get_gpu_layers())), self._emit_change()),
                ),
                "How many model layers llama-server puts on the GPU. -1: all (gpu_layers).",
            ))
            details.append(DescribedSettingRow(
                ft.Dropdown(
                    label="flash_attn",
                    value=svc.get_flash_attn(),
                    options=[ft.dropdown.Option(v, v) for v in NodeServiceConfig.FLASH_ATTN_VALUES],
                    on_select=lambda e, target_svc=svc: (target_svc.set_flash_attn(e.control.value or "on"), self._emit_change()),
                ),
                "Flash attention of llama-server: on, off or auto (flash_attn).",
            ))
            details.append(DescribedSettingRow(
                ft.TextField(
                    label="temp",
                    value=str(svc.get_temp()),
                    on_change=lambda e, target_svc=svc: (target_svc.set_temp(self._parse_float(e.control.value or "", target_svc.get_temp())), self._emit_change()),
                ),
                "Sampling temperature of the model (temp).",
            ))
            details.append(DescribedSettingRow(
                ft.TextField(
                    label="n_parallel",
                    value=str(svc.get_n_parallel()),
                    on_change=lambda e, target_svc=svc: (target_svc.set_n_parallel(self._parse_int(e.control.value or "", target_svc.get_n_parallel())), self._emit_change()),
                ),
                "How many requests llama-server handles in parallel (n_parallel).",
            ))
            details.append(DescribedSettingRow(
                ft.TextField(
                    label="extra_args",
                    value=svc.get_extra_args(),
                    on_change=lambda e, target_svc=svc: (target_svc.set_extra_args(e.control.value or ""), self._emit_change()),
                ),
                "Optional extra llama-server flags (extra_args).",
            ))
        elif svc_type == NodeServiceConfig.TEXT_TO_SPEECH:
            details.append(DescribedSettingRow(
                ft.Dropdown(
                    label="TTS model",
                    value=svc.get_model(),
                    options=[
                        ft.dropdown.Option("chatterbox_multilingual", "chatterbox_multilingual (23 languages)"),
                        ft.dropdown.Option("chatterbox", "chatterbox (English only)"),
                    ],
                    on_select=lambda e, target_svc=svc: (target_svc.set_model(e.control.value or NodeServiceConfig.DEFAULT_TTS_MODEL), self._emit_change()),
                ),
                "chatterbox_multilingual speaks 23 languages, chatterbox is English only (model).",
            ))
        elif svc_type == NodeServiceConfig.SPEECH_TO_TEXT:
            details.append(DescribedSettingRow(
                ft.TextField(
                    label="Parallel workers",
                    value=str(svc.get_workers()),
                    on_change=lambda e, target_svc=svc: (target_svc.set_workers(self._parse_int(e.control.value or "", target_svc.get_workers())), self._emit_change()),
                ),
                "How many transcriptions run in parallel (workers).",
            ))

        if not details:
            return header

        return ft.Column(
            [
                header,
                ft.Container(
                    content=ft.Column(details, spacing=0, horizontal_alignment=ft.CrossAxisAlignment.STRETCH),
                    bgcolor=theme.SURFACE_2,
                    border_radius=8,
                    padding=12,
                    margin=ft.Margin(left=24, top=0, right=0, bottom=4),
                ),
            ],
            spacing=4,
        )

    def _build_clients_section(self) -> ft.Control:
        chat_cb = ft.Switch(
            label="Install Rückgrat Chat",
            value=self._host.is_chat_enabled(),
            on_change=lambda e: (self._host.set_chat_enabled(bool(e.control.value)), self._emit_change()),
        )
        surv = self._host.get_surveillance()
        surv_cb = ft.Switch(
            label="Install Rückgrat Surveillance",
            value=surv is not None,
            on_change=lambda e: (self._host.set_surveillance_enabled(bool(e.control.value)), self._emit_change(rebuild=True)),
        )
        items: list[ft.Control] = [
            DescribedSettingRow(chat_cb, "The Rückgrat chat app on this host. Chat, voice and the transcribe app (chat)."),
            DescribedSettingRow(surv_cb, "A desktop app to watch your camera feeds live and look back through their timelines (surveillance)."),
        ]
        if surv is not None:
            items.append(DescribedSettingRow(
                ft.TextField(
                    label="Surveillance hub host",
                    value=surv.get_hub_host(),
                    hint_text=SurveillanceClientConfig.DEFAULT_HUB_HOST,
                    on_change=lambda e: (surv.set_hub_host(e.control.value or ""), self._emit_change()),
                ),
                f"Hub address the surveillance client connects to (surveillance.hub_host). Default {SurveillanceClientConfig.DEFAULT_HUB_HOST}.",
            ))
            items.append(DescribedSettingRow(
                ft.TextField(
                    label="Surveillance hub port",
                    value=str(surv.get_hub_port()),
                    on_change=lambda e: (surv.set_hub_port(self._parse_int(e.control.value or "", surv.get_hub_port())), self._emit_change()),
                ),
                f"Hub port the surveillance client connects to (surveillance.hub_port). Default {SurveillanceClientConfig.DEFAULT_HUB_PORT}.",
            ))
        return self._card(SettingsSection("Desktop Clients", *items))
