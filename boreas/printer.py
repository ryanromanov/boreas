"""Boreas AST -> Boreas source text.

Expressions are printed with Boreas's own precedence (not Fortran's), adding
parentheses only where the Boreas parser would otherwise group differently."""
from .lexer import LangError
from .parser import *

# Higher binds tighter. Mirrors the grammar in parser.py:
# ?? < or < and < not < compare < add < mul < unary < **
PREC = {"??": 0, "or": 1, "and": 2, "==": 4, "/=": 4, "<": 4, "<=": 4, ">": 4, ">=": 4,
        "+": 5, "-": 5, "*": 6, "/": 6, "+%": 5, "-%": 5, "*%": 6, "**": 8}
ATOM = 10


def prec(e):
    if isinstance(e, Binary):
        return PREC[e.op]
    if isinstance(e, Unary):
        return 3 if e.op == "not" else 7
    return ATOM


def generator(g):
    """`value, ... do i = lo, hi[, step]` (the caller adds any parentheses)."""
    body = ", ".join(f"({generator(x)})" if isinstance(x, Gen) else expr(x) for x in g.body)
    step = f", {expr(g.step)}" if g.step is not None else ""
    return f"{body} do {g.var} = {expr(g.lo)}, {expr(g.hi)}{step}"


def _args(args, bracket):
    """The arguments or subscripts of an Apply or FieldAccess, in the brackets or parentheses it was written with."""
    open_, close = ("[", "]") if bracket else ("(", ")")
    return open_ + ", ".join(expr(a) for a in args) + close


def expr(e, need=0):
    s = _expr(e)
    return f"({s})" if prec(e) < need else s


def _expr(e):
    k = type(e)
    if k is Num:
        if isinstance(e.value, float):
            if e.value != e.value or e.value in (float("inf"), float("-inf")):
                raise LangError("cannot print a non-finite number")
            return repr(e.value)
        return str(e.value)
    if k is Str:
        if "\n" in e.value or ('"' in e.value and "'" in e.value):
            raise LangError("a string with a newline, or with both kinds of quote, cannot be written")
        return f"'{e.value}'" if '"' in e.value else f'"{e.value}"'
    if k is Bool:
        return "true" if e.value else "false"
    if k is Var:
        return e.name
    if k is Null:
        return "null"
    if k is ArrayLit:
        if len(e.items) == 1 and isinstance(e.items[0], Gen) and len(e.items[0].body) == 1:
            return "[" + generator(e.items[0]) + "]"            # shorthand: [value do i = 1, n]
        return "[" + ", ".join(f"({generator(x)})" if isinstance(x, Gen) else expr(x) for x in e.items) + "]"
    if k is MatrixLit:
        return "[" + "; ".join(", ".join(expr(x) for x in row) for row in e.rows) + "]"
    if k is Marked:
        return "@" + expr(e.expr)
    if k is CollLit:
        if e.kind == "map":
            return "{" + ", ".join(f"{expr(a)}: {expr(b)}" for a, b in zip(e.keys, e.values)) + "}"
        return "{" + ", ".join(expr(x) for x in e.keys) + "}"
    if k is Slice:
        return ((expr(e.lo) if e.lo is not None else "") + ":" + (expr(e.hi) if e.hi is not None else "")
                + (":" + expr(e.step) if e.step is not None else ""))
    if k is Apply:
        return f"{e.name}{_args(e.args, e.bracket)}" + (_args(e.chain, True) if e.chain is not None else "")
    if k is NamedArg:
        return f"{e.name} = {expr(e.value)}"
    if k is FieldAccess:
        args = "" if e.args is None else _args(e.args, e.bracket)
        if e.chain is not None:
            args += _args(e.chain, True)
        return f"{expr(e.base, ATOM)}.{e.field}{args}"
    if k is Unary:
        sep = " " if e.op == "not" else ""
        return f"{e.op}{sep}{expr(e.operand, prec(e))}"
    if k is Binary:
        p = PREC[e.op]
        if e.op == "**":                  # Boreas: primary ** unary, right-associative
            left, right = expr(e.left, ATOM), expr(e.right, 7)
        elif p == 4:                      # comparisons do not chain
            left, right = expr(e.left, p + 1), expr(e.right, p + 1)
        else:
            left, right = expr(e.left, p), expr(e.right, p + 1)
        return f"{left} {e.op} {right}"
    if k is SelectExpr:                   # several lines; `stmts` indents the continuation lines
        lines = [f"select case {expr(e.subject)}"]
        for a in e.arms:
            lines.append(f"  case {_case_values(a.values)} -> {expr(a.value)}".replace("\n", "\n  "))
        return "\n".join(lines + ["end select"])
    raise LangError(f"cannot print expression {k.__name__}")


def _case_values(values):
    return "default" if values is None else ", ".join(expr(v) for v in values)


