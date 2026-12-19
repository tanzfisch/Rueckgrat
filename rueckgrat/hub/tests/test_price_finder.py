"""price finder reads shop pages only: a page that could not be read is tried once more, then skipped, the search
engine's snippet (which can mix in other shops' prices) never becomes a finding.
run from rueckgrat/hub (pytest.ini). no network, no docker, no model calls.
"""
import app.tasks  # noqa: F401 (import order: app.tools imported first hits a circular import)
from app.tools import price_finder_tool
from app.tools.price_finder_tool import PriceFinderTool

SHOP = "https://onlinemeats.co.nz/products/half-christmas-champagne-ham"
OTHER = "https://mandmmasterbutchers.co.nz/MMSite/product/manuka-smoked-half-cob-ham-4-5kg-5kg/"
PAGE = {"text": "Half Swiss Deli NZ Pork Champagne Ham (4kg-5kg) $98.95", "images": [], "url": SHOP,
        "product": {"name": "Half Swiss Deli NZ Pork Champagne Ham (4kg-5kg)", "price": "98.95", "currency": "NZD",
                    "image": "https://onlinemeats.co.nz/cdn/shop/files/ham.jpg"}}
# a garbled snippet like the one that made "Manuka Smoked Half COB Ham" at $15.90 a find of onlinemeats
RESULT = {"title": "Traditional Champagne Ham | Online MeatsManuka Smoked Half COB Ham 4.5kg -5kg",
          "url": SHOP, "snippet": "best value is country pride shaved leg ham at Pak'nSave for $15.90"}


def _tool(monkeypatch, pages):
    """a PriceFinderTool whose _extract_page answers from pages (url -> list of answers, one per call) and counts calls"""
    tool = PriceFinderTool.__new__(PriceFinderTool)
    tool.db, tool._user_id = None, None      # no user: the answer finding takes clock.DEFAULT_TIMEZONE
    calls = {}

    def extract(url):
        answers = pages[url]
        calls[url] = calls.get(url, 0) + 1
        return answers.pop(0) if len(answers) > 1 else answers[0]

    monkeypatch.setattr(tool, "_extract_page", extract)
    return tool, calls


def test_readable_page_gives_its_text_and_image():
    information, url, image = PriceFinderTool._information(RESULT, PAGE)
    assert url == SHOP
    assert image == PAGE["product"]["image"]
    assert "$98.95" in information and "PRODUCT DATA OF THE PAGE" in information


def test_unreadable_page_does_not_fall_back_to_the_snippet():
    assert PriceFinderTool._information(RESULT, None) is None


def test_page_is_read_once_more_after_a_failed_try(monkeypatch):
    tool, calls = _tool(monkeypatch, {SHOP: [None, PAGE]})
    assert tool._read_page(SHOP) == PAGE
    assert calls[SHOP] == 2


def test_readable_page_is_read_only_once(monkeypatch):
    tool, calls = _tool(monkeypatch, {SHOP: [PAGE]})
    assert tool._read_page(SHOP) == PAGE
    assert calls[SHOP] == 1


class _OfferTask:
    """stands in for FindOfferTask: answers with the offer the test gives for the page's information"""
    seen = []

    def __init__(self, question, information, infrastructure, timezone=None):
        self.information = information
        _OfferTask.seen.append(information)

    def offers(self):
        if "$15.90" in self.information:
            return [{"title": "Manuka Smoked Half COB Ham", "price": 15.9, "currency": "NZD", "match": 8, "note": ""}]
        return [{"title": "Half Swiss Deli NZ Pork Champagne Ham (4kg-5kg)", "price": 98.95, "currency": "NZD", "match": 8, "note": ""}]


def _findings(monkeypatch, pages, results):
    tool, calls = _tool(monkeypatch, pages)
    tool.infrastructure = None
    monkeypatch.setattr(tool, "_web_search", lambda query, n: results)
    monkeypatch.setattr(tool, "add_sub_task", lambda task: None)
    monkeypatch.setattr(tool, "wait_for", lambda tasks: None)
    monkeypatch.setattr(tool, "_site", lambda url: url.split("/")[2])
    monkeypatch.setattr(price_finder_tool, "FindOfferTask", _OfferTask)
    _OfferTask.seen = []
    return tool._findings("5kg ham NZ", "5kg ham NZ price"), calls


def test_page_unreadable_twice_is_skipped_and_the_others_stay(monkeypatch):
    other_page = {**PAGE, "url": OTHER, "text": "Manuka Smoked Half COB Ham 4.5kg -5kg $99.00"}
    other = {"title": "Manuka Smoked Half COB Ham 4.5kg -5kg", "url": OTHER, "snippet": "$99.00"}
    findings, calls = _findings(monkeypatch, {SHOP: [None], OTHER: [other_page]}, [RESULT, other])
    assert calls[SHOP] == 2
    assert [f["url"] for f in findings] == [OTHER]
    assert not any("$15.90" in text for text in _OfferTask.seen)


def test_page_read_on_the_retry_becomes_a_finding_with_its_image(monkeypatch):
    findings, calls = _findings(monkeypatch, {SHOP: [None, PAGE]}, [RESULT])
    assert calls[SHOP] == 2
    assert [(f["price"], f["image"]) for f in findings] == [(98.95, PAGE["product"]["image"])]
