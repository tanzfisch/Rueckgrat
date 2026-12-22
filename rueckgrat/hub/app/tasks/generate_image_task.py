import os
import random
from .task_queue import Task
from .image_task import ImageTask, ImageRequest
from typing import Dict, Any

from app.common import get_logger, Utils, image_resolution, image_steps, exact_steps, image_batch, image_seed, MAX_IMAGE_SEED
logger = get_logger()

MODEL = "DreamShaperXL_Turbo_V2-SFW"    # the sfw default of the other image jobs


class GenerateImageTask(Task):
    """image generation tool: one image (a batch of up to MAX_IMAGE_BATCH) from a free text prompt. no contact, no conversation.
    the png stays in /hub/images, the client fetches it from /downloads/images/<filename> like chat images.
    the job is remembered for its user in the generated_images table (GET /generated-images): a pending row when the job is
    created (the hub got the request, even if it waits in the queue), done + file name or failed when it ends, also when the
    client is gone by then. the user may send a negative prompt too, without one the default of ImageRequest is used.
    a batch is one image per seed (seed, seed + 1, ...): each image has its own file, its own generation info (seed included) and its
    own generated_images row, all with the request id of the batch. result() goes to the client as {"generated_image": {request_id,
    prompt, negative_prompt, width, height, images: [{filename, image_path, seed}] or error}}, filename and image_path of the first
    image too (older apps)"""
    def __init__(self, user_id: int, prompt: str, db, infrastructure, request_id: str = "", negative_prompt: str = "",
                 width=None, height=None, quality=None, batch=None, seed=None, steps=None):
        super().__init__(user_id=user_id)
        self.db = db
        self.infrastructure = infrastructure
        self.prompt = prompt
        self.request_id = request_id
        self.negative_prompt = negative_prompt.strip() or ImageRequest.model_fields["negative_prompt"].default
        # the requested size (a preset or a custom one), 1:1 if missing or bad
        self.width, self.height = image_resolution(width, height)
        # exact steps (#272, a reused image) override the quality preset, Normal if none or unknown
        self.steps = exact_steps(steps) or image_steps(quality)
        # one image per seed from the first seed on. no (or a bad) seed: a random one, a new image every time, also for the same prompt
        first_seed = image_seed(seed)
        if first_seed is None:
            first_seed = random.randint(0, MAX_IMAGE_SEED)
        self.seeds = [(first_seed + i) % (MAX_IMAGE_SEED + 1) for i in range(image_batch(batch))]
        self.images = []        # {filename, image_path, seed} of the images that were made
        self.row_ids = [db.add_generated_image_pending(user_id, prompt, request_id) for _ in self.seeds]

    def build_request(self, index: int = 0) -> ImageRequest:
        # #267 the prompt is used as the user typed it: the llm rewrite is not automatic anymore, the app's enhance
        # button calls POST /enhance-image-prompt and replaces the text in place before the user sends it
        positive_prompt = self.prompt
        request = ImageRequest(
            positive_prompt=positive_prompt,
            negative_prompt=self.negative_prompt,
            seed=self.seeds[index],
            width=self.width,
            height=self.height,
            steps=self.steps,
            cfg=11.0,
            model=os.getenv("IMAGE_MODEL_SFW", "").strip() or MODEL,
            output="",
        )
        request.output = f"{Utils.hash_image_request(request)}.png"
        return request

    def execute(self) -> None:
        for index, row_id in enumerate(self.row_ids):
            image = {}
            try:
                # run inline, not as a sub job: a sub job would send its own {"image": ...} to the client
                # with the db, the generation parameters are stored too, so a lost file can be generated again (ImageStore)
                image_task = ImageTask(self.build_request(index), self.infrastructure, self.db)
                image_task.execute()
                image = image_task.get_result().get("image") or {}
            except Exception as e:
                logger.error(f"failed to generate image {repr(e)}")
            if image:
                self.images.append({**image, "seed": self.seeds[index]})
                self.db.complete_generated_image(row_id, image["filename"])
            else:
                self.db.fail_generated_image(row_id)

    def get_result(self) -> Dict[str, Any]:
        generated = {"request_id": self.request_id, "prompt": self.prompt, "negative_prompt": self.negative_prompt,
                     "width": self.width, "height": self.height}
        if self.images:
            generated.update(images=self.images, filename=self.images[0]["filename"], image_path=self.images[0]["image_path"])
        else:
            generated["error"] = "image generation failed"
        return {"generated_image": generated}

    def has_response(self) -> bool:
        return True
