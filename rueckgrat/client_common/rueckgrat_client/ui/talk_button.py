import asyncio

import flet as ft
from ..common.i18n import t

from rueckgrat_client.common import get_logger
from rueckgrat_client.common.camera.ui.camera_tile import CameraTile
from rueckgrat_client.utils.audio_streamer import AudioStreamer
from rueckgrat_client.utils.hub import Hub
logger = get_logger()


class TalkButton(ft.IconButton):
    """#273 push-to-talk to one camera's speaker: a tap starts talking, the next one stops. the mic goes to the hub
    (AudioStreamer, the same as chat's recordings), the hub passes it on to the camera relay, whose go2rtc sends it to
    the camera's RTSP backchannel. while talking the camera's sound is muted, so the camera's microphone does not bring
    its own speaker back. leaving the view (the button goes away) stops it. on_info(text) shows what happens"""

    FINISH_SECONDS = 5      # the audio still on its way gets this long to reach the hub after a stop
    CONNECT_SECONDS = 10    # the camera (the hub) has this long to answer "connecting to the camera ...", then it failed

    def __init__(self, camera_id: int, tile: CameraTile, on_info, on_error=None, **kwargs):
        """on_info(text): progress and state (connecting to the camera ..., talking), on_error(text): an error (None: on_info)"""
        self._camera_id = camera_id
        self._tile = tile
        self._on_info = on_info
        self._on_error = on_error or on_info
        self._streamer: AudioStreamer | None = None
        self._ready = False                     # the camera answered (talk.ready)
        self._was_muted = True
        self._owner: ft.Page | None = None       # the page while talking: the streamer's thread hands its messages over to it
        super().__init__(ft.Icons.MIC_OFF, tooltip=t("common.talk"), selected=False, on_click=self._clicked, **kwargs)

    def is_talking(self) -> bool:
        return self._streamer is not None

    async def start(self):
        if self._streamer is not None:
            return
        self._owner = self.page
        self._was_muted = self._tile.is_muted()
        self._tile.set_muted(True)
        self._streamer = AudioStreamer(uri=Hub.camera_talk_uri(self._camera_id), token=Hub.access_token,
                                       cert=Hub.server_cert, on_message=self._on_streamer_message)
        try:
            self._streamer.attach(self._owner)
            await self._streamer.start()
        except Exception as e:
            logger.error(f"push-to-talk: the microphone did not start {repr(e)}")
            await self._end(self._streamer.stop())
            self._on_info("")
            self._on_error("the microphone did not start")
            return
        self._ready = False
        self._on_info("connecting to the camera ...")
        self._show()
        self._owner.run_task(self._connect_timeout, self._streamer)

    async def _connect_timeout(self, streamer: AudioStreamer):
        """the streamer keeps retrying a hub that does not answer: after CONNECT_SECONDS talking stops and the error shows"""
        await asyncio.sleep(self.CONNECT_SECONDS)
        if self._streamer is streamer and not self._ready:
            await self._end(streamer.stop())
            self._on_info("")
            self._on_error("the camera did not answer")

    async def stop(self):
        """mic off, the audio recorded so far still goes to the camera"""
        if self._streamer is not None:
            await self._end(self._streamer.finish(self.FINISH_SECONDS))
            self._on_info("")

    def will_unmount(self):
        if self._streamer is not None and self._owner is not None:
            self._owner.run_task(self.stop)

    async def _clicked(self, e):
        await (self.stop() if self._streamer is not None else self.start())

    async def _end(self, ending):
        """the streamer goes (ending: its stop() or finish()), the camera's sound as it was before"""
        self._streamer = None
        self._show()
        await ending
        self._tile.set_muted(self._was_muted)

    def _on_streamer_message(self, message: dict):
        """from the streamer's thread"""
        if self._owner is not None:
            self._owner.run_task(self._on_message, message)

    async def _on_message(self, message: dict):
        kind = message.get("type")
        if kind == "talk.ready":
            self._ready = True
            self._on_info("talking")
        elif kind in ("error", "mic.off") and self._streamer is not None:
            await self._end(self._streamer.stop())      # the hub closed (or the mic is off): no reconnects
            self._on_info("")
            self._on_error(message.get("text") or "talking stopped")

    def _show(self):
        talking = self._streamer is not None
        # like the mic button of the chat bar: crossed mic when off, the regular mic in the selected colour (primary) when on
        self.icon = ft.Icons.MIC if talking else ft.Icons.MIC_OFF
        self.selected = talking
        self.tooltip = "Stop talking" if talking else "Talk"
        try:
            self.update()
        except RuntimeError:
            pass    # not on a page (any more)
