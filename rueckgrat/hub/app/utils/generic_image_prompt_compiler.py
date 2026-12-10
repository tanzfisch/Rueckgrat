from app.common import get_logger, Utils
from . import prompts
logger = get_logger()

class GenericImagePromptCompiler:
    def __init__(self, prompt: str, infrastructure, temperature, seed: int, negative_prompt: str = ""):
        self.prompt = prompt
        self.negative_prompt = negative_prompt     # the negative prompt to improve, none: the llm writes one for the prompt
        self.infrastructure = infrastructure
        self.temperature = temperature
        self.seed = seed
    
    def _build_prompt(self) -> str:
        try:
            prompt = prompts.GENERIC_IMAGE_PROMPT.format(prompt=self.prompt)
            if self.negative_prompt:
                prompt += prompts.NEGATIVE_IMPROVE_PROMPT.replace("{negative_prompt}", self.negative_prompt)
            messages = [{"role": "developer", "content": prompt}]

            new_prompt = self.infrastructure.chat(
                messages=messages, 
                temperature=self.temperature, 
                seed=self.seed
            )
            
            logger.debug(new_prompt)

            loaded = Utils.json_loads(new_prompt)
            return loaded
        except Exception as e:
            logger.error(f"failed to generate new prompt {repr(e)}")

        return None

    def build(self) -> str:
        try:
            prompt = self._build_prompt()

            positive_prompt = prompt["positive_prompt"]
            negative_prompt = prompt["negative_prompt"]

            return positive_prompt, negative_prompt
        except Exception as e:
            logger.error(f"failed to build image prompt {repr(e)}")