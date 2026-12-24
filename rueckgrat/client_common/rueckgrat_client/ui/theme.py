"""the single place for colours and styles, in a dark and a light palette.

use it as a module: `from rueckgrat_client.ui import theme` (chat: `from app.ui import theme`, which is this module), then theme.TEXT, theme.STYLES["button"], theme.icon("menu").
pages are built anew on every visit, so reading theme.X while building always gets the active mode.
apply_theme(page, mode) switches the mode: the palette names below, STYLES and MARKDOWN_STYLE are
rebuilt and the flet theme is set; open pages then have to be rebuilt (the settings page does that).
"""
import os
import subprocess
import sys
import flet as ft

ASSETS_DIR = os.getenv("FLET_ASSETS_DIR") or "assets"
DARK, LIGHT = "dark", "light"
DEFAULT_MODE = DARK

PALETTES = {
    DARK: dict(
        BACKGROUND="#121212",
        SURFACE="#1E1E1E",
        SURFACE_2="#262626",           # code blocks
        SURFACE_3="#2A2A2A",           # selector buttons, tool tiles, dividers
        SURFACE_4="#343434",           # assistant bubbles
        SURFACE_FIELD="#2C2C2C",       # filled fields of the profile pages and the voice selector
        PRESSED="#777777",
        CODE_BORDER="#8D8D8D",
        TEAL="#37474F",                # bluish grey, was #00424c. user bubbles, one line bubbles, dialogs
        TEAL_FILL="#0b6b78",           # primary colour, selected tabs, "reconnected" strip
        TEAL_BRIGHT="#5aa2ac",         # active translate panel
        TEAL_HANDLE="#06424a",
        ACCENT="#0D7377",              # switches and focused fields of the profile pages
        FOCUS="#00424c",               # focused field border
        TEXT="#E0E0E0",
        BLOCKQUOTE="#1E3338",          # quote band: dark teal, light text stays readable (not flutter's pale blue)
        TEXT_DIM="#606060",
        TEXT_LABEL="#C8C8C8",          # row labels of the profile pages
        ON_ACCENT="#E0E0E0",           # text on TEAL_FILL and ERROR strips
        ERROR="#8f0000",
        WARNING=ft.Colors.AMBER,
        CODE_THEME=ft.MarkdownCodeTheme.ATOM_ONE_DARK,   # syntax colours in code blocks
        WALLPAPER="wallpaper_dark.jpg",
        ICON_SUFFIX="_light",          # light drawn icons on the dark background
        SCHEME={},                     # flutter's own role colours
    ),
    LIGHT: dict(
        BACKGROUND="#F6F6F6",
        SURFACE="#E4E4E4",             # buttons and fields: a clearly darker grey than the background
        SURFACE_2="#D9D9D9",
        SURFACE_3="#D4D4D4",
        SURFACE_4="#E6EAEB",
        SURFACE_FIELD="#D1D1D1",
        PRESSED="#C8C8C8",
        CODE_BORDER="#B0B6BA",
        TEAL="#A4B7C0",
        TEAL_FILL="#0b6b78",
        TEAL_BRIGHT="#0b6b78",
        TEAL_HANDLE="#8AA3AD",
        ACCENT="#0D7377",
        FOCUS="#0b6b78",
        TEXT="#1B1F20",
        BLOCKQUOTE="#C5D0D6",          # quote band: a step deeper than the page, dark text stays readable
        TEXT_DIM="#5F6B6D",
        TEXT_LABEL="#3A4446",
        ON_ACCENT="#FFFFFF",
        ERROR="#B3261E",
        WARNING="#B26A00",
        CODE_THEME=ft.MarkdownCodeTheme.ATOM_ONE_LIGHT,
        WALLPAPER="wallpaper.png",
        ICON_SUFFIX="",                # the dark drawn icons
        # flutter's light role colours are near white: input bars, cards, input bar icons, switch track and border
        SCHEME=dict(
            surface_container_high="#D0D4DB",
            surface_container="#E4E8EB",
            surface_container_highest="#D5DADC",
            on_surface_variant="#3A4446",
            outline="#5F6B6D",
        ),
    ),
}

