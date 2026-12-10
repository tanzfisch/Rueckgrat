#!/usr/bin/env python3
"""counts the size of a project's text files in files, lines (code, comment, blank), bytes, tokens and symbols: the
size that matters for an agent whose context window has to hold the code (#263).

usage: python3 count_tokens.py [PATH] [--context N] [--tokenizer NAME] [--depth N] [--top N] [--max-kb N] [--all-files]

the files are chosen like the project index (ProjectIndex.update in rueckgrat/hub/app/utils/project_index.py):
  - the tracked files of a git repository (git ls-files), or with --all-files and in a folder that is not a git
    repository the folder walked without EXCLUDED names (.git, .cache, node_modules, virtual environments ...)
  - build output and the agent's notes (BUILT) are left out
  - a file larger than --max-kb (HUB_INDEX_MAX_KB, 256) is skipped, it is not read
  - a binary file (a NUL in its first BINARY_PROBE bytes) is skipped
text files are grouped by what they are: code (source, scripts, Dockerfiles ...), docs (markdown, licenses ...),
config (yaml, toml, json, requirements, ignore files ...), data (jsonl, csv) and vector graphics (svg). the totals
are given for code only, code and docs, and every text file (what the index sees).
code, comment and blank lines and the symbols come from tree-sitter (tree-sitter-language-pack, the grammars and tags
queries of the project index) when it is installed. a line is a comment line when every character on it that is not
whitespace is in a comment or a docstring. without tree-sitter a line is a comment line when it starts with a line
comment marker of its language (#, //, --), and there are no symbols.
tokens: tiktoken o200k_base by default (an approximation of the tokenizer of the model in use, typically within
10-20%), --tokenizer cl100k_base, --tokenizer hf:PATH for a Hugging Face tokenizer.json or its folder (offline), or
--tokenizer chars for the estimate characters / 4 when no tokenizer library is installed (the fallback too)"""
import argparse
import math
import os
import posixpath
import re
import subprocess
import sys
from typing import Dict, Iterable, Iterator, List, Optional, Sequence, Tuple

MAX_FILE_KB = int(os.environ.get("HUB_INDEX_MAX_KB") or 256)   # a larger file is not counted, like the project index
BINARY_PROBE = 8192         # bytes looked at for a NUL: a binary file
AGENT_FOLDER = ".rueckgrat"
# the same as SandboxVolume / ProjectIndex: build output and the agent's notes, caches and installed packages
BUILT = re.compile(rf"(?:^|/)(?:build|cmake-build-[^/]*|CMakeFiles|dist|target|{re.escape(AGENT_FOLDER)})/|\.(?:o|obj|a|so|pyc|class|exe)$")
EXCLUDED = frozenset({".git", ".cache", ".local", ".npm", "__pycache__", "node_modules", ".venv", "venv"})

GROUPS = ("code", "docs", "config", "data", "vector")
# what a file is, by its language: everything not named here is code
LANGUAGE_GROUPS = {"markdown": "docs", "rst": "docs", "text": "docs", "asciidoc": "docs",
                   "yaml": "config", "toml": "config", "json": "config", "ini": "config", "xml": "config",
                   "nginx": "config", "gitignore": "config", "editorconfig": "config", "caddy": "config",
                   "properties": "config", "hcl": "config",
                   "jsonl": "data", "csv": "data", "tsv": "data",
                   "svg": "vector"}
LANGUAGE_NAMES = {"CMakeLists.txt": "cmake", "Makefile": "make", "Dockerfile": "dockerfile", "Caddyfile": "caddy",
                  "Containerfile": "dockerfile", ".gitignore": "gitignore", ".dockerignore": "gitignore",
                  ".gitmodules": "gitignore", ".editorconfig": "editorconfig"}
