"""markdown as the chat shows it, block by block: paragraphs, lists and headings, quotes, tables and code blocks each
with a copy button, a complete ```mermaid block drawn as a diagram (MermaidDiagram). a chat bubble shows its message
with it (ChatBubble), the preview of a .md file the file (TextPreview)"""
import re
import textwrap
import flet as ft
from app.ui import theme
from app.ui.widgets.copy_button import CopyButton
from app.ui.widgets.diagram import MermaidDiagram

CODE_RADIUS = theme.RADIUS - 4
_QUOTE_LINE = re.compile(r"^[ \t]{0,3}> ?(.*)$")
_TABLE_DELIMITER = re.compile(r"^[ \t]*\|?[ \t]*:?-+:?[ \t]*(\|[ \t]*:?-+:?[ \t]*)*\|?[ \t]*$")   # |---|:--:|
_TABLE_CELL_SPLIT = re.compile(r"(?<!\\)\|")     # a | that is not escaped (\|)
# a fenced block may be indented, e.g. in a list item ("1. Install:\n   ```\n   pip ...\n   ```")
_FENCE = r"(?P<code>^[ \t]*```(?:[\w+#.-]+)?[ \t]*\n.*?\n[ \t]*```)"
_FENCED = re.compile(_FENCE, re.DOTALL | re.MULTILINE)
_REMOTE_IMAGE = re.compile(r"!\[([^\]]*)\]\(\s*<?((?:https?://)[^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)", re.IGNORECASE)
_INLINE_CODE = re.compile(r"(`+)(.+?)\1", re.DOTALL)
_TAGGED = re.compile(_FENCE + r"|(\[IMAGE:\s*(?P<image>.*?)\])|(\[MOOD:\s*(?P<mood>.*?)\])", re.DOTALL | re.MULTILINE)


