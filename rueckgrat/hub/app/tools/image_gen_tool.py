from typing import Dict,  Any
from .image_tool import ImageTool
from . import prompts
from app.tasks.requested_image_task import RequestedImageTask

from app.common import get_logger
logger = get_logger()

class ImageGenTool(ImageTool):
    description = prompts.IMAGE_GEN_DESCRIPTION
    # #256 tune tries (dataset of 460 rows): 0. baseline, criteria from the laya questions: fp 0+0 weak 0 miss 0 ok 22/22 (kept, nothing to improve, no tries)
    thresholds = (0.6, 0.75)    # (recommended, mandatory), #254: from recommended offered, from mandatory called
    detection = "llm"    # "laya", "both" or "llm" (Tool.detection), #256: first pass, tuned by hand
    question_llm = [
        "The user asks you to draw, paint, sketch, illustrate, or generate an image or picture of something, "
        "even without saying the word 'picture' or 'image' (e.g. 'draw me a red house', 'Bitte zeichne mir ein kleines rotes Haus', "
        "'male mir einen Hund', 'skizziere einen Garten', 'dibuja una casa', 'dessine-moi une maison'). "
        "Also yes for designing a logo, poster, flyer, or app icon. "
        "No for a flowchart, diagram, chart, or ASCII art, and no for taking a photo of yourself.",
    ]
    question = [
        "Does the user ask you to paint, draw, sketch or generate a picture of something (even without saying 'picture')?",
        "Does the user ask for a logo, a poster or an app icon as a designed graphic?",
        "Does the user ask you to design a poster, a flyer, a logo or an icon?",
        "Bittet der Nutzer dich, etwas zu zeichnen, zu malen, zu skizzieren oder ein Bild zu erstellen (z. B. 'zeichne mir...', 'male mir...')?",
        "¿Pide el usuario dibujar, pintar, ilustrar o generar una imagen (p. ej. 'dibuja...', 'pinta...')?",
        "L'utilisateur demande-t-il de dessiner, peindre, esquisser ou générer une image (p. ex. 'dessine-moi...') ?",
    ]

    def __init__(self, db, infrastructure, user_id: int, contact_id: int, conversation_id: int, tool_call: Dict[str, Any]):
        super().__init__(db, infrastructure, user_id, contact_id, conversation_id, tool_call)

    @classmethod
    def name(cls) -> str: 
        return "generate_image"

    def create_image_job(self):
        """the RequestedImageTask for this tool call (not started), None if the call is invalid.
        execute() attaches its planned file name before the image is generated"""
        if not "positive_prompt" in self.tool_call:
            logger.error("invalid generate_image")
            return None
        return RequestedImageTask(self.tool_call["positive_prompt"], self.contact_id, self.db, self.infrastructure,
                                 conversation_id=self.get_conversation_id())

    def execute(self) -> None:
        image_task = self.create_image_job()
        if not image_task:
            return None

        logger.debug("generating image ...")
        self.add_sub_task(image_task)
        self.wait_for([image_task])
        image = (image_task.get_result() or {}).get("image")

        if not image:
            logger.error("generate_image failed, not attaching a placeholder")
            self.notify_failure("Image generation failed.")
            self.add_result({
                "tool": self.name(),
                "text": "Image generation failed; no image was generated or attached.",
            })
            return None

        self.attach_image(image["filename"])
        result = {
            "tool": self.name(),
            "text": "generated image",
            "image": image
        }
        self.held(result, image, prompts.IMAGE_ATTACHED_NOTE_PART)

        self.add_result(result)

    def planned_text(self) -> str:
        return prompts.IMAGE_GEN_PLANNED_PART

    @classmethod
    def prompt(cls) -> str: 
        return prompts.IMAGE_GEN_PROMPT
