"""#323 offline library search: reference book routing, batched /search requests, Xapian punctuation, /suggest hits,
content tables in Library.page_text and the shorter-query fallback of WebsearchTool._library_answers"""
from urllib.parse import parse_qs, urlparse

import pytest
import requests

import app.tasks  # noqa: F401 (import order: app.tools imported first hits a circular import)
from app.tools.websearch_tool import WebsearchTool
from app.utils.library import Library, SEARCH_BOOKS_PER_REQUEST

BASE = "http://library.test"


def _catalog(books):
    entries = "".join(
        f'<entry><name>{name}</name><title>{title}</title><language>{lang}</language><articleCount>{n}</articleCount>'
        f'<link type="text/html" href="/content/{book_id}"/></entry>'
        for book_id, name, title, lang, n in books)
    return f'<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">{entries}</feed>'


DEVDOCS = ["cpp", "c", "python", "cmake", "docker", "rust", "gcc", "qt", "bash"]
BOOKS = [(f"devdocs_en_{d}_2026-10", f"devdocs_en_{d}", f"{d.upper() if d in ('cpp', 'c', 'qt') else d.capitalize()} Docs", "eng", 100)
         for d in DEVDOCS]
BOOKS[0] = ("devdocs_en_cpp_2026-10", "devdocs_en_cpp", "C++ Docs", "eng", 100)
BOOKS += [(f"other_en_{i}_2026-10", f"other_en_{i}", f"Other {i}", "eng", 10) for i in range(300)]
BOOKS += [("wikipedia_en_all_maxi_2026-02", "wikipedia_en_all_maxi", "Wikipedia", "eng", 6000000),
          ("ted_mul_2026-09", "ted_mul", "TED", "eng,spa,fra", 10)]


def _rss(items):
    body = "".join(f"<item><title>{t}</title><link>/content/{b}/{p}</link><book><title>{b}</title></book></item>"
                   for b, t, p in items)
    return f'<?xml version="1.0"?><rss version="2.0"><channel>{body}</channel></rss>'


class Response:
    def __init__(self, content, status_code=200):
        self.content = content.encode() if isinstance(content, str) else content
        self.status_code = status_code
        self.text = content if isinstance(content, str) else ""


class FakeKiwix:
    """records requests. fail_over: /search requests naming more than this many books answer 500 (as NOMAD's kiwix-serve
    does for many book selections). results: book id -> [(title, path)] full text hits"""

    def __init__(self, results=None, suggestions=None, fail_over=None, unreachable=False, search_unreachable=False):
        self.results = results or {}
        self.suggestions = suggestions or {}
        self.fail_over = fail_over
        self.unreachable = unreachable
        self.search_unreachable = search_unreachable
        self.searches = []
        self.suggests = []

    def __call__(self, url, params=None, timeout=None):
        if params:
            url = requests.Request("GET", url, params=params).prepare().url
        parsed = urlparse(url)
        if self.unreachable:
            raise requests.ConnectionError("down")
        if parsed.path == "/catalog/v2/entries":
            return Response(_catalog(BOOKS))
        query = parse_qs(parsed.query)
        if parsed.path == "/suggest":
            book, term = query["content"][0], query["term"][0]
            self.suggests.append((book, term))
            found = self.suggestions.get((book, term.lower()), [])
            return Response("[" + ",".join(f'{{"kind": "path", "value": "{t}", "path": "{p}"}}' for t, p in found) + "]")
        if parsed.path == "/search":
            books = query.get("books.name", [])
            self.searches.append((query["pattern"][0], books, len(parsed.query)))
            if self.search_unreachable:
                raise requests.ConnectionError("down")
            if self.fail_over is not None and len(books) > self.fail_over:
                return Response("<html><title>Internal Server Error</title></html>", 500)
            items = [(b, t, p) for b in books for t, p in self.results.get(b, [])]
            return Response(_rss(items))
        if parsed.path.startswith("/raw/"):
            return Response(self.results.get("html", {}).get(parsed.path, "<html><body><p>page</p></body></html>"))
        return Response("", 404)


def test_reference_books_are_routed_by_name_and_alias():
    books = Library.catalog_books(_catalog(BOOKS))
    titles = lambda q: [b["title"] for b in Library.reference_books(books, q)]
    assert titles("std::vector") == ["C++ Docs"]
    assert titles("std::Vector") == ["C++ Docs"]
    assert "C++ Docs" in titles("how do I sort a vector in C++")
    assert titles("python list comprehension") == ["Python Docs"]
    assert titles("cmake target_link_libraries") == ["Cmake Docs"]
    assert titles("what is photosynthesis") == []
    assert titles("vitamin c") == []


def test_search_pattern_drops_xapian_operators():
    assert Library.search_pattern("std::vector") == "std vector"
    assert Library.search_pattern("std::Vector") == "std Vector"
    assert Library.search_pattern("C++ vector") == "C++ vector"
    assert Library.search_pattern("node.js streams") == "node js streams"
    assert Library.search_pattern("vector<int>") == "vector int"


