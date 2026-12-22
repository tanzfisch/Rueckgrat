import os
from .task_queue import Task
from .image_task import ImageTask, ImageRequest
from ..utils.generic_image_prompt_compiler import GenericImagePromptCompiler
from typing import Dict, Any

from app.common import get_logger, Utils
logger = get_logger()

class RequestedImageTask(Task):
    def __init__(self, prompt: str, contact_id: int, db, infrastructure, conversation_id: int = None):
        super().__init__(conversation_id=conversation_id)
        self.prompt = prompt
        self.contact_id = contact_id
        self.db = db
        self.infrastructure = infrastructure
        self.response = None
        self._request = None    # built once by build_request(), the llm prompt rewrite is not repeatable

    def build_request(self) -> ImageRequest:
        """llm prompt rewrite + image settings, output stays "". built once and cached, because the
        llm gives a different prompt every call. returns a copy, so the tool (attachment) and execute()
        get the same request and hash, and execute() can set .output without touching the cache"""
        if self._request is not None:
            return self._request.model_copy()

        compiler = GenericImagePromptCompiler(self.prompt, self.infrastructure, 10, 1337)
        positive_prompt, negative_prompt = compiler.build()

        image_request = ImageRequest(
            positive_prompt = positive_prompt,
            negative_prompt = negative_prompt,
            seed = 1337,
            width = 1024,
            height = 768,
            steps = 30.0,
            cfg = 5.0,
            model = os.getenv("IMAGE_MODEL_SFW", "").strip() or "DreamShaperXL_Turbo_V2-SFW",
            output = ""
        )
        self._request = image_request
        return self._request.model_copy()

    def execute(self) -> None:
        try:
            image_request = self.build_request()

            image_gen_hash = Utils.hash_image_request(image_request)
            self.output_file = f"{image_gen_hash}.png"
            self.db.add_contact_image(self.contact_id, self.output_file, "conversation_images")
            image_request.output = self.output_file

            image_task = ImageTask(image_request, self.infrastructure, self.db)
            self.add_sub_task(image_task)
            self.wait_for([image_task])

            self.response = image_task.get_result()
            if not self.response:
                logger.error("failed to generate assistant image")

        except Exception as e:
            logger.error(f"failed to execute image request {repr(e)}")

    def get_result(self) -> Dict[str, Any]:
        return self.response