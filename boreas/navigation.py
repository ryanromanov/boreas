"""Go to definition and hover for `boreas lsp`. Like completion, it finds declarations by scanning
the lines of a file rather than parsing it, so both work while the file is half-typed.

A name resolves to a declaration in the procedure or program around it first, then to a top-level
one (a procedure, struct, interface, module, or a module's variable or constant), then to one that a
`use` brings from another file. After a dot, it resolves to a field or function of the struct that
the value before the dot has.

Hover shows the declaration and, as its help, the comment above it or beside it."""
import re
from pathlib import Path

from .completion import (CHAIN_RE, FUNCTION, MODULE, STRING_RE, STRUCT, VARIABLE, base_type, code_part, declarations,
                         enclosing_scope, in_string, methods)
from .files import Files, shipped, shipped_path, shipped_text
from .values import BUILTINS, ELEMENTAL

WORD_RE = re.compile(r"[A-Za-z_]\w*")
# the call that the text is an argument of: `point(1.0, ` or `move(point(0.0), `
ARGUMENT_RE = re.compile(r"([A-Za-z_]\w*)\s*\((?:[^()]|\((?:[^()]|\([^()]*\))*\))*$")


def utf16_length(text):
    return len(text.encode("utf-16-le")) // 2


def word_at(text, character):
    """The word at a UTF-16 position in a line, as (start, end, word) in Python indexes, or None."""
    index = len(text.encode("utf-16-le")[:character * 2].decode("utf-16-le", "ignore"))
    for m in WORD_RE.finditer(text):
        if m.start() <= index <= m.end():
            return m.start(), m.end(), m.group()
    return None


def split_comment(line):
    """(code, comment) of a line; the comment starts with its `!`, or is empty."""
    at = STRING_RE.sub(lambda m: " " * len(m.group()), line).find("!")
    return (line, "") if at < 0 else (line[:at], line[at:])


def masked(line):
    """The line with its strings and comment blanked out, keeping every other character where it is."""
    return STRING_RE.sub(lambda m: " " * len(m.group()), split_comment(line)[0]).ljust(len(line))


def name_column(line, name, kind):
    """Where `name` is declared in `line` (a Python index): after `::` for a variable or field,
    after the keyword for a procedure, struct or module."""
    code = masked(line)
    word = re.escape(name)
    patterns = [rf"\b(?:function|subroutine|struct|module)\s+({word})\b", rf"::\s*({word})\b", rf"\b({word})\b"]
    for pattern in patterns:
        if m := re.search(pattern, code, re.I):
            return m.start(1)
    return 0


