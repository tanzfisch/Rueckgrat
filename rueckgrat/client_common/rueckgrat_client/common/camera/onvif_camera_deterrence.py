from xml.sax.saxutils import escape

from .camera_deterrence import CameraDeterrence
from .onvif_client import OnvifClient


class OnvifCameraDeterrence(CameraDeterrence):
    """#310 spotlight and siren through the camera's ONVIF relay outputs (Device service GetRelayOutputs and
    SetRelayOutputState): the first relay is the spotlight, the second the siren (the first if there is only one)"""

    def __init__(self, onvif: OnvifClient):
        self._onvif = onvif

    def set(self, spotlight: bool, siren: bool, active: bool) -> tuple[bool, bool, list[str]]:
        spot_ok = False
        siren_ok = False
        details = []
        relay_tokens = self._relay_output_tokens()
        state = "active" if active else "inactive"
        if relay_tokens:
            if spotlight:
                spot_ok = self._set_relay_state(relay_tokens[0], state)
                if spot_ok:
                    details.append(f"onvif relay spotlight={state}")
            if siren:
                token = relay_tokens[1] if len(relay_tokens) >= 2 else relay_tokens[0]
                siren_ok = self._set_relay_state(token, state)
                if siren_ok:
                    details.append(f"onvif relay siren={state}")
        return spot_ok, siren_ok, details

    def _relay_output_tokens(self) -> list[str]:
        root = self._onvif._call(self._onvif._device_url, "<tds:GetRelayOutputs/>")
        tokens = []
        for relay in self._onvif._all(root, "RelayOutputs"):
            token = relay.attrib.get("token", "").strip()
            if token:
                tokens.append(token)
        return tokens

    def _set_relay_state(self, token: str, state: str) -> bool:
        body = (f"<tds:SetRelayOutputState><tds:RelayOutputToken>{escape(token)}</tds:RelayOutputToken>"
                f"<tds:LogicalState>{escape(state)}</tds:LogicalState></tds:SetRelayOutputState>")
        return self._onvif._call(self._onvif._device_url, body) is not None
