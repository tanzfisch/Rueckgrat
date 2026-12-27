import re
import threading
import time
from typing import Dict, Any, Optional
from uuid import uuid4
from .tool import Tool
from . import prompts
from app.agent_jobs import prompts as job_prompts
from app.agent_jobs.agent_job import AgentJob, DEFAULT_TIME_LIMIT
from app.agent_jobs.controller import Controller, short_name
from app.agent_jobs.protocol import Protocol, ProtocolStore
from app.agent_jobs.job_monitor import JobMonitor, RunningJob

from app.common import get_logger, Utils, MessageQueue
from app.utils.trace import Trace
from app.utils.message_shape import MessageShape
logger = get_logger()

FAIL_REASON_CHARS = 1200    # the failure as the contact gets it, the full one is in the protocol
JOB_COMPLEXITY = 0.35       # a message whose shape (MessageShape.complexity) reaches it recommends spawn_job. t463: jobs of
                            # several steps 0.31-1.0, long but simple messages (a story, an email, a long question) at most 0.31


JOBS_LISTED = 5             # the conversation's newest jobs its prompt names (prompt_for)
# #263 a git repository named in the message: github/gitlab/codeberg owner/repo (https optional, .git and a trailing
# slash optional, not a page under the repo), git@host:path.git, or anything ending in .git. its text_score is then
# mandatory, so spawn_job (a PRIORITY_TOOLS tool) is the only mandatory tool (ToolRegistry.bands) and fetch_url, which
# also scores 1.0 for any link, is not called
REPO_REF = re.compile(
    r"(?:https?://)?(?:www\.)?(?:github\.com|gitlab\.com|codeberg\.org)/[\w.-]+/[\w.-]+?(?:\.git)?/?(?![\w/-])"
    r"|git@[\w.-]+:[\w./-]+\.git"
    r"|\b\S+\.git\b",
    re.IGNORECASE)