class Source:
    """A file, as the names it declares. `path` and `module`: those of a file that the document uses, else None."""
    def __init__(self, text, files, path=None, module=None, ours=False, seen=None):
        self.lines = text.split("\n")
        self.files, self.path, self.module, self.ours = files, path, module, ours
        self.seen = {} if seen is None else seen               # the other files that were read, by (module, is it used by ours)
        self.found, self.structs = declarations(self.lines)
        self.methods = methods(self.lines)
        self.uses = uses(self.lines)

    def other(self, module):
        """The Source of the file of `module`, or None. A file that comes with Boreas uses the others that do."""
        if (module, self.ours) in self.seen:
            return self.seen[module, self.ours]
        if self.ours and module + ".bor" in shipped():
            text, path, ours = shipped_text(module), shipped_path(module), True
        else:
            text, ours = self.files.text(module), self.files.is_shipped(module)
            path = self.files.where(module) if isinstance(text, str) else None
        source = Source(text, self.files, path, module, ours, self.seen) if isinstance(text, str) else None
        self.seen[module, self.ours] = source
        return source

    def module_around(self, row):
        """The row of the `module` line around a row, or None."""
        for i in range(min(row, len(self.lines) - 1), -1, -1):
            line = code_part(self.lines[i]).strip()
            if re.match(r"end\s+module\b", line, re.I) and i < row:
                return None
            if re.match(r"module\s+\w", line, re.I):
                return i
        return None

    def top(self, key, home=None):
        """The top-level declaration of a name, rather one in the module that starts at the row `home`."""
        found = [d for d in self.found if d[3] is None and d[0].lower() == key]
        return next((d for d in found if d[1] != MODULE and self.module_around(d[4]) == home), None) or next(iter(found), None)

    def find(self, name, row):
        """(Source, declaration) of a name as it is understood at a row, or None."""
        key, scope, home = name.lower(), enclosing_scope(self.lines, row), self.module_around(row)
        if scope is not None:
            if d := next((d for d in self.found if d[3] == scope and d[0].lower() == key), None):
                return self, d
            if d := self.tested(key, scope, row):
                return self, d
        for start, _, module, names in self.uses:
            around = enclosing_scope(self.lines, start)
            if key in names and around in (None, scope) and self.module_around(start) == home:
                return self.imported(module, key)
        d = self.top(key, home)
        return (self, d) if d else None

    def tested(self, key, scope, row):
        """The declaration of a name that a test gives: `if f is circle as c then`, `select type f as c` with a `case circle`."""
        case = None
        for i in range(row, scope, -1):
            code = code_part(self.lines[i])
            if m := re.search(rf"\bis\s+(\w+)\s+as\s+({key})\b", code, re.I):
                return m.group(2), VARIABLE, m.group(1), scope, i
            if m := re.match(rf"\s*select\s+type\b.*\bas\s+({key})\s*$", code, re.I):
                return m.group(1), VARIABLE, case or "", scope, i
            if case is None and (m := re.match(r"\s*case\s+(\w+)", code, re.I)):
                case = m.group(1)
        return None

    def imported(self, module, key):
        """(Source, declaration) of a name of a module, which is in this file or has its own; `key` None: of the module."""
        own = next((d[4] for d in self.found if d[1] == MODULE and d[0].lower() == module), None)
        source = self if own is not None else self.other(module)
        if source is None:
            return None
        start = next((d for d in source.found if d[1] == MODULE and d[0].lower() == module), None)
        d = source.top(key, start and start[4]) if key else start
        return (source, d) if d else None

    def struct(self, t, row):
        """(Source, name) of the struct or interface that a type names at a row, or None."""
        hit = self.find(base_type(t), row) if t else None
        return (hit[0], hit[1][0].lower()) if hit and hit[1][1] == STRUCT else None

    def member(self, struct, key):
        """(row, type, is it a function) of a field or function of a struct, or None."""
        for name, t, row in self.structs.get(struct, []):
            if name.lower() == key:
                return row, t, False
        for name, row in self.methods.get(struct, []):
            if name.lower() == key:
                return row, result_type(header(self.lines, row)), True
        return None

    def struct_of(self, chain, row):
        """(Source, name) of the struct that a chain like `s.to`, `pts[i]` or `t.plus_hours(2.0)` gives at a row, or None."""
        first, *rest = [re.sub(r"[(\[].*", "", part).strip().lower() for part in re.split(r"\.(?![^(\[]*[)\]])", chain)]
        hit = self.find(first, row)
        if hit is None:
            return None
        source, (name, kind, detail, _, at) = hit
        t = name if kind == STRUCT else detail if kind == VARIABLE else result_type(header(source.lines, at))
        struct = source.struct(t, at)
        for part in rest:
            if struct is None:
                return None
            source, name = struct
            member = source.member(name, part)
            struct = member and source.struct(member[1], member[0])
        return struct


def uses(lines):
    """The `use` lines, as [(first row, last row, module, names)]."""
    found = []
    for i, line in enumerate(lines):
        if re.match(r"\s*use\s", code_part(line), re.I):
            end, text = joined(lines, i)
            if m := re.match(r"use\s+(\w+)\s*:(.*)$", text, re.I):
                found.append((i, end, m.group(1).lower(), {n.strip().lower() for n in m.group(2).split(",")}))
    return found


def joined(lines, row):
    """(last row, text) of the statement that starts at a row, without its comments; `&` continues a line."""
    parts = []
    while True:
        code = code_of(lines[row])
        more = code.endswith("&") and row + 1 < len(lines)
        parts.append(code[:-1].strip() if more else code)
        if not more:
            return row, " ".join(parts)
        row += 1


def header(lines, row):
    """The first line of a procedure, struct and so on, without `public` or `private`."""
    return re.sub(r"^(public|private)\s+", "", joined(lines, row)[1], flags=re.I)


