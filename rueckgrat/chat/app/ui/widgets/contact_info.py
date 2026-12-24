import flet as ft
from rueckgrat_client.ui.app_dialog import AppDialog
from app.ui import theme
from rueckgrat_client.common.i18n import t
from app.utils import Contact, Hub
from rueckgrat_client.common import Utils
from app.ui.widgets.message_box import MessageBox


def _field(label: str, value) -> ft.Control | None:
    if not value:
        return None
    return ft.Column(
        [ft.Text(label, color=theme.TEXT_DIM, size=12), ft.Text(str(value), no_wrap=False, selectable=True)],
        spacing=2,
        tight=True,
    )


class ContactInfo:
    """dialog with what the contact list knows about a contact plus its memories from the hub"""

    @classmethod
    def show(cls, page: ft.Page, contact: Contact):
        profile = Utils.get_nested_value(contact.data, ["profile"], {})
        fields = [
            _field(t("contact_info.field_gender"), contact.get_gender()),
            _field(t("contact_info.field_role"), contact.get_role()),
            _field(t("contact_info.field_personality"), contact.get_persona()),
            _field(t("contact_info.field_background"), profile.get("background_hook")),
            _field(t("contact_info.field_relationship"), profile.get("relationship")),
            _field(t("contact_info.field_voice"), contact.get_voice_id()),
            _field(t("contact_info.field_created"), str(contact.data.get("created_at") or "")[:16]),
        ]

        memories = Hub.get_contact_memories(contact.get_id())
        memory_list = ft.ListView(spacing=8, padding=ft.Padding.only(top=8))
        memory_tab = ft.Tab(label=t("contact_info.tab_memories", count=len(memories or [])))

        def delete_memory(row: ft.Row, button: ft.IconButton, memory_id: int):
            def delete():
                # the hub can take seconds on mobile data: disable the button until it answers
                button.disabled = True
                button.update()
                if Hub.delete_contact_memory(contact.get_id(), memory_id):
                    memory_list.controls.remove(row)
                    memory_tab.label = t("contact_info.tab_memories", count=len(memory_list.controls))
                    if not memory_list.controls:
                        memory_list.controls.append(ft.Text(t("contact_info.no_memories"), color=theme.TEXT_DIM))
                    memory_tab.update()
                    memory_list.update()
                else:
                    button.disabled = False
                    button.update()
                    MessageBox.error(page, t("contact_info.delete_memory_error"))

            MessageBox.confirm(page, t("contact_info.delete_memory_confirm"), on_confirm=delete,
                               title=t("contact_info.delete_memory_title"), ok_text=t("common.delete"))

        def memory_row(m: dict) -> ft.Row:
            button = ft.IconButton(icon=ft.Icons.DELETE, width=40, height=40, style=theme.STYLES["icon_button"]["style"])
            row = ft.Row(
                vertical_alignment=ft.CrossAxisAlignment.START,
                controls=[
                    ft.Text(f"{str(m.get('created_at', ''))[:10]}  {m.get('text', '')}", no_wrap=False, selectable=True, expand=True),
                    button,
                ],
            )
            button.on_click = lambda e: delete_memory(row, button, m["id"])
            return row

        if memories is None:
            memory_list.controls = [ft.Text(t("contact_info.load_memories_error"), color=theme.TEXT_DIM)]
        elif not memories:
            memory_list.controls = [ft.Text(t("contact_info.no_memories"), color=theme.TEXT_DIM)]
        else:
            memory_list.controls = [memory_row(m) for m in memories]

        # one tab per list, each scrolls on its own: the memories can get long
        content = ft.Tabs(
            length=2,
            content=ft.Column(
                expand=True,
                controls=[
                    ft.TabBar(tabs=[ft.Tab(label=t("contact_info.tab_contact")), memory_tab]),
                    ft.TabBarView(
                        expand=True,
                        controls=[
                            ft.ListView(controls=[f for f in fields if f], spacing=8, padding=ft.Padding.only(top=8)),
                            memory_list,
                        ],
                    ),
                ],
            ),
        )

        page.show_dialog(
            AppDialog(fit_width=False,
                modal=False,
                title=ft.Text(contact.get_name()),
                content=ft.Container(width=400, height=480, content=content),
                actions=[ft.TextButton(t("common.close"), on_click=lambda e: page.pop_dialog(), style=theme.STYLES["button"]["style"])],
            )
        )