LANGUAGE_EXTENSIONS = {".txt": "text", ".md": "markdown", ".markdown": "markdown", ".rst": "rst", ".jsonl": "jsonl",
                       ".csv": "csv", ".tsv": "tsv", ".svg": "svg", ".iss": "inno setup",
                       ".py": "python", ".pyi": "python", ".sh": "bash", ".bash": "bash", ".dart": "dart",
                       ".js": "javascript", ".mjs": "javascript", ".cjs": "javascript", ".jsx": "javascript",
                       ".ts": "typescript", ".tsx": "tsx", ".c": "c", ".h": "c", ".cpp": "cpp", ".cc": "cpp",
                       ".hpp": "cpp", ".java": "java", ".go": "go", ".rs": "rust", ".kt": "kotlin", ".swift": "swift",
                       ".rb": "ruby", ".php": "php", ".lua": "lua", ".cs": "csharp", ".ps1": "powershell",
                       ".yml": "yaml", ".yaml": "yaml", ".toml": "toml", ".json": "json", ".ini": "ini", ".cfg": "ini",
                       ".xml": "xml", ".gradle": "groovy", ".conf": "nginx"}
LICENSE_NAME = re.compile(r"^(?:licen[cs]e|copying|notice)(?:\.[^/]*)?$", re.IGNORECASE)
COMMENT_NODE = re.compile(r"comment", re.IGNORECASE)
# line comment markers for the fallback without tree-sitter
LINE_COMMENTS = {"python": ("#",), "bash": ("#",), "yaml": ("#",), "toml": ("#",), "dockerfile": ("#",), "ruby": ("#",),
                 "perl": ("#",), "make": ("#",), "cmake": ("#",), "nginx": ("#",), "r": ("#",), "powershell": ("#",),
                 "c": ("//",), "cpp": ("//",), "java": ("//",), "javascript": ("//",), "typescript": ("//",),
                 "tsx": ("//",), "dart": ("//",), "go": ("//",), "rust": ("//",), "kotlin": ("//",), "swift": ("//",),
                 "csharp": ("//",), "php": ("//", "#"), "groovy": ("//",), "scala": ("//",),
                 "lua": ("--",), "sql": ("--",), "haskell": ("--",), "ini": (";", "#")}
WHITESPACE = b" \t\r\f\v"


class Tokenizer:
    """counts the tokens of a text with one tokenizer, and says which one (name) and how good it is (note)"""

    def __init__(self, choice: str):
        self._name = ""
        self._note = ""
        self._encode = None
        self._load(choice)

    def _load(self, choice: str) -> None:
        if choice.startswith("hf:"):
            self._load_hf(choice[3:])
            return
        if choice != "chars":
            try:
                import tiktoken
                encoding = tiktoken.get_encoding(choice)
                self._encode = lambda text: len(encoding.encode(text, disallowed_special=()))
                self._name = f"tiktoken {choice}"
                self._note = "an approximation of the tokenizer of the model in use, typically within 10-20%"
                return
            except ImportError:
                self._note = "tiktoken is not installed"
            except Exception as e:
                self._note = f"tiktoken {choice} not loaded ({e.__class__.__name__})"
        self._use_estimate()

    def _load_hf(self, path: str) -> None:
        file = os.path.join(path, "tokenizer.json") if os.path.isdir(path) else path
        for module in ("tokenizers", "transformers"):
            try:
                if module == "tokenizers":
                    from tokenizers import Tokenizer as HFTokenizer
                    tokenizer = HFTokenizer.from_file(file)
                    self._encode = lambda text: len(tokenizer.encode(text, add_special_tokens=False).ids)
                else:
                    from transformers import PreTrainedTokenizerFast
                    tokenizer = PreTrainedTokenizerFast(tokenizer_file=file)
                    self._encode = lambda text: len(tokenizer(text, add_special_tokens=False)["input_ids"])
                self._name = f"Hugging Face {file}"
                return
            except ImportError:
                self._note = "neither tokenizers nor transformers is installed"
            except Exception as e:
                self._note = f"{file} not loaded: {' '.join(str(e).split())[:120]}"
                break
        self._use_estimate()

    def _use_estimate(self) -> None:
        self._encode = lambda text: math.ceil(len(text) / 4)
        self._name = "estimate characters / 4"
        self._note = (self._note + ", " if self._note else "") + "a rough estimate, not a tokenizer"

    def name(self) -> str:
        return self._name

    def note(self) -> str:
        return self._note

    def count(self, text: str) -> int:
        return self._encode(text)