def result_type(text):
    """The type of the one result of a function, from its header; None if it has several, or none."""
    depth = 0
    for i, ch in enumerate(text):
        depth += (ch in "([") - (ch in ")]")
        if depth == 0 and text[i:i + 2] == "->":
            return text[i + 2:].strip() if re.match(r"\s*[A-Za-z_]", text[i + 2:]) else None
    return None


def resolve(src, line, character, path=None, read=None):
    """The declaration of the name at a position (0-based line, UTF-16 character); `path` and `read` as for Files.

    Returns a dict with the word's range on its line, and either `source` (the file), `row`, `column`, `text` (the
    declaration) and `help`, or `builtin` for a built-in function; None if there is no name there or it is not found."""
    lines = src.split("\n")
    if not 0 <= line < len(lines):
        return None
    hit = word_at(lines[line], character)
    if hit is None:
        return None
    start, end, word = hit
    before = lines[line][:start]
    if in_string(before) or "!" in STRING_RE.sub('""', before):   # in a string or a comment
        return None
    key = word.lower()
    source = Source(src, Files(src, path, read))
    result = {"start": start, "end": end, "word": word}

    for first, last, module, names in source.uses:
        if first <= line <= last:
            is_module = line == first and re.match(r"\s*use\s+$", before, re.I)
            found = source.imported(module, None if is_module else key) if is_module or key in names else None
            return {**result, **described(*found)} if found else None

    code = masked(lines[line])[:start]
    if m := CHAIN_RE.search(code):     # a field or function of a struct, after a dot
        struct = source.struct_of(m.group(1), line)
        return {**result, **described_member(*struct, key)} if struct and struct[0].member(struct[1], key) else None
    if code.rstrip().endswith("."):
        return None

    if m := re.match(r"\s*(?:function|subroutine)\s+$", code, re.I):      # the header of a struct's function
        for struct, functions in source.methods.items():
            if any(row == line for _, row in functions):
                return {**result, **described_member(source, struct, key)}
    if enclosing_scope(lines, line) is None:                               # a field, where it is declared
        for struct, fields in source.structs.items():
            if any(row == line and name.lower() == key for name, _, row in fields):
                return {**result, **described_member(source, struct, key)}

    if re.match(r"\s*=(?!=)", masked(lines[line])[end:]) and (m := ARGUMENT_RE.search(code)):      # point(x = 1.0)
        struct = source.struct(m.group(1), line)
        if struct and struct[0].member(struct[1], key):
            return {**result, **described_member(*struct, key)}
    if found := source.find(word, line):
        return {**result, **described(*found)}
    if key in BUILTINS or key in ELEMENTAL:
        return {**result, "builtin": key}
    return None


def described(source, declaration):
    """What is known about a declared name."""
    name, kind, detail, scope, row = declaration
    lines = source.lines
    text, comment = header(lines, row), comment_above(lines, row)
    if row == scope:                                       # a parameter, declared in the header
        text, comment = f"{detail} :: {name}", []
    elif kind == STRUCT:
        text = struct_text(source, name, row)
    elif kind == MODULE:
        text = f"module {name}"
        comment = comment or comment_at_the_top(lines, row)
    elif kind == VARIABLE:
        line = re.sub(r"^(public|private)\s+", "", code_of(lines[row]), flags=re.I)
        text = line[:-1].rstrip() if line.endswith("&") else line
        if "::" not in line:                               # `is circle as c`
            text = f"{detail} :: {name}" if detail else name
        comment = comment_beside(lines[row]) or (comment if scope is None else [])     # (in a procedure, it is about what happens there)
    return {"source": source, "row": row, "column": name_column(lines[row], name, kind), "name": name, "text": text,
            "help": markdown(comment), "module": None if kind == MODULE else source.module}


def described_member(source, struct, key):
    """The same, of a field or function of a struct."""
    row, _, is_function = source.member(struct, key)
    lines = source.lines
    names = source.methods[struct] if is_function else source.structs[struct]
    name = next(n[0] for n in names if n[0].lower() == key)
    shown = next(d[0] for d in source.found if d[1] == STRUCT and d[0].lower() == struct)
    comment = comment_above(lines, row) if is_function else comment_beside(lines[row]) or comment_above(lines, row)
    return {"source": source, "row": row, "column": name_column(lines[row], name, FUNCTION if is_function else VARIABLE), "name": name,
            "text": header(lines, row) + f"\n(function of {shown})" if is_function else code_of(lines[row]) + f"\n(field of {shown})",
            "help": markdown(comment), "module": source.module}


