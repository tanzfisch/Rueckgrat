import posixpath
import re
import threading
from typing import Optional, Dict, Any, List, Type, Callable, Tuple
from uuid import uuid4

from .agent_job import AgentJob, DEFAULT_TIME_LIMIT
from .worker import Worker, TIME_LIMIT as WORKER_TIME_LIMIT
from .check import Check, NAMED_FILE
from . import prompts
from .protocol import Protocol
from app.utils.sandbox_volume import SandboxVolume, MOUNT_PATH, PROJECTS, AGENT_FOLDER

from app.common import get_logger
logger = get_logger()

MAX_DELIVERED = 20          # folder files one job gives the user (delivery)
# build output and the agent's own notes (AGENT_FOLDER), a job never delivers them (delivery)
BUILT = re.compile(rf"(?:^|/)(?:build|cmake-build-[^/]*|CMakeFiles|dist|target|{re.escape(AGENT_FOLDER)})/|\.(?:o|obj|a|so|pyc|class|exe)$")

MAX_NAME_CHARS = 40         # the job's name in the StatusWidget
MAX_TASK_RETRIES = 1        # a job whose check failed runs again this often, told what failed, before it fails
EARLIER_JOBS = 3            # the earlier jobs in its folder a continuing job is told about (CONTINUE_PART)
EARLIER_CHARS = 600         # of one earlier job's prompt and of its summary there
NEW_NAME_WORDS = 3          # words of the job a new project's folder is named after, without a name from the chat
NAMED_PROJECT = re.compile(rf"(?:~|{re.escape(MOUNT_PATH)})/{re.escape(PROJECTS)}/([\w.-]+)")    # a project folder a text names


def short_name(text: str) -> str:
    """the first words of text, at most MAX_NAME_CHARS"""
    name = " ".join(str(text).split()[:5])
    return name if len(name) <= MAX_NAME_CHARS else name[:MAX_NAME_CHARS - 1].rstrip() + "…"

