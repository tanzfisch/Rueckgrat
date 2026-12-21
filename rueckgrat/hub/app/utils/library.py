"""
The offline library: a kiwix-serve (Project NOMAD's Information Library) with its ZIM books (Wikipedia, Q&A sites,
manuals ...). Read only GETs, used when the internet is not there (or an online lookup fails):
  /catalog/v2/entries?count=-1          the books (atom xml)
  /search?books.name=A&books.name=B&pattern=...&format=xml&pageLength=n   full text search, books of ONE language only.
                                          named in requests of at most SEARCH_BOOKS_PER_REQUEST books: kiwix-serve of NOMAD
                                          answers "Internal Server Error" ("Error opening ZIM file") for many selections of
                                          books once it holds ~300 books, a failed request is split in halves and retried
  /suggest?content=<book>&term=...      title suggestions of one book (json)
  /raw/<book>/content/<path>            an article's html
A book is addressed by its id, the last part of its /content/<id> link (e.g. wikipedia_en_top_nopic_2026-06), not by its name.
The hub keeps no book list: the catalog is read when it is needed (one request per search or lookup), kiwix-serve has it at hand.
"""
import json
import re
import time
import xml.etree.ElementTree as ET
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import quote, quote_plus, unquote, urlparse

import requests
from bs4 import BeautifulSoup

from app.common import get_logger
logger = get_logger()

LIBRARY_TIMEOUT = 15            # seconds per request, a search over many books takes a few
ATOM = "{http://www.w3.org/2005/Atom}"
OPENSEARCH = "{http://a9.com/-/spec/opensearch/1.1/}"
# the 2 letter codes the tools get -> the ISO 639-3 codes of the catalog
LANGUAGES = {"en": "eng", "de": "deu", "fr": "fra", "es": "spa", "it": "ita", "pt": "por", "nl": "nld", "ru": "rus",
             "pl": "pol", "sv": "swe", "da": "dan", "no": "nor", "fi": "fin", "ja": "jpn", "zh": "zho", "ko": "kor",
             "ar": "ara", "tr": "tur", "he": "heb", "hi": "hin", "el": "ell", "cs": "ces", "hu": "hun", "ro": "ron",
             "uk": "ukr", "vi": "vie", "id": "ind", "fa": "fas", "th": "tha", "mi": "mri"}
DROPPED = ("script", "style", "noscript", "sup", "figure", "nav", "footer", "header")
# content tables (e.g. the member tables of DevDocs / cppreference pages) are kept, these layout tables are dropped
DROPPED_CLASSES = re.compile(r"^(?:infobox.*|navbox.*|reference.*|mw-editsection|metadata|hatnote|toc|thumb.*|reflist|sidebar.*|noprint"
                            r"|vertical-navbox.*|ambox.*|tmbox.*|ombox.*|cmbox.*|fmbox)$")
SEARCH_BOOKS_PER_REQUEST = 20    # books.name= parameters of one /search request (see the module docstring)
SEARCH_QUERY_CHARS = 6000       # and at most this many characters of query string
MAX_REFERENCE_BOOKS = 3         # reference books (DevDocs ...) searched on their own for one query
TABLE_CELL_SEPARATOR = " | "
MAX_SUGGESTION_TERMS = 3         # /suggest requests per reference book
# Meilisearch next to NOMAD (DEVELOPMENT.md, "Improving offline websearches"): found on its own on the library's host,
# port 8600, index "kiwix". not there: kiwix-serve only, and not asked again for MEILISEARCH_RETRY_SECONDS
MEILISEARCH_PORT = 8600
MEILISEARCH_INDEX = "kiwix"
MEILISEARCH_TIMEOUT = 5         # seconds per search
MEILISEARCH_RETRY_SECONDS = 120
FILLER_WORDS = {"how", "to", "do", "i", "what", "is", "the", "a", "an", "use", "using", "does", "in", "of", "for", "about",
                "explain"}
