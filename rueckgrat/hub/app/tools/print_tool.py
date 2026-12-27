import posixpath
from typing import Any, Dict, Optional, Tuple
from .tool import Tool
from . import prompts
from app.utils.document_render import Document
from app.utils.page_render import BrowserMissing
from app.utils.printer import HubPrinter, PrinterError
from app.utils.sandbox_volume import SandboxVolume, MOUNT_PATH
from app.utils.text_files import is_text

from app.common import get_logger, MessageQueue
logger = get_logger()

MAX_FILE_BYTES = 50 * 1024 * 1024       # a file read from the sandbox files for printing
MARKDOWN = (".md", ".markdown")
STATUS_ACTIONS = ("status", "list", "printers", "check")


class PrintTool(Tool):
    """#325 prints on the hub machine's default printer (HubPrinter, CUPS): a file of the contact's sandbox files (PDF,
    image, text, a markdown file rendered as a PDF like make_pdf does), or markdown or plain text written into the call.
    action status tells the default printer and the printers there are"""
    description = prompts.PRINT_DESCRIPTION
    sequential = True           # after the round's bash and write_file calls that make the file
    detection = "llm"
    question_llm = [
        "The user asks to print something on a printer: a document, a file, a picture, a list or a text, on paper. "
        "Yes: 'print the watering plan', 'can you print this shopping list', 'print two copies of report.pdf'. "
        "Also yes when the user asks which printer is set up or whether printing works. "
        "No for making a PDF or a printable document without asking to print it, and for 'print' meaning to show or write text.",
    ]
    printer: Optional[HubPrinter] = None    # tests put their own here

    @classmethod
    def name(cls) -> str:
        return "print"

    def runs_detached(self) -> bool:
        """the reply has to know whether the job was sent"""
        return False

    @classmethod
    def hub_printer(cls) -> HubPrinter:
        return cls.printer if cls.printer is not None else HubPrinter()

    def volume(self) -> SandboxVolume:
        return SandboxVolume(self.get_user_id(), self.contact_id)

    def _resolve(self, path: str) -> str:
        """path as share_file resolves it: relative to the conversation's current bash folder when this call is for a
        stored message, else to the contact's sandbox files. ValueError outside the files"""
        return self.volume().resolve(path, self.get_conversation_id() if self.has_message() else None)

    def _file(self, path: str) -> Tuple[str, bytes]:
        """(the file's name in the sandbox files, its bytes). ValueError for a path outside the files, a missing file,
        a folder or a file that is too large"""
        try:
            real = self._resolve(path)
        except ValueError:
            raise ValueError(f"{path} is not a path in your files")
        if not real:
            raise ValueError(f"{path} is a folder, give a file")
        volume = self.volume()
        try:
            _, size, chunks = volume.read_file(real)
        except FileNotFoundError:
            raise ValueError(f"{path} is not in your files")
        except IsADirectoryError:
            raise ValueError(f"{path} is a folder, give a file")
        if size > MAX_FILE_BYTES:
            next(chunks, None)
            chunks.close()
            raise ValueError(f"{path} is larger than {MAX_FILE_BYTES // (1024 * 1024)} MB")
        data = b"".join(chunks)
        return real, data

    @staticmethod
    def _markdown_pdf(markdown: str, title: str) -> bytes:
        """the markdown as a PDF (document_render.Document). PrinterError when this hub can not make PDFs"""
        try:
            data, _ = Document(markdown, title).pdf()
        except (BrowserMissing, ImportError):
            raise PrinterError("this hub can not turn markdown into a PDF for printing")
        except Exception as e:
            logger.error(f"print: markdown not rendered {repr(e)}")
            raise PrinterError(f"the markdown could not be turned into a PDF ({type(e).__name__})")
        return data

    @staticmethod
    def _printable(name: str, data: bytes) -> bool:
        """a PDF, an image CUPS prints, or text. by the content, the name only for the image types"""
        if data.startswith(b"%PDF"):
            return True
        if data.startswith((b"\x89PNG", b"\xff\xd8\xff", b"GIF8", b"II*\x00", b"MM\x00*")) or \
                (data[:4] == b"RIFF" and data[8:12] == b"WEBP"):
            return True
        return is_text(data)

    def _content(self) -> Tuple[str, bytes, str]:
        """(what is printed, the bytes to send, the file name that tells its type) of the call: exactly one of path,
        markdown or text. ValueError, PrinterError"""
        call = self.tool_call
        path = call.get("path") if call.get("path") is not None else call.get("file")
        path = path.strip() if isinstance(path, str) else ""
        markdown = call.get("markdown") if isinstance(call.get("markdown"), str) else ""
        text = call.get("text") if isinstance(call.get("text"), str) else ""
        given = [bool(path), bool(markdown.strip()), bool(text.strip())]
        if sum(given) != 1:
            raise ValueError("give exactly one of path, markdown or text")
        title = str(call.get("title") or "")
        if path:
            real, data = self._file(path)
            if real.lower().endswith(MARKDOWN):
                if not is_text(data):
                    raise ValueError(f"{path} is not a text file")
                return real, self._markdown_pdf(data.decode("utf-8"), title or posixpath.splitext(posixpath.basename(real))[0]), \
                    posixpath.splitext(posixpath.basename(real))[0] + ".pdf"
            if not self._printable(real, data):
                raise ValueError(f"{path} is not a file that can be printed (PDF, image, markdown or text)")
            return real, data, posixpath.basename(real)
        if markdown.strip():
            return "markdown", self._markdown_pdf(markdown, title or "document"), "document.pdf"
        return "text", text.encode("utf-8"), "text.txt"

    def _status(self) -> Dict[str, Any]:
        status = self.hub_printer().status()
        if status["error"]:
            return {"tool": self.name(), "error": status["error"],
                    "text": prompts.PRINT_FAILED_PART.format(reason=status["error"])}
        printers = status["printers"]
        lines = [prompts.PRINT_PRINTER_LINE.format(name=p["name"], state=f", {p['state']}" if p["state"] else "",
                                                   default=" (default)" if p["default"] else "") for p in printers]
        if not printers:
            text = prompts.PRINT_NO_PRINTERS_PART
        elif status["default"]:
            text = prompts.PRINT_STATUS_PART.format(default=status["default"], printers="\n".join(lines))
        else:
            text = prompts.PRINT_NO_DEFAULT_PART.format(printers="\n".join(lines))
        return {"tool": self.name(), "default": status["default"], "printers": [p["name"] for p in printers], "text": text}

    def execute(self) -> None:
        action = str(self.tool_call.get("action") or "").strip().lower()
        call = self.tool_call
        has_content = any(isinstance(call.get(key), str) and call.get(key).strip() for key in ("path", "file", "markdown", "text"))
        if action in STATUS_ACTIONS or (not action and not has_content):
            self.add_result(self._status())
            return
        if action not in ("", "print"):
            self.add_result({"tool": self.name(), "error": f"unknown action {action!r}: print or status"})
            return
        MessageQueue().send_status_message("printing")
        try:
            what, data, filename = self._content()
            sent = self.hub_printer().print_bytes(data, filename, copies=call.get("copies"), title=call.get("title"),
                                                  sides=call.get("sides"), printer=call.get("printer"))
        except (ValueError, PrinterError) as e:
            logger.info(f"print not sent: {e}")
            self.add_result({"tool": self.name(), "error": str(e), "text": prompts.PRINT_FAILED_PART.format(reason=e)})
            return
        except Exception as e:
            logger.error(f"print failed {repr(e)}")
            self.add_result({"tool": self.name(), "error": type(e).__name__,
                             "text": prompts.PRINT_FAILED_PART.format(reason=type(e).__name__)})
            return
        copies = "" if sent["copies"] == 1 else prompts.PRINT_COPIES_PART.format(copies=sent["copies"])
        job = f" ({sent['job']})" if sent["job"] else ""
        self.add_result({"tool": self.name(), "printer": sent["printer"], "job": sent["job"], "copies": sent["copies"],
                         "text": prompts.PRINT_SENT_PART.format(what=what, printer=sent["printer"], copies=copies, job=job)})

    @classmethod
    def prompt(cls) -> str:
        return prompts.PRINT_PROMPT.format(files=MOUNT_PATH)