def _params(f, method=False):
    """`real :: x, inout integer :: n`; in a struct's function the first parameter is written `self`."""
    out = []
    for n, (typ, name, intent) in enumerate(f.params):
        mode = "" if intent == "in" else intent + " "
        out.append(f"{mode}self" if method and n == 0 else f"{mode}{typ} :: {name}")
    return ", ".join(out)


def _decl_head(d):
    """`public const allocatable real[,]`: modifiers, then the type with its brackets: sizes for a fixed array,
    only commas (the rank) for an allocatable one."""
    head = ("public " if d.public else "") + ("const " if d.const else "") \
        + ("allocatable " if d.allocatable else "") + str(d.type)
    if d.dims is not None:
        head += "[" + (",".join("" for _ in d.dims) if d.allocatable else ", ".join(expr(x) for x in d.dims)) + "]"
    return head


def _decl_entity(d):
    s = d.name
    if d.init is not None:
        s += " = " + expr(d.init)
    return s


def _comment(text):
    return "! " + " ".join(str(text).split())


def _label(s):
    return f"{s.label}: " if s.label else ""


def _end_do(s):
    return "end do" + (" " + s.label if s.label else "")


def stmts(body, depth=1):
    """Print a statement list, one statement per line."""
    pad = "  " * depth
    flat = []
    for s in body:
        flat.extend(s if isinstance(s, list) else [s])
    lines = []
    for s in flat:
        lines.extend(stmt(s, depth))
    return _indent_continuations(lines, pad)


def _indent_continuations(lines, pad):
    """A line holding a multi-line expression (a select) continues at the statement's indentation."""
    out = []
    for l in lines:
        first, *rest = l.split("\n")
        out.append(first)
        out.extend(pad + r for r in rest)
    return out


def stmt(s, depth):
    pad = "  " * depth
    k = type(s)
    if isinstance(s, Comment):
        return [pad + _comment(s.text)]
    if k is Assign:
        return [f"{pad}{'@' if s.update else ''}{expr(s.target)} = {expr(s.value)}"]
    if k is Print:
        if not s.args and not s.newline:
            raise LangError("print needs at least one value")
        word = ("write" if s.to is not None else "print") + ("ln" if s.newline else "")
        parts = ([expr(s.to)] if s.to is not None else []) + [expr(a) for a in s.args]
        return [f"{pad}{word}(" + ", ".join(parts) + ")"]
    if k is Close:
        return [pad + "close " + expr(s.file)]
    if k is Stop:
        return [pad + "stop" + (" " + expr(s.code) if s.code is not None else "")]
    if k is Call:
        who = ("@" if s.receiver_mark else "") + expr(s.receiver) + "." if s.receiver is not None else ""
        marks = s.marks or [False] * len(s.args)
        return [f"{pad}call {who}{s.name}(" + ", ".join(("@" if m else "") + expr(a) for a, m in zip(s.args, marks)) + ")"]
    if k is Return:
        return [pad + "return" + (" " + expr(s.value) if s.value is not None else "")]
    if k is ReturnMany:
        return [pad + "return " + ", ".join(expr(v) for v in s.values)]
    if k is MultiAssign:
        targets = ", ".join("_" if t is None else ("@" if u else "") + expr(t) for t, u in s.targets)
        return [f"{pad}({targets}) = {expr(s.value)}"]
    if k is Exit:
        return [pad + "exit" + (" " + s.label if s.label else "")]
    if k is Cycle:
        return [pad + "cycle" + (" " + s.label if s.label else "")]
    if k is Break:
        return [pad + "break"]
    if k is ExprStmt:
        return [pad + expr(s.expr)]
    if k is If:
        lines = []
        for n, (cond, body) in enumerate(s.branches):
            text = (f"{expr(cond.subject)} is {cond.type}" + (f" as {cond.var}" if cond.var else "")
                    if isinstance(cond, IsType) else expr(cond))
            lines.append(f"{pad}{'if' if n == 0 else 'else if'} {text} then")
            lines.extend(stmts(body, depth + 1))
        if s.orelse:
            lines.append(pad + "else")
            lines.extend(stmts(s.orelse, depth + 1))
        lines.append(pad + "end if")
        return lines
    if k is Where:
        lines = [f"{pad}where {expr(s.cond)} then"] + stmts(s.body, depth + 1)
        if s.orelse:
            lines += [pad + "elsewhere"] + stmts(s.orelse, depth + 1)
        return lines + [pad + "end where"]
    if k is SelectType:
        lines = [f"{pad}select type {expr(s.subject)} as {s.var}"]
        for c in s.cases:
            lines.append(f"{pad}  case {'default' if c.values is None else c.values}")
            lines.extend(stmts(c.body, depth + 2))
        return lines + [pad + "end select"]
    if k is Select:
        lines = [f"{pad}select case {'fallthrough ' if s.flow else ''}{expr(s.subject)}"]
        for c in s.cases:
            lines.append(f"{pad}  case {_case_values(c.values)}")
            lines.extend(stmts(c.body, depth + 2))
        return lines + [pad + "end select"]
    if k is Do:
        head = f"{pad}{_label(s)}do {s.var} = {expr(s.lo)}, {expr(s.hi)}"
        if s.step is not None:
            head += f", {expr(s.step)}"
        return [head] + stmts(s.body, depth + 1) + [pad + _end_do(s)]
    if k is DoEach:
        return [f"{pad}{_label(s)}do {', '.join(s.vars)} in {expr(s.source)}"] + stmts(s.body, depth + 1) + [pad + _end_do(s)]
    if k is DoWhile:
        return [f"{pad}{_label(s)}do while {expr(s.cond)}"] + stmts(s.body, depth + 1) + [pad + _end_do(s)]
    if k is Allocate:
        return [f"{pad}allocate {'@' if s.update else ''}{expr(s.place) if s.place else s.name}[" + ", ".join(expr(x) for x in s.dims) + "]"]
    if k is Deallocate:
        return [f"{pad}deallocate {'@' if s.update else ''}{expr(s.place) if s.place else s.name}"]
    if k is Decl:
        return [f"{pad}{_decl_head(s)} :: {_decl_entity(s)}"]
    raise LangError(f"cannot print statement {k.__name__}")