class TreeSitter:
    """the grammars and tags queries of tree-sitter-language-pack, loaded once per language, None without one or
    without the pack. tells comment lines and blank lines apart and finds the symbols like SourceFile of the index"""

    def __init__(self):
        self._grammars: Dict[str, object] = {}
        self._available: Optional[bool] = None

    def available(self) -> bool:
        if self._available is None:
            try:
                import tree_sitter  # noqa: F401
                import tree_sitter_language_pack  # noqa: F401
                self._available = True
            except ImportError:
                self._available = False
        return self._available

    def language(self, path: str) -> str:
        """the language the pack detects for a path, "" without one"""
        if not self.available():
            return ""
        try:
            import tree_sitter_language_pack as pack
            return pack.detect_language_from_path(path) or ""
        except Exception:
            return ""

    def _grammar(self, language: str):
        """(Language, tags Query or None) of language, None without a grammar"""
        if language not in self._grammars:
            grammar = None
            if language and self.available():
                try:
                    import tree_sitter
                    import tree_sitter_language_pack as pack
                    found = pack.get_language(language)
                    try:
                        tags = pack.get_tags_query(language)
                    except Exception:
                        tags = None
                    grammar = (found, tree_sitter.Query(found, tags) if tags else None)
                except Exception:
                    grammar = None
            self._grammars[language] = grammar
        return self._grammars[language]

    def lines(self, language: str, data: bytes) -> Optional[Tuple[int, int, int]]:
        """(code, comment, blank) lines of the file, None without a grammar"""
        grammar = self._grammar(language)
        if grammar is None:
            return None
        import tree_sitter
        tree = tree_sitter.Parser(grammar[0]).parse(data)
        spans: List[Tuple[int, int]] = []
        self._comment_spans(tree.root_node, spans)
        return self._split_lines(data, sorted(spans))

    @classmethod
    def _comment_spans(cls, node, spans: List[Tuple[int, int]]) -> None:
        """the byte ranges of the comments and docstrings below node"""
        if COMMENT_NODE.search(node.type) or node.type == "docstring":
            spans.append((node.start_byte, node.end_byte))
            return
        for child in node.children:
            cls._comment_spans(child, spans)

    @staticmethod
    def _split_lines(data: bytes, spans: List[Tuple[int, int]]) -> Tuple[int, int, int]:
        code = comment = blank = 0
        if not data:
            return code, comment, blank
        starts = []     # byte offset of every line
        offset = 0
        for line in data.split(b"\n"):
            starts.append((offset, line))
            offset += len(line) + 1
        if starts and starts[-1][1] == b"" and data.endswith(b"\n"):
            starts.pop()
        index = 0
        for start, line in starts:
            content = [start + i for i, byte in enumerate(line) if byte not in WHITESPACE]
            if not content:
                blank += 1
                continue
            while index < len(spans) and spans[index][1] <= content[0]:
                index += 1
            if all(TreeSitter._covered(position, spans, index) for position in content):
                comment += 1
            else:
                code += 1
        return code, comment, blank

    @staticmethod
    def _covered(position: int, spans: List[Tuple[int, int]], start: int) -> bool:
        for begin, end in spans[start:]:
            if begin > position:
                return False
            if begin <= position < end:
                return True
        return False

    def symbols(self, language: str, data: bytes) -> Optional[Dict[str, int]]:
        """{kind: count} of the definitions of the language's tags query, None without one (a name claimed by several
        patterns counts once, like SourceFile)"""
        grammar = self._grammar(language)
        if grammar is None or grammar[1] is None:
            return None
        import tree_sitter
        tree = tree_sitter.Parser(grammar[0]).parse(data)
        definitions: Dict[int, Tuple[int, str]] = {}
        for pattern, captures in tree_sitter.QueryCursor(grammar[1]).matches(tree.root_node):
            names = captures.get("name")
            if not names:
                continue
            for key in captures:
                tag, _, kind = key.partition(".")
                if tag == "definition" and (names[0].start_byte not in definitions or pattern < definitions[names[0].start_byte][0]):
                    definitions[names[0].start_byte] = (pattern, kind)
        kinds: Dict[str, int] = {}
        for _, kind in definitions.values():
            kinds[kind] = kinds.get(kind, 0) + 1
        return kinds


