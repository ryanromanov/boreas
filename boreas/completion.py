"""Completion for `boreas lsp`: the keywords, types, built-ins and the names declared in the
document that start with the word before the cursor. The document is usually half-typed when
completion is asked for, so the names are found by scanning its lines, not by parsing it."""
import re

from .values import BUILTINS, ELEMENTAL
from .parser import KEYWORDS, TYPES

# LSP CompletionItemKind values
FUNCTION, VARIABLE, MODULE, KEYWORD, STRUCT, TYPE = 3, 6, 9, 14, 22, 25

STRING_RE = re.compile(r'"[^"\n]*"?|\'[^\'\n]*\'?')
PROCEDURE_RE = re.compile(r"(?:(?:public|private)\s+)?(function|subroutine)\s+([A-Za-z_]\w*)\s*(\(.*)?$", re.I)
END_RE = re.compile(r"end\s+(function|subroutine|program)\b", re.I)
BLOCK_RE = re.compile(r"(?:(?:public|private)\s+)?(struct|module|interface)\s+([A-Za-z_]\w*)\s*(?:\bis\s.*)?$", re.I)
PROGRAM_RE = re.compile(r"program\b", re.I)
DECL_RE = re.compile(r"(?:\b(?:in|out|inout)\s+)?([A-Za-z_]\w*\??(?:\[(?:[^\[\]]|\[[^\]]*\])*\])?(?:\s*,\s*allocatable)?)\s*::\s*([A-Za-z_]\w*)", re.I)


# the value before a dot: `p.`, `s.to.`, `pts[i].` (and the old `pts(i).`)
CHAIN_RE = re.compile(r"([A-Za-z_]\w*(?:\([^()]*\)|\[[^\[\]]*\])*(?:\.[A-Za-z_]\w*(?:\([^()]*\)|\[[^\[\]]*\])*)*)\.$")


def code_part(line):
    """The line without its strings and comment, so that nothing in them looks like code."""
    return STRING_RE.sub('""', line).split("!", 1)[0]


def parameters(rest):
    """The parameters of a procedure header, from the text after its name, as [(name, kind, type)].
    Commas and `::` count only outside parentheses, so a procedure parameter such as
    `function(real :: x) -> real :: f` is one parameter, `f`, and `x` is not one."""
    found, depth, start, inside = [], 0, None, ""
    for i, ch in enumerate(rest):
        if ch == "(":
            depth += 1
            if depth == 1:
                start = i + 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                inside = rest[start:i]
                break
    parts, depth, piece = [], 0, ""
    for ch in inside:
        depth += (ch in "([") - (ch in ")]")
        if ch == "," and depth == 0:
            parts.append(piece)
            piece = ""
        else:
            piece += ch
    parts.append(piece)
    for part in parts:
        depth, split = 0, None
        for i in range(len(part) - 1):
            depth += (part[i] in "([") - (part[i] in ")]")
            if depth == 0 and part[i:i + 2] == "::":
                split = i
        if split is None:
            continue
        t = re.sub(r"^\s*(?:in|out|inout)\s+", "", part[:split], flags=re.I).strip()
        name = re.match(r"\s*([A-Za-z_]\w*)", part[split + 2:])
        if name and t:
            kind = FUNCTION if re.match(r"(function|subroutine)\s*\(", t, re.I) else VARIABLE
            found.append((name.group(1), kind, t))
    return found


def declarations(lines):
    """The names the lines declare, as [(name, kind, detail, scope, row)], and the fields of each
    struct, as {struct name: [(field, type, row)]}. `scope` is the index of the line that starts the
    enclosing procedure or program, or None for top-level names; `row` is the index of the line
    that declares the name. The functions of a struct are not among the names (see `methods`), but
    what they declare is, and `self`."""
    found, structs, scope, struct, owner = [], {}, None, None, None
    for i, raw in enumerate(lines):
        line = code_part(raw).strip()
        if struct is not None:            # fields are reached through a struct value
            if re.match(r"end\s+(struct|interface)\b", line, re.I):
                struct = scope = None
                continue
            if m := PROCEDURE_RE.match(line):
                scope = i
                found.append(("self", VARIABLE, owner, scope, i))
                found.extend((name, kind, t, scope, i) for name, kind, t in parameters(m.group(3) or ""))
                continue
            if scope is None:
                struct.extend((name, t, i) for t, name in DECL_RE.findall(line))
                continue
        if END_RE.match(line):
            scope = None
            continue
        if m := PROCEDURE_RE.match(line):
            found.append((m.group(2), FUNCTION, line, None, i))
            scope = i
            for name, kind, t in parameters(m.group(3) or ""):
                found.append((name, kind, t, scope, i))
            continue
        if PROGRAM_RE.match(line):
            scope = i
            continue
        if m := BLOCK_RE.match(line):
            is_struct = m.group(1).lower() != "module"
            found.append((m.group(2), STRUCT if is_struct else MODULE, m.group(1).lower(), None, i))
            if is_struct:
                struct, owner, scope = structs.setdefault(m.group(2).lower(), []), m.group(2), None
            continue
        for t, name in DECL_RE.findall(line):
            found.append((name, VARIABLE, t, scope, i))
    return found, structs


