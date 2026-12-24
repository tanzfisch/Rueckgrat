import re
import time
from typing import Dict, Any, List, Optional, Tuple
from .tool import Tool
from . import prompts
from app.utils.sandbox_volume import SandboxVolume, MOUNT_PATH, PROJECTS, PROJECT_FILE, DOCUMENTS, IMAGES
from app.utils.sandbox_container import SandboxContainer, CPUS, MEMORY_GB

from app.common import get_logger, MessageQueue
logger = get_logger()

COMMAND_TIMEOUT = 120       # seconds, a git clone or pip install needs a while
MAX_OUTPUT = 4000           # characters of stdout and of stderr for the model
MAX_COMMAND_ECHO = 300      # characters of the command repeated in its result
# the terminal stays open per conversation: the folder, the exported variables (an activated venv) and the shell
# functions of the conversation's last command are restored before the next one, a new conversation starts in its
# workdir. kept with the files (SandboxVolume.shell_state), .cache is not in a zip. {state}, {workdir}: of the conversation
RESTORE = ('S={state}; mkdir -p "$S"\n'
           '[ -f "$S/env" ] && . "$S/env" 2>/dev/null; [ -f "$S/functions" ] && . "$S/functions" 2>/dev/null\n'
           '{{ [ -s "$S/cwd" ] && cd "$(cat "$S/cwd")" 2>/dev/null; }} || {{ mkdir -p {workdir} && cd {workdir}; }}\n'
           'trap \'code=$?; pwd > "$S/cwd"; export -p | grep -v -E "^declare -x (PWD|OLDPWD|SHLVL|HOSTNAME|_)=" > "$S/env"; '
           'declare -p ${{!_OLD_VIRTUAL_*}} >> "$S/env" 2>/dev/null; declare -f > "$S/functions"; exit $code\' EXIT\n')


def clip(text: str, tail: bool = False) -> str:
    """text up to MAX_OUTPUT characters: its start, or its end (tail, where the errors are)"""
    text = (text or "").strip()
    if len(text) <= MAX_OUTPUT:
        return text
    return f"[... {len(text) - MAX_OUTPUT} characters cut]\n{text[-MAX_OUTPUT:]}" if tail \
        else f"{text[:MAX_OUTPUT]}\n[... {len(text) - MAX_OUTPUT} characters cut]"


