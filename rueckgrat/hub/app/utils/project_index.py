"""#263 the index of a project folder (ProjectIndex), so a worker finds its way in a project too large for one context.
it lives in the project's AGENT_FOLDER, next to the worker's notes:
  index.md        the top layer, the worker reads it first: what the project is, its main folders, entry points, how
                  it builds and tests, where its conventions are (write_overview)
  index.db        sqlite: files (path, lang, hash, size, lines, summary), symbols (name, kind, path, line, end_line,
                  signature, doc), refs (name, kind, path, line, scope: who calls or imports what) and folders (path,
                  summary), the paths relative to the project folder. the project tool (ProjectTool) reads it
  conventions.md  the conventions of a cloned project, distilled from its docs and configs (scan_conventions)
the symbols and references come from tree-sitter (SourceFile: the grammar of each language and its tags query from
tree-sitter-language-pack), for every language the pack has a tags query for, Python too. the index is kept up to date
by content hash (update): only new and changed files are parsed again and lose their summary, so it is cheap after
every job. files larger than MAX_FILE_KB (HUB_INDEX_MAX_KB), binary files, build output and the notes are skipped,
there is no limit on how many files. the summaries are written by the general llm bottom up (summarize):
files, then each folder from its files and folders, the project from the top folder. the hub reaches the files through
SandboxVolume (reader containers): index.db is loaded into memory (sqlite3 deserialize) and written back whole (save)"""
import hashlib
import json
import os
import posixpath
import re
import sqlite3
from typing import Any, Dict, List, Optional, Tuple

from app.utils import prompts
from app.tasks.find_answer_task import estimate_tokens, fit_tokens
from app.utils.sandbox_volume import (SandboxVolume, PROJECTS, INDEX_FILE, INDEX_DB, CONVENTIONS_FILE, PROJECT_FILE, BUILT)

from app.common import get_logger
logger = get_logger()

MAX_FILE_KB = int(os.environ.get("HUB_INDEX_MAX_KB") or 256)   # a larger file is not indexed
SCHEMA_VERSION = 1
SCHEMA = """
CREATE TABLE files (path TEXT PRIMARY KEY, lang TEXT, hash TEXT, size INTEGER, lines INTEGER, summary TEXT);
CREATE TABLE symbols (name TEXT, kind TEXT, path TEXT, line INTEGER, end_line INTEGER, signature TEXT, doc TEXT);
CREATE TABLE refs (name TEXT, kind TEXT, path TEXT, line INTEGER, scope TEXT);
CREATE TABLE folders (path TEXT PRIMARY KEY, summary TEXT, basis TEXT);
CREATE INDEX symbols_name ON symbols(name);
CREATE INDEX symbols_path ON symbols(path);
CREATE INDEX refs_name ON refs(name);
CREATE INDEX refs_path ON refs(path);
"""
HASH_CHARS = 16
BINARY_PROBE = 8192         # bytes looked at for a NUL: a binary file
HEAD_CHARS = 1500           # of a file's text its summary sees
SIGNATURE_CHARS = 200
DOC_CHARS = 200
SUMMARY_CHARS = 300         # of one summary the model writes
BRIEF_SYMBOLS = 40          # symbols of a file its summary sees
BRIEF_ENTRIES = 40          # files and folders of a folder its summary sees
BATCH_CHARS = 9000          # of the files or folders one summary call sees
BATCH_ITEMS = 25
CONVENTION_CHARS = 4000     # of one convention source the distilling call sees
CONVENTIONS_LINES = 60      # of the distilled text (the prompt asks for 45), the rest is cut
SAMPLE_TOKENS = 1200        # of the conventions call's code sample: layout and signatures (_sample), of CONVENTIONS_TOKENS
SAMPLE_FOLDERS = 30         # folders (two levels) in the sample
SAMPLE_TESTS = 8            # test files in the sample
SAMPLE_FILES = 4            # most used files whose signatures the sample shows
SAMPLE_SYMBOLS = 12         # signatures of each
SAMPLE_LINE_CHARS = 120     # of one signature
CONVENTIONS_TOKENS = 5000   # of all of them by estimate_tokens, and of the prompt around them: kept for the general llm the call goes to now: sized for a slot of 8192 (the smallest llama slot in use), a longer prompt was refused with 400
FIND_LIMIT = 40
USES_LIMIT = 60
OVERVIEW_FOLDERS = 30       # folders index.md lists (two levels when they fit, else the top level)
OVERVIEW_ENTRIES = 10
OVERVIEW_BUILD = 15
OVERVIEW_LANGUAGES = 8
# the docs and configs that say how a project is written, built and tested (scan_conventions)
CONVENTION = re.compile(r"^(?:README[^/]*|CONVENTIONS[^/]*|CONTRIBUTING[^/]*|DEVELOPMENT[^/]*|HACKING[^/]*|STYLE[^/]*|CODING[^/]*|AGENTS\.md|"
                        r"Makefile|justfile|package\.json|pytest\.ini|noxfile\.py|\.gitlab-ci\.yml|Jenkinsfile|"
                        r"CLAUDE\.md|\.cursorrules|\.cursor/rules/[^/]+|\.github/copilot-instructions\.md|\.editorconfig|"
                        r"\.clang-format|\.clang-tidy|pyproject\.toml|setup\.cfg|tox\.ini|\.flake8|\.pylintrc|ruff\.toml|"
                        r"\.eslintrc[^/]*|eslint\.config\.[^/]+|\.prettierrc[^/]*|tsconfig\.json|\.?rustfmt\.toml|"
                        r"\.github/workflows/[^/]+\.ya?ml|docs?/[^/]+\.(?:md|rst|txt))$", re.IGNORECASE)
