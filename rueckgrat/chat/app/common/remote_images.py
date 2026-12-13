"""pictures from the web (product pictures of a price ranking, the favicons of a web search's sources), fetched in Python.
they are never given to Flutter as a url: on the Linux full desktop client loading an https image there crashes it"""
import io
import requests

from app.common import get_logger
logger = get_logger()

TIMEOUT = 10                        # seconds for one picture
MAX_BYTES = 10 * 1024 * 1024        # a bigger download is no product picture
MAX_CACHED_BYTES = 2 * 1024 * 1024  # a bigger picture is shrunk to a thumbnail before it is kept
THUMBNAIL_SIZE = 288                 # px, the longest side of that thumbnail (the podium shows 72 px)
MAX_CACHED = 32                     # pictures kept for this session, the oldest goes first
# some shops answer 403 to the default python-requests user agent
HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36",
    "Accept": "image/*,*/*;q=0.8",
}


class RemoteImages:
    """downloads pictures with a timeout and a size cap, keeps only what Flutter can decode, shrinks big ones, and caches them"""
    def __init__(self):
        self._cache: dict[str, bytes] = {}      # url -> picture

    def cached(self, url: str) -> bytes | None:
        return self._cache.get(url)

    def get(self, url: str) -> bytes | None:
        """the picture of url, from the cache or downloaded. None if it does not load or is no picture"""
        picture = self.cached(url)
        if picture is None:
            picture = self._download(url)
            if picture:
                self._remember(url, picture)
        return picture

    def clear(self):
        self._cache.clear()

    def size(self) -> int:
        return len(self._cache)

    def _remember(self, url: str, picture: bytes):
        self._cache[url] = picture
        while len(self._cache) > MAX_CACHED:
            del self._cache[next(iter(self._cache))]

    def _download(self, url: str) -> bytes | None:
        """the bytes of a picture, read up to MAX_BYTES, a big one shrunk. None if it is not a 2xx picture or fails"""
        try:
            with requests.get(url, timeout=TIMEOUT, stream=True, headers=HEADERS) as response:
                if not 200 <= response.status_code < 300:
                    return None
                length = response.headers.get("Content-Length")
                if length and length.isdigit() and int(length) > MAX_BYTES:
                    return None
                data = bytearray()
                for chunk in response.iter_content(64 * 1024):
                    data.extend(chunk)
                    if len(data) > MAX_BYTES:
                        return None
            picture = bytes(data)
            if not self._is_picture(picture):
                return None
            if len(picture) > MAX_CACHED_BYTES and not self._is_icon(picture):
                picture = self._thumbnail(picture) or picture
            return picture
        except Exception as ex:
            logger.debug(f"picture {url} not loaded: {ex}")
            return None

    def _thumbnail(self, picture: bytes) -> bytes | None:
        """a JPEG of at most THUMBNAIL_SIZE px, transparency on white. None without Pillow or if it can not be decoded,
        then the picture is kept as it is"""
        try:
            from PIL import Image
        except ImportError:
            logger.debug("Pillow is not installed: big pictures are not shrunk")
            return None
        try:
            with Image.open(io.BytesIO(picture)) as image:
                image.load()
                if image.mode in ("RGBA", "LA", "PA") or (image.mode == "P" and "transparency" in image.info):
                    rgba = image.convert("RGBA")
                    flat = Image.new("RGB", rgba.size, (255, 255, 255))
                    flat.paste(rgba, mask=rgba.getchannel("A"))
                    image = flat
                else:
                    image = image.convert("RGB")
                image.thumbnail((THUMBNAIL_SIZE, THUMBNAIL_SIZE))
                out = io.BytesIO()
                image.save(out, "JPEG", quality=85)
            return out.getvalue()
        except Exception as ex:
            logger.debug(f"picture not shrunk: {ex}")
            return None

    def _is_icon(self, data: bytes) -> bool:
        return data.startswith(bytes([0x00, 0x00, 0x01, 0x00]))

    def _is_picture(self, data: bytes) -> bool:
        """a format Flutter decodes (png, jpeg, gif, bmp, webp, ico), not an html error page or an svg"""
        return (data.startswith((bytes([0x89]) + b"PNG" + bytes([0x0D, 0x0A, 0x1A, 0x0A]), bytes([0xFF, 0xD8, 0xFF]),
                                 b"GIF87a", b"GIF89a", b"BM"))
                or self._is_icon(data)
                or (data[:4] == b"RIFF" and data[8:12] == b"WEBP"))


remote_images = RemoteImages()      # the pictures loaded in this session, shared by the views that show them
