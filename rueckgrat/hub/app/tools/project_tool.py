from typing import Tuple
from . import prompts
from .read_file_tool import ReadFileTool
from app.utils.sandbox_volume import SandboxVolume, MOUNT_PATH, INDEX_FILE
from app.utils.project_index import ProjectIndex

from app.common import get_logger
logger = get_logger()


class ProjectTool(ReadFileTool):
    """#263 the project's index (ProjectIndex) for a job's worker: overview (index.md), folder (its files and folders
    with their summaries), file (its symbols), find (where a name is defined), uses (who calls, uses or imports it, and what a function calls itself) and
    read (ReadFileTool). the project is the one of the path, else the one the conversation's bash is in"""
    description = prompts.PROJECT_DESCRIPTION
    ACTIONS = ("overview", "folder", "file", "find", "uses", "read")

    @classmethod
    def name(cls) -> str:
        return "project"

    @classmethod
    def prompt(cls) -> str:
        return prompts.PROJECT_PROMPT.format(files=MOUNT_PATH, index=INDEX_FILE)

    def execute(self) -> None:
        action = str(self.tool_call.get("action") or "overview").strip().lower()
        if action not in self.ACTIONS:
            self._error(prompts.PROJECT_UNKNOWN_ACTION_PART.format(action=action, actions=", ".join(self.ACTIONS)))
            return
        if action == "read":
            super().execute()
            return
        name = str(self.tool_call.get("name") or "").strip()
        if action in ("find", "uses") and not name:
            self._error(prompts.PROJECT_NO_NAME_PART.format(action=action))
            return
        try:
            index, path = self._index()
            if not index.exists():
                self._error(prompts.PROJECT_NO_INDEX_PART.format(folder=f"{MOUNT_PATH}/{index.folder()}"))
                return
            text = getattr(self, f"_{action}")(index, path if action in ("folder", "file") else name)
        except ValueError as e:
            self._error(str(e))
            return
        except Exception as e:
            logger.error(f"project {action} failed {repr(e)}")
            self._error(f"the project's index could not be read: {e}")
            return
        self.add_result({"tool": self.name(), "text": text})

    def _index(self) -> Tuple[ProjectIndex, str]:
        """the index of the call's project and the call's path in it ("" the project itself). ValueError outside a project"""
        volume = SandboxVolume(self.get_user_id(), self.contact_id)
        given = str(self.tool_call.get("path") or "").strip()
        path = volume.resolve(given, self.get_conversation_id()) if given else volume.current_dir(self.get_conversation_id())
        root = ProjectIndex.root_of(path)
        if not root:
            raise ValueError(prompts.PROJECT_NO_PROJECT_PART.format(path=f"{MOUNT_PATH}/{path}"))
        return ProjectIndex(volume, root), path[len(root) + 1:] if given else ""

    @staticmethod
    def _overview(index: ProjectIndex, _: str) -> str:
        return index.overview() or prompts.PROJECT_NO_INDEX_PART.format(folder=f"{MOUNT_PATH}/{index.folder()}")

    @staticmethod
    def _folder(index: ProjectIndex, path: str) -> str:
        folders, files = index.folder_entries(path)
        lines = [prompts.PROJECT_FOLDER_LINE.format(name=name, files=count, summary=summary) for name, count, summary in folders]
        lines += [prompts.PROJECT_FILE_LINE.format(name=name, lang=lang or "text", lines=count, summary=summary) for name, lang, count, summary in files]
        full = f"{MOUNT_PATH}/{index.folder()}" + (f"/{path}" if path else "")
        return prompts.PROJECT_FOLDER_PART.format(path=full, entries="\n".join(lines) or prompts.PROJECT_EMPTY_PART)

    @staticmethod
    def _file(index: ProjectIndex, path: str) -> str:
        full = f"{MOUNT_PATH}/{index.folder()}/{path}"
        found = index.file_symbols(path)
        if found is None:
            raise ValueError(prompts.PROJECT_NOT_INDEXED_PART.format(path=full))
        (lang, count, summary), symbols = found
        lines = [prompts.PROJECT_SYMBOL_LINE.format(line=line, end=end, kind=kind, signature=signature or name, doc=f"  # {doc}" if doc else "")
                 for name, kind, line, end, signature, doc in symbols]
        return prompts.PROJECT_FILE_PART.format(path=full, lang=lang or "text", lines=count, summary=summary or "-",
                                               symbols="\n".join(lines) or prompts.PROJECT_NO_SYMBOLS_PART)

    @staticmethod
    def _find(index: ProjectIndex, name: str) -> str:
        rows = index.find(name)
        lines = [prompts.PROJECT_FOUND_LINE.format(path=f"{MOUNT_PATH}/{index.folder()}/{path}", line=line, kind=kind, signature=signature or found,
                                                  doc=f"  # {doc}" if doc else "") for found, kind, path, line, _, signature, doc in rows]
        return prompts.PROJECT_FIND_PART.format(name=name, found="\n".join(lines) or prompts.PROJECT_NOT_FOUND_PART)

    @staticmethod
    def _uses(index: ProjectIndex, name: str) -> str:
        total, rows = index.uses(name)
        lines = [prompts.PROJECT_USE_LINE.format(path=f"{MOUNT_PATH}/{index.folder()}/{path}", line=line, kind=kind, scope=f" in {scope}" if scope else "")
                 for kind, path, line, scope in rows]
        more = prompts.PROJECT_MORE_PART.format(count=total - len(rows)) if total > len(rows) else ""
        calls = [prompts.PROJECT_CALL_LINE.format(path=f"{MOUNT_PATH}/{index.folder()}/{path}", line=line, name=called) for called, path, line in index.calls(name)]
        return prompts.PROJECT_USES_PART.format(name=name, total=total, uses="\n".join(lines) or prompts.PROJECT_NOT_FOUND_PART, more=more) + \
            (prompts.PROJECT_CALLS_PART.format(name=name, calls="\n".join(calls)) if calls else "")