class FileCount:
    """one counted text file: its path, language, group, bytes, lines (code, comment, blank), tokens and symbols"""

    def __init__(self, path: str, language: str, group: str, size: int, lines: Tuple[int, int, int], tokens: int,
                 symbols: Optional[Dict[str, int]]):
        self._path = path
        self._language = language
        self._group = group
        self._size = size
        self._code, self._comment, self._blank = lines
        self._tokens = tokens
        self._symbols = symbols

    def path(self) -> str:
        return self._path

    def language(self) -> str:
        return self._language

    def group(self) -> str:
        return self._group

    def size(self) -> int:
        return self._size

    def lines(self) -> Tuple[int, int, int]:
        return self._code, self._comment, self._blank

    def tokens(self) -> int:
        return self._tokens

    def symbols(self) -> Optional[Dict[str, int]]:
        return self._symbols


class Totals:
    """the sum of the counts of some files"""

    def __init__(self):
        self._files = 0
        self._code = 0
        self._comment = 0
        self._blank = 0
        self._bytes = 0
        self._tokens = 0
        self._symbols: Dict[str, int] = {}
        self._has_symbols = False

    def add(self, file: FileCount) -> None:
        code, comment, blank = file.lines()
        self._files += 1
        self._code += code
        self._comment += comment
        self._blank += blank
        self._bytes += file.size()
        self._tokens += file.tokens()
        if file.symbols() is not None:
            self._has_symbols = True
            for kind, count in file.symbols().items():
                self._symbols[kind] = self._symbols.get(kind, 0) + count

    def files(self) -> int:
        return self._files

    def lines(self) -> int:
        return self._code + self._comment + self._blank

    def tokens(self) -> int:
        return self._tokens

    def symbols(self) -> Dict[str, int]:
        return dict(self._symbols)

    def row(self, label: str, symbols: bool) -> List[str]:
        cells = [label, str(self._files), str(self._code), str(self._comment), str(self._blank), str(self.lines()),
                 str(self._bytes), str(self._tokens)]
        if symbols:
            cells.append(str(sum(self._symbols.values())) if self._has_symbols else "")
        return cells


class ProjectFiles:
    """the files of a project folder that the project index would see, and the ones it skips (with why)"""

    def __init__(self, root: str, all_files: bool, max_kb: int):
        self._root = os.path.abspath(root)
        self._all_files = all_files
        self._max_bytes = max_kb * 1024
        self._source = ""
        self._skipped: Dict[str, List[str]] = {"binary": [], "too large": [], "build output": []}

    def source(self) -> str:
        return self._source

    def skipped(self) -> Dict[str, List[str]]:
        return self._skipped

    def _git_files(self) -> Optional[List[str]]:
        try:
            done = subprocess.run(["git", "-C", self._root, "ls-files", "-z", "--cached", "--full-name", "--", "."],
                                  capture_output=True)
            top = subprocess.run(["git", "-C", self._root, "rev-parse", "--show-prefix"], capture_output=True)
        except OSError:
            return None
        if done.returncode != 0 or top.returncode != 0:
            return None
        prefix = top.stdout.decode("utf-8", errors="surrogateescape").strip()
        paths = []
        for raw in done.stdout.split(b"\0"):
            if raw:
                path = raw.decode("utf-8", errors="surrogateescape")
                paths.append(path[len(prefix):] if prefix and path.startswith(prefix) else path)
        return sorted(set(paths))

    def _walk_files(self) -> List[str]:
        found = []
        for folder, dirs, files in os.walk(self._root):
            dirs[:] = [d for d in dirs if d not in EXCLUDED and not os.path.islink(os.path.join(folder, d))]
            for name in files:
                full = os.path.join(folder, name)
                if not os.path.islink(full):
                    found.append(os.path.relpath(full, self._root).replace(os.sep, "/"))
        return sorted(found)

    def _listed(self) -> List[str]:
        if os.path.isfile(self._root):
            self._source = "one file"
            return [os.path.basename(self._root)]
        paths = None if self._all_files else self._git_files()
        if paths is None:
            self._source = "folder walked (without .git, caches, virtual environments, node_modules)"
            return self._walk_files()
        self._source = "git ls-files (tracked files)"
        return paths

    def read(self) -> Iterator[Tuple[str, bytes]]:
        """(path relative to the root, bytes) of every text file the index would see"""
        base = os.path.dirname(self._root) if os.path.isfile(self._root) else self._root
        for path in self._listed():
            if EXCLUDED.intersection(path.split("/")):
                continue
            if BUILT.search(path):
                self._skipped["build output"].append(path)
                continue
            full = os.path.join(base, path)
            if not os.path.isfile(full) or os.path.islink(full):
                continue
            with open(full, "rb") as f:
                probe = f.read(BINARY_PROBE)
                if b"\0" in probe:
                    self._skipped["binary"].append(path)
                    continue
                if os.path.getsize(full) > self._max_bytes:
                    self._skipped["too large"].append(path)
                    continue
                data = probe + f.read()
            yield path, data