# the same in both modes
TRANSPARENT = ft.Colors.TRANSPARENT
SCRIM = ft.Colors.with_opacity(0.85, ft.Colors.BLACK)        # full screen image viewer
SCRIM_SOFT = ft.Colors.with_opacity(0.6, ft.Colors.BLACK)    # round button over a picture
ON_SCRIM = ft.Colors.WHITE
# material roles: flutter resolves them from the active flet theme
INPUT_BAR = ft.Colors.SURFACE_CONTAINER_HIGH                 # message / prompt input bars
CARD = ft.Colors.SURFACE_CONTAINER
TEXT_VARIANT = ft.Colors.ON_SURFACE_VARIANT
# the podium of a price ranking (PriceView): gold, silver, bronze and the text on them
GOLD, SILVER, BRONZE = "#D4AF37", "#A8A9AD", "#CD7F32"
MEDALS = (GOLD, SILVER, BRONZE)
ON_MEDAL = "#1B1F20"

RADIUS = 16


def _base_font_factor() -> float:
    """the text sizes here are flutter's material defaults (body 14 px). flutter itself applies the system text scale
    (android's font size, gnome's text-scaling-factor), so this only adds the desktop's base font size, which flutter
    ignores: gnome's 'Cantarell 11' is 11 pt = 14.7 px, a factor of 1.05. android and other desktops stay at 1.0"""
    if sys.platform != "linux":
        return 1.0
    try:
        out = subprocess.run(["gsettings", "get", "org.gnome.desktop.interface", "font-name"],
                             capture_output=True, text=True, timeout=2).stdout
        points = float(out.strip().strip("'").rsplit(" ", 1)[-1])
    except (OSError, ValueError, subprocess.SubprocessError):
        return 1.0
    return min(max(points * 96 / 72 / 14, 0.75), 2.0)


BASE_FONT_FACTOR = _base_font_factor()
FONT_SCALES = {"smaller": 0.8, "normal": 1.0, "bigger": 1.2}   # the user's choices in the settings
font_scale = 1.0                                               # the active one, any positive value works
SIZE_FACTOR = BASE_FONT_FACTOR

# #298 / #233 bundled fonts (OFL 1.1, LICENSE beside them) shipped with rueckgrat_client
_FONTS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts")
# #298 the full Noto Color Emoji ships under a family name of its own, used by flag_text only: Windows' Segoe UI Emoji
# has no flags. Other emoji keep the system's emoji font, the bundled font's space glyph would widen the gaps between words
FLAG_FONT = "Rueckgrat Flags"
FLAG_FONT_FILE = os.path.join(_FONTS_DIR, "NotoColorEmoji.ttf")
# #233 bundled Indic script fonts so Hindi (हिन्दी) and Bengali (বাংলা) render on Linux/Windows machines without system Indic fonts
DEVANAGARI_FONT = "Noto Sans Devanagari"
DEVANAGARI_FONT_FILE = os.path.join(_FONTS_DIR, "NotoSansDevanagari-Regular.ttf")
BENGALI_FONT = "Noto Sans Bengali"
BENGALI_FONT_FILE = os.path.join(_FONTS_DIR, "NotoSansBengali-Regular.ttf")
SCRIPT_FALLBACK = [DEVANAGARI_FONT, BENGALI_FONT]

# text font + color emoji and bundled script fallback (#68, #233). code blocks keep markdown's monospace default
TEXT_FONT = "DejaVu Sans"
EMOJI_FALLBACK = ["Noto Color Emoji", *SCRIPT_FALLBACK]

# the names of the active palette, filled in by set_mode()
BACKGROUND = SURFACE = SURFACE_2 = SURFACE_3 = SURFACE_4 = SURFACE_FIELD = PRESSED = CODE_BORDER = ""
TEAL = TEAL_FILL = TEAL_BRIGHT = TEAL_HANDLE = ACCENT = FOCUS = ""
TEXT = TEXT_DIM = TEXT_LABEL = ON_ACCENT = ERROR = WARNING = CODE_THEME = WALLPAPER = ICON_SUFFIX = ""
BLOCKQUOTE = ""
SCHEME: dict = {}

mode = DEFAULT_MODE
STYLES: dict = {}
MARKDOWN_STYLE: ft.MarkdownStyleSheet = None


def is_dark() -> bool:
    return mode == DARK


def icon(name: str) -> str:
    """an icon drawn in both colours, e.g. icon("menu"): menu_light.png in dark mode, menu.png in light mode"""
    return f"{ASSETS_DIR}/icons/{name}{ICON_SUFFIX}.png"


def profile_placeholder(gender: str | None) -> str:
    """#283 the picture of a contact or user without a profile image (none made yet, or no image gen installed): the
    drawn silhouette of the gender, male when unknown like the default of the profile forms"""
    return icon("profile_female" if gender == "female" else "profile_male")


def wallpaper() -> str:
    return f"{ASSETS_DIR}/icons/{WALLPAPER}"