class SpawnAgentJobTool(Tool):
    """#152 starts a background job: a Controller agent runs one worker for it in its folder (app.agent_jobs). the folder
    is chosen before the job starts (Controller.choose_folder: by default the conversation's last job's), stored with the
    job (jobs.folder) and named in the tool's result. the contact then tells the user about the result in a new
    message of the same conversation"""
    description = prompts.SPAWN_JOB_DESCRIPTION
    # scored on laya (/tmp/probe_spawn.py): jobs 0.44-0.90, chat messages (a how-to with a code block, explain, a follow-up
    # question, poem, weather) at most 0.38. "commanding you to put a task in the background" took a venv how-to for a job (0.66)
    # #256 tune tries (dataset of 460 rows): 0. baseline, the default judge: fp 0+14 (+2 overruled) weak 2 miss 0 ok 35/37
    # 1. own classify_judge, mandatory "several kinds of work chained", recommended "only when unclear": fp 5+6 weak 0 miss 0 ok 37/37 (forced joins and PDFs, replaced by 2)
    # 2. 1 with mandatory "research first, then write something longer, or a multi-file program", none naming joins and one text spoken or made a PDF: fp 0+7 weak 0 miss 0 ok 37/37 (kept)
    # 3. 2 with none "asking the user questions to help them decide (an interview, a quiz)": fp 0+7 weak 0 miss 0 ok 37/37 (no gain, reverted)
    # 4. 2 with recommended "names research and writing, or a program, but leaves open how big": fp 0+9 weak 2 miss 0 ok 35/37 (reverted)
    thresholds = (0.52, 0.95)    # (recommended, mandatory), #254: from recommended offered, from mandatory called
    detection = "llm"    # "laya", "both" or "llm" (Tool.detection), #256: first pass, tuned by hand
    whole_message = True    # a job of several steps shows as a whole: part by part the polished audiobook request scored 0.42, whole 0.98
    question_llm = [
        "The user asks for a bigger job you do in the background and report on later: "
        "build a program or project with several files, or research a topic and then write a longer piece from it, or several different kinds of work chained together. "
        "Yes: 'look up the best e-bikes, compare them and give me the result as a markdown table'. "
        "No for a question, a lookup, news, reviews or deals you can answer right away, for one step that one tool does on its own "
        "(speaking text, joining files, making one PDF or image, asking the user questions), and for anything at a later time or on a schedule."
    ]
    classify_judge = (     # #256 the default's recommended line offered it for any request of two steps
        "Judge whether the TEXT asks for a bigger job this TOOL runs in the background:\n"
        "- mandatory: it asks to research a topic first and then write something longer from it, or to build a program or project with several files\n"
        "- recommended: research or several kinds of work could be meant, but the TEXT does not say so clearly\n"
        "- none: a question, a lookup, asking the user questions, joining existing files, one text written and then spoken or made into a PDF, "
        "anything at a later time or on a schedule, or small talk\n"
        "A larger multi-file program or project is bigger background work, not a tool that makes, changes or reads a single file.")

    # set at hub start (main.py). the report waits while a reply is being made (AgentJob.get_turns())
    # and is pushed only to a user with an open /ws (AgentJob.connections), it is in the db anyway
    tool_registry = None    # the workers' tools
    running: Dict[str, "SpawnAgentJobTool"] = {}    # job_id -> the tool of a running job: cancel, the user's messages
    running_lock = threading.Lock()

    def __init__(self, db, infrastructure, user_id: int, contact_id: int, conversation_id: int, tool_call: Dict[str, Any]):
        super().__init__(db, infrastructure, user_id, contact_id, conversation_id, tool_call)

    @classmethod
    def name(cls) -> str:
        return "spawn_job"

    @classmethod
    def text_score(cls, prompt: str) -> float:
        """mandatory when the message names a git repository (REPO_REF): spawn_job then outranks a link's fetch_url
        (ToolRegistry.bands). a message of several steps (MessageShape.complexity at least JOB_COMPLEXITY) recommends
        spawn_job, never more than that: the model decides"""
        if REPO_REF.search(prompt or ""):
            return cls.thresholds[1]
        return cls.thresholds[0] if MessageShape(prompt).complexity() >= JOB_COMPLEXITY else 0.0

    def execute(self) -> None:
        prompt = str(self.tool_call.get("prompt") or "").strip()
        continue_job, project = str(self.tool_call.get("continue_job") or "").strip(), str(self.tool_call.get("project") or "").strip()
        repo = str(self.tool_call.get("repo") or "").strip()     # #263 a public git repository the job clones and works on
        job_id = uuid4().hex     # the one id of this job: jobs.id, the tool result and the logs use this same value
        with self.running_lock:     # one job per conversation: the check and the start in one go
            current = self._running_in(self.get_user_id(), self.get_conversation_id())
            if current is None:
                try:
                    saved = self.db.add_job(job_id, prompt, self.get_conversation_id())
                except Exception as e:
                    saved = False
                    logger.error(f"spawn_job: job {job_id} not saved {repr(e)}")
                if saved:
                    self.job_id, self.cancelled = job_id, False
                    self.message_id = self._message_id()    # #174 the user message that started the job, in its protocol
                    tool_context = {"tool_registry": self.tool_registry, "db": self.db, "user_id": self.get_user_id(), "contact_id": self.contact_id,
                                    "conversation_id": self.get_conversation_id(), "user_name": AgentJob.user_name(self.db, self.get_user_id())} if self.tool_registry else None
                    # #215 the protocol is stored as it happens, the Backroom shows the job live (JobMonitor)
                    protocol = Protocol(ProtocolStore.create(self.db, job_id, "job", self.get_user_id(), short_name(prompt), contact_id=self.contact_id,
                                                             conversation_id=self.get_conversation_id(), message_id=self.message_id,
                                                             time_limit=DEFAULT_TIME_LIMIT))
                    self.controller = Controller(prompt, job_id, infrastructure=self.infrastructure, progress=self._progress, tool_context=tool_context,
                                                 protocol=protocol, continue_job=continue_job, project=project, repo=repo,
                                                 on_ask_user=self._on_ask_user, on_user_replied=self._on_user_replied)
                    self.running[job_id] = self
        if current is not None:
            # the user's message is in its inbox already (main.py, add_message), the job's next review reads it
            logger.info(f"spawn_job: job {current.job_id} runs in conversation {self.get_conversation_id()}, no second job")
            self.add_result({"tool": self.name(), "job_id": current.job_id,
                "text": prompts.SPAWN_JOB_RUNNING_PART})
            return
        if not saved:
            self.add_result({"tool": self.name(), "job_id": job_id, "error": "the job could not be started"})
            return
        folder = self._choose_folder()
        JobMonitor().start(RunningJob(job_id, "job", self.controller.name, self.get_user_id(), self.controller.protocol, self.controller.time_limit,
                                      contact_id=self.contact_id, conversation_id=self.get_conversation_id(), cancel=self._cancel))

        threading.Thread(target=self._run, args=(job_id, prompt), daemon=True, name=f"job-{job_id[:8]}").start()
        logger.debug(f"spawn_agent_job id:{job_id} started, prompt:\n{prompt}")
        self.add_result({"tool": self.name(), "job_id": job_id, "folder": folder, "text": prompts.SPAWN_JOB_STARTED_PART.format(
            job_id=job_id, folder=f"~/{folder}" if folder else "the conversation's folder",
            how=prompts.SPAWN_JOB_CONTINUES_PART if self.controller.continues() else prompts.SPAWN_JOB_NEW_PART)})

    def _choose_folder(self) -> str:
        """the job's folder (Controller.choose_folder), stored with it at once (jobs.folder), so a job of the
        conversation started next continues there even before this one finished. "" when it could not be chosen"""
        try:
            folder = self.controller.choose_folder()
        except Exception as e:
            logger.error(f"spawn_job: job {self.job_id} has no folder yet {repr(e)}")
            return ""
        self.db.set_job(self.job_id, "initializing", folder=folder)
        return folder

    def _run(self, job_id: str, prompt: str):
        failure, attachments = None, None
        try:
            self.db.set_job(job_id, "running")
            try:
                result = self.controller.run()
            finally:
                with self.running_lock:
                    self.running.pop(job_id, None)     # no cancel and no messages any more
            if not self.cancelled:
                if not result or "error" in result:
                    raise RuntimeError(f"agent failed: {result}")
                if not self.db.set_job(job_id, "done", result):
                    raise RuntimeError("result not saved")
                logger.info(f"job {job_id} done")
                self._end("done")
        except Exception as e:
            if not self.cancelled:     # a cancel can also end in an error, e.g. of a stopped worker
                logger.error(f"job {job_id} failed {repr(e)}")
                self.db.set_job(job_id, "failed", {"error": " ".join(str(e).split())[:FAIL_REASON_CHARS]})
                self._end("failed", repr(e))
                failure = " ".join(str(e).split())
        if failure is not None:     # the contact tells the user, like a done or cancelled job
            name = self.controller.name
            reason = failure if len(failure) <= FAIL_REASON_CHARS else failure[:FAIL_REASON_CHARS - 1] + "…"
            # the files its workers made so far go with the report, as unfinished and not checked
            attachments = self._partial_attachments()
            names = "\n".join(f"- {held['name']}" for held in attachments)
            task = prompts.SPAWN_JOB_FAILED_PROMPT.format(prompt=prompt, name=name, reason=reason,
                                                          attachments=prompts.SPAWN_JOB_PARTIAL_PART.format(names=names) if attachments else "")
            fallback = f'The background job "{name}" failed: {reason}'
        elif self.cancelled:
            logger.info(f"job {job_id} cancelled by the user")
            self.db.set_job(job_id, "cancelled", {"error": "cancelled", "details": "cancelled by the user"})
            self._end("cancelled")
            name = self.controller.name
            task, fallback = prompts.SPAWN_JOB_CANCELLED_PROMPT.format(prompt=prompt, name=name), f'The background job "{name}" is cancelled.'
        else:
            attachments = result.get("attachments") or []
            names = "\n".join(f"- {held['name']}" for held in attachments)
            folder = self.controller.folder()
            task = prompts.SPAWN_JOB_REPORT_PROMPT.format(prompt=prompt, summary=result["summary"], details=result["details"],
                                        folder=f"~/{folder}" if folder else "none",
                                        attachments=prompts.SPAWN_JOB_ATTACHMENTS_PART.format(names=names) if attachments else "")
            fallback = f"The background job is done: {result['summary']}"
        try:
            self._report(task, fallback, attachments or None)
        except Exception as e:
            logger.error(f"job {job_id}: report failed {repr(e)}")

    def _partial_attachments(self) -> list:
        """the files a failed job made so far (Controller.delivery), [] when they can't be read"""
        try:
            return self.controller.delivery()
        except Exception as e:
            logger.error(f"job {self.job_id}: files of the failed job not found {repr(e)}")
            return []

    def _message_id(self):
        """the conversation's last user message when the job starts (it is stored before the tools run), None if not found"""
        try:
            return self.db.last_user_message_id(self.get_conversation_id())
        except Exception as e:
            logger.error(f"spawn_job: no user message for the protocol {repr(e)}")
            return None

    def _end(self, status: str, error: str = None):
        """#174 #215 the job's last protocol line, its end in the protocol (job_protocols) and in the Backroom (JobMonitor).
        it never fails the job"""
        Trace.write(self.get_conversation_id(), f"job {self.job_id} {status}", error=error, result=getattr(self.controller, "result", None))
        controller = self.controller
        try:
            controller.trace("job_finished", ok=status == "done", status=status, name=controller.name,
                             **controller.protocol.counts(controller.job_id), error=error)
            JobMonitor().finish(self.job_id, status)
        except Exception as e:
            logger.error(f"job {self.job_id}: protocol not finished {repr(e)}")
        # the "done" status stops the spinner of the workers' tool status messages, but not while a reply is being made
        # (it would end the reply's status). only to a user with an open /ws, a closed one would pile up in its queue
        turns = AgentJob.get_turns()
        if AgentJob.user_connected(self.get_user_id()) and not (turns and turns.busy(self.get_conversation_id())):
            MessageQueue().set_status("done", user_id=self.get_user_id(), conversation_id=self.get_conversation_id())   # #244 its own conversation, not whichever is open

    @classmethod
    def _running_in(cls, user_id: int, conversation_id: int):
        """the running job of the conversation or None. with running_lock held"""
        return next((tool for tool in cls.running.values() if tool.get_user_id() == user_id and tool.get_conversation_id() == conversation_id), None)

    def _on_ask_user(self, question: str, poll: Optional[Dict[str, Any]] = None) -> Optional[int]:
        """#264 posts a clarifying question or poll into the conversation and persists the job's waiting state"""
        turns = AgentJob.get_turns()
        while turns and turns.busy(self.get_conversation_id()):
            if self.cancelled or self.controller.stopped():
                return None
            time.sleep(0.1)
        if self.cancelled or self.controller.stopped():
            return None
        contact = self.db.get_contact_by_id(self.contact_id)
        name = Utils.get_nested_value(contact, ["identity", "name"], "")
        text = job_prompts.CLARIFY_POLL_MESSAGE if poll is not None else question
        message_id, pushed = AgentJob.post_message(self.db, self.get_user_id(), self.get_conversation_id(), text, name)
        if poll is not None and self.tool_registry is not None:
            self.tool_registry.show_held(self.db, self.get_user_id(), self.get_conversation_id(), message_id, {"poll": poll}, push=pushed)
        waiting_state = {"waiting_for_user": True, "question": question, "message_id": message_id,
                         **({"poll": poll} if poll is not None else {})}
        self.db.set_job(self.job_id, "running", waiting_state)
        if AgentJob.user_connected(self.get_user_id()) and not (turns and turns.busy(self.get_conversation_id())):
            MessageQueue().set_status("done", user_id=self.get_user_id(), conversation_id=self.get_conversation_id())
        logger.info(f"job {self.job_id}: waiting for user in conversation {self.get_conversation_id()} (message {message_id})")
        return message_id

    def _on_user_replied(self, answer: str) -> None:
        """#264 clears persisted waiting state once the user's answer resumes the job"""
        self.db.set_job(self.job_id, "running")
        logger.info(f"job {self.job_id}: resumed with user answer in conversation {self.get_conversation_id()}")

    @classmethod
    def resume_waiting(cls, user_id: int, conversation_id: int, text: str,
                       poll_answer: Optional[Dict[str, Any]] = None) -> bool:
        """#264 delivers the user's clarifying answer (poll submission or chat reply) to a waiting job in this
        conversation. False if no job is waiting there or poll_answer targets a different poll"""
        poll_message_id = None
        if isinstance(poll_answer, dict) and poll_answer.get("message_id") is not None:
            try:
                poll_message_id = int(poll_answer["message_id"])
            except (TypeError, ValueError):
                poll_message_id = None
        with cls.running_lock:
            tool = cls._running_in(user_id, conversation_id)
            if tool is None:
                return False
            return tool.controller.deliver_user_answer(text, poll_message_id=poll_message_id)

    @classmethod
    def add_message(cls, user_id: int, conversation_id: int, text: str) -> bool:
        """a user message of the conversation goes to its running job too, its next step gets it (Controller.add_message).
        False: no job running there"""
        with cls.running_lock:
            tool = cls._running_in(user_id, conversation_id)
            if tool is not None:
                tool.controller.add_message(text)
        return tool is not None

    def _cancel(self) -> bool:
        """the user's cancel (JobMonitor.cancel, it checked the user): stops the job. its thread saves it as cancelled, ends
        its progress and the contact reacts to it. False: it is finished"""
        with self.running_lock:
            if self.running.get(self.job_id) is not self:
                return False
            self.cancelled = True
            self.controller.trace("cancelled")
            self.controller.stop()
        logger.info(f"job {self.job_id}: cancel by user {self.get_user_id()}")
        return True

    def _progress(self, name: str, step: int, total: int):
        """the Controller's progress: planning (0 of 0) and every step i of n that starts. the planning counts as
        one part of the job, so step i of n is i / (n + 1) done"""
        JobMonitor().progress(self.job_id, name, step, total, round(100 * step / (total + 1)) if total else 0)

    def _report(self, task: str, fallback: str, attachments=None):
        """the contact tells the user what the job found, that it failed or was cancelled (task: prompts.SPAWN_JOB_REPORT_PROMPT / SPAWN_JOB_FAILED_PROMPT / SPAWN_JOB_CANCELLED_PROMPT):
        a new assistant message, stored and pushed like a companion message (AgentJob.post_message). attachments: the files
        the workers' tools held (write_file, generate_image), attached to that message, also a failed job's (unverified)"""
        contact = self.db.get_contact_by_id(self.contact_id)
        name = Utils.get_nested_value(contact, ["identity", "name"], "")
        messages = AgentJob.persona_messages(contact, self.db.get_conversation(self.get_conversation_id()), AgentJob.user_name(self.db, self.get_user_id()), task)
        text = self.controller.chat(messages, 0.7).strip() or fallback

        turns = AgentJob.get_turns()
        while turns and turns.busy(self.get_conversation_id()):
            time.sleep(1)   # a reply is being made, the report comes after it
        message_id, pushed = AgentJob.post_message(self.db, self.get_user_id(), self.get_conversation_id(), text, name)
        logger.info(f"job report sent as message {message_id}, conversation {self.get_conversation_id()}")
        JobMonitor().report(self.get_user_id(), self.job_id, message_id)    # #215 'open protocol' under it
        if attachments:
            self.tool_registry.attach_held(self.db, self.get_user_id(), self.get_conversation_id(), message_id, attachments, push=pushed)

    @classmethod
    def working_line(cls, db, conversation_id: int | None) -> str:
        """SPAWN_JOB_WORKING_PART when the conversation has a job folder, else "". the chat and the tool setup
        show it, also next to this tool's own prompt (which already lists the jobs)"""
        if db is None or conversation_id is None:
            return ""
        try:
            folder = db.conversation_folder(conversation_id)
        except Exception as e:
            logger.warning(f"spawn_job: folder of conversation {conversation_id} not read {repr(e)}")
            return ""
        return prompts.SPAWN_JOB_WORKING_PART.format(folder=folder) if folder else ""

    @classmethod
    def prompt(cls) -> str:
        return prompts.SPAWN_JOB_PROMPT.format(jobs="")

    @classmethod
    def prompt_for(cls, user_id: int, contact_id: int, conversation_id: int, loop: bool = False) -> str:
        """the prompt with the conversation's newest jobs (ChatDB.conversation_jobs): their ids and folders are the chat's
        handle to continue one (continue_job)"""
        try:
            jobs = cls.tool_registry.db.conversation_jobs(conversation_id, JOBS_LISTED) if cls.tool_registry else []
        except Exception as e:
            logger.warning(f"spawn_job: jobs of conversation {conversation_id} not listed {repr(e)}")
            jobs = []
        lines = [prompts.SPAWN_JOB_JOB_LINE.format(id=job["id"], folder=f"~/{job['folder']}", status=job["status"],
                                                   prompt=short_name(job["prompt"])) for job in jobs if job.get("folder")]
        return prompts.SPAWN_JOB_PROMPT.format(jobs=prompts.SPAWN_JOB_JOBS_PART.format(jobs="\n".join(lines)) if lines else "")
