"""#311 one machine found by the LAN discovery of the Rückgrat application."""


class DiscoveredHost:
    """A machine on the LAN with an open ssh port, and what the read-only probe found on it.

    Same information install.sh's LAN discovery collects: name, sudo, rsync, whether Rückgrat is installed and how many
    of its containers run, and the listening TCP ports with what holds them.
    """

    SMB_PORT = 445

    def __init__(self, addr: str):
        self._addr = addr
        self._reachable = False       # the ssh key login (or the direct check of this machine) worked
        self._local = False
        self._name = ""
        self._sudo = "no"             # yes: without password, password: in a sudo group, no
        self._rsync = False
        self._installed = False
        self._running = 0
        self._listen: dict[int, str] = {}
        self._host_key_changed = False

    def get_addr(self) -> str:
        return self._addr

    def is_reachable(self) -> bool:
        return self._reachable

    def is_local(self) -> bool:
        return self._local

    def get_name(self) -> str:
        return self._name

    def get_sudo(self) -> str:
        return self._sudo

    def has_rsync(self) -> bool:
        return self._rsync

    def is_installed(self) -> bool:
        return self._installed

    def get_running_containers(self) -> int:
        return self._running

    def has_host_key_changed(self) -> bool:
        return self._host_key_changed

    def set_host_key_changed(self, changed: bool) -> None:
        self._host_key_changed = changed

    def set_local(self, local: bool) -> None:
        self._local = local

    def read_probe_output(self, output: str) -> None:
        """Reads the key=value lines of the probe. Without a name the host counts as not reachable."""
        info: dict[str, str] = {}
        for line in output.splitlines():
            key, sep, value = line.partition("=")
            if sep:
                info[key.strip()] = value.strip()
        if not info.get("name"):
            self._reachable = False
            return
        self._reachable = True
        self._name = info["name"]
        self._sudo = info.get("sudo", "no")
        self._rsync = info.get("rsync") == "yes"
        self._installed = info.get("installed") == "yes"
        try:
            self._running = int(info.get("running", "0") or 0)
        except ValueError:
            self._running = 0
        self._listen = {}
        for entry in info.get("listen", "").split(","):
            port, sep, holder = entry.strip().partition(":")
            if sep and port.isdigit():
                self._listen[int(port)] = holder

    def get_unusable_reason(self) -> str:
        """Why this host can't be used to install Rückgrat, empty if it can (install.sh's lan_unusable for install)."""
        if not self._reachable and self._host_key_changed:
            return "ssh host key changed"
        if not self._reachable:
            return "no ssh key login"
        if self._sudo == "no":
            return "no sudo rights"
        if not self._rsync and not self._local:
            return "rsync missing"
        return ""

    def needs_ssh_key_setup(self) -> bool:
        """The ssh key login failed, but not because the host key changed: installing the key may help."""
        return not self._reachable and not self._host_key_changed and not self._local

    def is_usable(self) -> bool:
        return self.get_unusable_reason() == ""

    def get_smb_port_holder(self) -> str | None:
        """What holds the SMB port, if something other than Rückgrat's rueckgrat_smb does ("" if unknown), else None."""
        if self.SMB_PORT not in self._listen:
            return None
        holder = self._listen[self.SMB_PORT]
        if holder == "rueckgrat_smb":
            return None
        return holder

    def get_notes(self) -> list[str]:
        """Short notes shown next to the host, like the labels of install.sh's host menu."""
        notes: list[str] = []
        if self._local:
            notes.append("this machine")
        reason = self.get_unusable_reason()
        if reason == "ssh host key changed":
            notes.append(f"ssh host key changed. If that is expected (reinstalled machine): ssh-keygen -R {self._addr}")
        elif reason:
            notes.append(reason)
        if self._reachable and self._sudo == "password":
            notes.append("sudo asks for the password")
        if self._installed:
            notes.append(f"Rückgrat installed ({self._running} containers running)")
        holder = self.get_smb_port_holder()
        if holder is not None:
            notes.append(f"port {self.SMB_PORT} in use by {holder or 'another program'}")
        return notes
