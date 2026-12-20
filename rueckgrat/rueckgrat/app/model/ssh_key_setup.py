"""#311 set up the ssh key login of a discovered machine from inside the Rückgrat application."""

import os
import shlex
import shutil
import sys
import tempfile
import subprocess
from pathlib import Path


class SshKeySetup:
    """Installs this user's ssh key on one machine with ssh-copy-id, using a password typed in the app.

    The password is written into a pipe, and ssh gets it through SSH_ASKPASS: the askpass program is this Python
    interpreter running this file, which reads the password from the inherited pipe. It is never on a command line,
    in the environment, in a file or in a log. If there is no local public key yet, ~/.ssh/id_ed25519 is created
    without a passphrase and without prompts.
    """

    PUBLIC_KEYS = ("id_ed25519.pub", "id_ecdsa.pub", "id_rsa.pub")
    ASKPASS_FIFO_ENV = "RUECKGRAT_ASKPASS_FIFO"
    HELPER_FAILED = "rueckgrat-askpass:"
    TIMEOUT = 60

    OK = "ok"
    WRONG_PASSWORD = "wrong_password"
    HOST_KEY_CHANGED = "host_key_changed"
    FAILED = "failed"

    def has_local_key(self) -> bool:
        ssh_dir = Path.home() / ".ssh"
        return any((ssh_dir / name).is_file() for name in self.PUBLIC_KEYS)

    @staticmethod
    def is_safe_argument(value: str) -> bool:
        """A user name or address that ssh can't mistake for an option and that has no spaces."""
        return bool(value) and not value.startswith("-") and not any(c.isspace() for c in value)

    def ensure_local_key(self) -> str:
        """Creates ~/.ssh/id_ed25519 if there is no public key. Returns an error message, empty on success."""
        if self.has_local_key():
            return ""
        ssh_dir = Path.home() / ".ssh"
        key = ssh_dir / "id_ed25519"
        if key.exists():
            return f"{key} exists without its public key. Not overwritten."
        try:
            ssh_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            result = subprocess.run(
                ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key), "-C", f"{os.environ.get('USER', '')}"],
                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=self.TIMEOUT,
            )
        except (OSError, subprocess.TimeoutExpired) as ex:
            return f"Could not create an ssh key: {ex}"
        if result.returncode != 0 or not self.has_local_key():
            return "Could not create an ssh key."
        return ""

    @staticmethod
    def write_askpass_wrapper(directory: Path) -> Path:
        """An executable askpass program for ssh: runs this file with the current Python. Contains no password."""
        wrapper = directory / "askpass"
        helper = Path(__file__).resolve()
        wrapper.write_text(
            "#!/bin/sh\n"
            f"exec {shlex.quote(sys.executable)} {shlex.quote(str(helper))} \"$@\"\n",
            encoding="utf-8",
        )
        wrapper.chmod(0o700)
        return wrapper

    def install_key(self, user: str, addr: str, password: str) -> tuple[str, str]:
        """Runs ssh-copy-id for user@addr with the password. Blocking, run it in a worker thread.

        Returns (result, message): result is OK, WRONG_PASSWORD, HOST_KEY_CHANGED or FAILED.
        """
        if not (self.is_safe_argument(user) and self.is_safe_argument(addr)):
            return self.FAILED, "Invalid user name or address."
        if shutil.which("ssh-copy-id") is None:
            return self.FAILED, "ssh-copy-id is not installed."
        error = self.ensure_local_key()
        if error:
            return self.FAILED, error

        # The password goes through a FIFO in the private temporary directory. ssh closes inherited file
        # descriptors when it starts the askpass program, so the helper opens the FIFO by its path instead.
        wrapper_dir = Path(tempfile.mkdtemp(prefix="rueckgrat-askpass-"))
        fifo = wrapper_dir / "password"
        fifo_fd = -1
        try:
            os.mkfifo(fifo, 0o600)
            env = dict(os.environ)
            env["SSH_ASKPASS"] = str(self.write_askpass_wrapper(wrapper_dir))
            env["SSH_ASKPASS_REQUIRE"] = "force"
            env[self.ASKPASS_FIFO_ENV] = str(fifo)
            env.setdefault("DISPLAY", ":0")
            # O_RDWR: the FIFO has a writer from the start, so writing doesn't wait for the helper and the helper
            # doesn't wait for a writer. the password stays in the FIFO's memory buffer until the helper reads it
            fifo_fd = os.open(fifo, os.O_RDWR | os.O_NONBLOCK)
            os.write(fifo_fd, password.encode("utf-8") + b"\n")
            cmd = [
                "ssh-copy-id", "-o", f"User={user}", "-o", "StrictHostKeyChecking=accept-new",
                "-o", "NumberOfPasswordPrompts=1", "-o", "ConnectTimeout=10", addr,
            ]
            try:
                result = subprocess.run(
                    cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, env=env,
                    start_new_session=True, timeout=self.TIMEOUT,
                )
            except subprocess.TimeoutExpired:
                return self.FAILED, "Timed out while installing the ssh key."
            except OSError as ex:
                return self.FAILED, f"Could not run ssh-copy-id: {ex}"
        except OSError as ex:
            return self.FAILED, f"Could not prepare the password for ssh: {ex.strerror or ex}"
        finally:
            if fifo_fd >= 0:
                os.close(fifo_fd)
            shutil.rmtree(wrapper_dir, ignore_errors=True)

        stderr = result.stderr or ""
        if "HOST IDENTIFICATION HAS CHANGED" in stderr or "Host key verification failed" in stderr:
            return self.HOST_KEY_CHANGED, (
                f"The ssh host key of {addr} changed. If that is expected (reinstalled machine): ssh-keygen -R {addr}"
            )
        if self.HELPER_FAILED in stderr:
            detail = stderr[stderr.index(self.HELPER_FAILED) + len(self.HELPER_FAILED):].splitlines()[0].strip()
            return self.FAILED, f"The password could not be passed to ssh: {detail}"
        if result.returncode == 0:
            return self.OK, f"The ssh key is installed on {addr}."
        if "Permission denied" in stderr or "password" in stderr.lower():
            return self.WRONG_PASSWORD, "The login failed. Check the password and try again."
        lines = [line.strip() for line in stderr.splitlines() if line.strip()]
        return self.FAILED, lines[-1] if lines else f"ssh-copy-id failed (exit code {result.returncode})."


def _askpass_main() -> int:
    """Called by ssh as SSH_ASKPASS: writes the password from the FIFO to stdout. Never prints the password elsewhere."""
    try:
        fd = os.open(os.environ[SshKeySetup.ASKPASS_FIFO_ENV], os.O_RDONLY | os.O_NONBLOCK)
        try:
            data = b""
            while not data.endswith(b"\n"):
                try:
                    chunk = os.read(fd, 1024)
                except BlockingIOError:
                    chunk = None
                if chunk == b"":
                    break
                if chunk is None:
                    if data:
                        break
                    import time
                    time.sleep(0.05)
                    continue
                data += chunk
        finally:
            os.close(fd)
    except (KeyError, OSError) as ex:
        os.write(2, f"{SshKeySetup.HELPER_FAILED} {ex}\n".encode("utf-8", "replace"))
        return 1
    if not data:
        os.write(2, f"{SshKeySetup.HELPER_FAILED} no password available\n".encode())
        return 1
    os.write(1, data if data.endswith(b"\n") else data + b"\n")
    return 0


if __name__ == "__main__":
    sys.exit(_askpass_main())