class MarkdownBlocks(ft.Column):
    def __init__(self, background: str, text: str = "", tags: bool = False):
        """background: the colour the blocks sit on (#rrggbb), the diagrams are drawn on it. tags: [IMAGE: ...] and
        [MOOD: ...] are a chat message's tags and not shown (the bubble shows its images itself), without tags they are
        text like any other"""
        super().__init__(spacing=8, tight=True, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        self._background = background
        self._tags = tags
        self.set_text(text)

    def set_text(self, text: str) -> None:
        """the blocks of text, built anew. a code block that is still open (streamed) is closed to show it, and not
        drawn as a diagram yet"""
        self.controls = []
        parsable = text
        if parsable.count("```") % 2 == 1:
            parsable += "\n```"
        items = self._parse_content(parsable)
        open_code = max((i for i, item in enumerate(items) if item["type"] == "code"), default=-1) \
            if parsable != text else -1
        for index, item in enumerate(items):
            if item["type"] == "text":
                for part in self._split_blockquotes(item["value"]):
                    if part["type"] == "quote":
                        self._add_quote(part["value"])
                        continue
                    for block in self._split_tables(part["value"]):
                        if block["type"] == "table":
                            self._add_table(block["value"])
                        elif block["value"].strip():
                            self._add_text(block["value"])
            elif item["type"] == "code":
                self._add_code(item["value"], drawable=index != open_code)

    def _split_blockquotes(self, text: str) -> list[dict]:
        """text and quote runs. a quote is consecutive '>' lines, including a blank gap before another '>' line"""
        lines = text.splitlines(keepends=True)
        parts, buf, i = [], [], 0

        def flush():
            if buf:
                parts.append({"type": "text", "value": "".join(buf)})
                buf.clear()

        while i < len(lines):
            if not _QUOTE_LINE.match(lines[i]):
                buf.append(lines[i])
                i += 1
                continue
            flush()
            quote = []
            while i < len(lines):
                if _QUOTE_LINE.match(lines[i]):
                    quote.append(lines[i])
                    i += 1
                    continue
                if lines[i].strip() != "":
                    break
                j = i
                while j < len(lines) and lines[j].strip() == "":
                    j += 1
                if j < len(lines) and _QUOTE_LINE.match(lines[j]):
                    quote.extend(lines[i:j])
                    i = j
                else:
                    break
            parts.append({"type": "quote", "value": "".join(quote)})
        flush()
        return parts

    async def _open_link(self, e):
        url = e.data
        if url:
            await ft.UrlLauncher().launch_url(url)

    def _md(self, value: str, code: bool = False) -> ft.Markdown:
        return ft.Markdown(
            value=value if code else self._link_remote_images(value),
            selectable=True,
            extension_set=ft.MarkdownExtensionSet.GITHUB_WEB,
            code_theme=theme.CODE_THEME,
            on_tap_link=self._open_link,
            shrink_wrap=True,
            md_style_sheet=None if code else theme.MARKDOWN_STYLE,
        )

    def _link_remote_images(self, value: str) -> str:
        """remote images ![alt](https://...) as links [alt](url), the url as the text without an alt. Flutter loading an
        https image crashes the Linux full desktop client. inline code keeps its text"""
        parts = []
        last = 0
        for m in _INLINE_CODE.finditer(value):
            parts.append(_REMOTE_IMAGE.sub(self._image_link, value[last:m.start()]))
            parts.append(m.group(0))
            last = m.end()
        parts.append(_REMOTE_IMAGE.sub(self._image_link, value[last:]))
        return "".join(parts)

    def _image_link(self, m: re.Match) -> str:
        alt, url = m.group(1).strip(), m.group(2)
        return f"[{alt or url}]({url})"

    def _code_text(self, block: str) -> str:
        m = re.fullmatch(r"\s*```[^\n]*\n(.*?)\n?[ \t]*```\s*", textwrap.dedent(block), re.DOTALL)
        return m.group(1) if m else block

    @staticmethod
    def _with_copy(control: ft.Control, text: str, kind: str) -> ft.Stack:
        """control with a compact copy button for text over its top right corner, data {"id": kind}. The button is
        positioned and no higher than a text line, so the block keeps its own height"""
        return ft.Stack([control, CopyButton(text, compact=True, top=3, right=1)], data={"id": kind})

    @staticmethod
    def _copy_room() -> ft.Padding:
        """right padding of a text or table block, its copy button does not cover the text"""
        return ft.Padding(0, 0, CopyButton.compact_size() + 4, 0)

    @staticmethod
    def _code_language(block: str) -> str:
        """the language after the opening ``` in lower case, "" without one"""
        m = re.match(r"\s*```([\w+#.-]*)", block)
        return m.group(1).lower() if m else ""

    def _add_code(self, content: str, drawable: bool = True):
        """a code block. a complete ```mermaid block (drawable) is drawn as a diagram (MermaidDiagram), the block
        until then and when it can not be drawn"""
        content = textwrap.dedent(content)  # a block of a list item, it is shown at full width
        # #173 the button copies the block's code
        text = self._code_text(content)
        code = ft.Container(
            content=self._with_copy(ft.Row([self._md(content, code=True)], scroll=ft.ScrollMode.AUTO, wrap=False), text, "code"),
            border_radius=CODE_RADIUS,
            clip_behavior=ft.ClipBehavior.ANTI_ALIAS,   # the code background keeps the rounded corners
        )
        if drawable and self._code_language(content) == "mermaid":
            code = MermaidDiagram(text, code, lambda control: self._with_copy(control, text, "diagram"), self._background)
        self.controls.append(code)

    def _quote_text(self, block: str) -> str:
        """the quote's text, one leading > marker removed from each line"""
        lines = []
        for line in block.splitlines():
            match = _QUOTE_LINE.match(line)
            lines.append(match.group(1) if match else line)
        return "\n".join(lines).strip("\n")

    def _add_quote(self, content: str):
        """the quote still renders as markdown, so the theme background and corners apply. the button copies the text"""
        self.controls.append(self._with_copy(self._md(content), self._quote_text(content), "quote"))

    @staticmethod
    def _split_tables(text: str) -> list[dict]:
        """text and table runs. a table is a line with | followed by a delimiter line (|---|---|) and the | lines after it"""
        lines = text.splitlines(keepends=True)
        parts, buf, i = [], [], 0
        while i < len(lines):
            if not ("|" in lines[i] and i + 1 < len(lines) and "|" in lines[i + 1] and _TABLE_DELIMITER.match(lines[i + 1])):
                buf.append(lines[i])
                i += 1
                continue
            if buf:
                parts.append({"type": "text", "value": "".join(buf)})
                buf = []
            j = i + 2
            while j < len(lines) and "|" in lines[j] and lines[j].strip():
                j += 1
            parts.append({"type": "table", "value": "".join(lines[i:j])})
            i = j
        if buf:
            parts.append({"type": "text", "value": "".join(buf)})
        return parts

    @staticmethod
    def _table_text(block: str) -> str:
        """the table tab separated, a line per row without the delimiter line: pastes into a spreadsheet"""
        rows = []
        for line in block.strip("\n").splitlines():
            if _TABLE_DELIMITER.match(line):
                continue
            cells = _TABLE_CELL_SPLIT.split(line.strip())
            if cells and cells[0] == "":
                cells = cells[1:]
            if cells and cells[-1] == "":
                cells = cells[:-1]
            rows.append("\t".join(cell.strip().replace("\\|", "|") for cell in cells))
        return "\n".join(rows)

    def _add_table(self, content: str):
        self.controls.append(self._with_copy(ft.Container(content=self._md(content), padding=self._copy_room()),
                                                  self._table_text(content), "table"))

    def _add_text(self, content: str):
        """paragraphs, lists and headings between the other blocks, the button copies their markdown"""
        self.controls.append(self._with_copy(ft.Container(content=self._md(content), padding=self._copy_room()),
                                                  content.strip("\n"), "text"))

    def _parse_content(self, content: str) -> list[dict]:
        """text and code runs, and with tags the [IMAGE: ...] and [MOOD: ...] tags. without tags those are text"""
        parts = []
        last_pos = 0
        for m in (_TAGGED if self._tags else _FENCED).finditer(content):
            if m.start() > last_pos:
                parts.append({"type": "text", "value": content[last_pos:m.start()].strip()})
            found = m.groupdict()
            if found.get("code") is not None:
                parts.append({"type": "code", "value": found["code"]})
            elif found.get("image") is not None:
                parts.append({"type": "image", "value": found["image"].strip()})
            elif found.get("mood") is not None:
                parts.append({"type": "mood", "value": found["mood"].strip()})
            last_pos = m.end()

        if last_pos < len(content):
            parts.append({"type": "text", "value": content[last_pos:].strip()})
        return parts