def struct_text(source, name, row):
    """A struct or interface: its fields, with the comments beside them, and the first lines of its functions."""
    lines, key = source.lines, name.lower()
    fields = [(code_of(lines[at]), " ".join(comment_beside(lines[at]))) for _, _, at in source.structs.get(key, [])]
    wide = max((len(code) for code, comment in fields if comment), default=0)
    shown = [f"  {code.ljust(wide)}  ! {comment}" if comment else f"  {code}" for code, comment in fields]
    functions = [f"  {header(lines, at)}" for _, at in source.methods.get(key, [])]
    first = header(lines, row)
    return "\n".join([first, *shown, *([""] if shown and functions else []), *functions, f"end {first.split()[0]}"])


def code_of(line):
    """The line without its comment (and with its strings, unlike code_part)."""
    return split_comment(line)[0].strip()


def comment_beside(line):
    """The comment after the code on a line, as a list of lines like comment_above."""
    code, comment = split_comment(line)
    return [comment[1:].strip()] if comment and code.strip() else []


def comment_above(lines, row):
    """The comment lines that end right above a row, without their `!`."""
    found = []
    while row > 0 and lines[row - 1].strip().startswith("!"):
        row -= 1
        found.insert(0, re.sub(r"^! ?", "", lines[row].strip()))
    return found


def comment_at_the_top(lines, row):
    """The comment a file starts with, if the row is its first line of code."""
    top = [line.strip() for line in lines[:row]]
    if any(line and not line.startswith("!") for line in top):
        return []
    last = next((i for i, line in enumerate(top) if not line and any(top[:i])), row)
    return comment_above(lines, last)


def markdown(comment):
    """The lines of a comment as Markdown: lines that follow each other are one paragraph, and indented ones are code.
    A ruler (`! ------`) is left out."""
    blocks = []                                            # (is it code, its lines)
    for line in comment:
        if re.fullmatch(r"\s*[-=*#!_ ]*\s*", line):
            blocks.append((None, []))
            continue
        code = line.startswith("   ")
        if not blocks or blocks[-1][0] != code:
            blocks.append((code, []))
        blocks[-1][1].append(line.rstrip() if code else escaped(line.strip()))
    shown = []
    for code, found in blocks:
        if code:
            indent = min(len(line) - len(line.lstrip()) for line in found)
            shown.append("\n".join(["```boreas", *(line[indent:] for line in found), "```"]))
        elif found:
            shown.append(" ".join(found))
    return "\n\n".join(shown)


def escaped(text):
    """Text that Markdown shows as it is; what stands between backticks is code."""
    parts = re.split(r"(`[^`]+`)", text)
    return "".join(part if i % 2 else re.sub(r"([\\`*_\[\]<>&#~])", r"\\\1", part) for i, part in enumerate(parts))


def position(lines, row, column):
    return {"line": row, "character": utf16_length(lines[row][:column])}


def definition(src, uri, line, character, path=None, read=None):
    """The LSP Location of the declaration of the name at a position, or None."""
    found = resolve(src, line, character, path, read)
    if not found or "row" not in found:
        return None
    lines = found["source"].lines
    if found["source"].path:
        uri = Path(found["source"].path).as_uri()
    start = position(lines, found["row"], found["column"])
    end = position(lines, found["row"], found["column"] + len(found["name"]))
    return {"uri": uri, "range": {"start": start, "end": end}}


def hover(src, line, character, path=None, read=None):
    """The LSP Hover for the name at a position, or None."""
    found = resolve(src, line, character, path, read)
    if not found:
        return None
    lines = src.split("\n")
    if "builtin" in found:
        value = f"built-in function `{found['builtin']}`"
    else:
        value = "```boreas\n" + found["text"] + "\n```"
        if found["help"]:
            value += "\n\n" + found["help"]
        if found["module"]:
            value += f"\n\n*From the module `{found['module']}`.*"
    return {"contents": {"kind": "markdown", "value": value},
            "range": {"start": position(lines, line, found["start"]), "end": position(lines, line, found["end"])}}
