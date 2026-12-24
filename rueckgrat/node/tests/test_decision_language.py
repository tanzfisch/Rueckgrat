"""#233 DecisionModel routes English text to the English Laya checkpoint and text in another language, or whose language
is not identified, to the multilingual checkpoint in <install path>/multilingual. without that folder the English one
decides, with one warning. no model files, no network: laya and the registry are
faked. laya's language detection (laya.lang) is used when the laya package is installed, otherwise the texts below carry
the detection result laya 0.4.15 gives them (checked against it)"""
import importlib.util
import sys
import types
from pathlib import Path

import pytest

from app.utils import decision
from app.utils.decision import DecisionModel



class _Agent:
    def __init__(self, name):
        self.name = name
        self.device = "cpu"
        self.texts = []

    def predict(self, text, questions):
        self.texts.append(text)
        return {"answers": {key: {"type": "noul", "noul": 0.5, "by": self.name} for key in questions}}


class _Registry:
    installs = 0

    def is_installed(self, name):
        return True

    def install_model(self, name):
        return True

    def get_install_path(self, name):
        return "decision/laya"


def _language_module():
    """laya.lang of the installed laya package (pure python, loaded by file so the package's numpy is not needed)"""
    spec = importlib.util.find_spec("laya")
    if spec is None or not spec.submodule_search_locations:
        return None
    path = Path(list(spec.submodule_search_locations)[0]) / "lang.py"
    lang_spec = importlib.util.spec_from_file_location("laya_lang_for_test", path)
    module = importlib.util.module_from_spec(lang_spec)
    lang_spec.loader.exec_module(module)
    return module


LANG = _language_module()
if LANG is None:   # the node and hub test images do not install laya: the detection laya 0.4.15 gave the texts below
    def _recorded(state):
        english, undecided = RECORDED[state]
        return {"is_english": english, "language_undecided": undecided}
    LANG = types.SimpleNamespace(analyse=_recorded)


@pytest.fixture
def models(tmp_path, monkeypatch):
    """a fake laya package whose load() returns an agent named after the folder, and a model folder"""
    root = tmp_path / "decision" / "laya"
    root.mkdir(parents=True)
    loaded = []

    def load(path, **kwargs):
        loaded.append(path)
        return _Agent("multilingual" if Path(path).name == "multilingual" else "english")

    fake = types.ModuleType("laya")
    fake.load = load
    fake.lang = LANG
    monkeypatch.setitem(sys.modules, "laya", fake)
    monkeypatch.setitem(sys.modules, "laya.lang", LANG)
    registry_module = types.ModuleType("app.utils.registry")
    registry_module.ModelRegistry = _Registry
    monkeypatch.setitem(sys.modules, "app.utils.registry", registry_module)
    monkeypatch.setattr(decision, "MODELS_DIR", str(tmp_path))
    return root, loaded


def _with_multilingual(root):
    folder = root / "multilingual"
    folder.mkdir()
    (folder / "rl_agent_config.json").write_text("{}")
    return folder


def _who(model, text, whole=()):
    answers, whole_answers = model.decide(text, {"q": {"type": "noul", "instructions": "?"}}, whole)
    return {answer["by"] for answer in list(answers.values()) + list(whole_answers.values())}


ENGLISH = [
    "Please draw a picture of a cat sitting on a red sofa in the living room",
    "Can you tell me what the weather will be like tomorrow in Palmerston North?",
    "What time is it?",
    "Show me a map of Berlin",
]

OTHER_LANGUAGES = [
    ("de", "Zeichne mir eine Katze"),
    ("de", "Zeichne mir bitte ein Bild von einer Katze auf dem Sofa"),
    ("vi", "Hãy vẽ cho tôi một con mèo"),
    ("vi", "Thời tiết ngày mai ở Hà Nội thế nào?"),
    ("pl", "Jaka będzie jutro pogoda w Warszawie?"),
    ("zh", "给我画一只猫"),
    ("zh", "明天北京的天气怎么样？"),
    ("es", "Dibújame un gato"),
    ("hi", "मुझे एक बिल्ली का चित्र बनाओ"),
    ("ru", "Нарисуй мне кошку"),
    ("pt", "Desenhe um gato para mim"),
    ("bn", "আমাকে একটি বিড়াল এঁকে দাও"),
    ("de", "Zeig mir eine Karte von Berlin"),
]

# short texts laya's detection does not identify, some English, some not (Polish, French): all go to multilingual
UNDECIDED = ["Narysuj mi kota", "Dessine-moi un chat", "draw a cat", "hello", "danke"]

