"""runtime readiness of the paired cluster nodes, shown next to their deploy status on the Hub Manager Dashboard"""


class NodeReadiness:
    """the runtime state of a paired node: "stopped", "initialising" or "ready".

    stopped:      the node is offline, or its rueckgrat_node container is not running (a node without a rueckgrat_node
                  container, e.g. a gateway running only cloudflared: none of its containers is running)
    initialising: rueckgrat_node is running but has not finished its startup yet (it loads its modules before it serves,
                  so the hub's websocket to it is not connected yet)
    ready:        rueckgrat_node finished its startup and the hub is connected to it (a node without rueckgrat_node:
                  online with its containers running)"""

    STOPPED = "stopped"
    INITIALISING = "initialising"
    READY = "ready"
    DEGRADED = "degraded"   # the node runs, but a container of its deployed stack is stopped

    NODE_CONTAINER = "rueckgrat_node"
    NODE_ROLES = ("image_gen", "tts", "stt", "embedding", "decision", "cameras", "llama", "instruct_llama")
    HUB_NODE_ADDRS = ("host.docker.internal", "localhost", "127.0.0.1")   # the hub reaches a node on its own host by these
    ACTIVE_STATES = ("restarting", "starting", "created")                 # container states on the way up

    def __init__(self, infrastructure=None):
        self._infrastructure = infrastructure

    @staticmethod
    def _state(container: dict) -> str:
        return str(container.get("state") or container.get("status") or "").strip().lower()

    @classmethod
    def _running(cls, container: dict) -> bool:
        state = cls._state(container)
        return state == "running" or state.startswith("running") or state == "up" or state.startswith("up ")

    @classmethod
    def _active(cls, container: dict) -> bool:
        return cls._running(container) or cls._state(container).startswith(cls.ACTIVE_STATES)

    @classmethod
    def _is_node_container(cls, container: dict) -> bool:
        name = str(container.get("name") or "").strip().lstrip("/")
        return name == cls.NODE_CONTAINER or str(container.get("service") or "").strip() == "node"

    @classmethod
    def _addresses(cls, node: dict) -> set[str]:
        addresses = {str(node.get("ip") or ""), str(node.get("hostname") or "")}
        roles = [str(r).strip().lower() for r in (node.get("roles") or [])]
        if node.get("mode") == "hub" or "hub" in roles:
            addresses.update(cls.HUB_NODE_ADDRS)
        return {a.strip().lower() for a in addresses if a.strip()}

    def _connected(self, node: dict):
        lookup = getattr(self._infrastructure, "node_connected", None)
        if lookup is None:
            return None
        try:
            return lookup(self._addresses(node))
        except Exception:
            return None

    @classmethod
    def _has_stopped_container(cls, node: dict) -> bool:
        """a container of the node's stack that is neither running nor on its way up (e.g. exited after docker stop)"""
        containers = [c for c in (node.get("containers") or []) if isinstance(c, dict)]
        return any(not cls._active(c) for c in containers)

    @classmethod
    def is_degraded(cls, node: dict) -> bool:
        """the node is online, deployed, and one of its stack containers is stopped"""
        status = node.get("deploy_status") or ("Synced" if node.get("synced") else "Pending")
        return bool(node.get("online")) and status == "Synced" and node.get("runtime_state") == cls.DEGRADED

    def state_of(self, node: dict) -> str:
        state = self._node_state(node)
        if state not in (self.READY, self.INITIALISING):
            return state
        status = node.get("deploy_status") or ("Synced" if node.get("synced") else "Pending")
        # Only a deployed stack is expected to have all its containers running; during a deploy they come and go.
        if status == "Synced" and self._has_stopped_container(node):
            return self.DEGRADED
        return state

    def _node_state(self, node: dict) -> str:
        if not node.get("online"):
            return self.STOPPED
        containers = [c for c in (node.get("containers") or []) if isinstance(c, dict)]
        node_containers = [c for c in containers if self._is_node_container(c)]
        roles = [str(r).strip().lower() for r in (node.get("roles") or [])]
        runs_node = bool(node_containers) or any(r in self.NODE_ROLES for r in roles)
        if not runs_node:
            # no rueckgrat_node on this host (e.g. a gateway running only cloudflared)
            if not containers or any(self._running(c) for c in containers):
                return self.READY
            return self.INITIALISING if any(self._active(c) for c in containers) else self.STOPPED
        if not node_containers:
            # assigned node services, but rueckgrat_node is not reported (yet)
            return self.INITIALISING if not containers else self.STOPPED
        if not any(self._active(c) for c in node_containers):
            return self.STOPPED
        if not any(self._running(c) for c in node_containers):
            return self.INITIALISING
        return self.INITIALISING if self._connected(node) is False else self.READY

    def add_to(self, nodes: list[dict]) -> list[dict]:
        for node in nodes:
            node["runtime_state"] = self.state_of(node)
        return nodes
