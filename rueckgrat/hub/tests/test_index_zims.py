"""#323 scripts/index_zims.py: book selection by glob, page text with content tables, Meilisearch settings and the
incremental state (pure helpers and a fake Meilisearch, no libzim needed)"""
import importlib.util
import json
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "index_zims.py"
spec = importlib.util.spec_from_file_location("index_zims", SCRIPT)
iz = importlib.util.module_from_spec(spec)
spec.loader.exec_module(iz)


def test_selection_defaults_to_devdocs_and_honours_exclude():
    assert iz.ZimIndexer.selected("devdocs_en_cpp_2026-10.zim", iz.DEFAULT_INCLUDE, [])
    assert not iz.ZimIndexer.selected("wikipedia_en_all_maxi_2026-02.zim", iz.DEFAULT_INCLUDE, [])
    assert not iz.ZimIndexer.selected("devdocs_en_dart_2026-10.zim.part", iz.DEFAULT_INCLUDE, [])
    include = ["*.zim"]
    assert iz.ZimIndexer.selected("diy.stackexchange.com_en_all_2026-10.zim", include, ["wikipedia_*.zim"])
    assert not iz.ZimIndexer.selected("wikipedia_en_all_maxi_2026-02.zim", include, ["wikipedia_*.zim"])
    assert iz.ZimIndexer.selected("robotics.stackexchange.com_en_all_2026-10.zim", ["*stackexchange*.zim"], [])


def test_arguments_defaults_and_repeatable_globs():
    args = iz.parse_args(["--include", "devdocs_*.zim", "--include", "*stackexchange*.zim", "--exclude", "wikipedia_*.zim"])
    assert args.zim_dir == "/opt/project-nomad/storage/zim"
    assert args.meili_url == "http://127.0.0.1:8600"
    assert args.index == "kiwix"
    assert args.max_chars == 8000 and args.batch_size == 2000
    assert args.include == ["devdocs_*.zim", "*stackexchange*.zim"]
    assert args.exclude == ["wikipedia_*.zim"]
    assert not args.force


def test_index_settings():
    s = iz.INDEX_SETTINGS
    assert s["searchableAttributes"] == ["title", "path", "headings", "book_title", "text"]
    assert s["filterableAttributes"] == ["book_id", "book_name", "category", "language"]
    assert s["displayedAttributes"] == ["id", "book_id", "book_title", "category", "language", "path", "title", "headings"]
    assert sorted(s["nonSeparatorTokens"]) == ["#", "+"]


CPP = """<html><body><nav>navbar secret</nav><h1>Standard library header &lt;vector&gt;</h1>
<p>This header is part of the containers library.</p>
<table class="t-dsc-begin"><tr><td colspan="2"><h3>Classes</h3></td></tr>
<tr><td>vector</td><td>resizable contiguous array</td></tr></table></body></html>"""

WIKI = """<html><body><div class="mw-parser-output"><table class="infobox"><tr><td>Infobox secret</td></tr></table>
<p>Photosynthesis is a process used by plants.</p><div class="navbox">Navbox secret</div></div></body></html>"""


def test_page_text_keeps_content_tables_and_drops_chrome():
    text, headings = iz.PageText(CPP).extract(8000)
    assert "navbar secret" not in text
    assert "vector | resizable contiguous array" in text
    assert text.count("resizable contiguous array") == 1
    assert "Standard library header <vector>" in headings and "Classes" in headings
    text, _ = iz.PageText(WIKI).extract(8000)
    assert text == "Photosynthesis is a process used by plants."
    short, _ = iz.PageText("<p>" + "word " * 100 + "</p>").extract(50)
    assert len(short) <= 50


class _FakeMeili:
    def __init__(self):
        self.deleted = []
        self.prepared = 0
        self.waits = 0

    def prepare_index(self):
        self.prepared += 1

    def delete_book(self, book_id):
        self.deleted.append(book_id)

    def add_documents(self, documents):
        pass

    def wait_all(self):
        self.waits += 1

    def document_count(self):
        return 0


def test_unchanged_books_are_skipped_and_changed_books_deleted_first(tmp_path, monkeypatch):
    zim_dir = tmp_path / "zim"
    zim_dir.mkdir()
    book = zim_dir / "devdocs_en_cpp_2026-10.zim"
    book.write_bytes(b"one")
    (zim_dir / "wikipedia_en_all_maxi_2026-02.zim").write_bytes(b"wiki")
    indexed = []

    class _Book:
        def __init__(self, path):
            indexed.append(Path(path).name)

        def id(self):
            return "devdocs_en_cpp_2026-10"

        def documents(self, max_chars):
            return iter([{"id": "a"}])

    monkeypatch.setattr(iz, "ZimBook", _Book)
    state = tmp_path / "state.json"
    meili = _FakeMeili()

    def run(force=False):
        return iz.ZimIndexer(str(zim_dir), meili, [], [], 8000, 500, str(state), force).run()

    assert run() == 0
    assert indexed == ["devdocs_en_cpp_2026-10.zim"]
    assert meili.deleted == []              # first time: no delete needed
    assert meili.waits == 1
    assert json.loads(state.read_text())["devdocs_en_cpp_2026-10.zim"][0] == 3

    assert run() == 0                       # unchanged: skipped
    assert indexed == ["devdocs_en_cpp_2026-10.zim"]

    book.write_bytes(b"updated")            # changed size: indexed again, old documents deleted first
    assert run() == 0
    assert len(indexed) == 2
    assert meili.deleted == ["devdocs_en_cpp_2026-10"]

    assert run(force=True) == 0
    assert len(indexed) == 3
    assert meili.deleted == ["devdocs_en_cpp_2026-10"] * 2