def _uses(uses, depth=1):
    return ["  " * depth + f"use {u.module}: " + ", ".join(u.names) for u in uses]


def interface(d):
    lines = [f"{'public ' if d.public else ''}interface {d.name}"]
    for f in d.functions.values():
        kind = "subroutine" if f.is_sub else "function"
        head = f"  {kind} {f.name}({_params(f, True)})"
        lines.append(head + (f" -> {f.ret}" if f.ret else ""))
    return lines + ["end interface"]


def struct(r):
    is_ = (" is " + ", ".join(n for n, _ in r.implements)) if r.implements else ""
    lines = [f"{'public ' if r.public else ''}struct {r.name}{is_}"]
    lines.extend(stmts(r.fields))
    for f in r.functions.values():
        lines.append("")
        lines.extend("  " + l if l else l for l in procedure(f, method=True))
    return lines + ["end struct"]


def module(m):
    lines = [_comment(c) for c in m.comments] + [f"module {m.name}"] + _uses(m.uses)
    for d in m.interfaces.values():
        lines.extend("  " + l if l else l for l in interface(d))
    for r in m.structs.values():
        lines.extend("  " + l if l else l for l in struct(r))
    lines.extend(stmts(m.decls))
    for f in m.functions.values():
        lines.extend("  " + l if l else l for l in procedure(f))
    return lines + [f"end module {m.name}"]


def procedure(f, method=False):
    kind = "subroutine" if f.is_sub else "function"
    lines = [_comment(c) for c in f.comments]
    head = f"{'public ' if f.public else ''}{kind} {f.name}({_params(f, method)})"
    if f.ret:
        head += f" -> {f.ret}"
    lines.append(head)
    lines.extend(_uses(f.uses))
    lines.extend(stmts(f.body))
    lines.append(f"end {kind}")
    return lines


def to_source(unit, header=()):
    """Render a whole Unit. `header` is a sequence of comment lines for the top."""
    blocks = []
    if header:
        blocks.append([_comment(h) for h in header])
    if unit.ieee:
        blocks.append(["use ieee"])
    for d in unit.interfaces.values():
        blocks.append(interface(d))
    for r in unit.structs.values():
        blocks.append(struct(r))
    for m in unit.modules.values():
        blocks.append(module(m))
    for f in unit.functions.values():
        blocks.append(procedure(f))
    if unit.program is not None:
        p = unit.program
        blocks.append([_comment(c) for c in p.comments] + [f"program {p.name}"]
                      + _uses(p.uses) + stmts(p.body) + [f"end program {p.name}"])
    return "\n\n".join("\n".join(b) for b in blocks) + "\n"


def without_comments(unit):
    """A deep copy of `unit` with every comment removed (for structural round-trip checks)."""
    import copy
    u = copy.deepcopy(unit)

    def strip(stmts):
        stmts[:] = [s for s in stmts if not isinstance(s, Comment)]
        for s in stmts:
            if isinstance(s, If):
                for _, b in s.branches:
                    strip(b)
                strip(s.orelse)
            elif isinstance(s, (Do, DoEach, DoWhile)):
                strip(s.body)
            elif isinstance(s, Where):
                strip(s.body)
                strip(s.orelse)
            elif isinstance(s, Select):
                for c in s.cases:
                    strip(c.body)

    for m in u.modules.values():
        m.comments = []
    for f in list(u.functions.values()) + [f for m in u.modules.values() for f in m.functions.values()]:
        f.comments = []
        strip(f.body)
    if u.program is not None:
        u.program.comments = []
        strip(u.program.body)
    return u
