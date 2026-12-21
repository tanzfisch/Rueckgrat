#!/usr/bin/env python3
"""indexes selected ZIM books of Project NOMAD's Information Library (kiwix) into Meilisearch (#323).

kiwix-serve searches its books with its own full text index. this script reads the articles of the ZIM files directly
with libzim and stores their title, headings and text in a Meilisearch index, which ranks titles and symbols such as
std::vector or C++ better and can be searched across the selected books.

usage (on the NOMAD machine, in a venv with libzim, beautifulsoup4 and requests):
  python3 index_zims.py                                   the DevDocs books (devdocs_*.zim) into the index "kiwix"
  python3 index_zims.py --include 'devdocs_*.zim' --include '*stackexchange*.zim'
  python3 index_zims.py --include '*.zim' --exclude 'wikipedia_*.zim' --exclude 'gutenberg_*.zim'
  python3 index_zims.py --force                           index the selected books again, also the unchanged ones

a book is indexed again only when its size or modification time changed (state file), its old documents are deleted
first. needs: pip install libzim beautifulsoup4 requests
"""
import argparse
import fnmatch
import hashlib
import json
import os
import re
import sys
import time
from typing import Any, Dict, Iterable, Iterator, List, Optional, Sequence, Tuple

import requests
from bs4 import BeautifulSoup

DEFAULT_ZIM_DIR = "/opt/project-nomad/storage/zim"
DEFAULT_MEILI_URL = "http://127.0.0.1:8600"
DEFAULT_INDEX = "kiwix"
DEFAULT_INCLUDE = ["devdocs_*.zim"]
DEFAULT_MAX_CHARS = 8000
DEFAULT_BATCH_SIZE = 2000
FLUSH_DOCUMENTS = 20000         # commit queued Meilisearch tasks after this many articles
DEFAULT_STATE_FILE = os.path.expanduser("~/.cache/rueckgrat-zim-indexer/state.json")
REQUEST_TIMEOUT = 60            # seconds per Meilisearch request
TASK_TIMEOUT = 1800             # seconds to wait for a Meilisearch task
TASK_POLL = 0.5

INDEX_SETTINGS = {
    "searchableAttributes": ["title", "path", "headings", "book_title", "text"],
    "filterableAttributes": ["book_id", "book_name", "category", "language"],
    "displayedAttributes": ["id", "book_id", "book_title", "category", "language", "path", "title", "headings"],
    "nonSeparatorTokens": ["+", "#"],
}

DROPPED = ("script", "style", "noscript", "sup", "figure", "nav", "footer", "header")
# content tables (e.g. the member tables of DevDocs / cppreference pages) are kept, these layout tables are dropped
DROPPED_CLASSES = re.compile(r"^(?:infobox.*|navbox.*|reference.*|mw-editsection|metadata|hatnote|toc|thumb.*|reflist|sidebar.*|noprint"
                            r"|vertical-navbox.*|ambox.*|tmbox.*|ombox.*|cmbox.*|fmbox|_navbar.*)$")
TABLE_CELL_SEPARATOR = " | "
BOOK_DATE = re.compile(r"_\d{4}-\d{2}$")


class IndexerError(Exception):
    """Meilisearch is not reachable or refused a request"""


