"""remote pictures loaded by Flutter crash the Linux full desktop client: favicons of a web search's sources
(BubbleActions) and markdown images. small tests, no window: the controls are never on a page, update() is counted and
the background thread runs inline"""
import flet as ft
import pytest

from rueckgrat_client.common import remote_images as remote_images_module
from rueckgrat_client.common.remote_images import RemoteImages, remote_images
from app.ui.widgets.bubbles import BubbleActions
from app.ui.widgets.markdown_blocks import MarkdownBlocks

ICO = bytes([0x00, 0x00, 0x01, 0x00]) + b"rest"
PNG = bytes([0x89]) + b"PNG" + bytes([0x0D, 0x0A, 0x1A, 0x0A]) + b"rest"


class Response:
    def __init__(self, status=200, body=ICO, headers=None):
        self.status_code, self.body, self.headers = status, body, headers or {}
    def __enter__(self):
        return self
    def __exit__(self, *a):
        return False
    def iter_content(self, size):
        for start in range(0, len(self.body), size):
            yield self.body[start:start + size]


@pytest.fixture(autouse=True)
def empty_cache():
    remote_images.clear()
    yield
    remote_images.clear()


@pytest.fixture(autouse=True)
def inline_thread(monkeypatch):
    """no page in these tests: the background thread set_sources starts runs right away"""
    def start(self):
        if self._mounted and self._pending_favicons and not self._loading:
            self._loading = True
            self._load_favicons()
    monkeypatch.setattr(BubbleActions, "_start_loading", start)


@pytest.fixture
def shown(monkeypatch):
    updates = []
    monkeypatch.setattr(ft.IconButton, "update", lambda self: updates.append(self))
    return updates


def sources(*urls):
    return [{"url": url, "title": url} for url in urls]


def source_buttons(row):
    return [c for c in row.controls if c.data == "source"]


def mount(row):
    """the row comes on the page, its background thread runs right away"""
    row._mounted = True
    if row._pending_favicons:
        row._load_favicons()


def test_ico_is_a_picture(monkeypatch):
    monkeypatch.setattr(remote_images_module.requests, "get", lambda url, timeout, stream, headers=None: Response(body=ICO))
    assert RemoteImages().get("https://github.com/favicon.ico") == ICO


def test_html_is_not_a_picture(monkeypatch):
    monkeypatch.setattr(remote_images_module.requests, "get", lambda url, timeout, stream, headers=None: Response(status=403, body=b"<!DOCTYPE html>"))
    assert RemoteImages().get("https://shop.example/favicon.ico") is None


def test_sources_before_mount_start_with_the_globe_and_load_on_mount(monkeypatch, shown):
    calls = []
    monkeypatch.setattr(RemoteImages, "_download", lambda self, url: calls.append(url) or ICO)
    row = BubbleActions()
    row.set_sources(sources("https://github.com/tanzfisch/Rueckgrat/issues/267", "https://www.amazon.com/dp/1"))
    buttons = source_buttons(row)
    assert all(isinstance(b.icon, ft.Icon) for b in buttons) and calls == []
    mount(row)
    assert calls == ["https://github.com/favicon.ico", "https://www.amazon.com/favicon.ico"]
    assert all(isinstance(b.icon, ft.Image) and b.icon.src == ICO for b in buttons)
    assert len(shown) == 2


def test_sources_after_mount_load_right_away(monkeypatch, shown):
    monkeypatch.setattr(RemoteImages, "_download", lambda self, url: ICO)
    row = BubbleActions()
    mount(row)
    row.set_sources(sources("https://github.com/a"))
    assert isinstance(source_buttons(row)[0].icon, ft.Image)


def test_cached_favicon_is_shown_without_fetching(monkeypatch, shown):
    calls = []
    monkeypatch.setattr(RemoteImages, "_download", lambda self, url: calls.append(url) or ICO)
    remote_images._remember("https://github.com/favicon.ico", ICO)
    row = BubbleActions()
    row.set_sources(sources("https://github.com/a", "https://github.com/b"))
    assert calls == [] and row._pending_favicons == []
    assert all(isinstance(b.icon, ft.Image) for b in source_buttons(row))


def test_failed_favicon_keeps_the_globe(monkeypatch, shown):
    monkeypatch.setattr(RemoteImages, "_download", lambda self, url: None)
    row = BubbleActions()
    row.set_sources(sources("https://shop.example/a"))
    mount(row)
    assert isinstance(source_buttons(row)[0].icon, ft.Icon) and shown == []


def test_unmounted_row_is_not_updated(monkeypatch, shown):
    monkeypatch.setattr(RemoteImages, "_download", lambda self, url: ICO)
    row = BubbleActions()
    row.set_sources(sources("https://github.com/a"))
    row._load_favicons()                    # never mounted
    assert shown == []
    row._mounted = True
    row.set_sources(sources("https://amazon.example/a"))     # loads while shown
    assert len(shown) == 1
    shown.clear()
    row._mounted = False
    row.set_sources(sources("https://mitre.example/a"))      # left the page before these load
    row._load_favicons()
    assert shown == []


