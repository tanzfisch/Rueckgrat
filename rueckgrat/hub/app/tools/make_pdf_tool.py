import posixpath
from typing import List, Tuple
from . import prompts
from .share_file_tool import ShareFileTool
from app.utils.document_render import Document
from app.utils.page_render import BrowserMissing
from app.utils.text_files import sanitize_relative_path
from app.utils.sandbox_volume import SandboxVolume, MOUNT_PATH, DOCUMENTS

from app.common import get_logger, MessageQueue
logger = get_logger()

MAX_MARKDOWN_BYTES = 2 * 1024 * 1024    # of the markdown files read for one pdf, held in memory
EXTENSION = ".pdf"


class MakePdfTool(ShareFileTool):
    """makes one pdf from markdown (document_render.Document: tables, code, ```mermaid blocks drawn as diagrams) written
    into the call, or from text files of the contact's sandbox files in their order (a blank line between them), and
    offers it like write_file does (ShareFileTool._kept). a plain name is kept as DOCUMENTS/<hash>/<name>.pdf
    (SandboxVolume.document_path), a full path is written there, a file there replaced only with overwrite
    (ShareFileTool._write). a diagram mermaid can not read stays code, the result names its error for the reply"""
    description = prompts.MAKE_PDF_DESCRIPTION
    sequential = False
    offered_with = ()
    thresholds = (0.6, 0.9)    # (recommended, mandatory): a laya score between them goes to the llm classifier
    question = [
        "Does the user ask for a PDF file or to turn something into a PDF?",
        "Does the user want a document, report, guide or chart as a PDF?",
    ]

    @classmethod
    def name(cls) -> str:
        return "make_pdf"

    def runs_detached(self) -> bool:
        """a few seconds in chromium; the reply waits, it has to know which diagrams were not drawn"""
        return False

    def _checked(self) -> Tuple[str, bool, str, List[str]]:
        """(the pdf's name or full path with .pdf, whether it is a full path in the sandbox files, the markdown or "",
        the paths) of the call, ValueError when it is not valid"""
        given = str(self.tool_call.get("name") or "").strip()
        full = SandboxVolume.file_path(given)
        name = full or sanitize_relative_path(given)
        if not name:
            raise ValueError("no valid name, give a file name like garden_plan or reports/garden_plan.pdf, "
                             "or a full path like ~/projects/garden/plan.pdf")
        base = name[:-len(EXTENSION)] if name.lower().endswith(EXTENSION) else name
        markdown, paths = self._text_or_files("markdown")
        return f"{base}{EXTENSION}", full is not None, markdown, paths

    def _markdown(self, markdown: str, paths: List[str]) -> str:
        """the call's markdown, or the files' texts joined by a blank line. ValueError for a path that is not a text file"""
        if markdown:
            return markdown
        return "\n\n".join(text.strip("\n") for _, text in self._texts(
            "", paths, MAX_MARKDOWN_BYTES, prompts.MAKE_PDF_NOT_TEXT_PART)) + "\n"

    def execute(self) -> None:
        given = self.tool_call.get("name")
        MessageQueue().send_status_message("making pdf")
        try:
            pdf, full, markdown, paths = self._checked()
            self._check_free(pdf, full)     # before the work: no pdf made for a file that is there
            title = posixpath.splitext(posixpath.basename(pdf))[0]
            data, errors = Document(self._markdown(markdown, paths), title).pdf()
            real, stored = (posixpath.basename(pdf), pdf) if full else (pdf, SandboxVolume.document_path(pdf, data))
            self._write(stored, data, full)
        except ValueError as e:
            self._failed(given, str(e))
            return
        except (BrowserMissing, ImportError):
            self._failed(given, "this hub can not make PDFs")
            return
        except Exception as e:
            logger.error(f"make_pdf {given} failed {repr(e)}")
            self._failed(given, type(e).__name__)
            return
        lead = prompts.MAKE_PDF_MADE_PART.format(name=real)
        if errors:
            lead += " " + prompts.MAKE_PDF_DIAGRAMS_PART.format(errors="; ".join(errors))
        self.add_result(self._kept(real, stored, data, lead))

    def _failed(self, name, reason: str) -> None:
        logger.warning(f"make_pdf {name}: {reason}")
        self.add_result({"tool": self.name(), "error": reason, "text": prompts.MAKE_PDF_FAILED_PART.format(name=name, reason=reason)})

    @classmethod
    def prompt(cls) -> str:
        return prompts.MAKE_PDF_PROMPT.format(files=MOUNT_PATH, documents=f"{MOUNT_PATH}/{DOCUMENTS}")