class PageText:
    """the readable text and headings of one article's html"""

    def __init__(self, html: str):
        self._html = html

    @staticmethod
    def _clean(text: str) -> str:
        text = re.sub(r"\[\s*(?:\d+|[a-z]|citation needed|note \d+)\s*\]", "", text)
        return " ".join(text.split())

    def _content(self):
        soup = BeautifulSoup(self._html, "html.parser")
        for tag in soup.find_all(DROPPED):
            tag.decompose()
        for tag in soup.find_all(class_=DROPPED_CLASSES):
            tag.decompose()
        for tag in soup.find_all(attrs={"role": "navigation"}):
            tag.decompose()
        return soup.select_one(".mw-parser-output") or soup.body or soup

    @classmethod
    def _table_lines(cls, table) -> List[str]:
        """the rows of a content table, one line per row, its cells joined by TABLE_CELL_SEPARATOR"""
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

    def extract(self, max_chars: int) -> Tuple[str, str]:
        """(text, headings): the text blocks in document order (headings, paragraphs, list items, preformatted text,
        quotes and content table rows), at most max_chars, and the headings joined by " | " """
        root = self._content()
        blocks, headings = [], []
        for el in root.find_all(["h1", "h2", "h3", "h4", "p", "li", "pre", "blockquote", "table", "dt", "dd"]):
            table = el.find_parent("table")
            if table is not None:
                # a heading inside a content table (e.g. "Classes" on cppreference pages) is a heading too
                if el.name in ("h1", "h2", "h3", "h4") and table.find_parent(class_=DROPPED_CLASSES) is None:
                    text = self._clean(el.get_text(" "))
                    if text and text not in headings:
                        headings.append(text)
                continue
            if el.name == "table":
                blocks += self._table_lines(el)
                continue
            text = self._clean(el.get_text(" "))
            blocks.append(text)
            if el.name in ("h1", "h2", "h3", "h4") and text and text not in headings:
                headings.append(text)
        text = "\n".join(b for b in blocks if b) or self._clean(root.get_text(" "))
        if len(text) > max_chars:
            text = text[:max_chars].rsplit(" ", 1)[0]
        return text, " | ".join(headings)


class Meilisearch:
    """the Meilisearch HTTP API, only what the indexer needs"""

    def __init__(self, url: str, api_key: Optional[str], index: str):
        self._url = url.rstrip("/")
        self._index = index
        self._session = requests.Session()
        self._pending: List[Dict[str, Any]] = []
        if api_key:
            self._session.headers["Authorization"] = f"Bearer {api_key}"

    def _request(self, method: str, path: str, body: Any = None, ok_404: bool = False) -> Any:
        try:
            resp = self._session.request(method, f"{self._url}{path}", json=body, timeout=REQUEST_TIMEOUT)
        except requests.RequestException as e:
            raise IndexerError(f"Meilisearch {self._url} unreachable ({type(e).__name__})")
        if resp.status_code == 404 and ok_404:
            return None
        if resp.status_code >= 300:
            raise IndexerError(f"Meilisearch answered {resp.status_code} for {method} {path}: {resp.text[:300]}")
        return resp.json() if resp.content else None

    def _wait(self, task: Dict[str, Any]) -> None:
        uid = task["taskUid"]
        deadline = time.monotonic() + TASK_TIMEOUT
        while True:
            state = self._request("GET", f"/tasks/{uid}")
            if state["status"] == "succeeded":
                return
            if state["status"] in ("failed", "canceled"):
                raise IndexerError(f"Meilisearch task {uid} {state['status']}: {state.get('error')}")
            if time.monotonic() > deadline:
                raise IndexerError(f"Meilisearch task {uid} not finished after {TASK_TIMEOUT} s")
            time.sleep(TASK_POLL)

    def prepare_index(self) -> None:
        """creates the index if it is missing and applies INDEX_SETTINGS"""
        if self._request("GET", f"/indexes/{self._index}", ok_404=True) is None:
            self._wait(self._request("POST", "/indexes", {"uid": self._index, "primaryKey": "id"}))
        self._wait(self._request("PATCH", f"/indexes/{self._index}/settings", INDEX_SETTINGS))

    def add_documents(self, documents: List[Dict[str, Any]]) -> None:
        if documents:
            self._pending.append(self._request("POST", f"/indexes/{self._index}/documents?primaryKey=id", documents))

    def delete_book(self, book_id: str) -> None:
        """queues deletion of book_id documents (before it is indexed again)"""
        self._pending.append(self._request("POST", f"/indexes/{self._index}/documents/delete",
                                           {"filter": f"book_id = {json.dumps(book_id)}"}))

    def wait_all(self) -> None:
        """waits until all queued Meilisearch tasks have succeeded"""
        while self._pending:
            self._wait(self._pending.pop(0))

    def document_count(self) -> int:
        return int(self._request("GET", f"/indexes/{self._index}/stats")["numberOfDocuments"])


