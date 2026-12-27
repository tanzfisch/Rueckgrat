"""#338 Proton Mail Bridge IMAP/SMTP client, hub-level email settings, and hub mailer (for surveillance alerts etc.).
Uses Python stdlib imaplib, smtplib, and email, handling Proton Mail Bridge's local self-signed STARTTLS certificate."""
from __future__ import annotations

import email
from email import policy
from email.header import decode_header, make_header
from email.message import EmailMessage
from email.utils import formatdate, getaddresses, make_msgid, parseaddr
import imaplib
import os
import re
import smtplib
import ssl
import time
from typing import Callable, Dict, Iterable, List, Optional, Tuple

from .hub_settings import HubSettings

from app.common import get_logger
logger = get_logger()

DEFAULT_BRIDGE_HOST = "protonmail_bridge"
DEFAULT_BRIDGE_IMAP_PORT = 143      # shenxn/protonmail-bridge container listens on 143/25 via socat
DEFAULT_BRIDGE_SMTP_PORT = 25
DEFAULT_HOST_IMAP_PORT = 1143
DEFAULT_HOST_SMTP_PORT = 1025
DEFAULT_TIMEOUT = 15
MAX_BODY_CHARS = 12000

SETTING_IMAP_HOST = "protonmail_imap_host"
SETTING_IMAP_PORT = "protonmail_imap_port"
SETTING_SMTP_HOST = "protonmail_smtp_host"
SETTING_SMTP_PORT = "protonmail_smtp_port"
SETTING_HUB_ADDRESS = "protonmail_hub_address"
SETTING_HUB_PASSWORD = "protonmail_hub_password"
SETTING_ALERT_RECIPIENT = "protonmail_alert_recipient"

_EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
_HTML_TAG_RE = re.compile(r"<[^>]+>")


class EmailError(Exception):
    """something went wrong talking to Proton Mail Bridge or validating an email request"""


def _truthy(value) -> bool:
    return str(value or "").strip().lower() in ("true", "1", "yes", "on")


def extract_email_address(raw: str) -> str:
    """returns the single canonical lowercase email address from a header value, or '' if missing/malformed/multiple.
    Uses email.utils.getaddresses so display-name spoofing like '"trusted@good.com" <attacker@evil.com>' cannot bypass checks."""
    cleaned = str(raw or "").strip()
    if not cleaned:
        return ""
    pairs = [(name, addr.strip().lower()) for name, addr in getaddresses([cleaned]) if addr and addr.strip()]
    if len(pairs) != 1:
        return ""
    addr = pairs[0][1]
    return addr if _EMAIL_RE.match(addr) else ""


def parse_allowed_senders(raw: str | Iterable[str] | None, *, strict: bool = True) -> Tuple[str, ...]:
    """parses comma/semicolon/newline-separated email addresses into a deduplicated lowercase tuple."""
    if raw is None or raw == "":
        return ()
    if isinstance(raw, str):
        tokens = re.split(r"[,;\n\r]+", raw)
    else:
        tokens = list(raw)
    result: List[str] = []
    for item in tokens:
        token = str(item or "").strip()
        if not token:
            continue
        addr = extract_email_address(token)
        if not addr:
            if strict:
                raise EmailError(f"allowed_senders contains an invalid email address: '{token}'")
            continue
        if addr not in result:
            result.append(addr)
    return tuple(result)


def format_allowed_senders(raw: str | Iterable[str] | None) -> str:
    return ", ".join(parse_allowed_senders(raw, strict=True))


def _validate_address(addr: str, field_name: str = "email address") -> str:
    cleaned = str(addr or "").strip()
    if not cleaned:
        return ""
    _, parsed = parseaddr(cleaned)
    if not _EMAIL_RE.match(parsed or cleaned):
        raise EmailError(f"{field_name} is not a valid email address")
    return cleaned


def _validate_port(value, default: int, field_name: str) -> int:
    if value is None or str(value).strip() == "":
        return default
    text = str(value).strip()
    if not text.isdigit() or not 1 <= int(text) <= 65535:
        raise EmailError(f"{field_name} must be between 1 and 65535")
    return int(text)


def _decode_mime_header(raw: Optional[str]) -> str:
    if not raw:
        return ""
    try:
        return str(make_header(decode_header(raw))).strip()
    except Exception:
        return str(raw).strip()


def _bridge_ssl_context() -> ssl.SSLContext:
    """Proton Mail Bridge presents a local self-signed STARTTLS certificate"""
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