def test_no_favicon_image_has_a_url_src(monkeypatch):
    monkeypatch.setattr(RemoteImages, "_download", lambda self, url: ICO)
    row = BubbleActions()
    row.set_sources(sources("https://github.com/a", "ftp://x/y", "not a url"))
    mount(row)
    for button in source_buttons(row):
        if isinstance(button.icon, ft.Image):
            assert isinstance(button.icon.src, bytes)


def md_values(blocks):
    found = []
    def walk(control):
        if isinstance(control, ft.Markdown):
            found.append(control.value)
        for child in getattr(control, "controls", None) or []:
            walk(child)
        content = getattr(control, "content", None)
        if content is not None:
            walk(content)
    walk(blocks)
    return found


def test_markdown_remote_image_becomes_a_link():
    blocks = MarkdownBlocks("#ffffff", "look ![pic](https://example.com/a.png) and ![](http://example.com/b.png)")
    text = "\n".join(md_values(blocks))
    assert "![" not in text
    assert "[pic](https://example.com/a.png)" in text and "[http://example.com/b.png](http://example.com/b.png)" in text


def test_markdown_local_image_and_code_stay():
    bt = chr(96)
    blocks = MarkdownBlocks("#ffffff", "![local](pic.png) " + bt + "![a](https://x.com/a.png)" + bt)
    text = "\n".join(md_values(blocks))
    assert "![local](pic.png)" in text and bt + "![a](https://x.com/a.png)" + bt in text
    code = MarkdownBlocks("#ffffff", bt * 3 + chr(92) + "n![a](https://x.com/a.png)" + chr(92) + "n" + bt * 3)
    assert any("![a](https://x.com/a.png)" in v for v in md_values(code))


def _png(mode, size=(1400, 1800)):
    import io
    from PIL import Image
    image = Image.effect_noise(size, 80).convert("L")
    if mode == "RGBA":
        image = image.convert("RGBA")
        image.putalpha(128)
    elif mode == "P":
        image = image.convert("P")
    out = io.BytesIO()
    image.save(out, "PNG", compress_level=0)
    return out.getvalue()


def test_browser_headers_are_sent(monkeypatch):
    seen = {}
    def get(url, timeout, stream, headers=None):
        seen.update(headers or {})
        return Response(body=PNG)
    monkeypatch.setattr(remote_images_module.requests, "get", get)
    RemoteImages()._download("https://shop.example/a.png")
    assert "Mozilla" in seen["User-Agent"] and "python-requests" not in seen["User-Agent"]
    assert seen["Accept"].startswith("image/")


def test_download_cap_is_10_mb(monkeypatch):
    from rueckgrat_client.common.remote_images import MAX_BYTES
    assert MAX_BYTES == 10 * 1024 * 1024
    big = Response(body=PNG, headers={"Content-Length": str(MAX_BYTES + 1)})
    monkeypatch.setattr(remote_images_module.requests, "get", lambda url, timeout, stream, headers=None: big)
    assert RemoteImages()._download("https://shop.example/big.png") is None


@pytest.mark.parametrize("mode", ["RGB", "RGBA", "P"])
def test_big_png_is_shrunk_to_a_small_jpeg(monkeypatch, mode):
    from rueckgrat_client.common.remote_images import MAX_CACHED_BYTES, THUMBNAIL_SIZE
    import io
    from PIL import Image
    body = _png(mode)
    assert len(body) > MAX_CACHED_BYTES
    monkeypatch.setattr(remote_images_module.requests, "get", lambda url, timeout, stream, headers=None: Response(body=body))
    picture = RemoteImages().get("https://shop.example/big.png")
    assert picture[:3] == bytes([0xFF, 0xD8, 0xFF]) and len(picture) < MAX_CACHED_BYTES
    image = Image.open(io.BytesIO(picture))
    assert image.mode == "RGB" and max(image.size) <= THUMBNAIL_SIZE


def test_big_picture_without_pillow_is_kept(monkeypatch):
    import builtins
    from rueckgrat_client.common.remote_images import MAX_CACHED_BYTES
    body = _png("RGB")
    real_import = builtins.__import__
    def no_pil(name, *args, **kwargs):
        if name == "PIL":
            raise ImportError("no Pillow")
        return real_import(name, *args, **kwargs)
    monkeypatch.setattr(builtins, "__import__", no_pil)
    monkeypatch.setattr(remote_images_module.requests, "get", lambda url, timeout, stream, headers=None: Response(body=body))
    assert RemoteImages().get("https://shop.example/big.png") == body and len(body) > MAX_CACHED_BYTES


def test_small_picture_is_not_changed(monkeypatch):
    monkeypatch.setattr(remote_images_module.requests, "get", lambda url, timeout, stream, headers=None: Response(body=PNG))
    assert RemoteImages().get("https://shop.example/a.png") == PNG