# a source that is the project's own rules: it gets twice the share of the conventions call
CONVENTION_FIRST = re.compile(r"^(?:CONVENTIONS[^/]*|AGENTS\.md|CLAUDE\.md|CONTRIBUTING[^/]*|\.cursorrules|\.cursor/rules/[^/]+|"
                              r"\.github/copilot-instructions\.md)$", re.IGNORECASE)
TESTS = re.compile(r"(?:^|/)(?:tests?|spec|__tests__)/|(?:^|/)test_[^/]*$|_test\.[^/]+$|\.(?:test|spec)\.[^/]+$", re.IGNORECASE)    # a test file
# the files that say how a project builds and tests, at most two folders below the top (write_overview)
BUILD = re.compile(r"(?:^|/)(?:CMakeLists\.txt|Makefile|meson\.build|configure\.ac|pyproject\.toml|setup\.py|requirements[^/]*\.txt|"
                   r"package\.json|Cargo\.toml|go\.mod|pom\.xml|build\.gradle(?:\.kts)?|pytest\.ini|tox\.ini|Dockerfile|"
                   r"(?:docker-)?compose\.ya?ml|[^/]+\.sh)$|^\.github/workflows/[^/]+\.ya?ml$")
ENTRY = "__main__"          # the symbol of a python file's main guard (kind "entry")
MAIN_GUARD = re.compile(rb"^if\s+__name__\s*==\s*['\"]__main__['\"]\s*:", re.MULTILINE)
INCLUDE = re.compile(rb"^[ \t]*#[ \t]*(?:include|import)[ \t]*[<\"]([^>\"\n]+)[>\"]", re.MULTILINE)   # c, c++: not in the tags queries
IMPORT_MODULE = re.compile(r"""(?:\bfrom|\bimport|\brequire|\buse)\s*\(?\s*['"<]?([\w./:@-]+)""")
STRING_QUOTES = re.compile(r"^[rRbBuUfF]*(?:\"\"\"|'''|\"|')|(?:\"\"\"|'''|\"|')\s*$")   # a docstring's quotes
COMMENT_MARKS = re.compile(r"^\s*(?:/\*+|\*+/|\*|///?|//!|#+|--+|;+)\s?|\s*\*+/\s*$")
LANGUAGE_NAMES = {"CMakeLists.txt": "cmake", "Makefile": "make", "Dockerfile": "dockerfile"}
LANGUAGE_EXTENSIONS = {".txt": "text", ".md": "markdown"}
SCOPES = ("function", "method", "class", "interface", "module", "struct", "trait", "impl")