class ZimBook:
    """one ZIM file, its articles read with libzim"""

    def __init__(self, path: str):
        from libzim.reader import Archive     # only needed when a book is read
        self._path = path
        self._archive = Archive(path)
        self._id = os.path.basename(path)[:-len(".zim")] if path.endswith(".zim") else os.path.basename(path)

    def id(self) -> str:
        return self._id

    def name(self) -> str:
        """the book name without its date, e.g. devdocs_en_cpp"""
        return BOOK_DATE.sub("", self._id)

    def category(self) -> str:
        """devdocs, wikipedia, stackexchange ... the first part of the file name, or the part before .stackexchange"""
        if ".stackexchange." in self._id or self._id.endswith(".stackexchange"):
            return "stackexchange"
        return self._id.split("_", 1)[0].split(".", 1)[0]

    def _metadata(self, key: str) -> str:
        try:
            return self._archive.get_metadata(key).decode("utf-8", errors="replace").strip()
        except Exception:
            return ""

    def title(self) -> str:
        return self._metadata("Title") or self.name()

    def language(self) -> str:
        return self._metadata("Language")

    def _entries(self) -> Iterator[Any]:
        """the entries in the order they are stored (iter_efficient), else by id"""
        archive = self._archive
        if hasattr(archive, "iter_efficient"):
            try:
                yield from archive.iter_efficient()
                return
            except Exception as e:
                print(f"  iter_efficient failed ({e}), reading entries by id", file=sys.stderr)
        get = getattr(archive, "get_entry_by_id", None) or getattr(archive, "_get_entry_by_id")
        for i in range(archive.entry_count):
            try:
                yield get(i)
            except Exception:
                continue

    def documents(self, max_chars: int) -> Iterator[Dict[str, Any]]:
        """one document per html article, redirects and other media skipped"""
        for entry in self._entries():
            if entry.is_redirect:
                continue
            try:
                item = entry.get_item()
                if not item.mimetype.startswith("text/html"):
                    continue
                html = bytes(item.content).decode("utf-8", errors="replace")
            except Exception:
                continue
            text, headings = PageText(html).extract(max_chars)
            title = " ".join((entry.title or "").split())
            if not text and not title:
                continue
            yield {
                "id": hashlib.sha1(f"{self._id}/{entry.path}".encode("utf-8")).hexdigest(),
                "book_id": self._id,
                "book_name": self.name(),
                "book_title": self.title(),
                "category": self.category(),
                "language": self.language(),
                "path": entry.path,
                "title": title,
                "headings": headings,
                "text": text,
            }