class BashTool(Tool):
    """runs one bash command in the contact's sandbox container (SandboxContainer: git, curl, python, C and C++ builds,
    sudo), as SANDBOX_USER, with network, in the contact's persistent files (SandboxVolume, shared by all its
    conversations), each with its own timeout and result, a failing command does not stop the next. the files and
    the container's installs carry over, and like an open terminal per conversation the folder, exported variables and
    functions (RESTORE), running processes do not"""
    description = prompts.BASH_DESCRIPTION
    sequential = True
    thresholds = (0.5, 0.7)
    detection = "llm"    # "laya", "both" or "llm" (Tool.detection), #256: first pass, tuned by hand
    caps = ("generate_image",)
    # #256 tune tries (dataset of 460 rows): 0. baseline, criteria from the laya questions: fp 3+4 weak 4 miss 12 ok 29/45
    # 1. question_llm: run a command or code, act on existing files, no for scripts to write, joining, PDFs: fp 7+0 weak 0 miss 11 ok 34/45 (more forced, replaced by 3)
    # 2. 1 plus own classify_judge "run or do something, even when you could work out the result": fp 8+2 weak 8 miss 4 ok 33/45 (worse, reverted)
    # 3. 1 with the no part naming the other tools (join_files, write_file, make_pdf): fp 1+2 weak 1 miss 10 ok 34/45 (kept)
    # 4. 3 plus "python code to run is always run here, even when you could work out the result": fp 1+3 weak 1 miss 10 ok 34/45 (no gain, reverted)
    # 5. 3 plus the default judge without "a question you can answer yourself": fp 2+4 (+10 overruled) weak 0 miss 9 ok 36/45 (more fp, reverted)
    # the python snippet rows stay missed: the classifier works their output out itself
    question_llm = [     # #256 the classifier missed code to run and counting in a file, offered it for scripts to write and files to join
        "The user asks you to run something in a shell or a sandbox: a command, a snippet of code to execute or to see its output, "
        "git, installing a package, or copying, moving, renaming, deleting, listing, searching or counting lines or words in existing files and folders. "
        "Not this tool: joining or merging several files (text, audio or chapters) into one file is the join_files tool, "
        "writing a script is the write_file tool, a PDF is the make_pdf tool, and explaining how something works needs no tool."
    ]
    question = [
        "Does the message ask to copy, move, rename, delete, list or unzip files or folders that already exist?",
        "Does the message ask to run git, like clone, pull or status?",
        "Does the message ask to install a package with pip, apt or npm?",
        "Does the user ask to see which processes run or how much memory or disk is used?",
        "Does the user ask to find files or to search for a word in files?",
        "Does the message ask to change the permissions of a file?",
        "Does the message ask to search inside files or count the lines of a file?",
        "Does the message ask to make a new directory with mkdir?"
    ]

    @classmethod
    def name(cls) -> str:
        return "bash"

    # write or create a script or program, and also run or execute it (not write alone, not "a script to run later")
    WRITE_SCRIPT = re.compile(r"\b(?:write|create|make)\b.{0,120}\b(?:script|program)s?\b", re.IGNORECASE | re.DOTALL)
    RUN_IT = re.compile(
        r"\b(?:(?:and|then|and then|afterwards|after that)\s+(?:please\s+)?(?:run|execute)(?:\s+it)?|"
        r"(?:please\s+)?(?:run|execute)\s+(?:it|(?:the|this|that)\s+(?:script|program|code|file)))\b",
        re.IGNORECASE,
    )

    # #233 the same in other languages: write / create a script or program (German verbs often stand at the end:
    # "ein Skript schreiben"), and run / execute it. a prefix match takes the verb forms (schreib, écris, напиши)
    WRITE_SCRIPT_OTHER = re.compile(
        r"\b(?:schreib|erstell|erzeug|mach|napisz|stwórz|utwórz|zrób|écris|écrire|crée|créer|fais|faire|"
        r"escribe|escribir|crea|haz|escreva|escrever|crie|faça|viết|tạo)\w*\b.{0,120}\b(?:skript|skrypt|script|programm|programa|"
        r"programme|program|chương trình|kịch bản)\w*\b"
        r"|\b(?:skript|skrypt|script|programm|programa|programme|program)\w*\b.{0,60}\b(?:schreib|erstell|napisz|écris|escribe|escreva)\w*\b"
        r"|(?:写|编写|创建)[^。！？]{0,40}(?:脚本|程序)|(?:脚本|程序)[^。！？]{0,20}(?:写|编写)"
        r"|\b(?:напиши|напишите|написать|создай|создайте|создать)\w*\b.{0,120}\b(?:скрипт|программ)\w*\b",
        re.IGNORECASE | re.DOTALL)
    RUN_IT_OTHER = re.compile(
        r"\b(?:führ\w*\s+(?:es|ihn|das|dieses)\s+aus|ausführ\w*|starte\s+(?:es|ihn)|"
        r"uruchom\w*|wykonaj\w*|exécute\w*|lance\w*|ejecuta\w*|ejecúta\w*|executa\w*|execute-o|"
        r"chạy\s+(?:nó|chương trình|tập lệnh)|запусти\w*|выполни\w*)\b"
        r"|(?:运行|执行)(?:它|一下|这个脚本|该脚本)?",
        re.IGNORECASE)

    @classmethod
    def text_score(cls, prompt: str) -> float:
        """recommended: the message asks to write or create a script or program and also to run it. never mandatory:
        spawn_job may still be the better fit for a larger project"""
        text = prompt or ""
        if cls.WRITE_SCRIPT.search(text) and cls.RUN_IT.search(text):
            return cls.thresholds[0]
        if cls.WRITE_SCRIPT_OTHER.search(text) and cls.RUN_IT_OTHER.search(text):
            return cls.thresholds[0]
        return 0.0

    # a plain listing: "ls -la", "ls .", "ls <workdir>", "cd <workdir> && ls -la", nothing chained, piped or substituted
    LISTING = re.compile(r"(?:cd\s+(?P<folder>[\w./~-]+)\s*&&\s*)?ls(?:\s+-[a-zA-Z]+)*(?:\s+(?P<path>[\w./~-]+))?")

    @classmethod
    def looks_around(cls, call: Dict[str, Any], conversation_id: int) -> bool:
        """a plain ls of the conversation's workdir (LISTING): read only, where a worker looks for the files of the
        steps before"""
        match = cls.LISTING.fullmatch(str(call.get("command") or "").strip())
        if not match:
            return False
        workdir = SandboxVolume.workdir(conversation_id)
        return match["folder"] in (None, workdir, f"{workdir}/") and match["path"] in (None, ".", "./", workdir, f"{workdir}/")

    def run(self, command: str) -> Dict[str, Any]:
        """the tool result {"tool", "text"|"error"} of one command"""
        try:
            restore = RESTORE.format(state=SandboxVolume.shell_state(self.get_conversation_id()),
                                     workdir=SandboxVolume.workdir(self.get_conversation_id()))
            started = time.monotonic()
            code, stdout, stderr = SandboxContainer(SandboxVolume(self.get_user_id(), self.contact_id)).run(
                restore + command, COMMAND_TIMEOUT)
            stopped = time.monotonic() - started >= COMMAND_TIMEOUT - 1
        except Exception as e:
            logger.error(f"bash failed: {repr(e)}")
            return {"tool": self.name(), "error": f"the command could not be run: {type(e).__name__}: {str(e)[:300]}"}
        # the command leads: a later round (attaching the files) and the reply see what each call did
        echo = command if len(command) <= MAX_COMMAND_ECHO else f"{command[:MAX_COMMAND_ECHO]} [...]"
        text = f"$ {echo}\nexit code {code}" + (f" (stopped after {COMMAND_TIMEOUT} seconds)" if code == 124 and stopped else "")
        text += f"\nSTDOUT:\n{clip(stdout) or '(empty)'}"
        if stderr.strip():
            text += f"\nSTDERR:\n{clip(stderr, tail=True)}"
        return {"tool": self.name(), "text": text}

    def execute(self) -> None:
        command = str(self.tool_call.get("command") or "").strip()
        if not command:
            self.add_result({"tool": self.name(), "error": "no command given"})
            return
        logger.debug(f"bash: {command}")
        MessageQueue().send_status_message("running bash")
        self.add_result(self.run(command))

    @classmethod
    def prompt(cls, workdir: str = f"{MOUNT_PATH}/workdir/<conversation>", projects: str = prompts.BASH_PROJECTS_UNKNOWN_PART,
               loop: bool = False) -> str:
        """loop: a worker's loop (Tool.prompt_for), else a setup that writes all its calls at once"""
        return prompts.BASH_PROMPT.format(files=MOUNT_PATH, timeout=COMMAND_TIMEOUT, workdir=workdir, projects=projects,
                                          cpus=CPUS, memory=MEMORY_GB,
                                          project_dir=f"{MOUNT_PATH}/{PROJECTS}", project_file=PROJECT_FILE, documents=f"{MOUNT_PATH}/{DOCUMENTS}",
                                          images=f"{MOUNT_PATH}/{IMAGES}",
                                          turns=prompts.BASH_LOOP_PART if loop else prompts.BASH_ONE_TURN_PART)

    @classmethod
    def prompt_for(cls, user_id: int, contact_id: int, conversation_id: int, loop: bool = False) -> str:
        """the prompt with the conversation's workdir and the contact's projects (SandboxVolume.projects): name and the
        first line of its PROJECT.md each"""
        try:
            projects = SandboxVolume(user_id, contact_id).projects()
        except Exception as e:
            logger.warning(f"projects of contact {contact_id} not listed {repr(e)}")
            projects = None
        return cls.prompt(SandboxVolume.workdir(conversation_id), cls.projects_text(projects), loop)

    @staticmethod
    def projects_text(projects: Optional[List[Tuple[str, str]]]) -> str:
        """the projects (SandboxVolume.projects) one line each: folder and the first line of its PROJECT.md. None: they
        could not be read"""
        if projects is None:
            return prompts.BASH_PROJECTS_UNKNOWN_PART
        return "\n".join(prompts.BASH_PROJECT_LINE.format(name=name, summary=summary or "no PROJECT.md")
                         for name, summary in projects) or prompts.BASH_NO_PROJECTS_PART