# (is_english, language_undecided) from laya 0.4.15's laya.lang.analyse, for the test images without the laya package
RECORDED = {
    **{text: (True, False) for text in ENGLISH},
    **{text: (False, text in ("Hãy vẽ cho tôi một con mèo", "Thời tiết ngày mai ở Hà Nội thế nào?",
                             "Jaka będzie jutro pogoda w Warszawie?", "给我画一只猫", "明天北京的天气怎么样？",
                             "Dibújame un gato", "मुझे एक बिल्ली का चित्र बनाओ", "Нарисуй мне кошку",
                             "আমাকে একটি বিড়াল এঁকে দাও")) for _, text in OTHER_LANGUAGES},
    **{text: (True, True) for text in UNDECIDED},
}
RECORDED["Bitte zeichne mir eine Katze, die auf einem roten Sofa sitzt. "
         "The cat is sleeping on the sofa in the living room and it looks very happy today. "
         "Danach male bitte noch einen Hund, der im Garten neben dem Baum spielt und einen Ball hat."] = (False, False)


@pytest.mark.parametrize("text", ENGLISH)
def test_english_text_goes_to_the_english_checkpoint(models, text):
    root, loaded = models
    _with_multilingual(root)
    assert _who(DecisionModel(), text) == {"english"}
    assert loaded == [str(root)]   # the multilingual checkpoint is not loaded for English


@pytest.mark.parametrize("language, text", OTHER_LANGUAGES)
def test_text_in_another_language_goes_to_the_multilingual_checkpoint(models, language, text):
    root, loaded = models
    folder = _with_multilingual(root)
    assert _who(DecisionModel(), text) == {"multilingual"}, language
    assert loaded == [str(root), str(folder)]


@pytest.mark.parametrize("text", UNDECIDED)
def test_short_or_undecided_text_goes_to_the_multilingual_checkpoint(models, text):
    root, _ = models
    _with_multilingual(root)
    assert _who(DecisionModel(), text) == {"multilingual"}


def test_the_multilingual_checkpoint_loads_once_and_only_when_needed(models):
    root, loaded = models
    folder = _with_multilingual(root)
    model = DecisionModel()
    _who(model, ENGLISH[0])
    _who(model, "Zeichne mir eine Katze")
    _who(model, "给我画一只猫")
    _who(model, ENGLISH[1])
    assert loaded == [str(root), str(folder)]


def test_every_chunk_of_a_text_uses_the_checkpoint_of_the_whole_text(models):
    root, _ = models
    _with_multilingual(root)
    model = DecisionModel()
    text = ("Bitte zeichne mir eine Katze, die auf einem roten Sofa sitzt. "
            "The cat is sleeping on the sofa in the living room and it looks very happy today. "
            "Danach male bitte noch einen Hund, der im Garten neben dem Baum spielt und einen Ball hat.")
    answers, whole = model.decide(text, {"q": {"type": "noul"}}, ("q",))
    assert answers["q"]["by"] == "multilingual"
    assert whole["q"]["by"] == "multilingual"
    assert len(model.multilingual_agent.texts) > 2   # the chunks and the whole text
    assert model.agent.texts == []


def test_without_the_multilingual_folder_the_english_checkpoint_decides_with_one_warning(models, monkeypatch):
    root, loaded = models
    warnings = []
    monkeypatch.setattr(decision.logger, "warning", lambda message: warnings.append(message))
    model = DecisionModel()
    assert _who(model, "Zeichne mir eine Katze") == {"english"}
    assert _who(model, "给我画一只猫") == {"english"}
    assert _who(model, ENGLISH[0]) == {"english"}
    assert loaded == [str(root)]
    assert len(warnings) == 1 and "multilingual decision model not available" in warnings[0]


def test_a_multilingual_checkpoint_that_does_not_load_falls_back_to_english(models, monkeypatch):
    root, loaded = models
    _with_multilingual(root)
    fake = sys.modules["laya"]
    original = fake.load

    def load(path, **kwargs):
        if Path(path).name == "multilingual":
            raise RuntimeError("broken checkpoint")
        return original(path)

    monkeypatch.setattr(fake, "load", load)
    warnings = []
    monkeypatch.setattr(decision.logger, "warning", lambda message: warnings.append(message))
    model = DecisionModel()
    assert _who(model, "Zeichne mir eine Katze") == {"english"}
    assert _who(model, "Нарисуй мне кошку") == {"english"}
    assert len(warnings) == 1


def test_the_multilingual_folder_is_picked_up_once_it_is_downloaded(models):
    root, _ = models
    model = DecisionModel()
    assert _who(model, "Zeichne mir eine Katze") == {"english"}
    _with_multilingual(root)
    assert _who(model, "Zeichne mir eine Katze") == {"multilingual"}
