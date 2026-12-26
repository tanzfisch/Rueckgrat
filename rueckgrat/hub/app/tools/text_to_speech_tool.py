import posixpath
from typing import Dict, Any, List, Tuple
from . import prompts
from .share_file_tool import ShareFileTool
from app.utils.speech_file import SpeechFile, SpeechFailed
from app.utils.audio_file import FORMATS, MAX_AUDIO_BYTES
from app.utils.text_files import sanitize_relative_path
from app.utils.sandbox_volume import SandboxVolume, MOUNT_PATH, TTS

from app.common import get_logger, MessageQueue, Utils
logger = get_logger()

MAX_TEXT_BYTES = 10 * 1024 * 1024   # of one text file read, about 15 hours of speech


class TextToSpeechTool(ShareFileTool):
    """speaks a short text of the call, or text files of the contact's sandbox files in their order, with the user's
    chosen voice or else the contact's (_voice) into one audio file (SpeechFile: chunk by chunk, so a long text never passes through the llm), kept as
    TTS/<hash>/<name>.wav, or .ogg when large, or in the format the name's extension asks for (.wav, .ogg, .mp3:
    AudioFile.finish) (SandboxVolume.tts_path), or at the full path the name gives (~/projects/x/book:
    SandboxVolume.file_path, a file there replaced only with overwrite: ShareFileTool._write), and offers it to the user
    like write_file does (ShareFileTool._kept). larger than MAX_AUDIO_BYTES it stays in the files.
    needs the tts node: without it the tool is not offered"""
    description = prompts.TEXT_TO_SPEECH_DESCRIPTION
    requires = ("tts",)
    max_attach_bytes = MAX_AUDIO_BYTES  # one file, held in memory once while it is written and attached, a larger one stays in the files
    sequential = False
    offered_with = ()
    # #256 tune tries (dataset of 460 rows, the classifier's table): 0. baseline (0.8, 0.95), the default judge: fp 0+3 (+7 overruled) weak 10 miss 1 ok 0/11
    # 1. thresholds (0.3, 0.95), the recommended pair, so laya confirms the classifier's mandatory: fp 1+2 weak 3 miss 1 ok 7/11 (kept)
    # 2. 1 plus question_llm "spoken audio, no for a story, a song or a repeat told in the chat": fp 1+2 (+8 overruled) weak 3 miss 1 ok 7/11 (no gain, reverted)
    # 3. 1 plus laya question "read a text out loud or narrate it": fp 2+1 weak 2 miss 1 ok 8/11, laya alone fp 0+28 (reverted)
    # 4. 1 plus own classify_judge "asks for spoken audio", recommended when audio is not said: fp 0+4 (+8 overruled) weak 3 miss 1 ok 7/11 (kept, no forced fp)
    # 5. 4 with none also "joining existing audio files into one": fp 0+4 weak 3 miss 1 ok 7/11 (no gain, reverted)
    thresholds = (0.65, 0.95)   # (recommended, mandatory), raised so laya noise on greetings does not recommend TTS
    detection = "both"    # "laya", "both" or "llm" (Tool.detection), #256: first pass, tuned by hand
    question_llm = []    # criteria for the llm classifier (Tool.question_llm), empty: its question
    classify_judge = (     # #256 the default judge forced it for a story or a song asked in the chat
        "Judge whether the TEXT asks for spoken audio this TOOL makes:\n"
        "- mandatory: it asks for text read out loud, narrated, or made into an mp3, an audio file or a voice message\n"
        "- recommended: audio could be meant, but the TEXT does not say audio, voice, mp3 or out loud\n"
        "- none: a story, a song or a repeat told in the chat without asking for audio, small talk, or work the tool does not do")
    question = [
        "Does the user want an audio file made from a text?",
    ]

    @classmethod
    def name(cls) -> str:
        return "text_to_speech"

    def runs_detached(self) -> bool:
        """speaking takes long (minutes for a chapter), in the chat the audio is attached when it is ready"""
        return True

    def _checked(self) -> Tuple[str, str, bool, str, List[str]]:
        """(the file name without extension, the extension it asks for or "", whether it is a full path in the sandbox
        files, the text or "", the paths) of the call, ValueError when it is not valid: a name or a full path (SandboxVolume.file_path), and either text or
        files"""
        given = str(self.tool_call.get("name") or "").strip()
        full = SandboxVolume.file_path(given)
        name = full or sanitize_relative_path(given)
        if not name:
            raise ValueError("no valid name, give a file name like story or books/chapter_1, or a full path like ~/projects/book/book")
        text, paths = self._text_or_files("text")
        base, extension = posixpath.splitext(name)
        return base, extension, full is not None, text, paths

    def _voice(self) -> str:
        """the voice the user chose for this tool (user settings, while it is still one of their voices), else the
        contact's voice (the user's voice uuid), "" the tts node's default"""
        user_id = self.get_user_id()
        chosen = self.db.get_user_tts_voice(user_id) if user_id is not None else None
        if chosen and self.db.find_user_voice(user_id, chosen):
            return chosen
        contact = self.db.get_contact_by_id(self.contact_id) or {}
        return Utils.get_nested_value(contact, ["profile", "tts_parameters", "voice_id"], "") or ""

    def execute(self) -> None:
        name = self.tool_call.get("name")
        MessageQueue().send_status_message("making audio")
        try:
            base, wanted, full, text, paths = self._checked()
            if full and wanted.lower() in FORMATS:     # known before speaking: no minutes of work for a file that is there
                self._check_free(f"{base}{wanted.lower()}", True)
            with SpeechFile(self.infrastructure, self._voice(), str(self.tool_call.get("language") or ""), background=self.background()) as speech:
                for source, content in self._texts(text, paths, MAX_TEXT_BYTES, prompts.TEXT_TO_SPEECH_NOT_TEXT_PART):
                    logger.debug(f"text_to_speech: speaking {source}")
                    speech.speak(content)
                extension, data = speech.finish(wanted)
                seconds = speech.seconds()
            audio = f"{base}{extension}"
            real, stored = (posixpath.basename(audio), audio) if full else (audio, SandboxVolume.tts_path(audio, data))
            self._write(stored, data, full)
        except (ValueError, SpeechFailed) as e:
            self._failed(name, str(e))
            return
        except Exception as e:
            logger.error(f"text_to_speech {name} failed {repr(e)}")
            self._failed(name, type(e).__name__)
            return
        self.add_result(self._kept(real, stored, data, prompts.TEXT_TO_SPEECH_MADE_PART.format(name=real, minutes=f"{seconds / 60:.1f}")))

    def _failed(self, name, reason: str) -> None:
        logger.warning(f"text_to_speech {name}: {reason}")
        self.add_result({"tool": self.name(), "error": reason, "text": prompts.TEXT_TO_SPEECH_FAILED_PART.format(name=name, reason=reason)})

    def planned_result(self) -> Dict[str, Any]:
        """the call is checked now, speaking runs detached"""
        try:
            base, wanted, full, _, _ = self._checked()
            if full and wanted.lower() in FORMATS:
                self._check_free(f"{base}{wanted.lower()}", True)
        except ValueError as e:
            return {self.name(): {"tool": self.name(), "error": str(e),
                                  "text": prompts.TEXT_TO_SPEECH_FAILED_PART.format(name=self.tool_call.get("name"), reason=e)}}
        return {self.name(): {"tool": self.name(), "text": prompts.TEXT_TO_SPEECH_PLANNED_PART.format(name=base)}}

    @classmethod
    def prompt(cls) -> str:
        return prompts.TEXT_TO_SPEECH_PROMPT.format(files=MOUNT_PATH, tts=f"{MOUNT_PATH}/{TTS}")