class SourceFile:
    """one file's text and what tree-sitter finds in it: its language (by its name), its symbols (the definitions of its
    language's tags query) and its references (the calls and class uses of the query, the imports). no grammar or no
    tags query for its language: no symbols, the file is indexed all the same"""
    _grammars: Dict[str, Any] = {}      # language -> (Language, Query), None without one (loaded once per language)

    def __init__(self, path: str, data: bytes):
        self._path = path
        self._data = data
        self._language = self._detect(path)

    @staticmethod
    def _detect(path: str) -> str:
        name = posixpath.basename(path)
        if name in LANGUAGE_NAMES:
            return LANGUAGE_NAMES[name]
        extension = posixpath.splitext(name)[1].lower()
        if extension in LANGUAGE_EXTENSIONS:
            return LANGUAGE_EXTENSIONS[extension]
        try:
            from tree_sitter_language_pack import detect_language_from_path
            return detect_language_from_path(path) or ""
        except Exception:
            return ""

    def language(self) -> str:
        return self._language

    def lines(self) -> int:
        return self._data.count(b"\n") + (1 if self._data and not self._data.endswith(b"\n") else 0)

    def head(self) -> str:
        return self._data[:HEAD_CHARS * 2].decode("utf-8", errors="replace")[:HEAD_CHARS]

    @classmethod
    def _grammar(cls, language: str):
        """(Language, tags Query) of language, None without a tags query or a grammar (the pack downloads a grammar
        it does not have yet, the hub image comes with the common ones)"""
        if language not in cls._grammars:
            grammar = None
            try:
                import tree_sitter
                import tree_sitter_language_pack as pack
                tags = pack.get_tags_query(language) if language else None
                if tags:
                    found = pack.get_language(language)
                    grammar = (found, tree_sitter.Query(found, tags))
            except Exception as e:
                logger.warning(f"project index: no grammar for {language} {e!r}")
            cls._grammars[language] = grammar
        return cls._grammars[language]

    def parse(self) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        """(symbols [{name, kind, line, end_line, signature, doc}], references [{name, kind, line, scope}]), the lines
        from 1"""
        symbols, references = [], []
        grammar = self._grammar(self._language)
        if grammar is not None:
            import tree_sitter
            language, query = grammar
            tree = tree_sitter.Parser(language).parse(self._data)
            definitions = {}    # the name node's start -> (pattern, symbol): the first pattern claims a name (method before function)
            for pattern, captures in tree_sitter.QueryCursor(query).matches(tree.root_node):
                names = captures.get("name")
                if not names:
                    continue
                name = names[0].text.decode("utf-8", errors="replace")
                for key, nodes in captures.items():
                    tag, _, kind = key.partition(".")
                    if tag == "definition" and (names[0].start_byte not in definitions or pattern < definitions[names[0].start_byte][0]):
                        node = nodes[0]
                        definitions[names[0].start_byte] = (pattern, {"name": name, "kind": kind, "line": node.start_point[0] + 1,
                                                                      "end_line": node.end_point[0] + 1, "signature": self._signature(node),
                                                                      "doc": self._doc(node)})
                    elif tag == "reference":
                        references.append({"name": name, "kind": kind, "line": names[0].start_point[0] + 1})
            symbols = sorted((symbol for _, symbol in definitions.values()), key=lambda symbol: (symbol["line"], symbol["name"]))
        references += self._imports()
        if MAIN_GUARD.search(self._data) and self._language == "python":
            line = self._data[:MAIN_GUARD.search(self._data).start()].count(b"\n") + 1
            symbols.append({"name": ENTRY, "kind": "entry", "line": line, "end_line": line, "signature": "if __name__ == \"__main__\":", "doc": ""})
        for reference in references:
            reference["scope"] = self._scope(symbols, reference["line"])
        return symbols, references

    def _signature(self, node) -> str:
        """the definition up to its body, on one line"""
        body = node.child_by_field_name("body")
        end = body.start_byte if body is not None and body.start_byte > node.start_byte else node.end_byte
        text = self._data[node.start_byte:min(end, node.start_byte + SIGNATURE_CHARS * 4)].decode("utf-8", errors="replace")
        if body is None:
            text = text.split("\n", 1)[0]
        return " ".join(text.split())[:SIGNATURE_CHARS].rstrip("{ ").strip()

    def _doc(self, node) -> str:
        """the first line of a definition's docstring (python), else of the comment right above it"""
        body = node.child_by_field_name("body")
        if body is not None and body.named_children:
            first = body.named_children[0]
            if first.type == "expression_statement" and first.named_children:
                first = first.named_children[0]
            if first.type in ("docstring", "string"):
                return self._first_line(STRING_QUOTES.sub("", first.text.decode("utf-8", errors="replace")))
        outer = node     # the comment is above what holds the definition on its line (export, a decorator, a template)
        while outer.parent is not None and outer.parent.start_point[0] == outer.start_point[0] and outer.parent.parent is not None:
            outer = outer.parent
        comments, line = [], outer.start_point[0]
        sibling = outer.prev_named_sibling
        while sibling is not None and "comment" in sibling.type and sibling.end_point[0] >= line - 1:
            comments.insert(0, sibling.text.decode("utf-8", errors="replace"))
            line = sibling.start_point[0]
            sibling = sibling.prev_named_sibling
        return self._first_line("\n".join(comments))

    @staticmethod
    def _first_line(text: str) -> str:
        for line in text.splitlines():
            line = COMMENT_MARKS.sub("", line).strip()
            if line:
                return line[:DOC_CHARS]
        return ""

    def _imports(self) -> List[Dict[str, Any]]:
        """the imports [{name, kind "import", line}]: c and c++ includes, else what the pack's import extraction finds
        (the module and its imported names)"""
        if self._language in ("c", "cpp", "objc"):
            return [{"name": match.group(1).decode("utf-8", errors="replace"), "kind": "import",
                     "line": self._data[:match.start()].count(b"\n") + 1} for match in INCLUDE.finditer(self._data)]
        if self._grammar(self._language) is None:
            return []
        try:
            from tree_sitter_language_pack import process, ProcessConfig
            found = process(self._data.decode("utf-8", errors="replace"), ProcessConfig(language=self._language, features=["imports"])).imports
        except Exception as e:
            logger.debug(f"project index: no imports of {self._path} {e!r}")
            return []
        imports = []
        for item in found:
            module = IMPORT_MODULE.search(item.source or "")
            for name in dict.fromkeys(([module.group(1)] if module else []) + list(item.items or [])):
                imports.append({"name": name, "kind": "import", "line": item.span.start_line + 1})
        return imports

    @staticmethod
    def _scope(symbols: List[Dict[str, Any]], line: int) -> str:
        """the name of the narrowest definition around line, "" at the top level"""
        around = [symbol for symbol in symbols if symbol["kind"] in SCOPES and symbol["line"] <= line <= symbol["end_line"]]
        return min(around, key=lambda symbol: symbol["end_line"] - symbol["line"])["name"] if around else ""


