"""markdown as a document the hub draws in headless chromium (page_render.chromium): a whole text as a pdf (Document), one
```mermaid block as a png for the chat (Diagram). markdown is read as commonmark with github's tables and strikethrough
(markdown_it), like the chat shows it. a ```mermaid block (flowchart, sequence, class, state, er, gantt, pie, xychart,
mindmap, timeline, ...) is drawn by mermaid.js, which the hub image keeps at MERMAID_JS. chromium never goes to the
network: everything it would load is aborted (a remote image stays empty), the script is put into the page from disk.
a diagram mermaid can not read stays its code in the pdf, its error is returned so the AI can tell or fix it"""
import hashlib
import html
import re
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Callable, List, Tuple

from app.utils.page_render import chromium

from app.common import get_logger
logger = get_logger()

MERMAID_JS = Path("/hub/assets/mermaid.min.js")    # Dockerfile, a pinned release of mermaid
RENDER_TIMEOUT = 60         # seconds for one document or diagram, waiting for a free browser included
MAX_DIAGRAM_CHARS = 20000   # of one diagram's source
MAX_CACHED_DIAGRAMS = 64    # pngs kept by their source, theme and background, the chat asks again for every bubble it builds
LIGHT, DARK = "light", "dark"
# mermaid's own theme for the chat's light and dark mode, and the background when the chat names none. a pdf is light
MERMAID_THEMES = {LIGHT: "default", DARK: "dark"}
BACKGROUNDS = {LIGHT: "#ffffff", DARK: "#121212"}
# mermaid's dark theme derives its pie slices from its near black node colour: they vanish on a dark background. these
# are mid tones that read on dark grey and dark teal, with light labels and edges
DARK_PIE = {**{f"pie{i}": colour for i, colour in enumerate(
    ("#3d7ea6", "#c27c3a", "#5a9e6f", "#a65d8a", "#c9a227", "#7b6fd0", "#3f9a9a", "#a0674b"), 1)},
    "pieStrokeColor": "#d0d0d0", "pieOuterStrokeColor": "#d0d0d0", "pieSectionTextColor": "#ffffff"}
_HEX_COLOR = re.compile(r"#[0-9a-fA-F]{6}")

# draws every pre.mermaid of the page with mermaid's theme and theme variables (_mermaid_config). a block mermaid can not
# parse becomes code (pre.mermaid-failed), its error is returned: [{"index": its number from 1, "error": the first lines
# of mermaid's message}]
DRAW_JS = """async ([theme, variables]) => {
    mermaid.initialize({startOnLoad: false, securityLevel: "strict", theme: theme, themeVariables: variables,
                        fontFamily: "Noto Sans, sans-serif"});
    const errors = [], good = [];
    const nodes = Array.from(document.querySelectorAll("pre.mermaid"));
    for (let i = 0; i < nodes.length; i++) {
        try {
            await mermaid.parse(nodes[i].textContent);
            good.push(nodes[i]);
        } catch (e) {
            const message = String((e && (e.message || e.str)) || e).split("\\n").filter(l => l.trim()).slice(0, 4).join(" ");
            errors.push({index: i + 1, error: message});
            nodes[i].className = "mermaid-failed";
        }
    }
    if (good.length) await mermaid.run({nodes: good});
    return errors;
}"""

STYLE = """
@page { size: A4; margin: 18mm 16mm 20mm 16mm; }
body { font-family: "Noto Sans", "DejaVu Sans", sans-serif; font-size: 10.5pt; line-height: 1.5; color: #1f2328; }
h1, h2, h3, h4 { line-height: 1.25; margin: 1.2em 0 0.5em; break-after: avoid; }
h1 { font-size: 20pt; border-bottom: 1px solid #d0d7de; padding-bottom: 0.2em; }
h2 { font-size: 15pt; border-bottom: 1px solid #d0d7de; padding-bottom: 0.15em; }
h3 { font-size: 12.5pt; }
a { color: #0969da; text-decoration: none; }
code { font-family: "Noto Sans Mono", "DejaVu Sans Mono", "Liberation Mono", monospace; font-size: 0.9em; background: #f0f2f4; padding: 0.1em 0.3em; border-radius: 4px; }
pre { background: #f6f8fa; border: 1px solid #d0d7de; border-radius: 6px; padding: 0.7em 0.9em; white-space: pre-wrap; word-break: break-word; }
pre code { background: none; padding: 0; }
pre.mermaid { background: none; border: none; padding: 0; text-align: center; break-inside: avoid; margin: 1em 0; }
pre.mermaid svg { max-width: 100%; max-height: 115mm; height: auto; }
blockquote { margin: 0.8em 0; padding: 0 1em; color: #59636e; border-left: 4px solid #d0d7de; }
table { border-collapse: collapse; margin: 0.8em 0; break-inside: auto; }
th, td { border: 1px solid #d0d7de; padding: 0.3em 0.7em; }
th { background: #f6f8fa; }
tr { break-inside: avoid; }
img { max-width: 100%; }
hr { border: none; border-top: 1px solid #d0d7de; }
"""

FOOTER = ('<div style="font-size:8px;width:100%;text-align:center;color:#888;">'
          '<span class="pageNumber"></span> / <span class="totalPages"></span></div>')


class DiagramFailed(Exception):
    """a diagram that was not drawn: its source is not valid mermaid, too long, or the hub can not draw diagrams"""


def _page_html(body: str, title: str) -> str:
    return (f'<!DOCTYPE html><html><head><meta charset="utf-8"><title>{html.escape(title)}</title>'
            f'<style>{STYLE}</style></head><body>{body}</body></html>')


