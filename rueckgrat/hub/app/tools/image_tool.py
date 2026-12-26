from pathlib import Path
from typing import Dict, Any

from .tool import Tool
from app.common import get_logger, MessageQueue, Utils
logger = get_logger()

# base class for other image generation related tools
class ImageTool(Tool):
    """a tool that makes one image (generate_image, take_photo). with a message the planned file is attached before the
    image exists. without one (agent jobs, companions) the file is held in the result's "attachments" and attached by
    attach_held to the message the job posts later"""
    requires = ("image",)

    def attach_image(self, image_filename: str) -> None:
        """attaches the generated image file to the message in self.message_id (after generation succeeds).
        no message: nothing, the result holds it for attach_held"""
        message_id = self.message_id
        if not message_id or message_id < 0:
            logger.debug(f"{self.name()}: no message, the image is held in the result")
            return
        try:
            self._attach_image(self.db, self.get_user_id(), self.get_conversation_id(), message_id, image_filename, True)
        except Exception as e:
            logger.error(f"{self.name()}: failed to attach image {image_filename}: {repr(e)}")

    def notify_failure(self, note: str = "Image generation failed.") -> None:
        """when a detached image tool fails after the reply was sent, appends a failure notice to the message so the user
        is told instead of seeing a broken placeholder"""
        message_id = self.message_id
        if not message_id or message_id < 0 or self.db is None:
            return
        delta = f"\n\n({note})"
        try:
            self.db.append_to_message(message_id, delta)
            MessageQueue().send_data({
                "delta": delta,
                "conversation_id": self.get_conversation_id(),
                "message_id": message_id,
            }, user_id=self.get_user_id())
        except Exception as e:
            logger.error(f"{self.name()}: failed to notify image failure: {repr(e)}")

    def held(self, result: Dict[str, Any], image: Dict[str, Any], note: str) -> Dict[str, Any]:
        """result with the image held when there is no message: its "attachments" and note added to its text"""
        if self.message_id is None:
            result["text"] = f"{result['text']}, {note}"
            result["attachments"] = [{"tool": self.name(), "name": image["filename"]}]
        return result

    @classmethod
    def attach_held(cls, db, user_id: int, conversation_id: int, message_id: int, held: Dict[str, Any], push: bool) -> None:
        """held: {"tool", "name" (the image's file name)}"""
        cls._attach_image(db, user_id, conversation_id, message_id, held["name"], push)

    @staticmethod
    def _attach_image(db, user_id: int, conversation_id: int, message_id: int, image_filename: str, push: bool) -> None:
        """the image file (it may not exist yet) as an attachment of the message. push: tell the client now (the user has
        an open /ws), the image itself takes minutes. it shows the placeholder and starts the download"""
        path = Path(f"/hub/images/{image_filename}")
        size = path.stat().st_size if path.is_file() else 0     # 0 until ImageTask writes the file and records its size
        db.add_attachment(message_id, image_filename, f"images/{image_filename}", "image/png", size)
        logger.debug(f"attached image {image_filename} to message {message_id}")
        if push:
            MessageQueue().send_data({
                "attachment": {
                    "conversation_id": conversation_id,
                    "message_id": message_id,
                    "filename": image_filename
                }
            }, user_id=user_id)
