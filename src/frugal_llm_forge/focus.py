"""Pick the Python code that a question names, so that the model need not read whole files.

select() returns the numbered bodies of the named definitions with what they use directly. It
returns None when the names do not settle what to read. The caller then sends the complete files.
"""

import ast
import hashlib
import re
import threading
from collections import OrderedDict

MAX_MATCHES = 6
MAX_DEPENDENCY_CHARS = 6000

_WHOLE = re.compile(
    r"\b(review|audit|bugs?|issues|summari[sz]e|overview|architecture|entire|whole)\b"
    r"|\b(all|every|each)\s+(of\s+)?(the\s+)?(code|(source\s+)?files?|functions?|methods?|class(es)?|modules?)\b"
    r"|전체|모든|전부|검토|리뷰|요약|구조|버그", re.IGNORECASE)
_USAGE = re.compile(r"\b(call(s|ed|ers?)|call sites?|us(es|ed|ages?)|references?)\b|호출|사용처|참조", re.IGNORECASE)
_LOCATION = re.compile(r"""([\w./~-]+\.pyi?)(?:"?, line |:|#L)(\d+)""")
_FILE = re.compile(r"[\w./~-]+\.\w+(?=[^\w(]|$)")
_FUNCTION = (ast.FunctionDef, ast.AsyncFunctionDef)


class _Item:
    def __init__(self, path, name, node, is_code):
        self.path, self.name, self.node, self.is_code = path, name, node, is_code
        self.first = min([node.lineno, *(d.lineno for d in getattr(node, "decorator_list", ()))])
        self.last = node.end_lineno


class _File:
    def __init__(self, path, text):
        self.path = path
        self.lines = text.replace("\r\n", "\n").replace("\r", "\n").removesuffix("\n").split("\n")
        self.tree = ast.parse(text)
        self.items = list(self._collect(self.tree))

    def _collect(self, scope, prefix=""):
        for node in _statements(scope):
            if isinstance(node, _FUNCTION):
                yield _Item(self, prefix + node.name, node, True)
            elif isinstance(node, ast.ClassDef):
                yield _Item(self, prefix + node.name, node, True)
                yield from self._collect(node, prefix + node.name + ".")
            elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for target in targets:
                    for name in ast.walk(target):
                        if isinstance(name, ast.Name):
                            yield _Item(self, prefix + name.id, node, False)

    def enclosing(self, line):
        """Return the innermost listed definition around a line."""
        around = [i for i in self.items if i.first <= line <= i.last]
        return max(around, key=lambda i: (i.first, -i.last), default=None)


_parsed = OrderedDict()
_parse_lock = threading.Lock()


def _parsed_file(path, text):
    """Share read-only syntax between selectors, never cache a filesystem read."""
    if len(text) > 65536:
        return _File(path, text)
    key = (path, hashlib.sha256(text.encode()).digest())
    with _parse_lock:
        if key in _parsed:
            _parsed.move_to_end(key)
            return _parsed[key]
    parsed = _File(path, text)
    with _parse_lock:
        _parsed[key] = parsed
        if len(_parsed) > 16:
            _parsed.popitem(last=False)
    return parsed


def _statements(scope):
    """Yield statements of a module or class, including those under if and try."""
    for node in scope.body:
        yield node
        if isinstance(node, (ast.If, ast.Try)):
            for part in (node.body, node.orelse, getattr(node, "finalbody", [])):
                yield from _statements(ast.Module(part, []))
            for handler in getattr(node, "handlers", []):
                yield from _statements(ast.Module(handler.body, []))


def _identifiers(task):
    """Return words that are certainly code: quoted, called, or not spelled like prose."""
    quoted = " ".join(re.findall(r"`([^`]+)`", task))
    found = set(re.findall(r"[A-Za-z_]\w*", quoted))
    found.update(re.findall(r"([A-Za-z_]\w*)\(", task))
    for word in re.findall(r"[A-Za-z_]\w*", task):
        if "_" in word.strip("_") or word.startswith("_") or re.search(r"[a-z][A-Z]", word):
            found.add(word)
    return found


def _occurrences(files, name):
    pattern = re.compile(rf"\b{re.escape(name)}\b")
    for file in files:
        for number, line in enumerate(file.lines, 1):
            if pattern.search(line):
                yield file, number


def _enclosing_all(files, name):
    """Return definitions that mention a name, or None if there are too many to be sure."""
    found = []
    for file, number in _occurrences(files, name):
        item = file.enclosing(number)
        if item is None:
            continue  # Imports and module level statements.
        if item not in found:
            found.append(item)
        if len(found) > MAX_MATCHES:
            return None
    return found


