"""price ranking (PriceView): the product pictures are fetched in Python and shown as bytes, never given to Flutter as a
url (an https image loaded by Flutter crashes the Linux full desktop client). small tests, no window: the frames are
never on a page, so their update() is replaced by a counter"""
import flet as ft
import pytest

from app.ui.widgets import price_view
from app.ui.widgets.price_view import PriceView
from rueckgrat_client.common import remote_images as remote_images_module
from rueckgrat_client.common.remote_images import RemoteImages, remote_images, MAX_BYTES, MAX_CACHED

PNG = bytes([0x89]) + b"PNG" + bytes([0x0D, 0x0A, 0x1A, 0x0A]) + b"rest"
JPEG = bytes([0xFF, 0xD8, 0xFF]) + b"rest"


def prices(*images):
    return {"query": "headphones", "findings": [
        {"title": f"find {i}", "price": 10 + i, "currency": "NZD", "shop": "shop", "url": "https://shop.example/p", "image": image}
        for i, image in enumerate(images)]}


def frames(view):
    """the picture frames of the podium, in the order of the findings"""
    found = []
    def walk(control):
        if isinstance(control, ft.Container) and control.height == price_view.IMAGE_SIZE and isinstance(control.content, (ft.Icon, ft.Image)):
            found.append(control)
        for child in getattr(control, "controls", None) or []:
            walk(child)
        if getattr(control, "content", None) is not None and not isinstance(control.content, (ft.Icon, ft.Image)):
            walk(control.content)
    walk(view)
    return found


class Response:
    def __init__(self, status=200, body=PNG, headers=None):
        self.status_code, self.body, self.headers = status, body, headers or {}
        self.read = 0
    def __enter__(self):
        return self
    def __exit__(self, *a):
        return False
    def iter_content(self, size):
        for start in range(0, len(self.body), size):
            chunk = self.body[start:start + size]
            self.read += len(chunk)
            yield chunk


@pytest.fixture(autouse=True)
def empty_cache():
    remote_images.clear()
    yield
    remote_images.clear()


@pytest.fixture
def shown(monkeypatch):
    """counts the frame updates"""
    updates = []
    monkeypatch.setattr(ft.Container, "update", lambda self: updates.append(self))
    return updates


def mounted(view):
    view._mounted = True
    return view


def test_placeholder_before_load_and_no_url_for_flutter():
    view = PriceView(prices("https://shop.example/a.png", "https://shop.example/b.jpg"))
    assert all(isinstance(frame.content, ft.Icon) for frame in frames(view))
    assert [url for url, _ in view._pending_pictures] == ["https://shop.example/b.jpg", "https://shop.example/a.png"]   # podium order: 2nd, 1st


def test_loaded_bytes_go_into_the_image(monkeypatch, shown):
    monkeypatch.setattr(RemoteImages, "_download", lambda self, url: PNG)
    view = mounted(PriceView(prices("https://shop.example/a.png")))
    view._load_pictures()
    image = frames(view)[0].content
    assert isinstance(image, ft.Image) and image.src == PNG
    assert len(shown) == 1


def test_cache_hit_avoids_a_second_fetch(monkeypatch, shown):
    calls = []
    monkeypatch.setattr(RemoteImages, "_download", lambda self, url: calls.append(url) or PNG)
    url = "https://shop.example/a.png"
    mounted(PriceView(prices(url)))._load_pictures()
    again = PriceView(prices(url))
    assert calls == [url]
    assert again._pending_pictures == []
    assert isinstance(frames(again)[0].content, ft.Image)


def test_cache_is_bounded():
    for i in range(MAX_CACHED + 5):
        remote_images._remember(f"https://shop.example/{i}.png", PNG)
    assert remote_images.size() == MAX_CACHED
    assert remote_images.cached("https://shop.example/0.png") is None


def fake_get(monkeypatch, response):
    monkeypatch.setattr(remote_images_module.requests, "get", lambda url, timeout, stream, headers=None: response)
    return response


def test_size_cap_by_header_and_by_reading(monkeypatch):
    view = PriceView(prices())
    big = Response(body=PNG, headers={"Content-Length": str(MAX_BYTES + 1)})
    fake_get(monkeypatch, big)
    assert remote_images._download("https://shop.example/big.png") is None and big.read == 0
    huge = Response(body=PNG + b"x" * (MAX_BYTES + 200_000))
    fake_get(monkeypatch, huge)
    assert remote_images._download("https://shop.example/huge.png") is None
    assert huge.read <= MAX_BYTES + 64 * 1024


def test_good_response_is_the_picture(monkeypatch):
    fake_get(monkeypatch, Response(body=JPEG))
    assert remote_images._download("https://shop.example/a.jpg") == JPEG


@pytest.mark.parametrize("response", [
    Response(status=404, body=PNG),
    Response(body=b"<html>not found</html>"),
    Response(body=b""),
])
def test_error_keeps_the_placeholder(monkeypatch, shown, response):
    fake_get(monkeypatch, response)
    view = mounted(PriceView(prices("https://shop.example/a.png")))
    view._load_pictures()
    assert isinstance(frames(view)[0].content, ft.Icon)
    assert shown == [] and remote_images.size() == 0


def test_network_error_keeps_the_placeholder(monkeypatch, shown):
    def fail(*a, **k):
        raise remote_images_module.requests.ConnectionError("offline")
    monkeypatch.setattr(remote_images_module.requests, "get", fail)
    view = mounted(PriceView(prices("https://shop.example/a.png")))
    view._load_pictures()
    assert isinstance(frames(view)[0].content, ft.Icon) and shown == []


def test_unmounted_view_is_not_updated(monkeypatch, shown):
    monkeypatch.setattr(RemoteImages, "_download", lambda self, url: PNG)
    view = PriceView(prices("https://shop.example/a.png"))      # never mounted
    view._load_pictures()
    assert shown == []
    view = mounted(PriceView(prices("https://shop.example/b.png")))
    view.will_unmount()
    view._load_pictures()
    assert shown == []


def test_no_image_in_the_view_has_a_url_src():
    view = PriceView(prices("https://shop.example/a.png", "http://shop.example/b.jpg", None, "https://shop.example/d.png"))
    images = []
    def walk(control):
        if isinstance(control, ft.Image):
            images.append(control)
        for child in getattr(control, "controls", None) or []:
            walk(child)
        content = getattr(control, "content", None)
        if content is not None:
            walk(content)
    walk(view)
    assert all(not isinstance(image.src, str) or not image.src.startswith(("http://", "https://")) for image in images)