def methods(lines):
    """The functions of each struct and interface, as {struct name: [(function, row)]}."""
    found, struct = {}, None
    for i, raw in enumerate(lines):
        line = code_part(raw).strip()
        if re.match(r"end\s+(struct|interface)\b", line, re.I):
            struct = None
        elif (m := BLOCK_RE.match(line)) and m.group(1).lower() != "module":
            struct = found.setdefault(m.group(2).lower(), [])
        elif struct is not None and (m := PROCEDURE_RE.match(line)):
            struct.append((m.group(2), i))
    return found


def base_type(t):
    """The struct or type name of a declared type such as `point?` or `real, allocatable`."""
    return re.match(r"\w*", str(t)).group().lower()


def fields(chain, variables, structs):
    """The fields of the struct that a chain like `s.to` or `pts(i)` names, as [(field, type, row)],
    or None."""
    parts = [re.sub(r"[(\[].*", "", p).strip().lower() for p in chain.split(".")]
    t = variables.get(parts[0])
    for part in parts[1:]:
        t = dict((f.lower(), ft) for f, ft, _ in structs.get(base_type(t or ""), [])).get(part)
    return structs.get(base_type(t or ""))


def in_string(before):
    """Whether the text before the cursor ends inside a string."""
    last = None
    for last in STRING_RE.finditer(before):
        pass
    return bool(last) and last.end() == len(before) and (len(last.group()) == 1 or last.group()[-1] != last.group()[0])


def enclosing_scope(lines, row):
    """The index of the line that starts the procedure or program around `row`, if any."""
    for i in range(min(row, len(lines) - 1), -1, -1):
        line = code_part(lines[i]).strip()
        if (END_RE.match(line) or re.match(r"end\s+(struct|interface|module)\b", line, re.I)) and i < row:
            return None
        if PROCEDURE_RE.match(line) or PROGRAM_RE.match(line):
            return i
    return None


def completions(src, line, character):
    """The LSP completion items at a position (0-based line, UTF-16 character)."""
    lines = src.split("\n")
    if not 0 <= line < len(lines):
        return []
    before = lines[line].encode("utf-16-le")[:character * 2].decode("utf-16-le", "ignore")
    if in_string(before) or code_part(before) != STRING_RE.sub('""', before):   # or in a comment
        return []
    prefix = re.search(r"[A-Za-z_]\w*$", before)
    prefix = prefix.group().lower() if prefix else ""
    scope = enclosing_scope(lines, line)
    found, structs = declarations(lines)
    items, seen = [], set()

    def add(label, kind, detail=None):
        key = label.lower()
        if key in seen or not key.startswith(prefix) or key == prefix:
            return
        seen.add(key)
        # clients sort by sortText, else by label: keep this order, the document's names first
        items.append({"label": label, "kind": kind, **({"detail": detail} if detail else {}),
                      "sortText": "%04d" % len(items)})

    visible = [d for d in found if d[3] is None or d[3] == scope]

    # a struct field after a dot
    if m := CHAIN_RE.search(before[:len(before) - len(prefix)]):
        variables = {name.lower(): detail for name, kind, detail, *_ in visible if kind == VARIABLE}
        for name, t, _ in fields(m.group(1), variables, structs) or []:
            add(name, VARIABLE, t)
        return items
    if before[:len(before) - len(prefix)].endswith("."):     # after a number, say
        return []

    for name, kind, detail, *_ in visible:
        add(name, kind, detail)
    for name in sorted(TYPES):
        add(name, TYPE, "type")
    for name in sorted(set(BUILTINS) | set(ELEMENTAL)):
        add(name, FUNCTION, "built-in")
    for name in sorted(KEYWORDS):
        add(name, KEYWORD, "keyword")
    return items