class ProjectCounter:
    """counts one project: every text file (FileCount), the totals by group, language and folder, and the report"""

    HEADER = ["", "files", "code", "comment", "blank", "lines", "bytes", "tokens"]

    def __init__(self, root: str, tokenizer: Tokenizer, tree_sitter: TreeSitter, all_files: bool, max_kb: int,
                 depth: int, top: int, context: Optional[int]):
        self._root = root
        self._tokenizer = tokenizer
        self._tree_sitter = tree_sitter
        self._files = ProjectFiles(root, all_files, max_kb)
        self._max_kb = max_kb
        self._depth = depth
        self._top = top
        self._context = context
        self._counts: List[FileCount] = []

    # ------------------------------------------------------------ counting

    def count(self) -> None:
        for path, data in self._files.read():
            language = self._language(path)
            text = data.decode("utf-8", errors="replace")
            lines = self._tree_sitter.lines(language, data)
            if lines is None:
                lines = self._fallback_lines(language, text)
            self._counts.append(FileCount(path, language, self._group(path, language), len(data), lines,
                                          self._tokenizer.count(text),
                                          self._tree_sitter.symbols(language, data)))

    def _language(self, path: str) -> str:
        name = posixpath.basename(path)
        if name in LANGUAGE_NAMES:
            return LANGUAGE_NAMES[name]
        extension = posixpath.splitext(name)[1].lower()
        if extension in LANGUAGE_EXTENSIONS:
            return LANGUAGE_EXTENSIONS[extension]
        if LICENSE_NAME.match(name):
            return "text"
        return self._tree_sitter.language(path) or (extension[1:] if extension else name.lower())

    @staticmethod
    def _group(path: str, language: str) -> str:
        if posixpath.basename(path).lower().startswith("requirements") and language in ("text", "vimdoc"):
            return "config"
        return LANGUAGE_GROUPS.get(language, "code")

    @staticmethod
    def _fallback_lines(language: str, text: str) -> Tuple[int, int, int]:
        markers = LINE_COMMENTS.get(language, ())
        code = comment = blank = 0
        lines = text.split("\n")
        if lines and lines[-1] == "":
            lines.pop()
        for line in lines:
            stripped = line.strip()
            if not stripped:
                blank += 1
            elif markers and stripped.startswith(markers):
                comment += 1
            else:
                code += 1
        return code, comment, blank

    # ------------------------------------------------------------ the report

    @staticmethod
    def _totals(files: Iterable[FileCount]) -> Totals:
        totals = Totals()
        for file in files:
            totals.add(file)
        return totals

    def _by(self, key) -> List[Tuple[str, Totals]]:
        groups: Dict[str, Totals] = {}
        for file in self._counts:
            groups.setdefault(key(file), Totals()).add(file)
        return sorted(groups.items(), key=lambda item: (-item[1].tokens(), item[0]))

    def _folder(self, file: FileCount) -> str:
        parts = file.path().split("/")[:-1]
        return "/".join(parts[:self._depth]) + "/" if parts else "(top-level files)"

    @staticmethod
    def _number(cell: str) -> str:
        return f"{int(cell):,}" if cell.isdigit() else cell

    @classmethod
    def _table(cls, header: Sequence[str], rows: Sequence[Sequence[str]]) -> str:
        widths = [max(len(cls._number(row[i])) for row in [header, *rows]) for i in range(len(header))]
        lines = []
        for n, row in enumerate([header, *rows]):
            cells = [row[0].ljust(widths[0])] + [cls._number(cell).rjust(widths[i]) for i, cell in enumerate(row) if i]
            lines.append("  ".join(cells).rstrip())
            if n == 0:
                lines.append("  ".join("-" * width for width in widths))
        return "\n".join(lines)

    def _group_files(self, groups: Sequence[str]) -> List[FileCount]:
        return [file for file in self._counts if file.group() in groups]

    def report(self) -> str:
        symbols = self._tree_sitter.available()
        header = self.HEADER + (["symbols"] if symbols else [])
        skipped = self._files.skipped()
        out = [f"project: {os.path.abspath(self._root)}",
               f"files: {self._files.source()}",
               f"tokenizer: {self._tokenizer.name()}" + (f" ({self._tokenizer.note()})" if self._tokenizer.note() else ""),
               "lines: " + ("code / comment (comments and docstrings) / blank from tree-sitter" if symbols else
                            "code / comment (lines starting with a comment marker) / blank, without tree-sitter"),
               "skipped: " + ", ".join(f"{len(paths)} {why}" + (f" (> {self._max_kb} KB)" if why == "too large" else "")
                                       for why, paths in skipped.items()),
               "", "by group",
               self._table(header, [totals.row(name, symbols) for name, totals in
                                    sorted(self._by(FileCount.group), key=lambda item: GROUPS.index(item[0]))]),
               "", "by language",
               self._table(["language (group)"] + header[1:],
                           [totals.row(name, symbols) for name, totals in
                            self._by(lambda file: f"{file.language()} ({file.group()})")]),
               "", f"by folder (depth {self._depth})",
               self._table(header, [totals.row(name, symbols) for name, totals in self._by(self._folder)])]
        if self._top:
            out += ["", f"largest files by tokens (top {self._top})"]
            largest = sorted(self._counts, key=lambda file: (-file.tokens(), file.path()))[:self._top]
            out.append(self._table(["file", "language", "lines", "bytes", "tokens"],
                                   [[file.path(), file.language(), str(sum(file.lines())), str(file.size()),
                                     str(file.tokens())] for file in largest]))
        out += ["", "totals"]
        rows = []
        for label, groups in (("code only", ("code",)), ("code + docs", ("code", "docs")), ("all text", GROUPS)):
            totals = self._totals(self._group_files(groups))
            row = totals.row(label, symbols)
            row.append(f"{totals.tokens() / totals.files():,.0f}" if totals.files() else "0")
            if self._context:
                row.append(f"{totals.tokens() / self._context:.1f}")
            rows.append(row)
        out.append(self._table(header + ["tokens/file"] + ([f"x {self._context:,} ctx"] if self._context else []), rows))
        if symbols:
            kinds = self._totals(self._group_files(("code",))).symbols()
            if kinds:
                out.append("symbols in code by kind: " + ", ".join(
                    f"{kind} {count:,}" for kind, count in sorted(kinds.items(), key=lambda item: (-item[1], item[0]))))
        return "\n".join(out)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="counts files, lines, bytes, tokens and symbols of a project's text files")
    parser.add_argument("path", nargs="?", default=".", help="project folder (or one file), default the current folder")
    parser.add_argument("--context", type=int, help="context window size in tokens, shows how many windows the project is")
    parser.add_argument("--tokenizer", default="o200k_base",
                        help="tiktoken encoding (o200k_base, cl100k_base), hf:PATH of a tokenizer.json, or chars")
    parser.add_argument("--depth", type=int, default=1, help="folder levels of the folder table, default 1 (top level)")
    parser.add_argument("--top", type=int, default=10, help="largest files listed, default 10")
    parser.add_argument("--max-kb", type=int, default=MAX_FILE_KB, help=f"larger files are skipped, default {MAX_FILE_KB}")
    parser.add_argument("--all-files", action="store_true", help="walk the folder instead of git ls-files")
    args = parser.parse_args(argv)
    if not os.path.exists(args.path):
        parser.error(f"{args.path} is not there")
    if args.context is not None and args.context <= 0:
        parser.error("--context must be positive")
    counter = ProjectCounter(args.path, Tokenizer(args.tokenizer), TreeSitter(), args.all_files, args.max_kb,
                             max(args.depth, 1), max(args.top, 0), args.context)
    counter.count()
    print(counter.report())
    return 0


if __name__ == "__main__":
    sys.exit(main())
