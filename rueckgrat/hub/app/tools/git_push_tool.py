"""#335 Hub-controlled git push tool: keeps the user's agent GitHub token server-side, enforces Hub-side branch
restrictions (rejecting master and develop), validates that the remote is an HTTPS GitHub URL, and runs git push
inside a short-lived container mounting the contact's SandboxVolume."""
import base64
import posixpath
import re
from urllib.parse import quote, urlparse

from .tool import Tool
from . import prompts
from app.utils.sandbox_volume import (
    SandboxVolume,
    MOUNT_PATH,
    PROJECTS,
    SANDBOX_IMAGE,
    SANDBOX_USER,
    LABEL,
    docker_client,
)

from app.common import get_logger, MessageQueue
logger = get_logger()


class GitPushTool(Tool):
    """pushes a repository in the contact's sandbox to GitHub through a short-lived Hub-controlled container, using
    the owning user's server-side GitHub token without ever exposing the token to the sandbox container"""
    description = prompts.GIT_PUSH_DESCRIPTION
    sequential = True
    offered_with = ("bash",)
    requires = ("internet",)

    PROTECTED_BRANCHES = frozenset({"master", "develop"})
    SAFE_REMOTE = re.compile(r"^[A-Za-z0-9._][A-Za-z0-9._-]{0,99}$")
    SAFE_REF_PART = re.compile(r"^[A-Za-z0-9._/#-]+$")
    GITHUB_PATH = re.compile(r"^/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:\.git)?/?$")
    INSPECT_TIMEOUT = 30
    PUSH_TIMEOUT = 120
    OUTPUT_LIMIT = 4000

    @classmethod
    def name(cls) -> str:
        return "git_push"

    @classmethod
    def prompt(cls) -> str:
        return prompts.GIT_PUSH_PROMPT.format(files=MOUNT_PATH, projects=f"{MOUNT_PATH}/{PROJECTS}")

    @classmethod
    def validate_remote(cls, remote: str | None) -> str:
        """validates a git remote name (defaults to 'origin'), rejecting URLs, flags, slashes and whitespace"""
        name = (remote or "origin").strip()
        if not name or not cls.SAFE_REMOTE.fullmatch(name):
            raise ValueError(f"invalid git remote name: {remote!r}")
        return name

    @classmethod
    def validate_github_remote_url(cls, url: str) -> str:
        """only plain https://github.com/<owner>/<repo>[.git] remotes may receive the user's GitHub token"""
        cleaned = (url or "").strip()
        parsed = urlparse(cleaned)
        if (
            parsed.scheme.lower() != "https"
            or (parsed.hostname or "").lower() != "github.com"
            or parsed.port is not None
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
            or not cls.GITHUB_PATH.fullmatch(parsed.path or "")
        ):
            raise ValueError(
                "git_push only supports HTTPS GitHub remotes (https://github.com/<owner>/<repo>.git) without embedded credentials"
            )
        return cleaned

    @classmethod
    def _normalize_branch_name(cls, ref: str) -> str:
        """normalizes a single branch name (stripping optional refs/heads/ prefix) and rejects unsafe git ref syntax"""
        value = (ref or "").strip()
        if not value or any(ch.isspace() or ord(ch) < 32 for ch in value):
            raise ValueError(f"invalid branch name: {ref!r}")
        if value.startswith("-") or "+" in value or "*" in value or ":" in value:
            raise ValueError(f"invalid or force branch ref: {ref!r}")
        if value.lower().startswith("refs/heads/"):
            value = value[len("refs/heads/"):]
        elif value.lower().startswith("refs/"):
            raise ValueError(f"only branch refs under refs/heads/ are allowed: {ref!r}")
        if (
            not value
            or value.startswith("/")
            or value.endswith("/")
            or "//" in value
            or ".." in value
            or "@{" in value
            or value.endswith(".lock")
            or not cls.SAFE_REF_PART.fullmatch(value)
        ):
            raise ValueError(f"invalid branch name: {ref!r}")
        return value

    @classmethod
    def parse_and_validate_refspec(cls, branch: str) -> tuple[str, str]:
        """validates a branch or src:dst refspec, rejecting force pushes, deletions, globs, and protected branches
        (master, develop). returns (src_ref, dst_ref) ready for git push"""
        raw = (branch or "").strip()
        if not raw or any(ch.isspace() or ord(ch) < 32 for ch in raw):
            raise ValueError("branch is required")
        if raw.startswith("-") or "+" in raw or "*" in raw:
            raise ValueError(f"force pushes, flags, and wildcard refspecs are not allowed: {branch!r}")

        if ":" in raw:
            parts = raw.split(":")
            if len(parts) != 2:
                raise ValueError(f"invalid refspec: {branch!r}")
            src_raw, dst_raw = parts[0].strip(), parts[1].strip()
            if not src_raw or not dst_raw:
                raise ValueError(f"branch deletion or incomplete refspec is not allowed: {branch!r}")
            src_ref = "HEAD" if src_raw == "HEAD" else f"refs/heads/{cls._normalize_branch_name(src_raw)}"
            dst_name = cls._normalize_branch_name(dst_raw)
        else:
            if raw.upper() == "HEAD":
                raise ValueError("detached HEAD cannot be pushed directly; check out a feature branch first")
            name = cls._normalize_branch_name(raw)
            src_ref = f"refs/heads/{name}"
            dst_name = name

        if dst_name.upper() == "HEAD":
            raise ValueError("cannot push to HEAD directly; specify a feature branch")
        if dst_name.lower() in cls.PROTECTED_BRANCHES:
            raise ValueError(
                f"pushing to protected branch '{dst_name}' is blocked by the Hub; push to a feature branch instead "
                "(configure GitHub branch protection rules on master and develop as the real boundary)"
            )
        return src_ref, f"refs/heads/{dst_name}"

    @classmethod
    def scrub_secret(cls, text: str, token: str) -> str:
        """removes any raw, URL-encoded, or Basic-auth base64 occurrence of token from command output"""
        if not text or not token:
            return text
        cleaned = text
        b64_basic = base64.b64encode(f"x-access-token:{token}".encode("utf-8")).decode("ascii")
        b64_raw = base64.b64encode(token.encode("utf-8")).decode("ascii")
        url_quoted = quote(token, safe="")
        for needle in (token, url_quoted, b64_basic, b64_raw):
            if needle:
                cleaned = cleaned.replace(needle, "[REDACTED]")
        return cleaned

    def _resolve_repo_path(self, volume: SandboxVolume, project: str) -> str:
        """resolves project (name, projects/<name>, or /home/...) to a normalized path under MOUNT_PATH"""
        raw = str(project or "").strip()
        if not raw:
            raise ValueError("project is required (e.g. a project folder name or /home/projects/<name>)")
        full = volume.full_path(raw)
        if full is not None:
            if not full:
                raise ValueError("project must point to a repository folder inside your files")
            return posixpath.join(MOUNT_PATH, full)
        rel = volume.clean_path(raw)
        if not rel:
            raise ValueError("project must point to a repository folder inside your files")
        if "/" not in rel and rel != PROJECTS:
            rel = f"{PROJECTS}/{rel}"
        return posixpath.join(MOUNT_PATH, rel)

    def _inspect_repo(self, volume: SandboxVolume, repo_abs: str, remote: str) -> tuple[str, str]:
        """inspects the repository in a read-only, network-disabled short-lived container with no credentials.
        returns (remote_url, current_branch)"""
        if not volume.exists():
            raise FileNotFoundError("no sandbox files exist for this contact yet")
        script = (
            'repo="$1"; remote="$2"; '
            '[ -d "$repo/.git" ] || { echo "not a git repository" >&2; exit 2; }; '
            'url=$(git -C "$repo" remote get-url -- "$remote" 2>&1) || { echo "$url" >&2; exit 3; }; '
            'branch=$(git -C "$repo" symbolic-ref --short -q HEAD 2>/dev/null || true); '
            'printf "%s\n%s\n" "$url" "$branch"'
        )
        if volume.is_remote():
            code, stdout, stderr = volume.run_helper(
                ["sh", "-c", script, "sh", repo_abs, remote],
                read_only=True,
                network_disabled=True,
                mem_limit="128m",
                timeout=self.INSPECT_TIMEOUT,
                label="git_push_inspect",
            )
            if code:
                raise ValueError(stderr.strip() or "could not inspect git repository")
        else:
            container = docker_client().containers.create(
                SANDBOX_IMAGE,
                ["sh", "-c", script, "sh", repo_abs, remote],
                mounts=[volume.mount(read_only=True)],
                user=SANDBOX_USER,
                network_disabled=True,
                cap_drop=["ALL"],
                mem_limit="128m",
                labels={LABEL: "git_push_inspect"},
            )
            try:
                container.start()
                status = container.wait(timeout=self.INSPECT_TIMEOUT)
                stdout = container.logs(stdout=True, stderr=False).decode("utf-8", errors="replace")
                stderr = container.logs(stdout=False, stderr=True).decode("utf-8", errors="replace").strip()
                if status.get("StatusCode"):
                    raise ValueError(stderr or "could not inspect git repository")
            finally:
                container.remove(force=True)
        lines = stdout.splitlines()
        remote_url = lines[0].strip() if lines else ""
        current_branch = lines[1].strip() if len(lines) > 1 else ""
        return remote_url, current_branch

    def _run_push(self, volume: SandboxVolume, repo_abs: str, remote: str, refspec: str, token: str) -> tuple[int, str, str]:
        """runs git push in a short-lived Hub-controlled container, injecting the GitHub token only via environment
        for that single command (never written to .git/config or any file in the sandbox volume)"""
        basic = base64.b64encode(f"x-access-token:{token}".encode("utf-8")).decode("ascii")
        env = {
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "http.https://github.com/.extraHeader",
            "GIT_CONFIG_VALUE_0": f"AUTHORIZATION: basic {basic}",
        }
        if volume.is_remote():
            code, raw_stdout, raw_stderr = volume.run_helper(
                ["git", "-C", repo_abs, "push", "--", remote, refspec],
                read_only=False,
                network_disabled=False,
                mem_limit="256m",
                timeout=self.PUSH_TIMEOUT,
                environment=env,
                label="git_push",
            )
            return code, self.scrub_secret(raw_stdout, token), self.scrub_secret(raw_stderr, token)
        container = docker_client().containers.create(
            SANDBOX_IMAGE,
            ["git", "-C", repo_abs, "push", "--", remote, refspec],
            mounts=[volume.mount(read_only=False)],
            user=SANDBOX_USER,
            cap_drop=["ALL"],
            mem_limit="256m",
            environment=env,
            labels={LABEL: "git_push"},
        )
        try:
            container.start()
            status = container.wait(timeout=self.PUSH_TIMEOUT)
            code = int(status.get("StatusCode") or 0)
            stdout = self.scrub_secret(container.logs(stdout=True, stderr=False).decode("utf-8", errors="replace"), token)
            stderr = self.scrub_secret(container.logs(stdout=False, stderr=True).decode("utf-8", errors="replace"), token)
            return code, stdout, stderr
        finally:
            container.remove(force=True)

    def execute(self) -> None:
        token = self.db.get_user_github_token(self.get_user_id()) if self.db else None
        if not token:
            self.add_result({
                "tool": self.name(),
                "error": (
                    "No GitHub token is configured for your account. Add a dedicated agent GitHub token in "
                    "Chat Settings -> Preferences (and enable GitHub branch protection on master and develop)."
                ),
            })
            return

        volume = SandboxVolume(self.get_user_id(), self.contact_id)
        try:
            repo_abs = self._resolve_repo_path(volume, self.tool_call.get("project") or "")
            remote = self.validate_remote(self.tool_call.get("remote"))
            remote_url, current_branch = self._inspect_repo(volume, repo_abs, remote)
            self.validate_github_remote_url(remote_url)
            requested_branch = str(self.tool_call.get("branch") or "").strip()
            target = requested_branch or current_branch
            if not target:
                raise ValueError("repository is in detached HEAD state; check out a feature branch or pass branch explicitly")
            src_ref, dst_ref = self.parse_and_validate_refspec(target)
        except (ValueError, FileNotFoundError) as e:
            self.add_result({"tool": self.name(), "error": str(e)})
            return
        except Exception as e:
            logger.error(f"git_push inspect failed: {repr(e)}")
            self.add_result({"tool": self.name(), "error": f"could not inspect repository: {type(e).__name__}: {str(e)[:300]}"})
            return

        refspec = f"{src_ref}:{dst_ref}"
        MessageQueue().send_status_message(f"pushing {dst_ref.removeprefix('refs/heads/')} to {remote}")
        try:
            code, stdout, stderr = self._run_push(volume, repo_abs, remote, refspec, token)
        except Exception as e:
            safe_err = self.scrub_secret(str(e), token)
            logger.error(f"git_push failed: {type(e).__name__}: {safe_err[:300]}")
            self.add_result({"tool": self.name(), "error": f"git push failed: {type(e).__name__}: {safe_err[:300]}"})
            return

        output = "\n".join(part.strip() for part in (stdout, stderr) if part and part.strip())[:self.OUTPUT_LIMIT]
        branch_label = dst_ref.removeprefix("refs/heads/")
        if code != 0:
            self.add_result({
                "tool": self.name(),
                "error": f"git push to {remote}/{branch_label} failed (exit code {code})" + (f":\n{output}" if output else ""),
            })
            return
        summary = f"pushed {branch_label} to {remote} ({remote_url})"
        self.add_result({
            "tool": self.name(),
            "text": f"{summary}\n{output}" if output else summary,
        })
