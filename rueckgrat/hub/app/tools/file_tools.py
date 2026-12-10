from typing import Tuple
from .tool import Tool
from app.utils.sandbox_volume import SandboxVolume

MAX_FILE_BYTES = 1024 * 1024    # a text file read or changed whole, a bigger one is looked into with commands


class FileTool(Tool):
    """a text file of the contact's sandbox files (SandboxVolume), read or changed without a sandbox container: the
    tools of an agent job's worker loop (Worker). no laya question: only the Worker offers them, a tool setup never
    (ToolRegistry.LOOP_TOOLS). sequential: in a round with bash, in the order of the calls"""
    sequential = True

    def _volume_path(self) -> Tuple[SandboxVolume, str]:
        """the contact's volume and the call's path below MOUNT_PATH (SandboxVolume.resolve: full, or relative to the
        conversation's folder). ValueError when it is missing or outside the files"""
        path = self.tool_call.get("path")
        if not isinstance(path, str) or not path.strip():
            raise ValueError("path is missing")
        volume = SandboxVolume(self.get_user_id(), self.contact_id)
        return volume, volume.resolve(path, self.get_conversation_id())

    @staticmethod
    def _read(volume: SandboxVolume, path: str) -> bytes:
        """the bytes of the file path, ValueError when it is larger than MAX_FILE_BYTES, FileNotFoundError"""
        _, size, chunks = volume.read_file(path)
        if size > MAX_FILE_BYTES:
            next(chunks, None)      # started and closed: its reader container is removed
            chunks.close()
            raise ValueError("too large")
        return b"".join(chunks)

    def _error(self, text: str) -> None:
        self.add_result({"tool": self.name(), "error": text})

    @classmethod
    def prompt(cls) -> str:
        raise NotImplementedError