def _strip_html(html: str) -> str:
    text = re.sub(r"(?is)<(script|style).*?>.*?</\1>", "", html)
    text = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>", "\n", text)
    text = _HTML_TAG_RE.sub("", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _parse_folder_name(raw_line: bytes | str) -> str:
    line = raw_line.decode("utf-8", errors="replace") if isinstance(raw_line, bytes) else str(raw_line)
    # IMAP LIST response: (\Flags) "delimiter" "Folder Name"  or  (\Flags) "/" INBOX
    match = re.search(r'"[^"]*"\s+(?:"([^"]+)"|(\S+))\s*$', line)
    if match:
        return (match.group(1) or match.group(2) or "").strip()
    parts = line.rsplit(" ", 1)
    return parts[-1].strip('" ') if parts else ""


class EmailAccount:
    """one Proton Mail Bridge account (either the hub's own account or a single contact's account)"""

    def __init__(
        self,
        address: str,
        password: str,
        imap_host: str = DEFAULT_BRIDGE_HOST,
        imap_port: int = DEFAULT_BRIDGE_IMAP_PORT,
        smtp_host: str = DEFAULT_BRIDGE_HOST,
        smtp_port: int = DEFAULT_BRIDGE_SMTP_PORT,
        allowed_senders: str | Iterable[str] = "",
    ):
        self._address = str(address or "").strip()
        self._password = str(password or "")
        self._imap_host = str(imap_host or DEFAULT_BRIDGE_HOST).strip() or DEFAULT_BRIDGE_HOST
        self._imap_port = int(imap_port or DEFAULT_BRIDGE_IMAP_PORT)
        self._smtp_host = str(smtp_host or DEFAULT_BRIDGE_HOST).strip() or DEFAULT_BRIDGE_HOST
        self._smtp_port = int(smtp_port or DEFAULT_BRIDGE_SMTP_PORT)
        self._allowed_senders: Tuple[str, ...] = parse_allowed_senders(allowed_senders, strict=False)

    def address(self) -> str:
        return self._address

    def password(self) -> str:
        return self._password

    def imap_host(self) -> str:
        return self._imap_host

    def imap_port(self) -> int:
        return self._imap_port

    def smtp_host(self) -> str:
        return self._smtp_host

    def smtp_port(self) -> int:
        return self._smtp_port

    def allowed_senders(self) -> Tuple[str, ...]:
        return self._allowed_senders

    def has_whitelist(self) -> bool:
        return bool(self._allowed_senders)

    def is_allowed_sender(self, raw_header: str) -> bool:
        if not self._allowed_senders:
            return False
        addr = extract_email_address(raw_header)
        return bool(addr and addr in self._allowed_senders)

    def is_own_address(self, raw_header: str) -> bool:
        addr = extract_email_address(raw_header)
        return bool(addr and addr == self._address.lower())

    def check_recipients(self, *fields: str) -> Tuple[bool, List[str]]:
        """validates every recipient address across header fields against the whitelist (fail-closed)."""
        if not self._allowed_senders:
            return False, []
        non_empty = [str(f).strip() for f in fields if f and str(f).strip()]
        if not non_empty:
            return False, []
        pairs = getaddresses(non_empty)
        valid_addrs: List[str] = []
        disallowed: List[str] = []
        for name, addr in pairs:
            cleaned = (addr or "").strip().lower()
            if not cleaned or not _EMAIL_RE.match(cleaned):
                bad = (cleaned or name or "(invalid)").strip()
                if bad and bad not in disallowed:
                    disallowed.append(bad)
                continue
            valid_addrs.append(cleaned)
            if cleaned not in self._allowed_senders and cleaned not in disallowed:
                disallowed.append(cleaned)
        return bool(valid_addrs) and not disallowed, disallowed

    def configured(self) -> bool:
        return bool(self._address and self._password)


class HubEmailSettings:
    """#338 hub-level Proton Mail Bridge settings and Rueckgrat's own email account (hub_settings.json + env).
    Secrets are never exposed by public()."""

    def __init__(self, settings: Optional[HubSettings] = None, environ: Optional[Dict[str, str]] = None):
        self._settings = settings if settings is not None else HubSettings()
        self._environ = environ if environ is not None else os.environ

    def service_enabled(self) -> bool:
        return _truthy(self._environ.get("PROTONMAIL_ENABLED", "false"))

    def host_imap_port(self) -> int:
        try:
            return int(self._environ.get("PROTONMAIL_IMAP_PORT", str(DEFAULT_HOST_IMAP_PORT)))
        except ValueError:
            return DEFAULT_HOST_IMAP_PORT

    def host_smtp_port(self) -> int:
        try:
            return int(self._environ.get("PROTONMAIL_SMTP_PORT", str(DEFAULT_HOST_SMTP_PORT)))
        except ValueError:
            return DEFAULT_HOST_SMTP_PORT

    def imap_host(self) -> str:
        return self._settings.get(SETTING_IMAP_HOST).strip() or DEFAULT_BRIDGE_HOST

    def imap_port(self) -> int:
        raw = self._settings.get(SETTING_IMAP_PORT).strip()
        return int(raw) if raw.isdigit() and 1 <= int(raw) <= 65535 else DEFAULT_BRIDGE_IMAP_PORT

    def smtp_host(self) -> str:
        return self._settings.get(SETTING_SMTP_HOST).strip() or DEFAULT_BRIDGE_HOST

    def smtp_port(self) -> int:
        raw = self._settings.get(SETTING_SMTP_PORT).strip()
        return int(raw) if raw.isdigit() and 1 <= int(raw) <= 65535 else DEFAULT_BRIDGE_SMTP_PORT

    def hub_address(self) -> str:
        return self._settings.get(SETTING_HUB_ADDRESS).strip()

    def hub_password(self) -> str:
        return self._settings.get(SETTING_HUB_PASSWORD)

    def alert_recipient(self) -> str:
        return self._settings.get(SETTING_ALERT_RECIPIENT).strip()

    def configured(self) -> bool:
        return bool(self.hub_address() and self.hub_password())

    def alert_configured(self) -> bool:
        return self.configured() and bool(self.alert_recipient())

    def account(self) -> EmailAccount:
        return EmailAccount(
            address=self.hub_address(),
            password=self.hub_password(),
            imap_host=self.imap_host(),
            imap_port=self.imap_port(),
            smtp_host=self.smtp_host(),
            smtp_port=self.smtp_port(),
        )

    def build_contact_account(self, row: Optional[dict]) -> Optional[EmailAccount]:
        """builds an EmailAccount for a contact row, falling back to the hub's Bridge host/port defaults"""
        if not row:
            return None
        addr = str(row.get("address") or "").strip()
        pwd = str(row.get("password") or "")
        if not addr or not pwd:
            return None
        return EmailAccount(
            address=addr,
            password=pwd,
            imap_host=str(row.get("imap_host") or "").strip() or self.imap_host(),
            imap_port=int(row["imap_port"]) if row.get("imap_port") else self.imap_port(),
            smtp_host=str(row.get("smtp_host") or "").strip() or self.smtp_host(),
            smtp_port=int(row["smtp_port"]) if row.get("smtp_port") else self.smtp_port(),
            allowed_senders=row.get("allowed_senders") or "",
        )

    def public(self) -> dict:
        """what Cluster Setup shows, without secrets"""
        return {
            "service_enabled": self.service_enabled(),
            "host_imap_port": self.host_imap_port(),
            "host_smtp_port": self.host_smtp_port(),
            "imap_host": self._settings.get(SETTING_IMAP_HOST).strip(),
            "imap_port": self.imap_port(),
            "smtp_host": self._settings.get(SETTING_SMTP_HOST).strip(),
            "smtp_port": self.smtp_port(),
            "hub_address": self.hub_address(),
            "hub_password_set": bool(self.hub_password()),
            "alert_recipient": self.alert_recipient(),
        }

    def save(self, values: dict) -> None:
        if "imap_host" in values and values["imap_host"] is not None:
            self._settings.set(SETTING_IMAP_HOST, str(values["imap_host"]).strip())
        if "imap_port" in values and values["imap_port"] is not None:
            port = _validate_port(values["imap_port"], DEFAULT_BRIDGE_IMAP_PORT, "imap_port")
            self._settings.set(SETTING_IMAP_PORT, str(port))
        if "smtp_host" in values and values["smtp_host"] is not None:
            self._settings.set(SETTING_SMTP_HOST, str(values["smtp_host"]).strip())
        if "smtp_port" in values and values["smtp_port"] is not None:
            port = _validate_port(values["smtp_port"], DEFAULT_BRIDGE_SMTP_PORT, "smtp_port")
            self._settings.set(SETTING_SMTP_PORT, str(port))
        if "hub_address" in values and values["hub_address"] is not None:
            self._settings.set(SETTING_HUB_ADDRESS, _validate_address(values["hub_address"], "hub_address"))
        if values.get("clear_hub_password"):
            self._settings.set(SETTING_HUB_PASSWORD, "")
        elif values.get("hub_password"):
            self._settings.set(SETTING_HUB_PASSWORD, str(values["hub_password"]))
        if "alert_recipient" in values and values["alert_recipient"] is not None:
            self._settings.set(SETTING_ALERT_RECIPIENT, _validate_address(values["alert_recipient"], "alert_recipient"))


class EmailClient:
    """IMAP + SMTP client for one EmailAccount (Proton Mail Bridge)"""

    def __init__(self, account: EmailAccount, timeout: int = DEFAULT_TIMEOUT, enforce_whitelist: bool = True):
        self._account = account
        self._timeout = int(timeout)
        self._enforce_whitelist = bool(enforce_whitelist)

    def account(self) -> EmailAccount:
        return self._account

    def _require_whitelist(self) -> None:
        if self._enforce_whitelist and not self._account.has_whitelist():
            raise EmailError(
                "No whitelisted email contacts are configured for this contact. "
                "Add allowed email addresses in the contact's profile settings."
            )

    def _is_message_allowed(self, from_header: str, to_header: str, folder: str) -> bool:
        if not self._enforce_whitelist:
            return True
        if self._account.is_allowed_sender(from_header):
            return True
        if folder.strip().lower() in ("sent", "drafts", "sent mail", "sent items") and self._account.is_own_address(from_header):
            ok, _ = self._account.check_recipients(to_header)
            return ok
        return False

    def _require_allowed_recipients(self, *fields: str) -> None:
        if not self._enforce_whitelist:
            return
        self._require_whitelist()
        ok, disallowed = self._account.check_recipients(*fields)
        if not ok:
            if disallowed:
                raise EmailError(
                    "Recipient(s) not in this contact's email whitelist: " + ", ".join(disallowed)
                )
            raise EmailError("at least one whitelisted recipient is required")

    # ------------------------------------------------------------ connections

    def _open_imap(self) -> imaplib.IMAP4:
        if not self._account.configured():
            raise EmailError("email account is not configured (address and Bridge password are required)")
        host, port = self._account.imap_host(), self._account.imap_port()
        ctx = _bridge_ssl_context()
        try:
            if port == 993:
                conn: imaplib.IMAP4 = imaplib.IMAP4_SSL(host, port, ssl_context=ctx, timeout=self._timeout)
            else:
                conn = imaplib.IMAP4(host, port, timeout=self._timeout)
                try:
                    conn.starttls(ssl_context=ctx)
                except (imaplib.IMAP4.error, OSError):
                    # Plain local Bridge socket or server without STARTTLS
                    pass
            conn.login(self._account.address(), self._account.password())
            return conn
        except imaplib.IMAP4.error as e:
            raise EmailError(f"IMAP login failed: {e}") from e
        except OSError as e:
            raise EmailError(f"cannot reach IMAP server {host}:{port}: {e}") from e

    def _close_imap(self, conn: Optional[imaplib.IMAP4]) -> None:
        if conn is None:
            return
        try:
            conn.logout()
        except Exception:
            pass

    def _open_smtp(self) -> smtplib.SMTP:
        if not self._account.configured():
            raise EmailError("email account is not configured (address and Bridge password are required)")
        host, port = self._account.smtp_host(), self._account.smtp_port()
        ctx = _bridge_ssl_context()
        try:
            if port == 465:
                conn: smtplib.SMTP = smtplib.SMTP_SSL(host, port, timeout=self._timeout, context=ctx)
            else:
                conn = smtplib.SMTP(host, port, timeout=self._timeout)
                conn.ehlo()
                if conn.has_extn("starttls"):
                    conn.starttls(context=ctx)
                    conn.ehlo()
            conn.login(self._account.address(), self._account.password())
            return conn
        except smtplib.SMTPException as e:
            raise EmailError(f"SMTP login failed: {e}") from e
        except OSError as e:
            raise EmailError(f"cannot reach SMTP server {host}:{port}: {e}") from e

    def _close_smtp(self, conn: Optional[smtplib.SMTP]) -> None:
        if conn is None:
            return
        try:
            conn.quit()
        except Exception:
            pass

    @staticmethod
    def _quote_folder(folder: str) -> str:
        clean = str(folder or "INBOX").strip() or "INBOX"
        if any(c in clean for c in (" ", '"', "\\")):
            escaped = clean.replace("\\", "\\\\").replace('"', '\\"')
            return f'"{escaped}"'
        return clean

    def _select_folder(self, conn: imaplib.IMAP4, folder: str, readonly: bool = True) -> int:
        status, data = conn.select(self._quote_folder(folder), readonly=readonly)
        if status != "OK":
            raise EmailError(f"folder '{folder}' could not be opened")
        try:
            return int(data[0]) if data and data[0] else 0
        except (ValueError, TypeError):
            return 0

    # ------------------------------------------------------------ operations

    def status(self) -> dict:
        if not self._account.configured():
            return {"ok": False, "error": "email account is not configured"}
        imap_conn = None
        smtp_conn = None
        try:
            imap_conn = self._open_imap()
            total = self._select_folder(imap_conn, "INBOX", readonly=True)
            st, unseen_data = imap_conn.uid("search", None, "UNSEEN")
            unread = len(unseen_data[0].split()) if st == "OK" and unseen_data and unseen_data[0] else 0
        except EmailError as e:
            return {"ok": False, "address": self._account.address(), "error": str(e)}
        finally:
            self._close_imap(imap_conn)

        try:
            smtp_conn = self._open_smtp()
        except EmailError as e:
            return {"ok": False, "address": self._account.address(), "imap": "ok", "error": str(e)}
        finally:
            self._close_smtp(smtp_conn)

        return {
            "ok": True,
            "address": self._account.address(),
            "imap": "ok",
            "smtp": "ok",
            "messages": total,
            "unread": unread,
        }

    def inbox_arrivals(self, since_uid: Optional[int] = None) -> dict:
        """#338 for EmailWatcher: {"uidvalidity", "uids": all INBOX uids, "unseen": [summaries of the unseen messages
        with a uid above since_uid]} (unseen only when since_uid is given). readonly, never marks a message seen"""
        conn = None
        try:
            conn = self._open_imap()
            self._select_folder(conn, "INBOX", readonly=True)
            uidvalidity = ""
            try:
                st, data = conn.status("INBOX", "(UIDVALIDITY)")
                match = re.search(rb"UIDVALIDITY\s+(\d+)", (data or [b""])[0] or b"") if st == "OK" else None
                uidvalidity = match.group(1).decode("ascii") if match else ""
            except (imaplib.IMAP4.error, OSError, AttributeError, TypeError):
                pass
            st, data = conn.uid("search", None, "ALL")
            uids = [int(u) for u in data[0].split() if u.isdigit()] if st == "OK" and data and data[0] else []
            unseen: List[dict] = []
            if since_uid is not None:
                st, data = conn.uid("search", None, "UNSEEN")
                new = [u.decode("ascii", errors="ignore") for u in data[0].split()] if st == "OK" and data and data[0] else []
                new = [u for u in new if u.isdigit() and int(u) > since_uid]
                unseen = self._fetch_summaries(conn, new[-20:]) if new else []
                unseen.reverse()
            return {"uidvalidity": uidvalidity, "uids": uids, "unseen": unseen}
        finally:
            self._close_imap(conn)

    def folders(self) -> List[str]:
        conn = None
        try:
            conn = self._open_imap()
            st, data = conn.list()
            if st != "OK":
                raise EmailError("could not list folders")
            out: List[str] = []
            for raw in data or []:
                if not raw:
                    continue
                name = _parse_folder_name(raw)
                if name and name not in out:
                    out.append(name)
            return out
        finally:
            self._close_imap(conn)

    def _fetch_summaries(self, conn: imaplib.IMAP4, uids: List[str]) -> List[dict]:
        summaries: List[dict] = []
        for uid in reversed(uids):
            st, msg_data = conn.uid("fetch", uid, "(FLAGS BODY.PEEK[HEADER.FIELDS (FROM TO SUBJECT DATE)])")
            if st != "OK" or not msg_data:
                continue
            flags_str = ""
            header_bytes = b""
            for item in msg_data:
                if isinstance(item, tuple):
                    flags_str = item[0].decode("utf-8", errors="replace") if isinstance(item[0], bytes) else str(item[0])
                    header_bytes = item[1] if isinstance(item[1], bytes) else str(item[1]).encode("utf-8")
                    break
            msg = email.message_from_bytes(header_bytes, policy=policy.default)
            unread = "\\Seen" not in flags_str
            summaries.append({
                "uid": uid,
                "from": _decode_mime_header(msg.get("From")),
                "to": _decode_mime_header(msg.get("To")),
                "subject": _decode_mime_header(msg.get("Subject")) or "(no subject)",
                "date": _decode_mime_header(msg.get("Date")),
                "unread": unread,
            })
        return summaries

    def list_messages(self, folder: str = "INBOX", limit: int = 20, unread_only: bool = False) -> List[dict]:
        self._require_whitelist()
        limit = max(1, min(int(limit or 20), 50))
        conn = None
        try:
            conn = self._open_imap()
            self._select_folder(conn, folder, readonly=True)
            criterion = "UNSEEN" if unread_only else "ALL"
            st, data = conn.uid("search", None, criterion)
            if st != "OK" or not data or not data[0]:
                return []
            all_uids = [u.decode("ascii", errors="ignore") for u in data[0].split()]
            fetch_count = limit * 3 if self._enforce_whitelist else limit
            summaries = self._fetch_summaries(conn, all_uids[-fetch_count:])
            if self._enforce_whitelist:
                summaries = [s for s in summaries if self._is_message_allowed(s.get("from", ""), s.get("to", ""), folder)]
            return summaries[:limit]
        finally:
            self._close_imap(conn)

    def search(self, query: str = "", sender: str = "", subject: str = "", folder: str = "INBOX",
               limit: int = 20) -> List[dict]:
        self._require_whitelist()
        limit = max(1, min(int(limit or 20), 50))
        criteria: List[str] = []
        if sender and sender.strip():
            safe = sender.strip().replace('"', "")
            criteria.extend(["FROM", f'"{safe}"'])
        if subject and subject.strip():
            safe = subject.strip().replace('"', "")
            criteria.extend(["SUBJECT", f'"{safe}"'])
        if query and query.strip():
            safe = query.strip().replace('"', "")
            criteria.extend(["TEXT", f'"{safe}"'])
        if not criteria:
            criteria = ["ALL"]

        conn = None
        try:
            conn = self._open_imap()
            self._select_folder(conn, folder, readonly=True)
            st, data = conn.uid("search", None, *criteria)
            if st != "OK" or not data or not data[0]:
                return []
            all_uids = [u.decode("ascii", errors="ignore") for u in data[0].split()]
            fetch_count = limit * 3 if self._enforce_whitelist else limit
            summaries = self._fetch_summaries(conn, all_uids[-fetch_count:])
            if self._enforce_whitelist:
                summaries = [s for s in summaries if self._is_message_allowed(s.get("from", ""), s.get("to", ""), folder)]
            return summaries[:limit]
        finally:
            self._close_imap(conn)

    def read(self, uid: str, folder: str = "INBOX") -> dict:
        self._require_whitelist()
        uid = str(uid or "").strip()
        if not uid:
            raise EmailError("message uid is required")
        conn = None
        try:
            conn = self._open_imap()
            self._select_folder(conn, folder, readonly=True)
            st, msg_data = conn.uid("fetch", uid, "(RFC822)")
            if st != "OK" or not msg_data:
                raise EmailError(f"message {uid} not found in '{folder}'")
            raw = b""
            for item in msg_data:
                if isinstance(item, tuple) and isinstance(item[1], (bytes, bytearray)):
                    raw = bytes(item[1])
                    break
            if not raw:
                raise EmailError(f"message {uid} not found in '{folder}'")
            msg = email.message_from_bytes(raw, policy=policy.default)
            raw_from = _decode_mime_header(msg.get("From"))
            raw_to = _decode_mime_header(msg.get("To"))
            if not self._is_message_allowed(raw_from, raw_to, folder):
                sender_label = extract_email_address(raw_from) or raw_from or "(unknown)"
                raise EmailError(f"Sender '{sender_label}' is not in this contact's email whitelist.")
            body_plain = ""
            body_html = ""
            attachments: List[str] = []
            if msg.is_multipart():
                for part in msg.walk():
                    disp = str(part.get_content_disposition() or "").lower()
                    fname = part.get_filename()
                    if fname or disp == "attachment":
                        attachments.append(_decode_mime_header(fname) or "attachment")
                        continue
                    ctype = part.get_content_type()
                    if ctype == "text/plain" and not body_plain:
                        payload = part.get_payload(decode=True) or b""
                        charset = part.get_content_charset() or "utf-8"
                        body_plain = payload.decode(charset, errors="replace")
                    elif ctype == "text/html" and not body_html:
                        payload = part.get_payload(decode=True) or b""
                        charset = part.get_content_charset() or "utf-8"
                        body_html = payload.decode(charset, errors="replace")
            else:
                payload = msg.get_payload(decode=True) or b""
                charset = msg.get_content_charset() or "utf-8"
                decoded = payload.decode(charset, errors="replace")
                if msg.get_content_type() == "text/html":
                    body_html = decoded
                else:
                    body_plain = decoded
            body = (body_plain or _strip_html(body_html)).strip()
            if len(body) > MAX_BODY_CHARS:
                body = body[:MAX_BODY_CHARS] + "\n...[truncated]"
            return {
                "uid": uid,
                "folder": folder,
                "from": _decode_mime_header(msg.get("From")),
                "to": _decode_mime_header(msg.get("To")),
                "cc": _decode_mime_header(msg.get("Cc")),
                "subject": _decode_mime_header(msg.get("Subject")) or "(no subject)",
                "date": _decode_mime_header(msg.get("Date")),
                "message_id": str(msg.get("Message-ID") or "").strip(),
                "references": str(msg.get("References") or "").strip(),
                "body": body,
                "attachments": attachments,
            }
        finally:
            self._close_imap(conn)

    def _build_message(
        self,
        to: str,
        subject: str,
        body: str,
        cc: str = "",
        in_reply_to: str = "",
        references: str = "",
        attachments: Optional[List[Tuple[str, bytes, str]]] = None,
    ) -> EmailMessage:
        to_clean = str(to or "").strip()
        if not to_clean:
            raise EmailError("recipient 'to' is required")
        msg = EmailMessage()
        msg["From"] = self._account.address()
        msg["To"] = to_clean
        if cc and cc.strip():
            msg["Cc"] = cc.strip()
        msg["Subject"] = str(subject or "").strip() or "(no subject)"
        msg["Date"] = formatdate(localtime=True)
        msg["Message-ID"] = make_msgid()
        if in_reply_to:
            msg["In-Reply-To"] = in_reply_to
        if references:
            msg["References"] = references
        msg.set_content(str(body or ""))
        for filename, data, mime_type in attachments or []:
            maintype, _, subtype = (mime_type or "application/octet-stream").partition("/")
            msg.add_attachment(data, maintype=maintype or "application", subtype=subtype or "octet-stream", filename=filename)
        return msg

    def draft(self, to: str, subject: str, body: str, cc: str = "", folder: str = "Drafts") -> dict:
        self._require_allowed_recipients(to, cc)
        msg = self._build_message(to=to, subject=subject, body=body, cc=cc)
        conn = None
        try:
            conn = self._open_imap()
            st, _ = conn.append(
                self._quote_folder(folder),
                "(\\Draft)",
                imaplib.Time2Internaldate(time.time()),
                msg.as_bytes(),
            )
            if st != "OK":
                raise EmailError(f"could not save draft into '{folder}'")
            return {"status": "draft_saved", "folder": folder, "to": msg["To"], "subject": msg["Subject"]}
        finally:
            self._close_imap(conn)

    def send(
        self,
        to: str,
        subject: str,
        body: str,
        cc: str = "",
        bcc: str = "",
        attachments: Optional[List[Tuple[str, bytes, str]]] = None,
    ) -> dict:
        self._require_allowed_recipients(to, cc, bcc)
        msg = self._build_message(to=to, subject=subject, body=body, cc=cc, attachments=attachments)
        recipients: List[str] = []
        for field in (to, cc, bcc):
            if field:
                recipients.extend([part.strip() for part in str(field).split(",") if part.strip()])
        if not recipients:
            raise EmailError("at least one recipient is required")
        conn = None
        try:
            conn = self._open_smtp()
            conn.send_message(msg, from_addr=self._account.address(), to_addrs=recipients)
            return {"status": "sent", "from": self._account.address(), "to": msg["To"], "subject": msg["Subject"]}
        except smtplib.SMTPException as e:
            raise EmailError(f"SMTP send failed: {e}") from e
        finally:
            self._close_smtp(conn)

    def reply(self, uid: str, body: str, folder: str = "INBOX", reply_all: bool = False) -> dict:
        original = self.read(uid, folder=folder)
        reply_to = original.get("from") or ""
        if not reply_to:
            raise EmailError(f"original message {uid} has no sender to reply to")
        subj = original.get("subject") or ""
        if not subj.lower().startswith("re:"):
            subj = f"Re: {subj}"
        cc = ""
        if reply_all:
            others = []
            my_addr = self._account.address().lower()
            for field in (original.get("to", ""), original.get("cc", "")):
                for part in field.split(","):
                    _, addr = parseaddr(part)
                    if addr and addr.lower() != my_addr and addr.lower() != parseaddr(reply_to)[1].lower():
                        others.append(part.strip())
            cc = ", ".join(others)
        msg_id = original.get("message_id") or ""
        refs = " ".join(x for x in (original.get("references") or "", msg_id) if x).strip()
        self._require_allowed_recipients(reply_to, cc)
        msg = self._build_message(
            to=reply_to,
            subject=subj,
            body=body,
            cc=cc,
            in_reply_to=msg_id,
            references=refs,
        )
        recipients = [reply_to] + ([p.strip() for p in cc.split(",") if p.strip()] if cc else [])
        conn = None
        try:
            conn = self._open_smtp()
            conn.send_message(msg, from_addr=self._account.address(), to_addrs=recipients)
            return {"status": "replied", "to": reply_to, "subject": subj, "in_reply_to": msg_id}
        except smtplib.SMTPException as e:
            raise EmailError(f"SMTP reply failed: {e}") from e
        finally:
            self._close_smtp(conn)

    def move(self, uid: str, destination: str, folder: str = "INBOX") -> dict:
        uid = str(uid or "").strip()
        destination = str(destination or "").strip()
        if not uid or not destination:
            raise EmailError("uid and destination folder are required")
        conn = None
        try:
            conn = self._open_imap()
            self._select_folder(conn, folder, readonly=False)
            st, _ = conn.uid("copy", uid, self._quote_folder(destination))
            if st != "OK":
                raise EmailError(f"could not copy message {uid} to '{destination}'")
            conn.uid("store", uid, "+FLAGS", "(\\Deleted)")
            conn.expunge()
            return {"status": "moved", "uid": uid, "from_folder": folder, "to_folder": destination}
        finally:
            self._close_imap(conn)

    def mark_read(self, uid: str, folder: str = "INBOX") -> dict:
        return self._set_seen(uid, folder, seen=True)

    def mark_unread(self, uid: str, folder: str = "INBOX") -> dict:
        return self._set_seen(uid, folder, seen=False)

    def _set_seen(self, uid: str, folder: str, *, seen: bool) -> dict:
        uid = str(uid or "").strip()
        if not uid:
            raise EmailError("message uid is required")
        conn = None
        try:
            conn = self._open_imap()
            self._select_folder(conn, folder, readonly=False)
            op = "+FLAGS" if seen else "-FLAGS"
            st, _ = conn.uid("store", uid, op, "(\\Seen)")
            if st != "OK":
                raise EmailError(f"could not update read flag for message {uid}")
            return {"status": "marked_read" if seen else "marked_unread", "uid": uid, "folder": folder}
        finally:
            self._close_imap(conn)

    def delete(self, uid: str, folder: str = "INBOX", permanent: bool = False) -> dict:
        uid = str(uid or "").strip()
        if not uid:
            raise EmailError("message uid is required")
        if not permanent and folder.strip().lower() != "trash":
            return self.move(uid, "Trash", folder=folder)
        conn = None
        try:
            conn = self._open_imap()
            self._select_folder(conn, folder, readonly=False)
            st, _ = conn.uid("store", uid, "+FLAGS", "(\\Deleted)")
            if st != "OK":
                raise EmailError(f"could not delete message {uid}")
            conn.expunge()
            return {"status": "deleted", "uid": uid, "folder": folder}
        finally:
            self._close_imap(conn)


class HubMailer:
    """#338 hub-level mailer using Rueckgrat's own Proton Mail account (e.g. surveillance alarm emails)"""

    def __init__(
        self,
        settings: Optional[HubEmailSettings] = None,
        client_factory: Optional[Callable[[EmailAccount], EmailClient]] = None,
    ):
        self._settings = settings if settings is not None else HubEmailSettings()
        self._client_factory = client_factory or (lambda account: EmailClient(account, enforce_whitelist=False))

    def settings(self) -> HubEmailSettings:
        return self._settings

    def configured(self) -> bool:
        return self._settings.configured()

    def alert_configured(self) -> bool:
        return self._settings.alert_configured()

    def status(self) -> dict:
        return self._client_factory(self._settings.account()).status()

    def send(
        self,
        to: str,
        subject: str,
        body: str,
        attachments: Optional[List[Tuple[str, bytes, str]]] = None,
    ) -> dict:
        if not self._settings.configured():
            raise EmailError("hub email account is not configured")
        client = self._client_factory(self._settings.account())
        return client.send(to=to, subject=subject, body=body, attachments=attachments)

    def send_surveillance_alert(
        self,
        payload: dict,
        snapshot_bytes: Optional[bytes] = None,
        snapshot_name: str = "snapshot.jpg",
    ) -> bool:
        """sends a surveillance alarm email to the configured alert recipient; returns True when sent"""
        if not self.alert_configured():
            return False
        camera = payload.get("camera") or f"Camera {payload.get('camera_id', '?')}"
        category = payload.get("category") or "alarm"
        situation = payload.get("situation") or ""
        kind = payload.get("kind") or ""
        message = payload.get("message") or kind or "Surveillance alert"
        subject = f"[Rueckgrat Surveillance] {camera}: {category}"
        lines = [
            f"Camera: {camera}",
            f"Category: {category}",
            f"Event: {kind}" if kind else "",
            f"Situation: {situation}" if situation else "",
            f"Details: {message}",
        ]
        body = "\n".join(line for line in lines if line)
        attachments = None
        if snapshot_bytes:
            ext = snapshot_name.rsplit(".", 1)[-1].lower() if "." in snapshot_name else "jpeg"
            mime = "image/png" if ext == "png" else ("image/webp" if ext == "webp" else "image/jpeg")
            attachments = [(snapshot_name, snapshot_bytes, mime)]
        try:
            self.send(
                to=self._settings.alert_recipient(),
                subject=subject,
                body=body,
                attachments=attachments,
            )
            return True
        except Exception as e:
            logger.warning(f"surveillance alert email failed: {e!r}")
            return False

