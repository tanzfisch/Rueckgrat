"""#325 the printers of the hub machine, through its CUPS (cups-client: lpstat and lp). the hub container reaches the
host's CUPS over its socket /run/cups/cups.sock, mounted into the container (stack_renderer, the agent's bootstrap stack).
prints to the host's default printer unless a call names another one. nothing here is a shell: lp and lpstat run with an
argument list, the printer name, title and sides are checked before they become arguments"""
import os
import re
import shutil
import subprocess
import tempfile
from typing import Dict, List, Optional, Tuple

from app.common import get_logger
logger = get_logger()

CUPS_SOCKET = "/run/cups/cups.sock"     # where CUPS listens on the host, and in the container when it is mounted
TIMEOUT = 30                # seconds for one lpstat or lp
MAX_COPIES = 20
MAX_PRINT_BYTES = 50 * 1024 * 1024      # one job
SIDES = ("one-sided", "two-sided-long-edge", "two-sided-short-edge")
PRINTER_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,126}")
JOB_ID = re.compile(r"request id is (\S+)")
DEFAULT = re.compile(r"system default destination:\s*(\S+)")


class PrinterError(Exception):
    """printing is not possible or failed, the text says why for the user"""


class HubPrinter:
    """the CUPS of the hub machine. run: (arguments) -> (exit code, stdout, stderr), replaced in tests"""

    def __init__(self, run=None):
        self._run = run or self._subprocess

    # ------------------------------------------------------------ running lp / lpstat

    @staticmethod
    def _environment() -> Dict[str, str]:
        """LC_ALL=C so the messages are the English ones parsed here. CUPS_SERVER is the mounted socket unless it is set"""
        env = dict(os.environ)
        env["LC_ALL"] = "C"
        env["LANG"] = "C"
        if not env.get("CUPS_SERVER") and os.path.exists(CUPS_SOCKET):
            env["CUPS_SERVER"] = CUPS_SOCKET
        return env

    def _subprocess(self, args: List[str]) -> Tuple[int, str, str]:
        if shutil.which(args[0]) is None:
            raise PrinterError("this hub has no printing commands (cups-client is not installed)")
        try:
            done = subprocess.run(args, capture_output=True, text=True, timeout=TIMEOUT, env=self._environment())
        except subprocess.TimeoutExpired:
            raise PrinterError(f"{args[0]} did not answer within {TIMEOUT} seconds")
        except OSError as e:
            raise PrinterError(f"{args[0]} could not be started: {e.strerror or type(e).__name__}")
        return done.returncode, done.stdout or "", done.stderr or ""

    @staticmethod
    def _unreachable(stderr: str) -> str:
        """the reason a failed lpstat or lp gives, as a message for the user"""
        text = " ".join(stderr.split())
        lowered = text.lower()
        if any(part in lowered for part in ("unable to connect", "connection refused", "no such file or directory",
                                            "bad file descriptor")):
            return ("the hub can not reach the printing service (CUPS) of the hub machine. CUPS has to run on the hub "
                    "machine and its socket /run/cups has to be mounted into the hub")
        return text or "the printing service (CUPS) failed without a message"

    # ------------------------------------------------------------ status

    def default_printer(self) -> Optional[str]:
        """the hub machine's default printer, None when it has none. PrinterError when CUPS can not be reached"""
        code, out, err = self._run(["lpstat", "-d"])
        match = DEFAULT.search(out)
        if match:
            return match.group(1)
        if "no system default destination" in out.lower() or code == 0:
            return None
        raise PrinterError(self._unreachable(err or out))

    def printers(self) -> List[str]:
        """the names of the printers the hub machine knows. PrinterError when CUPS can not be reached"""
        code, out, err = self._run(["lpstat", "-e"])
        if code != 0:
            if "no destinations" in (err + out).lower():
                return []
            raise PrinterError(self._unreachable(err or out))
        return [line.split()[0] for line in out.splitlines() if line.strip()]

    def state(self, printer: str) -> str:
        """"idle", "printing", "disabled" ... of one printer, "" when CUPS does not say"""
        code, out, _ = self._run(["lpstat", "-p", printer])
        if code != 0:
            return ""
        match = re.search(rf"^printer {re.escape(printer)} (?:is |now )?(.*?)\.?\s*(?:enabled|disabled)? since", out, re.MULTILINE)
        if not match:
            match = re.search(rf"^printer {re.escape(printer)} (?:is |now )?([^\.\n]+)", out, re.MULTILINE)
        state = match.group(1).strip() if match else ""
        if "disabled" in out and "disabled" not in state:
            state = f"{state}, disabled" if state else "disabled"
        return state

    def status(self) -> Dict[str, object]:
        """{"default": name or None, "printers": [{"name", "state", "default"}], "error": reason or ""}"""
        try:
            default = self.default_printer()
            names = self.printers()
        except PrinterError as e:
            return {"default": None, "printers": [], "error": str(e)}
        if default and default not in names:
            names.append(default)
        return {"default": default, "error": "",
                "printers": [{"name": name, "state": self.state(name), "default": name == default} for name in names]}

    # ------------------------------------------------------------ printing

    @staticmethod
    def copies(value) -> int:
        """the copies of a call, 1 when missing, clamped to 1..MAX_COPIES. PrinterError when it is not a number"""
        if value is None or value == "":
            return 1
        try:
            number = int(str(value).strip())
        except ValueError:
            raise PrinterError(f"copies {value!r} is not a number")
        return max(1, min(MAX_COPIES, number))

    @staticmethod
    def sides(value) -> Optional[str]:
        """one of SIDES, None when missing. also "duplex", "double-sided", "long edge", "short edge". PrinterError"""
        if value is None or str(value).strip() == "":
            return None
        text = str(value).strip().lower().replace("_", "-").replace(" ", "-")
        aliases = {"duplex": "two-sided-long-edge", "double-sided": "two-sided-long-edge", "two-sided": "two-sided-long-edge",
                   "long-edge": "two-sided-long-edge", "short-edge": "two-sided-short-edge", "simplex": "one-sided",
                   "single-sided": "one-sided"}
        text = aliases.get(text, text)
        if text not in SIDES:
            raise PrinterError(f"sides {value!r} is not one of {', '.join(SIDES)}")
        return text

    @staticmethod
    def title(value) -> str:
        """the job title: one line, at most 80 characters, "" when missing"""
        text = " ".join(str(value or "").split())
        return text[:80]

    def printer(self, name) -> str:
        """the printer to use: the named one, else the default. PrinterError when there is none or the name is not valid
        or not known"""
        wanted = str(name or "").strip()
        known = None
        if wanted:
            if not PRINTER_NAME.fullmatch(wanted):
                raise PrinterError(f"{wanted!r} is not a valid printer name")
            known = self.printers()
            if wanted not in known:
                raise PrinterError(f"there is no printer called {wanted}" + (f", the printers are: {', '.join(known)}" if known else ""))
            return wanted
        default = self.default_printer()
        if default:
            return default
        known = self.printers()
        if known:
            raise PrinterError("the hub machine has no default printer. set one as its default, or name one of its "
                               f"printers: {', '.join(known)}")
        raise PrinterError("the hub machine has no printer")

    def print_bytes(self, data: bytes, filename: str, *, copies=None, title=None, sides=None, printer=None) -> Dict[str, object]:
        """sends data to the printer as a job named by filename's type (CUPS reads the type from the content and the name).
        {"printer", "job", "copies"}. PrinterError"""
        if not data:
            raise PrinterError("there is nothing to print")
        if len(data) > MAX_PRINT_BYTES:
            raise PrinterError(f"the file is larger than {MAX_PRINT_BYTES // (1024 * 1024)} MB")
        count = self.copies(copies)
        side = self.sides(sides)
        target = self.printer(printer)
        job_title = self.title(title) or self.title(filename) or "Rueckgrat"
        suffix = os.path.splitext(filename or "")[1].lower()
        suffix = suffix if re.fullmatch(r"\.[a-z0-9]{1,8}", suffix) else ""
        args = ["lp", "-d", target, "-n", str(count), "-t", job_title]
        if side:
            args += ["-o", f"sides={side}"]
        handle, path = tempfile.mkstemp(prefix="rueckgrat-print-", suffix=suffix)
        try:
            with os.fdopen(handle, "wb") as f:
                f.write(data)
            code, out, err = self._run(args + ["--", path])
        finally:
            try:
                os.remove(path)
            except OSError:
                pass
        if code != 0:
            reason = " ".join((err or out).split())
            if "unable to connect" in reason.lower():
                reason = self._unreachable(err or out)
            raise PrinterError(reason or "the printer did not accept the job")
        match = JOB_ID.search(out)
        logger.info(f"print job {match.group(1) if match else '?'} sent to {target}, {count} copies")
        return {"printer": target, "job": match.group(1) if match else "", "copies": count}