def test_search_names_few_books_per_request_with_300_books():
    kiwix = FakeKiwix(results={"other_en_5_2026-10": [("Photosynthesis", "p")]})
    hits = Library(BASE, kiwix).search("what is photosynthesis", "en", 12)
    assert len(kiwix.searches) > 1
    for pattern, books, chars in kiwix.searches:
        assert len(books) <= SEARCH_BOOKS_PER_REQUEST
        assert chars < 6000
    searched = {b for _, books, _ in kiwix.searches for b in books}
    assert "ted_mul_2026-09" not in searched            # the English books only
    assert len(searched) == len([b for b in BOOKS if b[3] == "eng"])
    assert [h["title"] for h in hits] == ["Photosynthesis"]


def test_failed_search_batch_is_split_and_retried():
    kiwix = FakeKiwix(results={"other_en_7_2026-10": [("Hit", "h")]}, fail_over=5)
    hits = Library(BASE, kiwix).search("something", "en", 12)
    assert [h["title"] for h in hits] == ["Hit"]
    assert any(len(books) > 5 for _, books, _ in kiwix.searches)


def test_unreachable_library_is_not_retried_in_halves():
    kiwix = FakeKiwix(search_unreachable=True)
    assert Library(BASE, kiwix).search("something", "en", 12) == []


def test_std_vector_finds_cpp_docs_by_suggest_and_search():
    cpp = "devdocs_en_cpp_2026-10"
    kiwix = FakeKiwix(
        results={cpp: [("std::vector::vector", "container/vector/vector"), ("std::vector", "container/vector")],
                 "wikipedia_en_all_maxi_2026-02": [("Sequence container (C++)", "Sequence_container_(C++)")]},
        suggestions={(cpp, "std::vector"): [("std::vector::vector", "container/vector/vector"), ("std::vector", "container/vector")],
                     (cpp, "vector"): [("vector", "header/vector"), ("std::vector", "container/vector")]})
    hits = Library(BASE, kiwix).search("std::Vector", "en", 12)
    paths = [h["path"] for h in hits if h["book_id"] == cpp]
    assert paths[0] == "container/vector"                 # the exact title std::vector first
    assert "header/vector" in paths
    assert hits[0]["book_id"] == cpp                      # not drowned by the other books
    assert (cpp, "vector") in [(b, t.lower()) for b, t in kiwix.suggests]
    assert all(pattern == "std Vector" for pattern, books, _ in kiwix.searches)
    # the other books are searched without the C++ book, which was searched on its own
    assert all(cpp not in books for _, books, _ in kiwix.searches if len(books) > 1)
    urls = [h["url"] for h in hits]
    assert len(urls) == len(set(urls))


CPP_HEADER = """<html><body><main><h1>Standard library header &lt;vector&gt;</h1>
<p>This header is part of the containers library.</p>
<table class="t-dsc-begin">
<tr><td colspan="2"><h3>Classes</h3></td></tr>
<tr class="t-dsc"><td><div>vector</div></td><td>resizable contiguous array <br> (class template)</td></tr>
<tr class="t-dsc"><td><div>vector&lt;bool&gt;</div></td><td>space-efficient dynamic bitset</td></tr>
</table>
<h3>Synopsis</h3><pre>namespace std { template&lt;class T&gt; class vector; }</pre>
</main></body></html>"""

WIKI = """<html><body><div class="mw-parser-output">
<table class="infobox"><tr><th>Photosynthesis</th></tr><tr><td>Infobox secret</td></tr></table>
<p>Photosynthesis is a process used by plants.</p>
<table class="wikitable"><tr><th>Stage</th><th>Product</th></tr><tr><td>Light</td><td>ATP</td></tr></table>
<table class="navbox"><tr><td>Navbox secret</td></tr></table>
<h2>Overview</h2><p>More text.</p>
</div></body></html>"""


def test_page_text_keeps_content_tables():
    text = Library.page_text(CPP_HEADER, 8000)
    assert "vector | resizable contiguous array (class template)" in text
    assert "vector<bool> | space-efficient dynamic bitset" in text
    assert text.count("resizable contiguous array") == 1
    assert text.index("Classes") < text.index("resizable") < text.index("Synopsis")
    assert "namespace std" in text


def test_page_text_still_drops_wikipedia_layout_tables():
    text = Library.page_text(WIKI, 8000)
    assert "Infobox secret" not in text
    assert "Navbox secret" not in text
    assert "Photosynthesis is a process used by plants." in text
    assert "Stage | Product" in text and "Light | ATP" in text
    assert Library.lead_text(WIKI, 1500) == "Photosynthesis is a process used by plants."


class _Tool(WebsearchTool):
    def __init__(self):
        self.searched = []

    def _library_answers_for(self, query, search_query, library, pages):
        self.searched.append(search_query)
        return [{"answer": "found"}] if search_query in ("cmake install", "use cmake install") else []


def test_library_answers_retry_with_shorter_query():
    tool = _Tool()
    assert tool._library_answers("how to use cmake install", None, 6) == [{"answer": "found"}]
    assert tool.searched == ["how to use cmake install", "use cmake install"]


