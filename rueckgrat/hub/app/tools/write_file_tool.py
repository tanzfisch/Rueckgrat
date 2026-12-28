import posixpath
from typing import Dict, Any
from . import prompts
from .share_file_tool import ShareFileTool
from app.utils.text_files import check_file
from app.utils.sandbox_volume import SandboxVolume, MOUNT_PATH, DOCUMENTS

from app.common import get_logger, MessageQueue
logger = get_logger()

# what write_file refuses: it writes text, a "file" like these would be text with the wrong name (a placeholder mp3)
REFUSED_EXTENSIONS = frozenset({".mp3", ".wav", ".ogg", ".opus", ".flac", ".m4a", ".aac", ".wma",      # audio
                                ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff", ".ico", ".heic",     # images
                                ".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".7z", ".rar",     # archives
                                ".pdf"})


class WriteFileTool(ShareFileTool):
    """writes the one text file of the call (path, content) into the contact's sandbox files and offers it to the user
    like share_file does (one file as itself, the files of one answer also as a zip in the chat). a plain name is kept as
    DOCUMENTS/<hash>/<path> (SandboxVolume.document_path: it never overwrites another file), a full path (~/projects/x/a.md,
    /home/...: SandboxVolume.file_path) is written there, a file that is there is replaced only when the call says overwrite
    (ShareFileTool._write). text only: audio, image, archive and pdf names (REFUSED_EXTENSIONS) are refused"""
    description = prompts.WRITE_FILE_DESCRIPTION
    sequential = False
    offered_with = ()
    # #256 tune tries (dataset of 460 rows): 0. baseline, the active question_llm below: fp 0+0 (+3 overruled) weak 0 miss 0 ok 10/10 (kept, nothing to improve, no tries)
    # laya, not a prompt tool: a file is only made when the message asks for one, not on every turn
    thresholds = (0.5, 0.9)    # (recommended, mandatory), #254: from recommended offered, from mandatory called
    detection = "llm"    # "laya", "both" or "llm" (Tool.detection), #256: first pass, tuned by hand
#    question_llm = [
#        "The user asks for one small plain text file to download (txt, csv, markdown, json, a word list). "
#        "Yes: 'give me the guest list as a csv I can open in Excel'. "
#        "No for a PDF, an audio file, a picture or a whole program or project. "
#        "No when the user only wants the text shown in the chat.",
#    ]

#    question_llm = [
#        "The user asks you to write one small plain text file for them: a text, csv or spreadsheet, markdown, json "
#        "or a short script. "
#        "Yes: 'give me the guest list as a csv I can open in Excel'. "
#        "No for a PDF, a Word document, an audio file, a picture or a whole program or project. "
#        "No when the user only wants the text shown in the chat.",
#    ]    

    question_llm = [
        "The user explicitly asks for a downloadable plain text file right away: a txt, csv, markdown or json file to save or download. "
        "Yes: 'give me the guest list as a csv I can open in Excel', 'create a markdown file I can download', "
        "'erstelle mir eine CSV-Datei', 'créame un archivo txt'. "
        "No for taking a note, checklist, shopping list, or to-do list "
        "('create a note', 'crea una nota', 'erstelle eine Notiz', 'prends une note'), "
        "no for several files, a program or project, code or a script, an image or any non-text file, "
        "joining existing files, a file that comes at the end of research or a longer job, or text only shown in the chat.",
    ]

    @classmethod
    def name(cls) -> str:
        return "write_file"

    def runs_detached(self) -> bool:
        """the file is checked before (planned_result), writing it runs in the background"""
        return True

    def _checked(self) -> tuple[str, bytes, str, bool]:
        """(the name the user sees, the bytes, where it is kept in the sandbox files, whether that is a full path) of the
        call's file, ValueError if it is not a valid one (check_file, SandboxVolume.file_path, REFUSED_EXTENSIONS). a full
        path's name is its file name"""
        path = self.tool_call.get("path")
        full = SandboxVolume.file_path(path) if isinstance(path, str) else None
        real, data = check_file(posixpath.basename(full) if full else path, self.tool_call.get("content"))
        if posixpath.splitext(real)[1].lower() in REFUSED_EXTENSIONS:
            raise ValueError(prompts.WRITE_FILE_REFUSED_PART.format(name=real))
        return real, data, full or SandboxVolume.document_path(real, data), full is not None

    def execute(self) -> None:
        """writes the file into the sandbox files and attaches it to the assistant message. without a message (an
        agent job's worker) it is held in the result's "attachments", the job attaches it to its report (attach_held)"""
        path = self.tool_call.get("path")
        MessageQueue().send_status_message("writing files")
        try:
            real, data, stored, full = self._checked()
            self._write(stored, data, full)
        except Exception as e:
            logger.error(f"failed to write file {path} {repr(e)}")
            self.add_result({"tool": self.name(), "text": f"failed to write {path} - {e}"})
            return
        result = self._offered([(real, stored, data)], [])
        if result.get("file_names"):
            result.update(text=self._text(result["file_names"], [f"{MOUNT_PATH}/{stored}"]), saved=[f"{MOUNT_PATH}/{stored}"])
        self.add_result(result)

    def planned_result(self) -> Dict[str, Any]:
        """the file is checked now, writing it runs detached"""
        path = self.tool_call.get("path")
        try:
            real, _, stored, full = self._checked()
            self._check_free(stored, full)
        except Exception as e:
            return {self.name(): {"tool": self.name(), "text": f"failed to write {path} - {e}"}}
        saved = [f"{MOUNT_PATH}/{stored}"]
        return {self.name(): {"tool": self.name(), "text": self._text([real], saved), "file_names": [real], "saved": saved}}

    @classmethod
    def prompt(cls) -> str:
        return prompts.WRITE_FILE_PROMPT.format(documents=f"{MOUNT_PATH}/{DOCUMENTS}", files=MOUNT_PATH)
