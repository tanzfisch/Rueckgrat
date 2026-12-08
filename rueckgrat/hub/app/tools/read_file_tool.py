from . import prompts
from .file_tools import FileTool, MAX_FILE_BYTES
from app.utils.sandbox_volume import MOUNT_PATH

from app.common import get_logger
logger = get_logger()

READ_LINES = 200                # lines of one read by default
MAX_READ_LINES = 400
MAX_LINE_CHARS = 500            # of one line shown, a minified file has very long ones


class ReadFileTool(FileTool):
    """the lines start to start + lines of a text file, numbered"""
    description = prompts.READ_FILE_DESCRIPTION

    @classmethod
    def name(cls) -> str:
        return "read_file"

    @classmethod
    def prompt(cls) -> str:
        return prompts.READ_FILE_PROMPT.format(files=MOUNT_PATH)

    def execute(self) -> None:
        try:
            volume, path = self._volume_path()
            start = max(1, int(self.tool_call.get("start") or 1))
            count = min(MAX_READ_LINES, max(1, int(self.tool_call.get("lines") or READ_LINES)))
        except (ValueError, TypeError) as e:
            self._error(str(e))
            return
        full = f"{MOUNT_PATH}/{path}"
        try:
            data = self._read(volume, path)
        except FileNotFoundError:
            self._error(f"{full} is not there")
            return
        except ValueError:
            self._error(prompts.READ_FILE_TOO_LARGE_PART.format(path=full, limit=MAX_FILE_BYTES // (1024 * 1024)))
            return
        except Exception as e:
            logger.error(f"read_file {full} failed {repr(e)}")
            self._error(f"{full} could not be read: {e}")
            return
        if b"\0" in data:
            self._error(prompts.READ_FILE_BINARY_PART.format(path=full))
            return
        lines = data.decode("utf-8", errors="replace").splitlines()
        if not lines:
            self.add_result({"tool": self.name(), "text": prompts.READ_FILE_EMPTY_PART.format(path=full)})
            return
        first = min(start, len(lines))
        shown = lines[first - 1:first - 1 + count]
        numbered = "\n".join(f"{number:>5}| {line if len(line) <= MAX_LINE_CHARS else line[:MAX_LINE_CHARS] + ' [...]'}"
                             for number, line in enumerate(shown, first))
        self.add_result({"tool": self.name(), "text": prompts.READ_FILE_PART.format(
            path=full, first=first, last=first + len(shown) - 1, total=len(lines), lines=numbered)})
