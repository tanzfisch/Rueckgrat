import asyncio
import time
from collections import OrderedDict


class CameraClipCache:
    """#273 the clips of the events the timeline plays back (an event's frames: 5 a second (#302, before: one) from PRE_ROLL seconds before
    its start to POST_ROLL seconds after its end), kept small: the frame lists of the last MAX_CLIPS events and the
    pictures of the last MAX_IMAGES frames, so scrubbing back and forth asks the hub once. what is being fetched is
    remembered (claim_*() is True once for the caller that is to fetch it), what failed is not asked again for
    RETRY_SECONDS. a long event's clip grows while it goes on (the hub stores it chunk by chunk): a frame list with fewer
    frames than the event has now is fetched again. source (the Hub): get_camera_event_frames(event_id) and
    get_camera_event_frame(event_id, frame_id)"""

    PRE_ROLL = 5.0
    POST_ROLL = 5.0
    MAX_CLIPS = 16
    MAX_IMAGES = 900            # #302 clips have up to 15 frames a second: a minute of one
    RETRY_SECONDS = 5.0

    def __init__(self, source):
        self._source = source
        self._frames: "OrderedDict[int, list[dict]]" = OrderedDict()
        self._images: "OrderedDict[int, bytes]" = OrderedDict()
        self._pending: set[tuple] = set()
        self._failed: dict[tuple, float] = {}

    @staticmethod
    def index_at(frames: list[dict], ts: float) -> int:
        """the frame shown at ts: the latest taken at or before it, the first before the clip's start, -1: no frames"""
        index = -1 if not frames else 0
        for number, frame in enumerate(frames):
            if frame["at"] > ts:
                break
            index = number
        return index

    def frames(self, event_id: int) -> list[dict] | None:
        """the event's frame list [{id, at}], None while it is not loaded"""
        frames = self._frames.get(event_id)
        if frames is not None:
            self._frames.move_to_end(event_id)
        return frames

    def image(self, frame_id: int) -> bytes | None:
        image = self._images.get(frame_id)
        if image is not None:
            self._images.move_to_end(frame_id)
        return image

    def claim_frames(self, event_id: int, count: int | None = None) -> bool:
        """True when the caller is to fetch_frames(): they are neither here (or fewer than count, the frames the event
        has now), nor on their way, nor failed a moment ago"""
        frames = self._frames.get(event_id)
        return (frames is None or (count is not None and len(frames) < count)) and self._claim(("frames", event_id))

    def claim_image(self, frame_id: int) -> bool:
        return frame_id not in self._images and self._claim(("image", frame_id))

    async def fetch_frames(self, event_id: int) -> bool:
        """the event's frame list from the hub (after claim_frames), True when it is here now"""
        frames = await asyncio.to_thread(self._source.get_camera_event_frames, event_id)
        if frames:
            self._frames[event_id] = frames
            while len(self._frames) > self.MAX_CLIPS:
                self._frames.popitem(last=False)
        return self._done(("frames", event_id), bool(frames))

    async def fetch_image(self, event_id: int, frame_id: int) -> bool:
        """the frame's picture from the hub (after claim_image), True when it is here now"""
        image = await asyncio.to_thread(self._source.get_camera_event_frame, event_id, frame_id)
        if image:
            self._images[frame_id] = image
            while len(self._images) > self.MAX_IMAGES:
                self._images.popitem(last=False)
        return self._done(("image", frame_id), bool(image))

    def _claim(self, key: tuple) -> bool:
        if key in self._pending or time.monotonic() - self._failed.get(key, -self.RETRY_SECONDS) < self.RETRY_SECONDS:
            return False
        self._pending.add(key)
        return True

    def _done(self, key: tuple, ok: bool) -> bool:
        self._pending.discard(key)
        if ok:
            self._failed.pop(key, None)
        else:
            self._failed[key] = time.monotonic()
        return ok