def _named(task, files):
    chosen = []
    located = _LOCATION.findall(task)
    for name, line in located:
        for file in files:
            if file.path.endswith("/" + name.lstrip("./~")) or file.path == name:
                item = file.enclosing(int(line))
                if item is None:
                    return None
                chosen.append(item)
    mentioned = {word.rsplit("/", 1)[-1] for word in _FILE.findall(task)}
    preferred = [f for f in files if f.path.rsplit("/", 1)[-1] in mentioned]
    usage = _USAGE.search(task)
    for name in sorted(_identifiers(_FILE.sub(" ", task))):
        matches = []
        for scope in (preferred, files):
            matches = [i for f in scope for i in f.items if i.name.rsplit(".", 1)[-1] == name]
            if matches:
                break
        if len(matches) > MAX_MATCHES:
            return None
        if usage or not any(i.is_code for i in matches):
            # Constants, attributes and local names mean little without the code around them.
            users = _enclosing_all(files if usage else preferred or files, name)
            if users is None:
                if not matches or usage:
                    return None
                users = []
            matches = matches + users
        chosen.extend(matches)
    return chosen


def _dependencies(chosen, files):
    """Yield definitions that the chosen code refers to directly, the same file first."""
    seen = set()
    for item in chosen:
        if not item.is_code:
            continue
        for node in ast.walk(item.node):
            # An attribute is only certain on self, or as a function of another module.
            method = isinstance(node, ast.Attribute)
            name = node.attr if method else node.id if isinstance(node, ast.Name) else None
            if name is None:
                continue
            method = method and isinstance(node.value, ast.Name) and node.value.id in ("self", "cls")
            name = f"{item.name.rpartition('.')[0]}.{name}" if method else name
            if (item.path, name) in seen:
                continue
            seen.add((item.path, name))
            own = [i for i in item.path.items if i.name == name]
            matches = own or [i for f in files for i in f.items if i.is_code and i.name == name]
            if len(matches) == 1 and not isinstance(matches[0].node, ast.ClassDef):
                yield matches[0]


def _render(items):
    out = []
    for file in sorted({i.path for i in items}, key=lambda f: f.path):
        spans = sorted({(i.first, i.last) for i in items if i.path is file})
        out.append(f"=== FILE: {file.path} === [EXCERPT]")
        end = 0
        for first, last in spans:
            if end and first > end + 1:
                out.append("...")
            out.extend(f"{n}: {file.lines[n - 1]}" for n in range(max(first, end + 1), last + 1))
            end = max(end, last)
    return "\n".join(out)


def select(task, sources):
    """Return (excerpts, names) for (path, text) pairs, or None for whole files."""
    if _WHOLE.search(_FILE.sub(" ", re.sub(r"`[^`]*`", " ", task))):
        return None
    try:
        files = [_parsed_file(path, text) for path, text in sorted(sources)]
    except (SyntaxError, ValueError, RecursionError):
        return None  # Another language, or a file cut in the middle.
    chosen = _named(task, files)
    if not chosen:
        return None
    room = MAX_DEPENDENCY_CHARS
    items = list(chosen)
    for item in _dependencies(chosen, files):
        size = sum(len(line) + 6 for line in item.path.lines[item.first - 1:item.last])
        if size <= room and item not in items:
            room -= size
            items.append(item)
    names = list(dict.fromkeys(i.name for i in items))
    return _render(items), names


def _functions(node, prefix=""):
    if isinstance(node, _FUNCTION):
        yield prefix + node.name, node
    if isinstance(node, (*_FUNCTION, ast.ClassDef)):
        prefix += node.name + "."
    for child in ast.iter_child_nodes(node):
        yield from _functions(child, prefix)


def _function_mentions(question):
    """Plain prose such as 'retry' is not enough to identify a function."""
    for match in re.finditer(r"\b\w+(?:\.\w+)*", question):
        token = match.group()
        before, after = question[:match.start()], question[match.end():]
        quoted = before.endswith("`") and after.startswith("`")
        code_like = "." in token or "_" in token or re.search(r"[a-z][A-Z]", token)
        if quoted or after.startswith("(") or code_like:
            yield token


def exact_functions(question, sources, symbol=None):
    """Find whole definitions only. Avoid usage expansion and dependency guesses."""
    words = {symbol} if symbol else set(_function_mentions(question))
    matches = {}
    for index, (path, text) in enumerate(sources, 1):
        if not path.endswith((".py", ".pyi")):
            continue
        for qualified, node in _functions(_parsed_file(path, text).tree):
            name = node.name
            if name not in words and qualified not in words:
                continue
            key = name if name in words else qualified
            if key in matches:
                raise ValueError("ambiguous function")
            item = _Item(path, name, node, True)
            matches[key] = (index, item.first, item.last)
    if symbol and not matches:
        raise ValueError("missing function")
    return list(matches.values())