def test_library_answers_do_not_retry_when_answered_or_not_shorter():
    tool = _Tool()
    assert tool._library_answers("cmake install", None, 6) == [{"answer": "found"}]
    assert tool.searched == ["cmake install"]
    tool = _Tool()
    assert tool._library_answers("nothing useful", None, 6) == []
    assert tool.searched == ["nothing useful"]



# ---------------------------------------------------------------- Meilisearch on the NOMAD host (#323)

MEILI = "http://library.test:8600"
CPP = "devdocs_en_cpp_2026-10"
WIKI_BOOK = "wikipedia_en_all_maxi_2026-02"


class MeiliResponse:
    def __init__(self, hits, status_code=200):
        self._hits = hits
        self.status_code = status_code

    def json(self):
        return {"hits": self._hits}


class FakeMeili:
    """records POST /indexes/kiwix/search. hits: Meilisearch documents"""

    def __init__(self, hits=None, error=None, status_code=200):
        self.hits = hits or []
        self.error = error
        self.status_code = status_code
        self.requests = []

    def __call__(self, url, json=None, timeout=None):
        self.requests.append((url, json))
        if self.error is not None:
            raise self.error
        return MeiliResponse(self.hits, self.status_code)


def _doc(book_id, title, path, book_title="C++ Docs"):
    return {"book_id": book_id, "book_title": book_title, "path": path, "title": title, "headings": ""}


def test_meilisearch_url_is_the_library_host_on_port_8600():
    assert Library("http://192.168.2.158:8090").meilisearch_url() == MEILI.replace("library.test", "192.168.2.158")
    assert Library("http://192.168.2.158:8090", meilisearch_port=8700).meilisearch_url() == "http://192.168.2.158:8700"


def test_meilisearch_hits_map_to_kiwix_urls_and_come_first():
    kiwix = FakeKiwix()
    meili = FakeMeili([_doc(CPP, "std::vector", "container/vector"), _doc(CPP, "std::vector::push_back", "container/vector/push_back")])
    hits = Library(BASE, kiwix, meili).search("std::vector push_back", "en", 2)
    assert meili.requests == [(f"{MEILI}/indexes/kiwix/search", {"q": "std::vector push_back", "limit": 2})]
    assert hits == [
        {"title": "std::vector", "book_id": CPP, "book": "C++ Docs", "path": "container/vector",
         "url": f"{BASE}/content/{CPP}/container/vector"},
        {"title": "std::vector::push_back", "book_id": CPP, "book": "C++ Docs", "path": "container/vector/push_back",
         "url": f"{BASE}/content/{CPP}/container/vector/push_back"},
    ]
    assert kiwix.searches == [] and kiwix.suggests == []      # enough Meilisearch hits: kiwix-serve is not searched


def test_meilisearch_hits_are_supplemented_by_kiwix_without_duplicates():
    kiwix = FakeKiwix(results={CPP: [("std::vector", "container/vector")],
                              WIKI_BOOK: [("Sequence container (C++)", "Sequence_container_(C++)"),
                                          ("Vector (C++)", "Vector_(C%2B%2B)")]})
    meili = FakeMeili([_doc(CPP, "std::vector", "container/vector"),
                       _doc(WIKI_BOOK, "Sequence container (C++)", "Sequence_container_(C++)", "Wikipedia")])
    hits = Library(BASE, kiwix, meili).search("std::vector", "en", 5)
    assert [(h["book_id"], h["title"]) for h in hits] == [
        (CPP, "std::vector"), (WIKI_BOOK, "Sequence container (C++)"), (WIKI_BOOK, "Vector (C++)")]
    assert kiwix.searches                                   # fewer than 5 Meilisearch hits: kiwix-serve supplements


@pytest.mark.parametrize("meili", [
    FakeMeili(error=requests.ConnectionError("down")),
    FakeMeili(error=requests.ReadTimeout("slow")),
    FakeMeili(status_code=404),                              # no index "kiwix"
    FakeMeili(status_code=500),
])
def test_meilisearch_failure_falls_back_to_kiwix_and_pauses_meilisearch(meili):
    kiwix = FakeKiwix(results={WIKI_BOOK: [("Photosynthesis", "Photosynthesis")]})
    library = Library(BASE, kiwix, meili)
    expected = Library(BASE, FakeKiwix(results={WIKI_BOOK: [("Photosynthesis", "Photosynthesis")]})).search(
        "what is photosynthesis", "en", 12)
    assert library.search("what is photosynthesis", "en", 12) == expected
    assert [h["title"] for h in expected] == ["Photosynthesis"]
    library.search("what is photosynthesis", "en", 12)
    assert len(meili.requests) == 1                           # failed: not asked again during the pause


def test_kiwix_only_when_meilisearch_is_not_there(monkeypatch):
    asked = []
    def down(*a, **k):
        asked.append(a[0])
        raise requests.ConnectionError("down")
    kiwix = FakeKiwix(results={WIKI_BOOK: [("Photosynthesis", "Photosynthesis")]})
    hits = Library(BASE, kiwix, down).search("what is photosynthesis", "en", 12)
    assert [h["title"] for h in hits] == ["Photosynthesis"]
    assert asked == [f"{MEILI}/indexes/kiwix/search"]
