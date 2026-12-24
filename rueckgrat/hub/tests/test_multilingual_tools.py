"""#233 tool detection for messages in other languages: the llm classifier prompt tells it to judge a TEXT in any
language, the image prompts ask for English SDXL prompts, and the English keyword scores of map, bash and spawn_job
(MessageShape) also recognise the same short requests in other languages. English scores stay as they were (checked
against the 457 English rows of laya_tune/dataset.jsonl). no network, no model calls."""
import json
from pathlib import Path

import pytest

# sandbox_volume and a tool first: importing the agent jobs first hits a circular import of the tools package
from app.utils import sandbox_volume  # noqa: F401
from app.tools.share_file_tool import ShareFileTool  # noqa: F401 (import order)
from app.tasks import prompts as task_prompts
from app.tools import prompts as tool_prompts
from app.utils import prompts as util_prompts
from app.tools.bash_tool import BashTool
from app.tools.map_tool import MapTool
from app.tools.spawn_agent_job_tool import SpawnAgentJobTool
from app.utils.message_shape import MessageShape


def test_the_classifier_prompt_judges_a_text_in_any_language():
    prompt = task_prompts.TOOL_CLASSIFY_PROMPT.format(project="", tool="- generate_image: makes a picture", judge="judge",
                                                      name="generate_image", text="Zeichne mir eine Katze")
    assert "The TEXT may be written in any language." in prompt
    assert "Zeichne mir eine Katze" in prompt
    assert prompt.index("TEXT:") < prompt.index("any language") < prompt.index("judge")


def test_the_image_prompts_ask_for_english():
    assert "write both prompts in English, also when the input is in another language" in util_prompts.GENERIC_IMAGE_PROMPT
    assert "in English even when the user writes in another language" in tool_prompts.IMAGE_GEN_PROMPT


class _Chat:
    def __init__(self):
        self.messages = None

    def chat(self, messages, **kwargs):
        self.messages = messages
        return json.dumps({"positive_prompt": "a cat on a sofa", "negative_prompt": "blurry"})


def test_the_image_prompt_rewrite_sends_the_english_instruction():
    from app.utils.generic_image_prompt_compiler import GenericImagePromptCompiler
    chat = _Chat()
    assert GenericImagePromptCompiler("Zeichne mir eine Katze auf dem Sofa", chat, 0.7, 1).build() == ("a cat on a sofa", "blurry")
    assert "in English" in chat.messages[0]["content"]


class _Classifier:
    """records the classifier prompts of a detection and answers none"""

    def __init__(self):
        self.prompts = []

    def available(self, module):
        return False

    def chat(self, messages, **kwargs):
        self.prompts.append(messages[0]["content"])
        return None


def test_the_detection_classifier_gets_the_any_language_instruction():
    from app.tasks.tool_detection_task import ToolDetectionTask
    from app.tools.tool_registry import ToolRegistry
    llm = _Classifier()
    task = ToolDetectionTask("Zeichne mir eine Katze", ToolRegistry(None, None, None), llm)
    task.execute()
    assert llm.prompts and all("The TEXT may be written in any language." in prompt for prompt in llm.prompts)


@pytest.mark.parametrize("text", [
    "where is Berlin?",
    "Wo ist Berlin?",
    "Wo liegt Berlin?",
    "Où est Paris ?",
    "¿Dónde está Madrid?",
    "Gdzie jest Kraków?",
    "Onde fica Lisboa?",
    "Berlin ở đâu?",
    "柏林在哪里？",
    "Где находится Берлин?",
    "दिल्ली कहाँ है?",
    "কলকাতা কোথায়?",
])
def test_a_short_question_where_a_place_is_makes_the_map_mandatory(text):
    from app.tools.map_tool import WHERE_SCORE
    assert MapTool.text_score(text) == WHERE_SCORE


@pytest.mark.parametrize("text", ["where is my phone?", "Wo ist mein Handy?", "Wo ist das?", "where is it?"])
def test_a_short_where_question_about_no_place_does_not(text):
    assert MapTool.text_score(text) == 0.0


@pytest.mark.parametrize("text", [
    "write a script that lists files and run it",
    "Schreibe ein Skript, das Dateien auflistet, und führe es aus",
    "Napisz skrypt i uruchom go",
    "Écris un script et exécute-le",
    "Escribe un programa y ejecútalo",
    "Viết một chương trình và chạy nó",
    "写一个脚本并运行它",
    "Напиши скрипт и запусти его",
])
def test_writing_a_script_and_running_it_recommends_bash(text):
    assert BashTool.text_score(text) == BashTool.thresholds[0]


def test_writing_a_script_without_running_it_does_not_recommend_bash():
    assert BashTool.text_score("Schreibe ein Skript, das Dateien auflistet") == 0.0
    assert BashTool.text_score("write a script that lists files") == 0.0


@pytest.mark.parametrize("text", [
    "Research the best e-bikes, compare them and then write a report as a PDF and give me the file",
    "Recherchiere die besten E-Bikes, vergleiche sie und schreibe dann einen Bericht als PDF und gib mir die Datei",
    "Zbadaj najlepsze rowery elektryczne, porównaj je, a następnie napisz raport jako PDF",
    "Recherche les meilleurs vélos électriques, comparez-les puis écris un rapport en PDF",
    "Nghiên cứu những chiếc xe đạp điện tốt nhất, so sánh chúng rồi viết báo cáo dạng PDF",
    "研究最好的电动自行车，比较它们，然后写一份PDF报告",
    "Исследуй лучшие электровелосипеды, сравни их и затем напиши отчёт в PDF",
])
def test_a_job_of_several_steps_recommends_spawn_job(text):
    assert SpawnAgentJobTool.text_score(text) == SpawnAgentJobTool.thresholds[0]


@pytest.mark.parametrize("text", ["Erzähl mir eine Geschichte", "Opowiedz mi dowcip", "Raconte-moi une histoire", "Hallo, wie geht es dir?"])
def test_a_simple_message_in_another_language_does_not_recommend_spawn_job(text):
    assert SpawnAgentJobTool.text_score(text) == 0.0


def test_english_shape_words_are_not_counted_twice():
    shape = MessageShape("Create a python script that reads a CSV file and plots a chart.")
    assert shape.imperatives() == 1
    assert MessageShape("Tell me about the history of the Roman Empire.").deliverables() == frozenset()
    assert MessageShape("Compare Dyson V15 prices.").imperatives() == 1