def field_border(radius: float = RADIUS, focused_color: str | None = None) -> dict:
    """outlined text field or dropdown border: invisible, coloured while focused (flet 1.0 replaced border_radius, border_color and focused_border_color with this)"""
    return {
        ft.ControlState.DEFAULT: ft.OutlineInputBorder(border_radius=radius, side=ft.BorderSide(color=TRANSPARENT)),
        ft.ControlState.FOCUSED: ft.OutlineInputBorder(border_radius=radius, side=ft.BorderSide(width=2, color=focused_color or FOCUS)),
    }


def _md_text(size: float) -> ft.TextStyle:
    return ft.TextStyle(size=size*SIZE_FACTOR, color=TEXT, font_family=TEXT_FONT, font_family_fallback=EMOJI_FALLBACK)


def _markdown_style() -> ft.MarkdownStyleSheet:
    # sizes follow flutter_markdown's defaults (body_medium for text, headline_small..body_large for headings)
    return ft.MarkdownStyleSheet(
        p_text_style=_md_text(14),             # paragraphs and list items
        list_bullet_text_style=_md_text(14),
        blockquote_text_style=_md_text(14),
        blockquote_padding=ft.Padding(12, 12, 12, 12),
        blockquote_decoration=ft.BoxDecoration(bgcolor=BLOCKQUOTE, border_radius=RADIUS),
        table_head_text_style=_md_text(14),
        table_body_text_style=_md_text(14),
        h1_text_style=_md_text(24),
        h2_text_style=_md_text(22),
        h3_text_style=_md_text(16),
        h4_text_style=_md_text(16),
        h5_text_style=_md_text(16),
        h6_text_style=_md_text(16),
    )


def _button_style(padding) -> ft.ButtonStyle:
    return ft.ButtonStyle(
        bgcolor={
            ft.ControlState.DEFAULT: SURFACE,
            ft.ControlState.FOCUSED: SURFACE_3,
            ft.ControlState.PRESSED: PRESSED,
            ft.ControlState.SELECTED: TEAL,
        },
        color=TEXT,
        padding=padding,
        shape=ft.RoundedRectangleBorder(radius=RADIUS),
        overlay_color=TRANSPARENT,
    )


def _styles() -> dict:
    return {
        "one_line_bubble": dict(bgcolor=TEAL, border_radius=RADIUS, padding=10),
        "chat_bubble": dict(bgcolor=TEAL, border_radius=RADIUS, padding=10),
        "code": dict(bgcolor=SURFACE_2, border_radius=RADIUS, padding=16, border=ft.Border.all(2, CODE_BORDER)),
        "text": dict(bgcolor=TRANSPARENT, padding=0),
        "chat_user": dict(bgcolor=TEAL, border_radius=RADIUS, padding=10),
        "chat_assistant": dict(bgcolor=BACKGROUND, border_radius=RADIUS, padding=ft.Padding(left=10, top=4, right=10, bottom=4)),   # page background so the bubble blends in; was SURFACE_4
        "chat_error": dict(bgcolor=SURFACE, border_radius=RADIUS, padding=10),
        "input_container": dict(bgcolor=SURFACE, border_radius=RADIUS, padding=0),
        "flat_button": dict(bgcolor=TRANSPARENT),
        "button": dict(bgcolor=SURFACE, color=TEXT, style=_button_style(scaled(20))),
        "icon_button": dict(bgcolor=SURFACE, color=TEXT, style=_button_style(0)),
        "field": dict(
            bgcolor=SURFACE,
            color=TEXT,
            border=field_border(),
            content_padding=10,
        ),
        "input_box": dict(bgcolor=TRANSPARENT, border=ft.NoInputBorder(), color=TEXT),
        "label": dict(color=TEXT),
        "label_slider": ft.TextStyle(color=TEXT_DIM, size=12, font_family_fallback=SCRIPT_FALLBACK),
        "section_heading": ft.TextStyle(color=TEXT, size=18*SIZE_FACTOR, weight=ft.FontWeight.BOLD, font_family_fallback=SCRIPT_FALLBACK),   # settings and contact profile sections
        "contact_card": dict(bgcolor=SURFACE, border_radius=RADIUS, padding=10),
        "overlay_scrim": dict(bgcolor=ft.Colors.with_opacity(150 / 255, ft.Colors.BLACK)),
        "overlay_dialog": dict(bgcolor=TEAL, border_radius=RADIUS),
        "dropdown": dict(bgcolor=SURFACE, color=TEXT, border=field_border()),
    }