class ProjectIndex:
    """the index of one project folder (projects/<name>) of a contact's files, see the module. load on first use, save
    writes index.db back. the Controller keeps it up to date (update, summarize, write_overview at a job's start and
    end), the project tool reads it (overview, folder, file, find, uses)"""

    def __init__(self, volume: SandboxVolume, folder: str):
        self._volume = volume
        self._folder = SandboxVolume.clean_path(folder)
        self._db: Optional[sqlite3.Connection] = None
        self._stored = False        # index.db was there when it was loaded
        self._heads: Dict[str, str] = {}    # path -> the start of the text of the files update read, for their summaries
        self._texts: Dict[str, str] = {}    # path -> the text of the convention sources update read (scan_conventions)

    @staticmethod
    def root_of(path: str) -> str:
        """the project folder (projects/<name>) of a path below MOUNT_PATH, "" outside one"""
        parts = SandboxVolume.clean_path(path).split("/")
        return "/".join(parts[:2]) if len(parts) >= 2 and parts[0] == PROJECTS and parts[1] else ""

    def folder(self) -> str:
        return self._folder

    def exists(self) -> bool:
        """index.db was there"""
        self._conn()
        return self._stored

    # ------------------------------------------------------------ the db

    def _conn(self) -> sqlite3.Connection:
        if self._db is None:
            self._db = self._load()
        return self._db

    def _load(self) -> sqlite3.Connection:
        """index.db of the folder in memory, a new empty one when it is not there, not readable or of an older schema"""
        try:
            _, _, chunks = self._volume.read_file(f"{self._folder}/{INDEX_DB}")
            conn = sqlite3.connect(":memory:", check_same_thread=False)
            conn.deserialize(b"".join(chunks))
            if conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION:
                self._stored = True
                return conn
            conn.close()
        except FileNotFoundError:
            pass
        except (sqlite3.DatabaseError, ValueError) as e:
            logger.warning(f"project index {self._folder}: index.db not readable, made again {e!r}")
        conn = sqlite3.connect(":memory:", check_same_thread=False)
        conn.executescript(SCHEMA)
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        return conn

    def save(self) -> None:
        """index.db back into the folder"""
        conn = self._conn()
        conn.commit()
        self._volume.write_file(f"{self._folder}/{INDEX_DB}", conn.serialize())
        self._stored = True

    # ------------------------------------------------------------ keeping it up to date

    def update(self) -> Dict[str, int]:
        """indexes the folder's new and changed files (by content hash) and forgets the ones that are gone. returns the
        counts {files, changed, removed, skipped, symbols}. a folder that is not there: nothing"""
        conn = self._conn()
        known = dict(conn.execute("SELECT path, hash FROM files"))
        seen, changed, skipped = set(), 0, 0
        try:
            for path, _, data in self._volume.files(self._folder, max_bytes=MAX_FILE_KB * 1024):
                relative = path[len(self._folder) + 1:]
                if not relative or BUILT.search(relative):
                    continue
                if data is None or b"\0" in data[:BINARY_PROBE]:
                    skipped += 1
                    continue
                seen.add(relative)
                if CONVENTION.match(relative):
                    self._texts[relative] = data[:CONVENTION_CHARS * 2].decode("utf-8", errors="replace")
                digest = hashlib.sha256(data).hexdigest()[:HASH_CHARS]
                if known.get(relative) != digest:
                    self._add(relative, data, digest)
                    changed += 1
        except FileNotFoundError:
            pass
        removed = [path for path in known if path not in seen]
        for path in removed:
            self._forget(path)
        self._update_folders()
        conn.commit()
        counts = {"files": len(seen), "changed": changed, "removed": len(removed), "skipped": skipped,
                  "symbols": conn.execute("SELECT COUNT(*) FROM symbols").fetchone()[0]}
        logger.info(f"project index {self._folder}: {counts}")
        return counts

    def _add(self, path: str, data: bytes, digest: str) -> None:
        """a new or changed file: its symbols and references parsed again, its summary to be written again"""
        source = SourceFile(path, data)
        try:
            symbols, references = source.parse()
        except Exception as e:
            logger.warning(f"project index: {path} not parsed {e!r}")
            symbols, references = [], []
        self._forget(path)
        conn = self._conn()
        conn.execute("INSERT INTO files (path, lang, hash, size, lines, summary) VALUES (?, ?, ?, ?, ?, NULL)",
                     (path, source.language(), digest, len(data), source.lines()))
        conn.executemany("INSERT INTO symbols (name, kind, path, line, end_line, signature, doc) VALUES (?, ?, ?, ?, ?, ?, ?)",
                         [(s["name"], s["kind"], path, s["line"], s["end_line"], s["signature"], s["doc"]) for s in symbols])
        conn.executemany("INSERT INTO refs (name, kind, path, line, scope) VALUES (?, ?, ?, ?, ?)",
                         [(r["name"], r["kind"], path, r["line"], r["scope"]) for r in references])
        self._heads[path] = source.head()

    def _forget(self, path: str) -> None:
        conn = self._conn()
        for table in ("files", "symbols", "refs"):
            conn.execute(f"DELETE FROM {table} WHERE path = ?", (path,))

    def _update_folders(self) -> None:
        """the folders of the indexed files and their parents ("" the project itself), the others forgotten"""
        conn = self._conn()
        wanted = {""}
        for (path,) in conn.execute("SELECT path FROM files"):
            parent = posixpath.dirname(path)
            while parent and parent not in wanted:
                wanted.add(parent)
                parent = posixpath.dirname(parent)
        known = {path for (path,) in conn.execute("SELECT path FROM folders")}
        conn.executemany("DELETE FROM folders WHERE path = ?", [(path,) for path in known - wanted])
        conn.executemany("INSERT INTO folders (path, summary, basis) VALUES (?, NULL, NULL)", [(path,) for path in wanted - known])

    # ------------------------------------------------------------ the summaries (the model)

    def summarize(self, agent) -> int:
        """the summaries the index lacks, by agent's llm (AgentJob.chat, the general llm), bottom up: the files without
        one, then every folder whose files' or folders' summaries changed, deepest first, the project ("") last.
        returns how many were written. stops when the agent is stopped"""
        conn = self._conn()
        files = [path for (path,) in conn.execute("SELECT path FROM files WHERE summary IS NULL ORDER BY path")]
        written = self._ask(agent, prompts.INDEX_FILES_PROMPT, [(path, self._file_brief(path)) for path in files],
                            lambda path, summary: conn.execute("UPDATE files SET summary = ? WHERE path = ?", (summary, path)))
        folders = sorted((path for (path,) in conn.execute("SELECT path FROM folders")), key=lambda path: (-self._depth(path), path))
        for depth in sorted({self._depth(path) for path in folders}, reverse=True):
            if agent.stopped():
                break
            stale = []
            for path in (path for path in folders if self._depth(path) == depth):
                brief = self._folder_brief(path)
                basis = hashlib.sha256(brief.encode("utf-8")).hexdigest()[:HASH_CHARS]
                if conn.execute("SELECT basis FROM folders WHERE path = ?", (path,)).fetchone()[0] != basis:
                    stale.append((path, brief, basis))
            bases = {path: basis for path, _, basis in stale}
            written += self._ask(agent, prompts.INDEX_PROJECT_PROMPT if depth == 0 else prompts.INDEX_FOLDERS_PROMPT,
                                 [(path or ".", brief) for path, brief, _ in stale],
                                 lambda path, summary: conn.execute("UPDATE folders SET summary = ?, basis = ? WHERE path = ?",
                                                                    (summary, bases[self._unshown(path)], self._unshown(path))))
        conn.commit()
        return written

    @staticmethod
    def _depth(path: str) -> int:
        return path.count("/") + 1 if path else 0

    @staticmethod
    def _unshown(path: str) -> str:
        """the folder's path in the db of the path its summary call shows ("." the project)"""
        return "" if path == "." else path

    def _ask(self, agent, prompt: str, items: List[Tuple[str, str]], store) -> int:
        """the summaries of items [(path, brief)] in batches of BATCH_ITEMS and BATCH_CHARS, one call each with the json
        {"summaries": {path: summary}}: store(path, summary) for each item, "" for one the reply leaves out (it is not
        asked again until it changes)"""
        written, batch, size = 0, [], 0
        for index, (path, brief) in enumerate(items):
            batch.append((path, brief))
            size += len(brief)
            if len(batch) < BATCH_ITEMS and size < BATCH_CHARS and index < len(items) - 1:
                continue
            if agent.stopped():
                break
            reply = agent.chat([{"role": "user", "content": prompt.format(
                project=posixpath.basename(self._folder), items="\n\n".join(f"### {path}\n{brief}" for path, brief in batch))}],
                0.2, json_schema=SUMMARY_SCHEMA)
            summaries = self._summaries(reply)
            for path, _ in batch:
                summary = " ".join(str(summaries.get(path) or "").split())[:SUMMARY_CHARS]
                store(path, summary)
                written += bool(summary)
            batch, size = [], 0
        return written

    @staticmethod
    def _summaries(reply: str) -> Dict[str, Any]:
        try:
            data = json.loads(reply or "{}")
        except ValueError:
            return {}
        summaries = data.get("summaries") if isinstance(data, dict) else None
        return summaries if isinstance(summaries, dict) else {}

    def _file_brief(self, path: str) -> str:
        """what a file's summary call sees: its language, its symbols and the start of its text (when update read it)"""
        conn = self._conn()
        lang = conn.execute("SELECT lang FROM files WHERE path = ?", (path,)).fetchone()[0]
        symbols = [f"- {kind} {signature or name}" for name, kind, signature in conn.execute(
            "SELECT name, kind, signature FROM symbols WHERE path = ? ORDER BY line LIMIT ?", (path, BRIEF_SYMBOLS))]
        head = self._heads.get(path, "")
        return "\n".join(part for part in (f"language: {lang or 'unknown'}", "\n".join(symbols), f"starts with:\n{head}" if head else "") if part)

    def _folder_brief(self, path: str) -> str:
        """what a folder's summary call sees: its folders' and files' summaries"""
        lines = [f"- {name}/: {summary or ''}" for name, summary in self._children("folders", path)]
        lines += [f"- {name}: {summary or ''}" for name, summary in self._children("files", path)]
        return "\n".join(lines[:BRIEF_ENTRIES]) + (f"\n- ... {len(lines) - BRIEF_ENTRIES} more" if len(lines) > BRIEF_ENTRIES else "")

    def _children(self, table: str, path: str) -> List[Tuple[str, str]]:
        """(name, summary) of the files or folders right in the folder path, by name"""
        prefix = f"{path}/" if path else ""
        rows = self._conn().execute(f"SELECT path, summary FROM {table} WHERE path LIKE ? ESCAPE '\\' AND path != ''",
                                    (prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%",))
        return sorted((child[len(prefix):], summary) for child, summary in rows if "/" not in child[len(prefix):])

    # ------------------------------------------------------------ the conventions and the top layer

    def scan_conventions(self, agent=None) -> int:
        """conventions.md, always: the five sections (INDEX_CONVENTIONS_SECTIONS) distilled by agent's llm from the project's
        docs and configs (CONVENTION, the project's own rules first) and a code sample (_sample), and a list of the sources.
        without an llm, or when it says nothing, "not distilled yet". returns how many sources"""
        sources = sorted((path for (path,) in self._conn().execute("SELECT path FROM files") if CONVENTION.match(path)),
                         key=lambda path: not CONVENTION_FIRST.match(path))
        distilled = ""
        if agent is not None:
            project, texts = posixpath.basename(self._folder), []
            sample = fit_tokens(self._sample(), SAMPLE_TOKENS)
            room = CONVENTIONS_TOKENS - estimate_tokens(prompts.INDEX_CONVENTIONS_PROMPT.format(project=project, sources="", sample=sample))
            weights = [2 if CONVENTION_FIRST.match(path) else 1 for path in sources]
            for number, path in enumerate(sources):
                head = f"### {path}\n"
                share = room * weights[number] / sum(weights[number:])      # every source gets a share of what is left, so none is left out for the ones before it
                left = min(share, room) - estimate_tokens(head) - 2
                text = fit_tokens(self._text(path)[:CONVENTION_CHARS], left) if left > 0 else ""
                if not text:
                    continue
                texts.append(head + text)
                room -= estimate_tokens(head + text) + 2
            reply = (agent.chat([{"role": "user", "content": prompts.INDEX_CONVENTIONS_PROMPT.format(
                project=project, sources="\n\n".join(texts) or "none", sample=sample)}], 0.2) or "").strip()
            distilled = self._sections(reply) if reply else ""
        text = prompts.INDEX_CONVENTIONS_FILE.format(
            conventions=distilled or f"{prompts.INDEX_NO_CONVENTIONS_PART}\n\n## Housekeeping\n\n{prompts.INDEX_NEVER_COMMIT_PART}",
            sources="\n".join(f"- `{path}`" for path in sources) or prompts.INDEX_NOT_FOUND_PART)
        self._volume.write_file(f"{self._folder}/{CONVENTIONS_FILE}", text.encode("utf-8"))
        return len(sources)

    @staticmethod
    def _sections(reply: str) -> str:
        """the reply of the conventions call cut to CONVENTIONS_LINES, with every section of INDEX_CONVENTIONS_SECTIONS: one
        it left out says not found, and Housekeeping says the agent never commits"""
        lines = reply.split("\n")[:CONVENTIONS_LINES]
        for name in prompts.INDEX_CONVENTIONS_SECTIONS:
            if not any(line.startswith("#") and name.lower() in line.lower() for line in lines):
                lines += ["", f"## {name}", prompts.INDEX_NOT_FOUND_PART]
        at = next(number for number, line in enumerate(lines) if line.startswith("#") and prompts.INDEX_CONVENTIONS_SECTIONS[-1].lower() in line.lower())
        lines.insert(at + 1, prompts.INDEX_NEVER_COMMIT_PART)
        return "\n".join(lines)

    def _sample(self) -> str:
        """the code sample of the conventions call, so style and layout can be read where nothing says them: the folders (two
        levels), some test files, and the signatures in the files whose classes (else functions) most other files use"""
        conn = self._conn()
        folders = [path for (path,) in conn.execute("SELECT path FROM folders WHERE path != '' ORDER BY path") if path.count("/") < 2]
        tests = [path for (path,) in conn.execute("SELECT path FROM files ORDER BY path") if TESTS.search(path)]
        used = conn.execute("SELECT s.path, COUNT(*) AS n FROM symbols s LEFT JOIN refs r ON r.name = s.name AND r.path != s.path "
                            "WHERE s.kind IN ('class', 'function') GROUP BY s.path ORDER BY SUM(s.kind = 'class') DESC, n DESC, s.path LIMIT ?", (SAMPLE_FILES * 4,))
        lines = ["folders: " + ", ".join(folders[:SAMPLE_FOLDERS]), f"test files ({len(tests)}): " + ", ".join(tests[::max(1, len(tests) // SAMPLE_TESTS)][:SAMPLE_TESTS])]
        for path in [path for path, _ in used if not TESTS.search(path)][:SAMPLE_FILES]:
            lines.append(f"#### {path}")
            lines += ["- " + (signature or name).split("\n")[0][:SAMPLE_LINE_CHARS] for name, signature in conn.execute(
                "SELECT name, signature FROM symbols WHERE path = ? AND kind IN ('class', 'function', 'method') ORDER BY line LIMIT ?",
                (path, SAMPLE_SYMBOLS))]
        return "\n".join(lines)

    def _text(self, path: str) -> str:
        """the text of a file of the folder: read by update, else from the files, "" when it can't be read"""
        if path not in self._texts:
            try:
                _, _, chunks = self._volume.read_file(f"{self._folder}/{path}")
                self._texts[path] = b"".join(chunks)[:CONVENTION_CHARS * 2].decode("utf-8", errors="replace")
            except (FileNotFoundError, OSError, ValueError):
                self._texts[path] = ""
        return self._texts[path]

    def write_overview(self) -> str:
        """index.md, the top layer, and index.db into the folder. returns index.md's text, "" for a folder without files
        (nothing written)"""
        conn = self._conn()
        total = conn.execute("SELECT COUNT(*) FROM files").fetchone()[0]
        if not total:
            return ""
        root = conn.execute("SELECT summary FROM folders WHERE path = ''").fetchone()
        folders = [path for (path,) in conn.execute("SELECT path FROM folders WHERE path != '' ORDER BY path")]
        shown = [path for path in folders if self._depth(path) <= 2]
        if len(shown) > OVERVIEW_FOLDERS:
            shown = [path for path in folders if self._depth(path) == 1]
        folder_lines = [f"- `{path}/` ({self._count(path)} files){': ' + summary if summary else ''}"
                        for path in shown[:OVERVIEW_FOLDERS] for (summary,) in conn.execute("SELECT summary FROM folders WHERE path = ?", (path,))]
        if len(shown) > OVERVIEW_FOLDERS:
            folder_lines.append(f"- ... {len(shown) - OVERVIEW_FOLDERS} more")
        entries = [f"- `{path}:{line}` {signature}" for path, line, signature in conn.execute(
            "SELECT path, line, signature FROM symbols WHERE kind = 'entry' OR (name = 'main' AND kind IN ('function', 'method')) "
            "ORDER BY path LIMIT ?", (OVERVIEW_ENTRIES,))]
        build = [f"- `{path}`" for (path,) in conn.execute("SELECT path FROM files ORDER BY path")
                 if BUILD.search(path) and self._depth(path) <= 3][:OVERVIEW_BUILD]
        languages = ", ".join(f"{lang} {count}" for lang, count in conn.execute(
            "SELECT lang, COUNT(*) FROM files WHERE lang != '' GROUP BY lang ORDER BY COUNT(*) DESC LIMIT ?", (OVERVIEW_LANGUAGES,)))
        symbols = conn.execute("SELECT COUNT(*) FROM symbols").fetchone()[0]
        conventions = prompts.INDEX_MD_CONVENTIONS_PART.format(file=CONVENTIONS_FILE) if self._volume.has_file(f"{self._folder}/{CONVENTIONS_FILE}") else ""
        text = prompts.INDEX_MD.format(
            name=posixpath.basename(self._folder), overview=(root[0] if root and root[0] else prompts.INDEX_MD_NO_OVERVIEW_PART.format(file=PROJECT_FILE)),
            folders="\n".join(folder_lines) or prompts.INDEX_MD_NONE_PART, entries="\n".join(entries) or prompts.INDEX_MD_NONE_PART,
            build="\n".join(build) or prompts.INDEX_MD_NONE_PART, conventions=conventions, files=total, symbols=symbols,
            languages=languages or "none known")
        self._volume.write_file(f"{self._folder}/{INDEX_FILE}", text.encode("utf-8"))
        self.save()
        return text

    def _count(self, path: str) -> int:
        """the files below the folder path"""
        return self._conn().execute("SELECT COUNT(*) FROM files WHERE substr(path, 1, ?) = ?", (len(path) + 1, f"{path}/")).fetchone()[0]

    # ------------------------------------------------------------ reading it (ProjectTool)

    def overview(self) -> str:
        """index.md's text, "" when it is not there"""
        try:
            _, _, chunks = self._volume.read_file(f"{self._folder}/{INDEX_FILE}")
            return b"".join(chunks).decode("utf-8", errors="replace")
        except FileNotFoundError:
            return ""

    def folder_entries(self, path: str) -> Tuple[List[Tuple[str, int, str]], List[Tuple[str, str, int, str]]]:
        """(folders [(name, files below it, summary)], files [(name, lang, lines, summary)]) right in the folder path
        ("" the project)"""
        path = path.strip("/")
        conn = self._conn()
        folders = [(name, self._count(f"{path}/{name}" if path else name), summary or "") for name, summary in self._children("folders", path)]
        files = []
        for name, summary in self._children("files", path):
            lang, lines = conn.execute("SELECT lang, lines FROM files WHERE path = ?", (f"{path}/{name}" if path else name,)).fetchone()
            files.append((name, lang or "", lines or 0, summary or ""))
        return folders, files

    def file_symbols(self, path: str) -> Optional[Tuple[Tuple[str, int, str], List[Tuple[str, str, int, int, str, str]]]]:
        """((lang, lines, summary), symbols [(name, kind, line, end_line, signature, doc)] by line) of the file path,
        None when it is not indexed"""
        conn = self._conn()
        row = conn.execute("SELECT lang, lines, summary FROM files WHERE path = ?", (path.strip("/"),)).fetchone()
        if row is None:
            return None
        symbols = conn.execute("SELECT name, kind, line, end_line, signature, doc FROM symbols WHERE path = ? ORDER BY line",
                               (path.strip("/"),)).fetchall()
        return (row[0] or "", row[1] or 0, row[2] or ""), symbols

    def find(self, name: str) -> List[Tuple[str, str, str, int, int, str, str]]:
        """the definitions [(name, kind, path, line, end_line, signature, doc)] of name, else the ones whose name holds
        it (any case), at most FIND_LIMIT"""
        conn = self._conn()
        columns = "SELECT name, kind, path, line, end_line, signature, doc FROM symbols"
        rows = conn.execute(f"{columns} WHERE name = ? ORDER BY path, line LIMIT ?", (name, FIND_LIMIT)).fetchall()
        return rows or conn.execute(f"{columns} WHERE instr(lower(name), lower(?)) > 0 ORDER BY length(name), path, line LIMIT ?",
                                    (name, FIND_LIMIT)).fetchall()

    def uses(self, name: str) -> Tuple[int, List[Tuple[str, str, int, str]]]:
        """(how many, [(kind, path, line, scope)] at most USES_LIMIT) of the references to name: calls, class uses, imports"""
        conn = self._conn()
        total = conn.execute("SELECT COUNT(*) FROM refs WHERE name = ?", (name,)).fetchone()[0]
        rows = conn.execute("SELECT kind, path, line, scope FROM refs WHERE name = ? ORDER BY path, line LIMIT ?", (name, USES_LIMIT)).fetchall()
        return total, rows

    def calls(self, name: str) -> List[Tuple[str, str, int]]:
        """[(called name, path, first line)] at most USES_LIMIT: the calls made inside the definitions of name (the refs whose scope it is)"""
        return self._conn().execute(
            "SELECT r.name, r.path, MIN(r.line) FROM refs r JOIN symbols s ON s.path = r.path AND s.name = ? AND r.line BETWEEN s.line AND s.end_line "
            "WHERE r.scope = ? AND r.kind = 'call' GROUP BY r.name, r.path ORDER BY r.path, MIN(r.line), r.name LIMIT ?", (name, name, USES_LIMIT)).fetchall()


SUMMARY_SCHEMA = {"type": "object", "properties": {"summaries": {"type": "object", "additionalProperties": {"type": "string"}}},
                  "required": ["summaries"]}