XAPIAN_OPERATORS = re.compile(r"::|(?<!\w):|:(?!\w)|(?<=\w)\.(?=\w)|[<>()\[\]{}\"*~^]")
DEVDOCS_NAME = re.compile(r"^devdocs_[a-z]{2,3}_(.+)$")
# words of a query that name a reference book whose name is not the word itself: word -> book names (DevDocs slugs)
BOOK_ALIASES = {
    "c++": ("cpp", "gcc"), "cpp": ("cpp", "gcc"), "cplusplus": ("cpp",), "stl": ("cpp",),
    "cmake": ("cmake",), "python3": ("python",), "js": ("javascript",), "javascript": ("javascript",),
    "ts": ("typescript",), "node": ("node",), "nodejs": ("node",), "golang": ("go",), "shell": ("bash",),
    "postgres": ("postgresql",), "man": ("man",), "manpage": ("man",), "manpages": ("man",),
    "opengl": ("opengl",), "mdn": ("dom",),
}
# std:: names a C++ standard library symbol (std::vector), std:: alone as a word does not
STD_SYMBOL = re.compile(r"\bstd::\w")


class LibraryError(Exception):
    """the library is not reachable or answered with an error, the message is for the log and the model"""


class LibraryUnreachable(LibraryError):
    """the library did not answer at all (connection failed or timed out)"""


def language_code(lang: str) -> str:
    """"en" -> "eng", a 3 letter code stays, unknown: "eng" """
    lang = str(lang or "").strip().lower()
    if len(lang) == 3 and lang.isalpha():
        return lang
    return LANGUAGES.get(lang, "eng")


