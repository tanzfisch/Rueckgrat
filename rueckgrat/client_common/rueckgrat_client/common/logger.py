import os
import sys
import logging
import threading
import argparse
import re
from pathlib import Path
from contextvars import ContextVar
from contextlib import contextmanager

# ANSI color codes
RESET = "\033[0m"

# Basic colors
BLACK   = "\033[30m"
RED     = "\033[31m"
GREEN   = "\033[32m"
YELLOW  = "\033[33m"
BLUE    = "\033[34m"
MAGENTA = "\033[35m"
CYAN    = "\033[36m"
WHITE   = "\033[37m"

# Bright versions
BRIGHT_BLACK   = "\033[90m"
BRIGHT_RED     = "\033[91m"
BRIGHT_GREEN   = "\033[92m"
BRIGHT_YELLOW  = "\033[93m"
BRIGHT_BLUE    = "\033[94m"
BRIGHT_MAGENTA = "\033[95m"
BRIGHT_CYAN    = "\033[96m"
BRIGHT_WHITE   = "\033[97m"

# Background colors
BG_BLACK   = "\033[40m"
BG_RED     = "\033[41m"
BG_GREEN   = "\033[42m"
BG_YELLOW  = "\033[43m"
BG_BLUE    = "\033[44m"
BG_MAGENTA = "\033[45m"
BG_CYAN    = "\033[46m"
BG_WHITE   = "\033[47m"

# Bright background
BG_BRIGHT_BLACK   = "\033[100m"
BG_BRIGHT_RED     = "\033[101m"
BG_BRIGHT_GREEN   = "\033[102m"
BG_BRIGHT_YELLOW  = "\033[103m"
BG_BRIGHT_BLUE    = "\033[104m"
BG_BRIGHT_MAGENTA = "\033[105m"
BG_BRIGHT_CYAN    = "\033[106m"
BG_BRIGHT_WHITE   = "\033[107m"

# Text styles
BOLD      = "\033[1m"
DIM       = "\033[2m"
ITALIC    = "\033[3m"
UNDERLINE = "\033[4m"
INVERSE   = "\033[7m"