def set_mode(new_mode: str | None = None):
    """makes a palette the active one: its names (theme.TEXT, ...), STYLES and MARKDOWN_STYLE. unknown modes are dark"""
    global mode, MARKDOWN_STYLE
    mode = new_mode if new_mode in PALETTES else DEFAULT_MODE
    globals().update(PALETTES[mode])
    STYLES.clear()                     # in place, a dict imported elsewhere stays current
    STYLES.update(_styles())
    MARKDOWN_STYLE = _markdown_style()


def _flet_theme() -> ft.Theme:
    s = SIZE_FACTOR
    return ft.Theme(
        color_scheme=ft.ColorScheme(
            primary=TEAL_FILL,
            on_primary=ON_ACCENT,
            surface=SURFACE,
            on_surface=TEXT,
            error=ERROR,
            **SCHEME,
        ),
        scaffold_bgcolor=BACKGROUND,
        font_family="Segoe UI",
        icon_theme=ft.IconTheme(size=scaled(24)),                       # icons without a size of their own, with the text size
        icon_button_theme=ft.IconButtonTheme(style=ft.ButtonStyle(icon_size=scaled(24))),
        text_theme=ft.TextTheme(
            display_large=ft.TextStyle(size=57*s, color=TEXT, font_family_fallback=SCRIPT_FALLBACK),
            display_medium=ft.TextStyle(size=45*s, color=TEXT, font_family_fallback=SCRIPT_FALLBACK),
            display_small=ft.TextStyle(size=36*s, color=TEXT, font_family_fallback=SCRIPT_FALLBACK),
            headline_large=ft.TextStyle(size=32*s, color=TEXT, font_family_fallback=SCRIPT_FALLBACK),
            headline_medium=ft.TextStyle(size=28*s, color=TEXT, font_family_fallback=SCRIPT_FALLBACK),
            headline_small=ft.TextStyle(size=24*s, color=TEXT, font_family_fallback=SCRIPT_FALLBACK),
            title_large=ft.TextStyle(size=22*s, color=TEXT, font_family_fallback=SCRIPT_FALLBACK),
            title_medium=ft.TextStyle(size=16*s, color=TEXT, font_family_fallback=SCRIPT_FALLBACK),
            title_small=ft.TextStyle(size=14*s, color=TEXT, font_family_fallback=SCRIPT_FALLBACK),
            body_large=ft.TextStyle(size=16*s, color=TEXT, font_family_fallback=SCRIPT_FALLBACK),
            body_medium=ft.TextStyle(size=14*s, color=TEXT, font_family_fallback=SCRIPT_FALLBACK),
            body_small=ft.TextStyle(size=12*s, color=TEXT, font_family_fallback=SCRIPT_FALLBACK),
            label_large=ft.TextStyle(size=14*s, color=TEXT, font_family_fallback=SCRIPT_FALLBACK),
            label_medium=ft.TextStyle(size=12*s, color=TEXT, font_family_fallback=SCRIPT_FALLBACK),
            label_small=ft.TextStyle(size=11*s, color=TEXT, font_family_fallback=SCRIPT_FALLBACK),
        ),
    )


def scaled(size: float) -> float:
    # a fixed size in px made for text size 100% (a button's height, a padding, an icon, a column's width) at the
    # user's text size, so the controls follow the text: 48 is 38 at smaller (80%), 58 at bigger (120%)
    return round(size * font_scale)


def set_font_scale(value: float):
    """the user's text size on top of the system's (1.0), STYLES and MARKDOWN_STYLE are rebuilt with it"""
    global font_scale, SIZE_FACTOR
    font_scale = value if value > 0 else 1.0
    SIZE_FACTOR = BASE_FONT_FACTOR * font_scale
    set_mode(mode)


def apply_theme(page: ft.Page, new_mode: str | None = None, new_font_scale: float | None = None):
    """on startup with the stored mode and font scale, and when the user switches one. None keeps the active one"""
    if new_font_scale is not None:
        set_font_scale(new_font_scale)
    if new_mode is not None:
        set_mode(new_mode)
    page.theme_mode = ft.ThemeMode.DARK if mode == DARK else ft.ThemeMode.LIGHT
    page.bgcolor = BACKGROUND
    page.fonts = {
        **(page.fonts or {}),
        FLAG_FONT: FLAG_FONT_FILE,
        DEVANAGARI_FONT: DEVANAGARI_FONT_FILE,
        BENGALI_FONT: BENGALI_FONT_FILE,
    }   # #298 / #233, by full path inside the package
    page.theme = _flet_theme()
    page.dark_theme = _flet_theme()


def style(control, name: str):
    for k, v in STYLES[name].items():
        setattr(control, k, v)
    return control


set_mode(DEFAULT_MODE)