def _mermaid_config(theme: str, background: str) -> list:
    """[mermaid's theme, its theme variables] for the chat's theme (LIGHT, DARK) on a background (#rrggbb)"""
    return [MERMAID_THEMES[theme], {"background": background, "darkMode": theme == DARK, **(DARK_PIE if theme == DARK else {})}]


def _drawn(page_html: str, finish: Callable, scale: float = 1, config: list | None = None) -> Tuple[object, List[dict]]:
    """(what finish(page) returns, the errors of the diagrams) of page_html loaded into chromium with its diagrams
    drawn in config (_mermaid_config, default light on white). BrowserMissing, TimeoutError, playwright's errors.
    without MERMAID_JS the diagrams stay code, one error says so"""
    with chromium(RENDER_TIMEOUT) as browser:
        page = browser.new_page(device_scale_factor=scale, viewport={"width": 860, "height": 1200})
        page.route("**/*", lambda route: route.abort())     # nothing from the network
        page.set_default_timeout(RENDER_TIMEOUT * 1000)
        page.set_content(page_html, wait_until="load")
        errors: List[dict] = []
        if page.locator("pre.mermaid").count():
            if MERMAID_JS.is_file():
                page.add_script_tag(path=str(MERMAID_JS))
                errors = page.evaluate(DRAW_JS, config or _mermaid_config(LIGHT, BACKGROUNDS[LIGHT]))
            else:
                errors = [{"index": 0, "error": "this hub can not draw diagrams (mermaid is not installed)"}]
        return finish(page), errors


class Document:
    """one markdown text as a pdf: A4, page numbers, its ```mermaid blocks drawn as diagrams"""

    def __init__(self, markdown: str, title: str = ""):
        self._markdown = markdown
        self._title = title

    @staticmethod
    def _parser():
        """commonmark with tables and strikethrough, raw html is shown as text. ImportError without markdown_it"""
        from markdown_it import MarkdownIt
        from markdown_it.common.utils import escapeHtml
        from markdown_it.renderer import RendererHTML
        parser = MarkdownIt("commonmark", {"html": False}).enable(["table", "strikethrough"])

        def fence(renderer, tokens, idx, options, env):
            token = tokens[idx]
            if token.info.strip().split(maxsplit=1)[:1] == ["mermaid"]:
                return f'<pre class="mermaid">{escapeHtml(token.content)}</pre>\n'
            return RendererHTML.fence(renderer, tokens, idx, options, env)
        parser.add_render_rule("fence", fence)
        return parser

    def html(self) -> str:
        """the whole page, the diagrams still mermaid code (pre.mermaid)"""
        return _page_html(self._parser().render(self._markdown), self._title)

    def pdf(self) -> Tuple[bytes, List[str]]:
        """(the pdf, one line per diagram that was not drawn: "diagram 2: why"). BrowserMissing, TimeoutError,
        ImportError without markdown_it, playwright's errors"""
        def printed(page) -> bytes:
            return page.pdf(prefer_css_page_size=True, print_background=True, display_header_footer=True,
                            header_template="<div></div>", footer_template=FOOTER)
        data, errors = _drawn(self.html(), printed)
        return data, [f"diagram {error['index']}: {error['error']}" if error["index"] else error["error"] for error in errors]


class Diagram:
    """one mermaid source as a png (twice the css pixels), for the chat to show in place of the block: drawn in the
    chat's theme (LIGHT, DARK) on a card of the background it sits on (#rrggbb, default BACKGROUNDS of the theme).
    the pngs of recent sources are kept, by source, theme and background"""
    _cache: "OrderedDict[str, bytes]" = OrderedDict()
    _lock = threading.Lock()

    def __init__(self, source: str, theme: str = LIGHT, background: str = ""):
        """DiagramFailed for a theme that is not LIGHT or DARK, or a background that is not #rrggbb"""
        if theme not in MERMAID_THEMES:
            raise DiagramFailed(f"unknown theme {theme!r}, {LIGHT} or {DARK}")
        if background and not _HEX_COLOR.fullmatch(background):
            raise DiagramFailed(f"background {background!r} is not a #rrggbb colour")
        self._source = source.strip()
        self._theme = theme
        self._background = (background or BACKGROUNDS[theme]).lower()

    def _key(self) -> str:
        return hashlib.sha256(f"{self._theme}\0{self._background}\0{self._source}".encode("utf-8")).hexdigest()

    def png(self) -> bytes:
        """DiagramFailed when it can not be drawn (the reason in its text). BrowserMissing, TimeoutError, playwright's errors"""
        if not self._source:
            raise DiagramFailed("the diagram is empty")
        if len(self._source) > MAX_DIAGRAM_CHARS:
            raise DiagramFailed(f"the diagram is longer than {MAX_DIAGRAM_CHARS} characters")
        key = self._key()
        with self._lock:
            if key in self._cache:
                self._cache.move_to_end(key)
                return self._cache[key]
        body = f'<div id="card" style="display:inline-block;background:{self._background};padding:16px;">' \
               f'<pre class="mermaid">{html.escape(self._source)}</pre></div>'
        page_html = _page_html(body, "diagram").replace("<body>", f'<body style="margin:0;background:{self._background};">')
        data, errors = _drawn(page_html, lambda page: page.locator("#card").screenshot(type="png"), scale=2,
                              config=_mermaid_config(self._theme, self._background))
        if errors:
            raise DiagramFailed(errors[0]["error"])
        with self._lock:
            self._cache[key] = data
            while len(self._cache) > MAX_CACHED_DIAGRAMS:
                self._cache.popitem(last=False)
        return data