class Controller(AgentJob):
    """#152 the first agent: the spawn_job tool makes it. a job is one worker loop in one folder: the folder is decided
    first, in code (choose_folder: the job it continues, else the conversation's last one, never a guess of the llm), then
    one Worker works there until it calls finish or its calls or time run out, with its plan and notes in the folder's
    AGENT_FOLDER (todo.md, PROJECT.md). then the check is the final gate (Check: the files the job names and the command
    the worker gave in finish): passed -> the result with the folder and the files (delivery); failed -> one retry told
    what failed, in the same folder with the same notes, then the job fails. the user's messages while it runs go to the
    running worker. only the Controller spawns, and spawn() refuses another Controller, so the tree is one level deep"""

    def __init__(self, prompt: str, job_id: Optional[str] = None, time_limit: float = DEFAULT_TIME_LIMIT,
                 infrastructure=None, progress: Optional[Callable[[str, int, int], None]] = None, tool_context: Optional[Dict[str, Any]] = None,
                 protocol: Optional[Protocol] = None, continue_job: str = "", project: str = ""):
        super().__init__("controller", prompt, job_id, time_limit, infrastructure, tool_context)
        self.progress = progress        # callback(name, step, total): 0, 0 before the worker, then 1, 1
        self.name = short_name(prompt)
        self.workers: List[Worker] = []     # every worker it started, the retried one too
        self.current: Optional[Worker] = None   # the running worker
        self.done: Optional[Worker] = None      # the worker whose check passed
        self._lock = threading.Lock()           # the user's messages and the running worker (add_message)
        self._messages: List[str] = []          # the user's messages while the job runs, a retry's goal gets them all
        self._continue_job = str(continue_job or "").strip()    # an earlier job of the conversation it continues (spawn_job)
        self._project = str(project or "").strip()      # the project the chat named for it (spawn_job), "" for none
        self._folder: Optional[str] = None  # the job's folder below MOUNT_PATH (projects/<name>), None before choose_folder
        self._continues = False             # its folder holds an earlier job's work (choose_folder)
        self._earlier: List[Dict[str, Any]] = []    # the conversation's earlier jobs in its folder, newest first (choose_folder)
        self.protocol = protocol or Protocol()  # #174 the job's decision trace, its workers write into it too. #215 the spawn tool's is stored as it happens
        self.trace("job_started", prompt=prompt, **({"continue_job": self._continue_job} if self._continue_job else {}),
                   **({"project": self._project} if self._project else {}))

    def spawn(self, role: str, prompt: str, check: str = "", agent_class: Type[Worker] = Worker, time_limit: Optional[float] = None,
              step: Optional[int] = None, task: Optional[str] = None, attempt: int = 1) -> Worker:
        """makes a worker with a fixed role, its goal (prompt) and the check it is told about (Check: the command, else
        the files its goal names) and starts it on its own thread. without a time limit it gets a worker's
        (WORKER_TIME_LIMIT), at most the controller's"""
        if issubclass(agent_class, Controller):
            raise ValueError("a worker can not be a Controller, only the first agent spawns")
        worker = agent_class(role, prompt, f"{self.job_id[:8]}-{uuid4().hex[:8]}",
                             min(self.time_limit, WORKER_TIME_LIMIT) if time_limit is None else time_limit,
                             infrastructure=self.infrastructure, tool_context=self.tool_context)
        self.workers.append(worker)
        worker.protocol, worker.plan_step, worker.plan_task, worker.attempt = self.protocol, step, task, attempt
        worker.set_folder(self.folder())
        worker.check = Check(check, self.prompt, worker.folder()).command()
        self.trace("spawned", step=step, task=task, worker_id=worker.job_id, role=role, attempt=attempt if attempt > 1 else None,
                   prompt=prompt, check=worker.check or None)
        worker.start()
        return worker

    def stop(self):
        """also stops the workers, so a timed out controller ends its workers too"""
        for worker in self.workers:
            worker.stop()
        super().stop()

    def step(self) -> bool:
        """the folder (choose_folder), then the one worker: start it, wait for it (briefly per pass, so the loop keeps
        checking the time limit), then the final check (_check): passed -> the result; failed -> one retry told what
        failed (MAX_TASK_RETRIES), then the job fails"""
        if self.current is None and not self.workers:
            self._report_progress(0, 0)
            self.choose_folder()
            self.protocol.set_plan(self.name, [[{"role": "worker", "prompt": self.prompt}]])
            self.current = self._start()
            return False
        if self.current is None or not self.current.join(0.05):
            return False
        worker, self.current = self.current, None
        if self._stop.is_set():
            return True
        passed, output = self._check(worker)
        if not passed:
            failed = prompts.CHECK_FAILED_PART.format(check=worker.check, output=output) if worker.check else \
                prompts.WORKER_ERROR_PART.format(error=output or "no result")
            if worker.attempt > MAX_TASK_RETRIES:
                raise RuntimeError(prompts.JOB_FAILED_PART.format(attempts=worker.attempt, failed=failed))
            self.trace("retry", step=1, task=worker.plan_task, role=worker.role, attempt=worker.attempt + 1, reason=failed)
            self.current = self._start(failed, worker.attempt + 1)
            return False
        self.done = worker
        attachments = self.delivery()
        checked = prompts.CHECKED_PART.format(check=worker.check) if worker.check else prompts.NOT_CHECKED_PART
        self.result = {"summary": str(worker.result.get("summary") or ""), "details": f"{Worker.result_text(worker.result)}\n{checked}".strip(),
                       "folder": self.folder(), **({"attachments": attachments} if attachments else {})}
        self.trace("result", summary=self.result["summary"], folder=self.folder(), files=len(attachments))
        return True

    def _start(self, failed: str = "", attempt: int = 1) -> Worker:
        """the job's worker: the job with what it continues (CONTINUE_PART), the user's messages so far and what failed
        in the attempt before (RETRY_PART)"""
        with self._lock:
            goal = self.prompt + self._continue_text()
            goal += prompts.USER_MESSAGES_PART.format(messages="\n".join(f"- {message}" for message in self._messages)) if self._messages else ""
            goal += prompts.RETRY_PART.format(failed=failed) if failed else ""
            logger.info(f"controller {self.job_id}: worker in {self.folder() or 'no folder'}, attempt {attempt}")
            self._report_progress(1, 1)
            if attempt == 1:
                self.trace("step_started", step=1, total=1, roles=["worker"])
            self.current = self.spawn("worker", goal, step=1, task=self.protocol.task_id(1, 0), attempt=attempt)
            return self.current

    def _continue_text(self) -> str:
        """CONTINUE_PART for a job whose folder holds earlier work, with the conversation's earlier jobs there, else "" """
        if not self._continues:
            return ""
        lines = [prompts.EARLIER_JOB_LINE.format(prompt=" ".join(str(job.get("prompt") or "").split())[:EARLIER_CHARS],
                                                 summary=" ".join(str(job["result"].get("summary") or job["result"].get("error") or job["status"]).split())[:EARLIER_CHARS])
                 for job in self._earlier[:EARLIER_JOBS]]
        return prompts.CONTINUE_PART.format(jobs="\n".join(lines) or prompts.NO_EARLIER_JOBS_PART)

    def _check(self, worker: Worker) -> Tuple[bool, str]:
        """(passed, output) of the final check in the folder (Check): the files the job names and the command the worker
        gave in finish (worker.check becomes it), the only judge of its work. without a command: passed unless the
        worker crashed (its error is the output)"""
        result = worker.result or {"error": "no result"}
        given = str(result.get("check") or "").strip()
        if given and "error" not in result:
            planned = Check(" && ".join(part for part in (worker.check, f"( {given} )") if part), "", worker.folder())
            worker.check = planned.command() or worker.check
            if planned.replaced():
                self.trace("check_replaced", check=given)
        if worker.check:
            passed, output = Check(worker.check, "", worker.folder()).run(self.tool_context)
        else:
            passed, output = "error" not in result, str(result.get("error") or "")
        self.trace("check", ok=passed, step=worker.plan_step, task=worker.plan_task, command=worker.check or None, output=output or None)
        return passed, output

    def add_message(self, text: str):
        """a user message for the running job (thread-safe): the running worker's next turn gets it, a retry too"""
        with self._lock:
            self._messages.append(str(text))
            if self.current is not None:
                self.current.add_message(str(text))
        self.trace("user_message", step=1, text=str(text))

    def _report_progress(self, step: int, total: int):
        if self.progress:
            try:
                self.progress(self.name, step, total)
            except Exception as e:
                logger.warning(f"controller {self.job_id}: progress failed {repr(e)}")

    def folder(self) -> str:
        """the job's folder below MOUNT_PATH (projects/<name>), "" before choose_folder or without tools"""
        return self._folder or ""

    def continues(self) -> bool:
        """its folder holds earlier work (choose_folder): it continues a project, it does not start one"""
        return self._continues

    def choose_folder(self) -> str:
        """the job's one folder below MOUNT_PATH, decided once before its worker starts, in code. the first that fits:
        the earlier job of the conversation it continues (continue_job); the project the chat named (a listed one
        continues, another name gets a new folder); the project the job names by its path (~/projects/<folder>, likewise); the
        conversation's last job's folder; the project the conversation's bash is in (_current_project); the only listed
        project the job names as words ("colour app" for colour_app, _named); else a new folder named after the job. a
        new folder is reserved (SandboxVolume.reserve_project, never one that is there), a continued one is used as it
        is, made again when it is gone (Worker._enter). "" without tools"""
        if self._folder is not None:
            return self._folder
        if not self.tool_context:
            self._folder = ""
            return ""
        volume = SandboxVolume(self.tool_context["user_id"], self.tool_context["contact_id"])
        folders = [folder for folder, _ in self._projects(volume) or []]
        jobs = self._jobs()
        folder_of = lambda job: str(job.get("folder") or "")
        continued = next((job for job in jobs if job["id"] == self._continue_job and folder_of(job)), None) if self._continue_job else None
        project = volume.project_name(self._project) if self._project else ""
        named = NAMED_PROJECT.findall(self.prompt)
        last = next((folder_of(job) for job in jobs if folder_of(job).startswith(f"{PROJECTS}/")), "")
        current = self._current_project(volume)
        if continued is not None:
            how, name = "continue_job", folder_of(continued).removeprefix(f"{PROJECTS}/")
        elif project:
            how, name = ("project", project) if project in folders else ("new", project)
        elif named:
            how, name = ("named", named[0]) if named[0] in folders else ("new", volume.project_name(named[0]))
        elif last:
            how, name = "last_job", last.removeprefix(f"{PROJECTS}/")
        elif current in folders:
            how, name = "current", current
        else:
            words = self._named(folders)
            how, name = ("words", words[0]) if len(words) == 1 else ("new", self._new_name())
        if self._continue_job and continued is None:
            self.trace("continue_job", ok=False, job=self._continue_job, error="not a job of this conversation with a folder")
        if how == "new":
            try:
                name = volume.reserve_project(name)
            except Exception as e:
                logger.error(f"controller {self.job_id}: no project folder for {name} {repr(e)}")
                self.trace("project", ok=False, how=how, wanted=name, error=repr(e))
                name = ""
        self._folder = f"{PROJECTS}/{name}" if name else volume.workdir(self.tool_context["conversation_id"]).removeprefix(MOUNT_PATH + "/")
        self._continues = how != "new" and bool(name)
        self._earlier = [job for job in jobs if folder_of(job) == self._folder]
        logger.info(f"controller {self.job_id}: folder {self._folder} ({how})")
        self.trace("project", how=how, folder=self._folder, new=not self._continues, earlier=len(self._earlier))
        return self._folder

    def _jobs(self) -> List[Dict[str, Any]]:
        """the conversation's other jobs, newest first (ChatDB.conversation_jobs), [] when they can't be read"""
        try:
            jobs = self.tool_context["db"].conversation_jobs(self.tool_context["conversation_id"])
        except Exception as e:
            logger.warning(f"controller {self.job_id}: earlier jobs not read {repr(e)}")
            return []
        return [job for job in jobs if job["id"] != self.job_id]

    def _projects(self, volume: SandboxVolume) -> Optional[List[tuple]]:
        """the contact's projects [(folder, first line of its PROJECT.md)] (SandboxVolume.projects), None when they can't
        be read"""
        try:
            return volume.projects()
        except Exception as e:
            logger.warning(f"controller {self.job_id}: projects not listed {repr(e)}")
            return None

    def _named(self, folders: List[str]) -> List[str]:
        """the folders the job names as words, case and separators aside: colour_app in "the colour app" or "Colour-App" """
        named = []
        for folder in folders:
            parts = [part for part in re.split(r"[_.-]+", folder) if part]
            if parts and re.search(r"(?<![\w])" + r"[\s_.-]*".join(map(re.escape, parts)) + r"(?![\w])", self.prompt, re.IGNORECASE):
                named.append(folder)
        return named

    def _new_name(self) -> str:
        """a new project's name without one from the chat: the job's first NEW_NAME_WORDS words of more than three letters"""
        words = [word for word in re.findall(r"[^\W\d_]+", self.prompt) if len(word) > 3]
        return "_".join(words[:NEW_NAME_WORDS]) or "project"

    def _current_project(self, volume: SandboxVolume) -> str:
        """the project folder the conversation's bash is in (SandboxVolume.current_dir below PROJECTS), "" outside one
        or when it can't be read"""
        try:
            path = volume.current_dir(self.tool_context["conversation_id"]).split("/")
        except Exception as e:
            logger.warning(f"controller {self.job_id}: current folder not read {repr(e)}")
            return ""
        return path[1] if len(path) > 1 and path[0] == PROJECTS else ""

    def delivery(self) -> List[Dict[str, Any]]:
        """the files the job gives the user, also a failed job (its partial files): what its workers' tools held (an
        image, a written text, audio; a later one of the same name replaces the earlier) and the files of its folder:
        those the job names that are there (_named_files), else the ones its workers changed, no build output and no
        notes (BUILT), at most MAX_DELIVERED. more than one sandbox file is one zip of them, named like the folder"""
        held = {}
        for worker in self.workers:
            for item in worker.attachments:
                key = (item.get("tool"), item.get("name"))
                held.pop(key, None)
                held[key] = item
        changed = [path.removeprefix(MOUNT_PATH + "/") for worker in self.workers for path in (worker.result or {}).get("changed") or []]
        changed = list(dict.fromkeys(path for path in changed if not BUILT.search(path)))
        folder = self.folder()
        files = [{"tool": "share_file", "name": posixpath.relpath(path, folder) if folder else posixpath.basename(path), "path": path,
                  "sandbox": True} for path in (self._named_files() or changed)[:MAX_DELIVERED]]
        delivered = list(held.values()) + [item for item in files if ("share_file", item["name"]) not in held]
        delivered = self._zipped(delivered)
        self.trace("delivery", files=[item.get("name") for item in delivered])
        return delivered

    def _zipped(self, delivered: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """more than one sandbox file becomes one zip of those files, named like the job's folder; a single file stays
        a file; held items of other tools stay as they are"""
        files, other = [], []
        for item in delivered:
            (files if item.get("tool") == "share_file" and item.get("sandbox") else other).append(item)
        if len(files) <= 1:
            return delivered
        name = f"{posixpath.basename(self.folder()) or 'files'}.zip"
        return other + [{"tool": "share_file", "name": name, "files": files, "zip": True, "sandbox": True}]

    def _named_files(self) -> List[str]:
        """the files of the job's folder (below MOUNT_PATH) the job names (NAMED_FILE), in the order it names them, []
        without a folder or when it can't be read"""
        names = list(dict.fromkeys(NAMED_FILE.findall(self.prompt)))
        if not names or not self.folder() or not self.tool_context:
            return []
        try:
            paths = SandboxVolume(self.tool_context["user_id"], self.tool_context["contact_id"]).stats(self.folder())
        except Exception as e:
            logger.warning(f"controller {self.job_id}: folder files not read {repr(e)}")
            return []
        return [path for name in names for path in paths if path == f"{self.folder()}/{name}" or path.endswith(f"/{name}")]