class Library:
    """one kiwix-serve, its books are read from its catalog on each use. http_get: requests.get or a fake with the same signature"""

    def __init__(self, base_url: str, http_get: Callable = requests.get, http_post: Callable = requests.post,
                 meilisearch_port: int = MEILISEARCH_PORT):
        self._base = base_url.rstrip("/")
        self._get = http_get
        self._post = http_post
        self._meilisearch_port = meilisearch_port
        self._meilisearch = self._meilisearch_url(self._base, meilisearch_port)
        self._meilisearch_retry_at = 0.0     # monotonic time, Meilisearch is not asked before it after it failed
        self._meilisearch_failed = False     # the last request failed (logged once, and once when it answers again)

    @staticmethod
    def _meilisearch_url(base_url: str, port: int) -> str:
        """Meilisearch on the library's host, the given port. "" without a host"""
        parsed = urlparse(base_url)
        if not parsed.hostname:
            return ""
        host = f"[{parsed.hostname}]" if ":" in parsed.hostname else parsed.hostname
        return f"{parsed.scheme or 'http'}://{host}:{port}"

    def meilisearch_url(self) -> str:
        return self._meilisearch

    def meilisearch_port(self) -> int:
        return self._meilisearch_port

    def base_url(self) -> str:
        return self._base

    def answers(self, timeout: float) -> bool:
        """the catalog answers with at least one book (one entry asked for, the capability probe)"""
        try:
            resp = self._get(f"{self._base}/catalog/v2/entries", params={"count": "1"}, timeout=timeout)
            return resp.status_code == 200 and ET.fromstring(resp.content).find(f"{ATOM}entry") is not None
        except Exception as e:
            logger.debug(f"library {self._base}: {e!r}")
            return False

    def books(self) -> List[Dict[str, Any]]:
        """the books right now, [{"id", "name", "title", "language", "articles"}] without the duplicates (catalog_books).
        raises LibraryError"""
        return self.catalog_books(self._request("/catalog/v2/entries", {"count": "-1"}).content)

    def content_url(self, book_id: str, path: str) -> str:
        """the page for people, the source link of a result"""
        return f"{self._base}/content/{quote(book_id)}/{quote(path, safe='/')}"

    # ---------------------------------------------------------------- catalog
    @staticmethod
    def catalog_books(xml_text) -> List[Dict[str, Any]]:
        """the books of /catalog/v2/entries. one book in several copies (maxi and nopic of the same name): the one with
        the most articles. raises LibraryError for xml that is no catalog"""
        try:
            root = ET.fromstring(xml_text)
        except ET.ParseError as e:
            raise LibraryError(f"library catalog not readable ({e})")
        books: Dict[str, Dict[str, Any]] = {}
        for entry in root.findall(f"{ATOM}entry"):
            link = next((l.get("href", "") for l in entry.findall(f"{ATOM}link") if l.get("type") == "text/html"), "")
            book_id = link.rstrip("/").rsplit("/", 1)[-1] if link else ""
            if not book_id:
                continue
            try:
                articles = int(entry.findtext(f"{ATOM}articleCount") or 0)
            except ValueError:
                articles = 0
            book = {"id": book_id, "name": entry.findtext(f"{ATOM}name") or book_id, "title": entry.findtext(f"{ATOM}title") or book_id,
                    "language": (entry.findtext(f"{ATOM}language") or "").strip(), "articles": articles}
            known = books.get(book["name"])
            if known is None or book["articles"] > known["articles"]:
                books[book["name"]] = book
        return list(books.values())

    def wikipedia_book(self, lang: str = "en") -> Optional[Dict[str, Any]]:
        """the biggest Wikipedia book in lang (2 or 3 letter code), else the biggest in any language, None without one.
        raises LibraryError"""
        wikis = [b for b in self.books() if b["name"].startswith("wikipedia_")]
        code = language_code(lang)
        own = [b for b in wikis if b["language"] == code]
        pool = own or wikis
        return max(pool, key=lambda b: b["articles"]) if pool else None

    @staticmethod
    def language_groups(books: List[Dict[str, Any]], lang: str = "en") -> List[List[Dict[str, Any]]]:
        """books (books()) by language, kiwix searches only books of one language together: the books of lang alone when
        it has any, else every group (a book with several languages is a group of its own)"""
        groups: Dict[str, List[Dict[str, Any]]] = {}
        for book in books:
            groups.setdefault(book["language"], []).append(book)
        code = language_code(lang)
        if code in groups:
            return [groups[code]]
        return list(groups.values())

    # ---------------------------------------------------------------- reference books
    @staticmethod
    def book_key(book: Dict[str, Any]) -> str:
        """the name a reference book is known by: the DevDocs slug ("cpp" of devdocs_en_cpp), "" for other books"""
        match = DEVDOCS_NAME.match(book["name"])
        return match.group(1).lower() if match else ""

    @classmethod
    def reference_books(cls, books: List[Dict[str, Any]], query: str) -> List[Dict[str, Any]]:
        """the reference books query names, by their name or an alias (c++, cpp, std::vector -> C++ Docs, python ->
        Python Docs), at most MAX_REFERENCE_BOOKS, the longest name first"""
        query = " ".join(query.split())
        lowered = query.lower()
        words = set(re.findall(r"[a-z0-9+#.]+", lowered))
        capitals = set(re.findall(r"(?<![\w#.])[A-Z](?![\w#.])", query))     # "C" in "C pointers", not "c" in "vitamin c"
        words |= {w.strip(".") for w in words}
        wanted: Dict[str, int] = {}
        if STD_SYMBOL.search(lowered):
            wanted["cpp"] = 3
        keyed = [(cls.book_key(b), b) for b in books]
        for key, book in keyed:
            if not key:
                continue
            names = {key, key.replace("-", " "), key.replace("-", "")}
            title = re.sub(r"\s+docs$", "", book["title"].strip().lower())
            if title:
                names.add(title)
            for name in names:
                if not name:
                    continue
                if " " in name or any(c in name for c in "+#."):
                    hit = re.search(r"(?<![\w+#.])" + re.escape(name) + r"(?![\w+#]|\.\w)", lowered) is not None
                elif len(name) == 1:
                    hit = name.upper() in capitals
                else:
                    hit = name in words
                if hit:
                    wanted[key] = max(wanted.get(key, 0), len(name))
        for word in words:
            for key in BOOK_ALIASES.get(word, ()):
                wanted[key] = max(wanted.get(key, 0), len(word))
        matched = [(wanted[key], book) for key, book in keyed if key in wanted]
        matched.sort(key=lambda m: -m[0])
        return [book for _, book in matched[:MAX_REFERENCE_BOOKS]]

    @staticmethod
    def search_pattern(query: str) -> str:
        """query for /search: Xapian reads "::" as a field prefix, "." between word characters and brackets as syntax,
        so they become spaces ("std::vector" -> "std vector", "C++" stays)"""
        return " ".join(XAPIAN_OPERATORS.sub(" ", query).split()) or query.strip()

    @staticmethod
    def suggestion_terms(query: str) -> List[str]:
        """terms for /suggest of a reference book: the query, its words without a leading namespace or filler
        ("std::vector" -> "vector", "how to use cmake target_link_libraries" -> "cmake target_link_libraries"), the query
        first, at most MAX_SUGGESTION_TERMS"""
        terms: List[str] = []
        text = " ".join(query.split()).strip("?!.,")
        words = text.split()
        candidates = [text]
        rest = list(words)
        while rest and rest[0].lower().strip("?,.!:;\"'") in FILLER_WORDS:
            rest = rest[1:]
        if rest and rest != words:
            candidates.append(" ".join(rest))
        for candidate in list(candidates):
            if "::" in candidate:
                candidates.append(candidate.rsplit("::", 1)[-1])
        for candidate in candidates:
            candidate = candidate.strip("?!.,: ")
            if candidate and candidate.lower() not in [t.lower() for t in terms]:
                terms.append(candidate)
        return terms[:MAX_SUGGESTION_TERMS]

    def reference_hits(self, book: Dict[str, Any], query: str, count: int) -> List[Dict[str, Any]]:
        """the hits of one reference book for query: its titles that start like the query or its symbol (/suggest, an
        exact title first), then its full text hits. a failed request is logged and skipped"""
        hits: List[Dict[str, Any]] = []
        wanted = {" ".join(query.split()).lower(), *(t.lower() for t in self.suggestion_terms(query))}
        for term in self.suggestion_terms(query):
            try:
                suggestions = self.suggest(book["id"], term, count)
            except LibraryError as e:
                logger.debug(f"library suggestions {term!r} in {book['id']} failed: {e}")
                continue
            exact = [s for s in suggestions if s["title"].lower() in wanted]
            hits += [self._hit(book, s["title"], book["id"], s["path"]) for s in exact + [s for s in suggestions if s not in exact]]
        hits += self._search_books(self.search_pattern(query), [book], count, split_failed=False)
        return hits

    def _hit(self, book: Dict[str, Any], title: str, book_id: str, path: str) -> Dict[str, Any]:
        return {"title": " ".join(title.split()), "book_id": book_id, "book": book["title"], "path": path,
                "url": self.content_url(book_id, path)}

    # ---------------------------------------------------------------- requests
    def _request(self, path: str, params=None) -> requests.Response:
        try:
            resp = self._get(f"{self._base}{path}", params=params, timeout=LIBRARY_TIMEOUT)
        except Exception as e:
            raise LibraryUnreachable(f"offline library unreachable ({type(e).__name__})")
        if resp.status_code != 200:
            raise LibraryError(f"offline library answered {resp.status_code}")
        return resp

    def search(self, query: str, lang: str = "en", count: int = 10) -> List[Dict[str, Any]]:
        """the Meilisearch hits (meilisearch_hits) first, then the kiwix-serve hits (_kiwix_search) that are not among
        them (same book and path, or same book and title). Meilisearch with count hits or more: kiwix-serve is not
        searched. raises LibraryError when the catalog does not answer"""
        hits = self.meilisearch_hits(query, count)
        if len(hits) >= count:
            return hits
        paths = {(h["book_id"], h["path"]) for h in hits}
        titles = {(h["book_id"], h["title"].lower()) for h in hits}
        for hit in self._kiwix_search(query, lang, count):
            if (hit["book_id"], hit["path"]) not in paths and (hit["book_id"], hit["title"].lower()) not in titles:
                paths.add((hit["book_id"], hit["path"]))
                titles.add((hit["book_id"], hit["title"].lower()))
                hits.append(hit)
        return hits

    # ---------------------------------------------------------------- meilisearch
    def meilisearch_hits(self, query: str, count: int) -> List[Dict[str, Any]]:
        """the hits of the Meilisearch index, [{"title", "book_id", "book", "path", "url"}] like the kiwix-serve hits,
        the url is the article in kiwix-serve. [] when Meilisearch is not there, fails or is in its retry pause"""
        if not self._meilisearch or time.monotonic() < self._meilisearch_retry_at:
            return []
        try:
            resp = self._post(f"{self._meilisearch}/indexes/{MEILISEARCH_INDEX}/search", json={"q": query, "limit": count},
                              timeout=MEILISEARCH_TIMEOUT)
            if resp.status_code != 200:
                raise LibraryError(f"answered {resp.status_code}")
            found = resp.json().get("hits") or []
        except Exception as e:
            self._meilisearch_retry_at = time.monotonic() + MEILISEARCH_RETRY_SECONDS
            if not self._meilisearch_failed:
                logger.info(f"meilisearch {self._meilisearch} not used ({e!r}), offline search uses kiwix-serve only, "
                            f"tried again after {MEILISEARCH_RETRY_SECONDS} s")
            self._meilisearch_failed = True
            return []
        if self._meilisearch_failed:
            logger.info(f"meilisearch {self._meilisearch} answers again")
        self._meilisearch_failed = False
        hits = []
        for item in found if isinstance(found, list) else []:
            if not isinstance(item, dict):
                continue
            book_id, path = str(item.get("book_id") or ""), str(item.get("path") or "")
            title = " ".join(str(item.get("title") or "").split())
            if book_id and path and title:
                hits.append({"title": title, "book_id": book_id, "book": str(item.get("book_title") or book_id),
                             "path": path, "url": self.content_url(book_id, path)})
        return hits

    def _kiwix_search(self, query: str, lang: str = "en", count: int = 10) -> List[Dict[str, Any]]:
        """search over the books of lang (language_groups), [{"title", "book_id", "book", "path", "url"}]: the hits of the
        reference books query names (reference_books, reference_hits) first, then the full text hits of the other books,
        best first, one hit per book and title. the full text search runs in requests of at most
        SEARCH_BOOKS_PER_REQUEST books (a group that fails is logged and skipped). raises LibraryError when the catalog
        does not answer"""
        books = self.books()
        hits: List[Dict[str, Any]] = []
        seen = set()

        def add(found: List[Dict[str, Any]]) -> None:
            for hit in found:
                key = (hit["book_id"], hit["title"].lower())
                if hit["title"] and key not in seen:
                    seen.add(key)
                    hits.append(hit)

        for group in self.language_groups(books, lang):
            reference = self.reference_books(group, query)
            for book in reference:
                add(self.reference_hits(book, query, count))
            rest = [b for b in group if b not in reference]
            add(self._search_books(self.search_pattern(query), rest, count, split_failed=True))
        return hits

    def _search_batches(self, books: List[Dict[str, Any]]) -> List[List[Dict[str, Any]]]:
        """books in batches of at most SEARCH_BOOKS_PER_REQUEST whose /search query string stays below SEARCH_QUERY_CHARS"""
        batches: List[List[Dict[str, Any]]] = []
        batch: List[Dict[str, Any]] = []
        chars = 0
        for book in books:
            size = len(quote_plus(book["id"])) + len("books.name=&")
            if batch and (len(batch) >= SEARCH_BOOKS_PER_REQUEST or chars + size > SEARCH_QUERY_CHARS):
                batches.append(batch)
                batch, chars = [], 0
            batch.append(book)
            chars += size
        if batch:
            batches.append(batch)
        return batches

    def _search_books(self, pattern: str, books: List[Dict[str, Any]], count: int,
                      split_failed: bool) -> List[Dict[str, Any]]:
        """the full text hits of books for pattern, batch by batch, the batches merged in turn (best of each batch first).
        a failed batch is split in halves and retried when split_failed, else logged and skipped"""
        results = []
        for batch in self._search_batches(books):
            results.append(self._search_batch(pattern, batch, count, split_failed))
        merged: List[Dict[str, Any]] = []
        for i in range(max((len(r) for r in results), default=0)):
            merged += [r[i] for r in results if i < len(r)]
        return merged

    def _search_batch(self, pattern: str, batch: List[Dict[str, Any]], count: int, split_failed: bool) -> List[Dict[str, Any]]:
        params = [("pattern", pattern), ("format", "xml"), ("pageLength", str(count))] + [("books.name", b["id"]) for b in batch]
        try:
            root = ET.fromstring(self._request("/search", params).content)
        except (LibraryError, ET.ParseError) as e:
            if split_failed and len(batch) > 1 and not isinstance(e, LibraryUnreachable):
                half = len(batch) // 2
                logger.info(f"library search {pattern!r} in {len(batch)} book(s) failed: {e}, trying halves")
                return self._search_batch(pattern, batch[:half], count, True) + self._search_batch(pattern, batch[half:], count, True)
            logger.warning(f"library search {pattern!r} in {len(batch)} book(s) failed: {e}")
            return []
        titles = {b["id"]: b["title"] for b in batch}
        hits = []
        for item in root.iter("item"):
            link = item.findtext("link") or ""
            match = re.match(r"/content/([^/]+)/(.+)", link)
            title = " ".join((item.findtext("title") or "").split())
            if not match or not title:
                continue
            book_id, path = unquote(match.group(1)), unquote(match.group(2))     # the link is url encoded, a path is not
            book = (item.find("book").findtext("title") if item.find("book") is not None else None) or titles.get(book_id, book_id)
            hits.append({"title": title, "book_id": book_id, "book": book, "path": path, "url": self.content_url(book_id, path)})
        return hits

    def suggest(self, book_id: str, term: str, count: int = 5) -> List[Dict[str, str]]:
        """the titles of book_id that start like term, [{"title", "path"}]"""
        try:
            data = json.loads(self._request("/suggest", {"content": book_id, "term": term, "count": str(count)}).content)
        except ValueError:
            return []
        return [{"title": str(s.get("value", "")).strip(), "path": s["path"]} for s in data
                if isinstance(s, dict) and s.get("kind") == "path" and s.get("path")]

    def article(self, book_id: str, path: str) -> str:
        """the html of one article"""
        resp = self._request(f"/raw/{quote(book_id)}/content/{quote(path, safe='/')}")
        return resp.content.decode("utf-8", errors="replace")     # kiwix-serve sends no charset, requests would read latin-1

    def lookup(self, book_id: str, query: str) -> Optional[Dict[str, str]]:
        """the article of book_id about query: a title that is query (suggest), else the best full text hit in the book,
        else the first suggestion. {"title", "path", "html", "url"} or None"""
        suggestions = self.suggest(book_id, query)
        wanted = " ".join(query.split()).lower()
        best = next((s for s in suggestions if s["title"].lower() == wanted), None)
        if best is None:
            params = [("pattern", self.search_pattern(query)), ("format", "xml"), ("pageLength", "1"), ("books.name", book_id)]
            try:
                item = next(ET.fromstring(self._request("/search", params).content).iter("item"), None)
            except ET.ParseError:
                item = None
            match = re.match(r"/content/[^/]+/(.+)", item.findtext("link") or "") if item is not None else None
            if match:
                best = {"title": " ".join((item.findtext("title") or "").split()), "path": unquote(match.group(1))}
        if best is None and suggestions:
            best = suggestions[0]
        if best is None:
            return None
        return {**best, "html": self.article(book_id, best["path"]), "url": self.content_url(book_id, best["path"])}

    # ---------------------------------------------------------------- html
    @staticmethod
    def _clean(text: str) -> str:
        text = re.sub(r"\[\s*(?:\d+|[a-z]|citation needed|note \d+)\s*\]", "", text)
        return " ".join(text.split())

    @classmethod
    def _content(cls, html: str):
        soup = BeautifulSoup(html, "html.parser")
        for tag in soup.find_all(DROPPED):
            tag.decompose()
        for tag in soup.find_all(class_=DROPPED_CLASSES):
            tag.decompose()
        return soup.select_one(".mw-parser-output") or soup.body or soup

    @classmethod
    def _table_lines(cls, table) -> List[str]:
        """the rows of a content table, one line per row, its cells joined by TABLE_CELL_SEPARATOR. a row that only holds
        a heading is the heading, a nested table's rows follow their row"""
        lines = []
        for row in table.find_all("tr"):
            if row.find_parent("table") is not table:
                continue
            cells, nested = [], []
            for cell in row.find_all(["td", "th"]):
                if cell.find_parent("tr") is not row:
                    continue
                inner = [t for t in cell.find_all("table") if t.find_parent("table") is table]
                for t in inner:
                    nested += cls._table_lines(t)
                    t.extract()
                text = cls._clean(cell.get_text(" "))
                if text:
                    cells.append(text)
            if cells:
                lines.append(TABLE_CELL_SEPARATOR.join(cells))
            lines += nested
        return lines

    @classmethod
    def _blocks(cls, root) -> List[str]:
        """the text blocks of a page in document order: headings, paragraphs, list items, preformatted text, quotes and
        the rows of content tables. blocks inside a table are part of its rows"""
        blocks = []
        for el in root.find_all(["h1", "h2", "h3", "p", "li", "pre", "blockquote", "table"]):
            if el.find_parent("table") is not None:
                continue
            if el.name == "table":
                blocks += cls._table_lines(el)
            else:
                blocks.append(cls._clean(el.get_text(" ")))
        return blocks

    @classmethod
    def page_text(cls, html: str, max_chars: int) -> str:
        """the readable text of a page (no scripts, navigation, references, layout tables), at most max_chars"""
        root = cls._content(html)
        blocks = cls._blocks(root)
        text = "\n".join(b for b in blocks if b) or cls._clean(root.get_text(" "))
        return text[:max_chars].rsplit(" ", 1)[0] + " ..." if len(text) > max_chars else text

    @classmethod
    def lead_text(cls, html: str, max_chars: int) -> str:
        """the paragraphs before the first section heading (an article's summary), at most max_chars"""
        paragraphs = []
        for el in cls._content(html).find_all(["p", "h2"]):
            if el.name == "h2":
                if paragraphs:
                    break
                continue
            text = cls._clean(el.get_text(" "))
            if text:
                paragraphs.append(text)
        text = "\n".join(paragraphs)
        return text[:max_chars].rsplit(" ", 1)[0] + " ..." if len(text) > max_chars else text

    @staticmethod
    def coordinates(html: str) -> Optional[Tuple[float, float, int]]:
        """(lat, lon, decimals) of an article's place: its last <span class="geo"> (an article about a country lists its
        capital first and its own coordinates at the end), decimals: the fewest decimals of the two (how exact it is)"""
        found = re.findall(r'<span class="geo">\s*(-?\d+(?:\.(\d+))?)\s*;\s*(-?\d+(?:\.(\d+))?)\s*<', html)
        if not found:
            return None
        lat, lat_dec, lon, lon_dec = found[-1]
        lat, lon = float(lat), float(lon)
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            return None
        return lat, lon, min(len(lat_dec), len(lon_dec))