class ZimIndexer:
    """indexes the selected ZIM files of a folder into one Meilisearch index, unchanged books are skipped"""

    def __init__(self, zim_dir: str, meili: Meilisearch, include: Sequence[str], exclude: Sequence[str], max_chars: int,
                 batch_size: int, state_file: str, force: bool):
        self._zim_dir = zim_dir
        self._meili = meili
        self._include = list(include) or list(DEFAULT_INCLUDE)
        self._exclude = list(exclude)
        self._max_chars = max_chars
        self._batch_size = max(1, batch_size)
        self._state_file = state_file
        self._force = force
        self._state: Dict[str, List[Any]] = self._load_state()

    def _load_state(self) -> Dict[str, List[Any]]:
        try:
            with open(self._state_file, encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save_state(self) -> None:
        folder = os.path.dirname(os.path.abspath(self._state_file))
        os.makedirs(folder, exist_ok=True)
        tmp = self._state_file + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self._state, f, indent=1, sort_keys=True)
        os.replace(tmp, self._state_file)

    @staticmethod
    def selected(name: str, include: Sequence[str], exclude: Sequence[str]) -> bool:
        """a .zim file matching one include glob and no exclude glob"""
        return (name.endswith(".zim") and any(fnmatch.fnmatchcase(name, p) for p in include)
                and not any(fnmatch.fnmatchcase(name, p) for p in exclude))

    def _files(self) -> List[str]:
        names = sorted(n for n in os.listdir(self._zim_dir) if self.selected(n, self._include, self._exclude))
        return [os.path.join(self._zim_dir, n) for n in names]

    @staticmethod
    def _stamp(path: str) -> List[Any]:
        st = os.stat(path)
        return [st.st_size, int(st.st_mtime)]

    def _index_book(self, path: str, replace: bool) -> int:
        book = ZimBook(path)
        if replace:
            self._meili.delete_book(book.id())
        count, batch = 0, []
        for document in book.documents(self._max_chars):
            batch.append(document)
            if len(batch) >= self._batch_size:
                self._meili.add_documents(batch)
                count += len(batch)
                batch = []
        self._meili.add_documents(batch)
        return count + len(batch)

    def _flush(self, pending: Dict[str, List[Any]], pending_docs: int) -> None:
        if not pending:
            return
        start = time.monotonic()
        print(f"waiting for Meilisearch to commit {len(pending)} book(s) ({pending_docs} articles)...", flush=True)
        self._meili.wait_all()
        self._state.update(pending)
        self._save_state()
        print(f"committed {len(pending)} book(s) in {time.monotonic() - start:.1f} s", flush=True)
        pending.clear()

    def run(self) -> int:
        files = self._files()
        if not files:
            print(f"no ZIM file in {self._zim_dir} matches {self._include} without {self._exclude}")
            return 1
        self._meili.prepare_index()
        indexed = skipped = failed = 0
        pending: Dict[str, List[Any]] = {}
        pending_docs = 0
        for path in files:
            name = os.path.basename(path)
            stamp = self._stamp(path)
            if not self._force and self._state.get(name) == stamp:
                skipped += 1
                continue
            start = time.monotonic()
            try:
                count = self._index_book(path, replace=self._force or name in self._state)
            except IndexerError:
                raise
            except Exception as e:
                failed += 1
                print(f"{name}: failed ({type(e).__name__}: {e})", file=sys.stderr)
                continue
            pending[name] = stamp
            pending_docs += count
            indexed += 1
            print(f"{name}: {count} articles queued in {time.monotonic() - start:.1f} s", flush=True)
            if pending_docs >= FLUSH_DOCUMENTS:
                self._flush(pending, pending_docs)
                pending_docs = 0
        self._flush(pending, pending_docs)
        print(f"indexed {indexed} book(s), skipped {skipped} unchanged, failed {failed}, "
              f"{self._meili.document_count()} documents in the index")
        return 1 if failed else 0


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="index selected ZIM books of NOMAD's Information Library into Meilisearch")
    parser.add_argument("--zim-dir", default=DEFAULT_ZIM_DIR, help=f"folder of the ZIM files (default {DEFAULT_ZIM_DIR})")
    parser.add_argument("--meili-url", default=DEFAULT_MEILI_URL, help=f"Meilisearch address (default {DEFAULT_MEILI_URL})")
    parser.add_argument("--api-key", default=os.environ.get("MEILI_MASTER_KEY"),
                        help="Meilisearch API key (default: MEILI_MASTER_KEY from the environment)")
    parser.add_argument("--index", default=DEFAULT_INDEX, help=f"Meilisearch index (default {DEFAULT_INDEX})")
    parser.add_argument("--include", action="append", default=[], metavar="GLOB",
                        help=f"file name glob to index, repeatable (default {' '.join(DEFAULT_INCLUDE)})")
    parser.add_argument("--exclude", action="append", default=[], metavar="GLOB", help="file name glob to skip, repeatable")
    parser.add_argument("--max-chars", type=int, default=DEFAULT_MAX_CHARS,
                        help=f"characters of an article's text (default {DEFAULT_MAX_CHARS})")
    parser.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE,
                        help=f"documents per Meilisearch request (default {DEFAULT_BATCH_SIZE})")
    parser.add_argument("--state-file", default=DEFAULT_STATE_FILE,
                        help=f"which books were indexed, with size and time (default {DEFAULT_STATE_FILE})")
    parser.add_argument("--force", action="store_true", help="index the selected books again, also unchanged ones")
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    indexer = ZimIndexer(args.zim_dir, Meilisearch(args.meili_url, args.api_key, args.index), args.include, args.exclude,
                         args.max_chars, args.batch_size, args.state_file, args.force)
    try:
        return indexer.run()
    except IndexerError as e:
        print(str(e), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