class ColorFormatter(logging.Formatter):
    LEVEL_COLORS = {
        "DEBUG": CYAN,
        "INFO": GREEN,
        "WARNING": YELLOW,
        "ERROR": RED,
        "CRITICAL": MAGENTA
    }

    DEFAULTS = {"user_prefix": ""}

    def __init__(self, use_colors=True, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.use_colors = use_colors

    def format(self, record):
        record = logging.makeLogRecord({**self.DEFAULTS, **record.__dict__})
        msg = record.getMessage()
        
        if self.use_colors:
            color = self.LEVEL_COLORS.get(record.levelname, RESET)
            colored_level = f"{color}{record.levelname}{RESET}:"
            if record.levelname in ["WARNING", "ERROR", "CRITICAL", "FATAL"]:
                colored_msg = f"{color}{msg}{RESET}"
            else:
                colored_msg = f"{BOLD}{msg}{RESET}"
        else:
            colored_level = f"{record.levelname}:"
            colored_msg = msg
        
        record.msg = colored_msg
        record.args = ()
        

        if self.use_colors:
            record.levelname = f"{colored_level:<18}"
            record.pathname = f"{DIM}{record.pathname}:{record.lineno}{RESET}"
        else:
            record.levelname = f"{colored_level:<9}"
            record.pathname = f"{record.pathname}:{record.lineno}"
        
        return super().format(record)

current_user_id: ContextVar[str | None] = ContextVar("current_user_id", default=None)

@contextmanager
def logger_context(user_id: str):
    token = current_user_id.set(user_id)
    try:
        yield
    finally:
        current_user_id.reset(token)

class UserFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        uid = current_user_id.get()
        record.user_prefix = f"[{uid}] " if uid else ""
        return True

class LockedStreamHandler(logging.StreamHandler):
    def __init__(self, lock, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._lock = lock

    def emit(self, record):
        with self._lock:
            super().emit(record)

class QuietPathFilter(logging.Filter):
    QUIET_PATHS = frozenset(("/health", "/capabilities"))

    def filter(self, record: logging.LogRecord) -> bool:
        # uvicorn.access: args = (client, method, path with query, http version, status)
        if not (record.args and isinstance(record.args, tuple) and len(record.args) >= 3):
            return True
        return str(record.args[2]).split("?", 1)[0] not in self.QUIET_PATHS

class RedactSecretsFilter(logging.Filter):
    """#331 the websockets library (uvicorn's websocket server, the hub's websocket clients) logs every handshake
    header at DEBUG, among them "authorization: Bearer <token>". Such header lines and any "Bearer <token>" in a
    log message are logged with the secret replaced by "***"."""
    _HEADER = re.compile(r"^(\s*[<>]\s*)(authorization|proxy-authorization|cookie|set-cookie)(\s*:\s*).+$", re.IGNORECASE)
    _BEARER = re.compile(r"(bearer\s+)[A-Za-z0-9\-._~+/=]+", re.IGNORECASE)
    _QUERY = re.compile(r"([?&](?:access_token|token|refresh_token)=)[^&\s\"']+", re.IGNORECASE)

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
        except Exception:
            return True
        redacted = self._HEADER.sub(lambda m: m.group(1) + m.group(2) + m.group(3) + "***", msg)
        redacted = self._BEARER.sub(lambda m: m.group(1) + "***", redacted)
        redacted = self._QUERY.sub(lambda m: m.group(1) + "***", redacted)
        if redacted != msg:
            record.msg = redacted
            record.args = ()
        return True

    @classmethod
    def install(cls) -> None:
        # a logger's filters only see records logged to that logger itself, so the handlers get it too
        for name in ("uvicorn", "uvicorn.error", "uvicorn.access", "websockets", "websockets.client", "websockets.server"):
            log = logging.getLogger(name)
            for target in [log, *log.handlers]:
                if not any(isinstance(f, cls) for f in target.filters):
                    target.addFilter(cls())


def console_stream():
    """stderr, or the terminal itself when a packaged flet app has replaced stderr.
    dart_bridge._DartBridgeNativeWriter has no fileno; on Linux its fwrite still goes
    to fd 2, but the Flutter runner prints that capture without the newlines, so a
    `rueckgrat-chat` run in a terminal shows every record on one line. /dev/tty is the
    real terminal and is not captured. Android keeps stderr so logcat still gets the lines."""
    if sys.platform == "android":
        return sys.stderr
    try:
        sys.stderr.fileno()
        return sys.stderr
    except Exception:
        pass
    try:
        return open("/dev/tty", "w", encoding="utf-8", errors="replace", buffering=1)
    except OSError:
        return sys.stderr


class Logger:
    def __init__(self, level=logging.DEBUG):
        if sys.platform != "android":
            parser = argparse.ArgumentParser(add_help=False)
            parser.add_argument("--logfile", default=None)
            args, _ = parser.parse_known_args()
            logfile = args.logfile
        else:
            logfile = None

        self._logger = logging.getLogger("Rückgrat")
        self._logger.propagate = False
        self._logger.setLevel(level)
        self._lock = threading.Lock()

        if not self._logger.handlers:
            if logfile:
                logfile_path = Path(os.path.expanduser(logfile))
                os.makedirs(logfile_path.parent, exist_ok=True)
                fh = logging.FileHandler(logfile_path, mode="w")
                os.chmod(logfile_path, 0o666)
                fh.setLevel(level)
                fh.setFormatter(ColorFormatter(
                    use_colors=False,
                    fmt="%(levelname)s %(user_prefix)s%(message)s\n          %(pathname)s"
                ))
                self._logger.addHandler(fh)
                self._logger.debug(f"logging to file {logfile_path}")

            ch = LockedStreamHandler(self._lock, console_stream())
            ch.setLevel(level)
            ch.setFormatter(ColorFormatter(
                use_colors=True,
                fmt="%(levelname)s %(user_prefix)s%(message)s\n          %(pathname)s",
            ))
            self._logger.addHandler(ch)
            self._logger.addFilter(UserFilter())

        access = logging.getLogger("uvicorn.access")
        if not any(isinstance(f, QuietPathFilter) for f in access.filters):
            access.addFilter(QuietPathFilter())

        RedactSecretsFilter.install()

    def get_logger(self):
        return self._logger

def get_logger(level=logging.DEBUG):
    return Logger(level).get_logger()

def set_log_level(level):
    name = str(level).upper()
    logging._checkLevel(name)
    for log_name in ("Rückgrat", "uvicorn", "uvicorn.error", "uvicorn.access"):
        log = logging.getLogger(log_name)
        log.setLevel(name)
        for handler in log.handlers:
            handler.setLevel(name)