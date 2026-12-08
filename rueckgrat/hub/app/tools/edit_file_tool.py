from . import prompts
from .file_tools import FileTool, MAX_FILE_BYTES
from app.utils.sandbox_volume import MOUNT_PATH

from app.common import get_logger
logger = get_logger()


class EditFileTool(FileTool):
    """replaces the one place of old in a text file by new, or (no old) writes new as the whole file. the file belongs
    to the sandbox user (SandboxVolume.write_file), its full path goes into the result's "saved" """
    description = prompts.EDIT_FILE_DESCRIPTION

    @classmethod
    def name(cls) -> str:
        return "edit_file"

    @classmethod
    def prompt(cls) -> str:
        return prompts.EDIT_FILE_PROMPT.format(files=MOUNT_PATH)

    def execute(self) -> None:
        old, new = self.tool_call.get("old"), self.tool_call.get("new")
        try:
            volume, path = self._volume_path()
            if not isinstance(new, str):
                raise ValueError("new is missing: the new text, \"\" to delete the old one")
            if old is not None and not isinstance(old, str):
                raise ValueError("old must be text")
        except ValueError as e:
            self._error(str(e))
            return
        full = f"{MOUNT_PATH}/{path}"
        try:
            if old:
                text = self._read(volume, path).decode("utf-8")
                count = text.count(old)
                if count != 1:
                    self._error((prompts.EDIT_FILE_MANY_PART if count else prompts.EDIT_FILE_NOT_FOUND_PART).format(path=full, count=count))
                    return
                text = text.replace(old, new)
                volume.write_file(path, text.encode("utf-8"))
                result = prompts.EDIT_FILE_REPLACED_PART.format(path=full, old_lines=old.count("\n") + 1,
                                                                new_lines=new.count("\n") + 1 if new else 0, lines=len(text.splitlines()))
            else:
                volume.write_file(path, new.encode("utf-8"))
                result = prompts.EDIT_FILE_WRITTEN_PART.format(path=full, lines=len(new.splitlines()))
        except FileNotFoundError:
            self._error(prompts.EDIT_FILE_NO_FILE_PART.format(path=full))
            return
        except UnicodeDecodeError:
            self._error(prompts.READ_FILE_BINARY_PART.format(path=full))
            return
        except ValueError:
            self._error(prompts.EDIT_FILE_TOO_LARGE_PART.format(path=full, limit=MAX_FILE_BYTES // (1024 * 1024)))
            return
        except Exception as e:
            logger.error(f"edit_file {full} failed {repr(e)}")
            self._error(f"{full} could not be written: {e}")
            return
        self.add_result({"tool": self.name(), "text": result, "saved": [full]})
