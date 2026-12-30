"""The static type checker, first part: it works out the type of every expression it can, without running the program.

`infer(unit, linked)` returns a Checker whose `types` maps `id(node)` to a `Type` (types.py). Anything it cannot work
out is UNKNOWN, and UNKNOWN never makes an error. A type that depends on a value (`floor(x)` is an `int32` or an
`int` depending on how big the answer is) is also UNKNOWN: those are recorded in `Checker.value_dependent`, because a
compiler needs them decided."""
import re
from dataclasses import replace
from types import SimpleNamespace
from . import types as T
from .parser import (Allocate, Apply, ArrayLit, Assign, Bool, Binary, Call, Case, Deallocate, Decl, ResultList, ReturnMany, Do, DoEach, DoWhile, FieldAccess, Gen, If, IsType, Stop, Where,
                     CollLit, MapType, MatrixLit, MultiAssign, NamedArg, SetType, Null, Num, Print, Return, Select, SelectExpr, Break, Exit, SelectType, Slice, Str, Unary, Var,
                     NOT_LITERAL, is_optional, literal_value, root_name, show_value, literal_type)
from .tree import STATEMENTS, bodies, children, declared_before, names_used_by, statements_in, walk
from .types import (COMPLEX, INT, INT32, LOGICAL, NULL, REAL, REAL32, STRING, UNKNOWN, Type, parse, promote)
from .kinds import INT_RANGE, LO32, HI32

NARROW_INTS = ("int8", "int16", "int32")    # narrowest first: a whole-number literal next to one takes its width
from .lexer import LangError
from .values import article_for

TAKES_SCALAR = T.SCALAR_KINDS - {"file"}


ARRAY_VALUES = {f"{k}[{',' * (r - 1)}]": Type(k, r) for k in (*T.NUMBERS, "logical", "string") for r in (1, 2, 3)}    # a map's values that are arrays

SET_VALUES = ("set[string]", *(f"set[{k}]" for k in T.INTEGERS))


def rank_of(args):
    """The rank of an elementwise result: 0 for all single values, the arrays' rank otherwise, -1 if unknown."""
    ranks = [a.rank for a in args]
    if any(r < 0 for r in ranks):
        return -1
    return max(ranks, default=0)


def float_kind(args):
    """The kind a real-valued function gives: complex for a complex argument, a single for single arguments only."""
    kinds = {a.kind for a in args}
    if "complex" in kinds:
        return "complex"
    return "real32" if "real32" in kinds and "real" not in kinds else "real"


def elemental(kind_of):
    def rule(args):
        if not args or not all(a.known and a.is_number for a in args):
            return UNKNOWN
        return Type(kind_of(args), rank_of(args))
    return rule


def fixed(result):
    """A function that always gives `result` (a Type), whatever its arguments."""
    return lambda args: result


def of_first(args):
    return args[0].unwrapped() if args and args[0].known else UNKNOWN


def reduction(args):
    """sum, product, maxval, minval: the element kind; with `dim`, one rank less."""
    if not args or not args[0].known or not args[0].is_number:
        return UNKNOWN
    a = args[0]
    if len(args) == 1 or a.rank < 0:
        return a.element() if len(args) == 1 else UNKNOWN
    return a.with_rank(a.rank - 1) if a.rank > 1 else a.element()


def logical_reduction(args):
    if not args or not args[0].known:
        return UNKNOWN
    a = args[0]
    if len(args) == 1:
        return LOGICAL
    return Type("logical", a.rank - 1) if a.rank > 1 else LOGICAL


def counting(args):
    if not args or not args[0].known:
        return UNKNOWN
    a = args[0]
    if len(args) == 1:
        return INT
    return Type("int", a.rank - 1) if a.rank > 1 else INT


def locating(takes_value):
    def rule(args):
        if not args or not args[0].known:
            return UNKNOWN
        a = args[0]
        dim_given = len(args) > (2 if takes_value else 1) and not (isinstance(args[-1], Type) and args[-1].kind == "logical"
                                                                   and len(args) == (3 if takes_value else 2))
        if a.rank < 0:
            return UNKNOWN
        if a.rank == 1:
            return INT
        return Type("int", a.rank - 1) if dim_given and a.rank > 1 else Type("int", 1)
    return rule


def numeric_kind(args):
    kinds = [a.kind for a in args]
    kind = kinds[0]
    for k in kinds[1:]:
        kind = promote(kind, k)
    return kind


def abs_kind(args):
    return "real" if args[0].kind == "complex" else args[0].kind


def conversion(kind):
    return elemental(lambda args: kind)


def widest(args):
    """max and min: the widest kind of the arguments (mixed numbers widen, so `max(3, 2.5)` is 2.5 and `max(3, 2.0)` 3.0)."""
    if len(args) < 2 or not all(a.known for a in args):
        return UNKNOWN
    if all(a.kind == "string" for a in args):
        return Type("string", rank_of(args))
    if not all(a.is_number and a.kind != "complex" for a in args):
        return UNKNOWN
    return Type(numeric_kind(args), rank_of(args))


def whole_number(args):
    """floor, ceiling, nint: an int for a real, an int32 for a real32 (a whole number stays as it is)."""
    if len(args) != 1 or not args[0].known or not args[0].is_number or args[0].kind == "complex":
        return UNKNOWN
    a = args[0]
    kind = {"real": "int", "real32": "int32"}.get(a.kind, a.kind)
    return Type(kind, a.rank)


def matmul(args):
    if len(args) != 2 or not all(a.known and a.is_number for a in args):
        return UNKNOWN
    a, b = args
    if a.rank not in (1, 2) or b.rank not in (1, 2):
        return UNKNOWN
    kind = promote(a.kind, b.kind)
    if a.rank == 2 and b.rank == 2:
        return Type(kind, 2)
    return Type(kind, 1)


def dot(args):
    if len(args) != 2 or not all(a.known and a.is_number for a in args):
        return UNKNOWN
    return Type(promote(args[0].kind, args[1].kind))


def reshape(args):
    if not args or not args[0].known:
        return UNKNOWN
    return Type(args[0].kind, -1, False, args[0].name)


def keep(args):
    return args[0].unwrapped() if args and args[0].known and args[0].rank != 0 else UNKNOWN


def vector_of(kind):
    return fixed(Type(kind, 1))


def bits(args):
    """iand, ior, ieor: the wider integer of the two."""
    if not args or not all(a.known and a.kind in T.INTEGERS for a in args):
        return UNKNOWN
    return Type(numeric_kind(args[:2]), rank_of(args))


def first_integer(args):
    if not args or not args[0].known or args[0].kind not in T.INTEGERS:
        return UNKNOWN
    return Type(args[0].kind, rank_of(args))


def shape_rule(args):
    return Type("int", 1) if len(args) == 1 else UNKNOWN


def bounds(args):
    return Type("int", 1) if len(args) == 1 else INT


def epsilon_like(args):
    return args[0].element() if args and args[0].known and args[0].is_number else UNKNOWN


FLOATS = ("sqrt", "sin", "cos", "tan", "asin", "acos", "atan", "sinh", "cosh", "tanh", "asinh", "acosh", "atanh", "exp",
          "log", "log10", "gamma", "log_gamma", "erf", "erfc", "hypot", "atan2", "bessel_j0", "bessel_j1", "bessel_y0",
          "bessel_y1", "bessel_jn", "bessel_yn")

BUILTIN_RULES = {name: elemental(float_kind) for name in FLOATS}
BUILTIN_RULES.update({
    "abs": elemental(abs_kind), "mod": elemental(numeric_kind), "modulo": elemental(numeric_kind),
    "sign": elemental(numeric_kind), "dim": elemental(numeric_kind),
    "aint": elemental(float_kind), "anint": elemental(float_kind),
    "real": conversion("real"), "real64": conversion("real"), "real32": conversion("real32"),
    "int": conversion("int"), "int32": conversion("int32"), "int8": conversion("int8"),
    "int16": conversion("int16"), "int64": conversion("int"),
    "max": widest, "min": widest, "floor": whole_number, "ceiling": whole_number, "nint": whole_number,
    "isnan": lambda args: Type("logical", rank_of(args)) if args and args[0].known else UNKNOWN,
    "isinf": lambda args: Type("logical", rank_of(args)) if args and args[0].known else UNKNOWN,
    "cmplx": elemental(lambda args: "complex"), "conjg": elemental(lambda args: "complex"),
    "aimag": elemental(lambda args: "real"),
    "iand": bits, "ior": bits, "ieor": bits, "bitnot": first_integer, "ishft": first_integer, "shiftl": first_integer,
    "shiftr": first_integer, "shifta": first_integer, "ibset": first_integer, "ibclr": first_integer,
    "ibits": first_integer, "btest": lambda args: Type("logical", rank_of(args)) if args and args[0].known else UNKNOWN,
    "popcnt": lambda args: Type("int", rank_of(args)) if args and args[0].known else UNKNOWN,
    "leadz": lambda args: Type("int", rank_of(args)) if args and args[0].known else UNKNOWN,
    "trailz": lambda args: Type("int", rank_of(args)) if args and args[0].known else UNKNOWN,
    "bit_size": fixed(INT),
    "size": fixed(INT), "len": fixed(INT), "len_trim": fixed(INT), "index": fixed(INT),
    "scan": fixed(INT), "verify": fixed(INT), "iachar": fixed(INT), "argument_count": fixed(INT),
    "count": counting, "shape": shape_rule, "lbound": bounds, "ubound": bounds,
    "sum": reduction, "product": reduction, "maxval": reduction, "minval": reduction,
    "any": logical_reduction, "all": logical_reduction,
    "maxloc": locating(False), "minloc": locating(False), "findloc": locating(True),
    "matmul": matmul, "dot_product": dot, "transpose": keep, "reshape": reshape,
    "norm2": lambda args: Type(float_kind(args)) if args and args[0].known and args[0].is_number else UNKNOWN,
    "pack": lambda args: Type(args[0].kind, 1, False, args[0].name) if args and args[0].known and args[0].is_array else UNKNOWN,
    "spread": lambda args: Type(args[0].kind, max(args[0].rank, 0) + 1, False, args[0].name) if args and args[0].known and args[0].rank >= 0 else UNKNOWN,
    "cshift": keep, "sort": keep, "sort_index": lambda args: Type("int", 1) if args and args[0].known and args[0].rank >= 1 else UNKNOWN,
    "clock": fixed(REAL), "flatten": lambda args: Type(args[0].kind, 1, False, args[0].name) if args and args[0].known and args[0].is_array else UNKNOWN,
    "merge": lambda args: Type(args[0].kind, rank_of(args), False, args[0].name) if len(args) == 3
    and all(a.known for a in args) and args[0].kind == args[1].kind and args[0].rank >= 0 else UNKNOWN,
    "trim": fixed(STRING), "upper": fixed(STRING), "lower": fixed(STRING), "replace": fixed(STRING),
    "join": fixed(STRING), "adjustl": fixed(STRING), "adjustr": fixed(STRING), "repeat": fixed(STRING),
    "achar": fixed(STRING), "fixed": fixed(STRING), "right": fixed(STRING), "left": fixed(STRING),
    "text": fixed(STRING), "scientific": fixed(STRING), "general": fixed(STRING), "tf": fixed(STRING),
    "argument": fixed(STRING),
    "contains": fixed(LOGICAL), "starts_with": fixed(LOGICAL), "ends_with": fixed(LOGICAL),
    "need": lambda args: Type(args[0].kind, 0, False, args[0].name) if len(args) == 1 and args[0].known and args[0].rank == 0
    and args[0].kind not in ("null", "map", "set") else UNKNOWN,
    "allocated": fixed(LOGICAL), "present": fixed(LOGICAL), "has": fixed(LOGICAL), "exists": fixed(LOGICAL),
    "split": vector_of("string"), "fields": vector_of("string"),
    "field": fixed(Type("string", 0, True)), "read_line": fixed(Type("string", 0, True)),
    "to_integer": fixed(Type("int", 0, True)), "to_real": fixed(Type("real", 0, True)),
    "to_logical": fixed(Type("logical", 0, True)),
    "random": fixed(REAL), "nan": fixed(REAL), "infinity": fixed(REAL),
    "get": lambda args: UNKNOWN if len(args) != 2 or args[0].kind != "map" or len(args[0].args) != 2
    else Type(args[0].args[1], 0, True) if args[0].args[1] in TAKES_SCALAR
    else Type(ARRAY_VALUES[args[0].args[1]].kind, ARRAY_VALUES[args[0].args[1]].rank, True) if args[0].args[1] in ARRAY_VALUES else UNKNOWN,
    "keys": lambda args: Type(args[0].args[0], 1) if len(args) == 1 and args[0].kind in ("map", "set") and args[0].args
    and args[0].args[0] in TAKES_SCALAR else UNKNOWN,
    "values": lambda args: Type(args[0].args[1], 1) if len(args) == 1 and args[0].kind == "map" and len(args[0].args) == 2
    and args[0].args[1] in TAKES_SCALAR else UNKNOWN,
    "huge": epsilon_like, "epsilon": epsilon_like, "tiny": epsilon_like,
    "read_bytes": vector_of("int"), "open": fixed(Type("file")), "try_open": fixed(Type("file", 0, True)),
})
VALUE_DEPENDENT = set()          # functions whose type depends on a value: there are none now (see D77)


SETTLES = (*T.NUMBERS, "logical", "string", "struct", "interface")      # the kinds of array `[]` can become


def empty_literal(e):
    """Is `e` an array literal without a single value: `[]`, or only such ones, `[[], []]`?"""
    return type(e) is ArrayLit and all(empty_literal(x) for x in e.items)


def null_item(items):
    """The place (from 1) of the first `null` written among the items of an array literal, generators included, or None."""
    return next((n for n, x in enumerate(items, 1) if type(x) is Null or type(x) is Gen and null_item(x.body)), None)


def leaves(items):
    """The values of an array literal's items, with each generator's body in place of the generator."""
    for x in items:
        if isinstance(x, Gen):
            yield from leaves(x.body)
        else:
            yield x


def placed(node, nodes):
    """`node` if it knows its column, else the first of its parts or of `nodes` that does (for where to point a mistake)."""
    for n in [*walk(node), *nodes]:
        if getattr(n, "col", 0):
            return n
    return node


def ends(body):
    """Whether running `body` surely ends in a return or a stop, never reaching its end (Go's rule of a terminating
    statement): the last statement is a return or stop, an `if` with an `else` whose every branch ends so, a `select`
    with a `case default` whose every case ends so (with `fallthrough`, a case may instead go on into one that does)
    and that no `break` leaves, or a `do while true` loop that no `exit` leaves."""
    s = next((s for s in reversed(body) if type(s).__name__ != "Comment"), None)
    if isinstance(s, (Return, ReturnMany, Stop)):
        return True
    if isinstance(s, If):
        return bool(s.orelse) and ends(s.orelse) and all(ends(b) for _, b in s.branches)
    if isinstance(s, Select):
        if not any(c.values is None for c in s.cases) or any(left_by(c.body, Break) for c in s.cases):
            return False
        done = False
        for c in reversed(s.cases):                 # with fallthrough, a case that does not end goes on into the next
            done = ends(c.body) or (s.flow and done)
            if not done:
                return False
        return True
    if isinstance(s, DoWhile):
        return isinstance(s.cond, Bool) and s.cond.value is True and not left_by(s.body, Exit, s.label)
    return False


def left_by(body, kind, label=None):
    """Whether a `break` (kind Break) in `body` leaves the select statement it is in, or an `exit` (kind Exit) the loop
    labelled `label`: one not inside a nested select (for break) or loop (for an unlabelled exit)."""
    for s in body:
        if isinstance(s, kind) and (kind is Break or s.label is None or s.label == label):
            return True
        nested = isinstance(s, Select) if kind is Break else isinstance(s, (Do, DoEach, DoWhile))
        for inner in bodies(s):
            if nested:
                if kind is Exit and label is not None and any(isinstance(n, Exit) and n.label == label for n in statements_in(inner)):
                    return True
            elif left_by(inner, kind, label):
                return True
    return False


def literal_fits(v, kind):
    """Can the number literal `v` be a `kind`: a whole number one of any kind it fits in, a real one a real or complex."""
    if isinstance(v, int):
        return INT_RANGE[kind][0] <= v <= INT_RANGE[kind][1] if kind in INT_RANGE else True
    if isinstance(v, float):
        return kind in ("real32", "real", "complex")
    return kind == "complex"


class Checker:
    def __init__(self, unit, linked):
        self.unit, self.linked = unit, linked
        self.types = {}                 # id(node) -> Type
        self.value_dependent = []       # (line, what): expressions whose type depends on a value
        self.keep = []                  # the nodes, so that their ids stay valid
        self.errors = []                # (line, col, message, length): mistakes the checker is sure of
        self.conv = {}                  # id(node) -> the type its value is converted to where it is used (for the compiler)
        self.map_fields = {}            # id(`r.m[k]`) -> the type of the map that is a field
        self.printed = ()               # ids of the arguments of the println being looked at
        self.where = {}                 # error -> the statement it was found in
        self.mixed_items = {}           # id(array literal) -> (its item types, line, statement): structs of more than one type in it
        self.homes = {}                 # id(array literal) -> the type of array it is stored in, passed as or returned as
        self.line = 0                   # the line of the statement being looked at
        self.stmt = None                # ... and the statement itself
        self.func = None                # the function being looked at
        self.procs = {}                 # callback parameter name -> its ProcType (per procedure)

    # -- procedures ---------------------------------------------------------
    def run(self):
        u, linked = self.unit, self.linked
        for f in self.all_functions():
            scope = linked.scopes.get(id(f))
            if scope is not None:
                self.func = f
                self.procedure(f.params, f.body, scope)
            if f.ret is not None and not f.is_sub and f.body is not None and not ends(f.body):
                ret, self.stmt = f.ret, None
                self.error(f"function {f.name} must return {len(ret.types)} values: return a, b" if isinstance(ret, ResultList)
                           else f"function {f.name} must return a {ret}", SimpleNamespace(line=f.end_line))
        self.func = None
        if u.program is not None and linked.program_scope is not None:
            self.procedure([], u.program.body, linked.program_scope)
        self.mixed_literals()
        from .shared import SharedUse
        shared = SharedUse(self)
        for node, message in [*shared.problems(), *shared.too_early()]:
            self.stmt = node
            self.error(message, node)
        return self

    def all_functions(self):
        u = self.unit
        out = list(u.functions.values())
        for mod in u.modules.values():
            out += mod.functions.values()
            for r in mod.structs.values():
                out += r.functions.values()
        for r in u.structs.values():
            out += r.functions.values()
        return out + [s.func for s in self.linked.starters]

    def struct_def(self, name):
        """The struct called `name` seen here, or else the one struct of that name in the file: a module's variable can be of a
        struct the module keeps to itself (`use bank: main`, then `main.total`)."""
        rdef = self.scope.structs.get(name)
        if rdef is not None:
            return rdef
        u = self.unit
        found = {id(r): r for r in list(u.structs.values()) + [r for m in u.modules.values() for r in m.structs.values()] if r.name == name}
        return next(iter(found.values())) if len(found) == 1 else None

    def slot_home(self, slot):
        """The scope of the module that declares the module variable `slot` (the same slot is shared by every scope that imports it)."""
        linked = self.linked
        for sc in list(linked.owner.values()) + list(linked.scopes.values()):
            for name, other in sc.consts.items():
                if other is slot and sc.structs is not None and isinstance(typ_base(slot[0]), str) and typ_base(slot[0]) in sc.structs:
                    return sc
        return None

    def slot_type(self, slot, scope):
        typ, value = slot[0], slot[1]
        rank = value.rank if hasattr(value, "rank") and hasattr(value, "shape") else 0
        if rank == 0 and slot[2]:
            rank = slot[4] if len(slot) > 4 else -1
        t = parse(typ, scope, max(rank, 0))
        if not t.known and len(slot) > 3 and slot[3] == "module":     # `use bank: main`: of a struct only the module sees
            home = self.slot_home(slot)
            if home is not None and home is not scope:
                t = parse(typ, home, max(rank, 0))
        return Type(t.kind, rank, t.optional, t.name) if t.known and rank != 0 and t.rank == 0 else t

    def decl_type(self, d, scope):
        rank = len(d.dims) if isinstance(d.dims, list) else 0
        t = parse(d.type, scope, rank)
        return t

    def procedure(self, params, body, scope):
        env = {}
        self.procs = {}
        for name, slot in scope.consts.items():
            env[name] = self.slot_type(slot, scope)
        self.fixed = {name: "const" for name, slot in scope.consts.items() if len(slot) > 3 and slot[3] == "const"}
        for typ, name, intent in params:
            env[name] = parse(typ, scope)
            self.fixed[name] = "in" if intent == "in" else None
            if not isinstance(typ, str) and hasattr(typ, "params"):
                self.procs[name] = typ
        declared = {}
        self.body = body
        self.decls = [d for d in walk(body) if isinstance(d, Decl)]
        self.locals = {name for _, name, _ in params} | {d.name for d in self.decls}
        self.select_names = {n.var for n in walk(body) if isinstance(n, SelectType) and n.var}
        for node in walk(body):
            if isinstance(node, Decl):
                declared.setdefault(node.name, set()).add(node.const)
        for name, consts in declared.items():            # (a name declared both ways, in different blocks, is a mistake: see below)
            self.fixed[name] = "const" if consts == {True} else None
        # what the linker's slot of each name says: its intent ("out", "inout", "module", "const", or None for a local)
        # and whether it is an allocatable array (None: not sure)
        self.intent = {name: (slot[3] if len(slot) > 3 else None) for name, slot in scope.consts.items()}
        self.alloc = {name: len(slot) > 4 for name, slot in scope.consts.items()}
        self.outer = set(scope.consts)                    # names already there when the body starts
        for typ, name, intent in params:
            self.intent[name], self.alloc[name] = intent, None
            self.outer.add(name)
        allocs = {}
        for node in walk(body):
            if isinstance(node, Decl):
                allocs.setdefault(node.name, set()).add(bool(node.allocatable))
                self.intent.setdefault(node.name, None)
        for name, kinds in allocs.items():
            if name not in self.outer:
                self.alloc[name] = (True in kinds) if len(kinds) == 1 else None
        if "pi" not in env and "pi" not in declared:      # the constant every program has, until it declares its own
            self.fixed["pi"] = self.intent["pi"] = "const"
        first = {}                                        # name -> its first declaration: another block may declare it again, with the same type
        for node in walk(body):
            if isinstance(node, Decl):
                t = env[node.name] = self.decl_type(node, scope)
                shown = str(node.type) if isinstance(node.type, (MapType, SetType)) else str(t)
                was, line, before, const = first.setdefault(node.name, (t, node.line, shown, node.const))
                if (was if was.known else None) != (t if t.known else None) and node.name not in self.outer:
                    self.stmt = node
                    self.error(f"'{node.name}' is declared as {before} on line {line} and as {shown} here: one name has one type in a procedure", node)
                elif bool(const) != bool(node.const) and node.name not in self.outer:
                    self.stmt = node
                    what = ("a constant", "a variable") if const else ("a variable", "a constant")
                    self.error(f"'{node.name}' is {what[0]} on line {line} and {what[1]} here: give one of them another name", node)
            elif isinstance(node, IsType) and node.var:
                env[node.var] = Type("interface" if node.type in scope.interfaces else "struct", 0, False, node.type)
            elif isinstance(node, SelectType):
                env[node.var] = UNKNOWN
        self.check_blocks(body, {}, {}, first, set())
        self.scope = scope
        self.mixed = {}              # select expressions whose arms are structs of several types, in the statement being checked
        over = {}                    # id(statement) -> the names a select type or `is` gives its copy, with their types there
        for s in statements_in(body):
            self.line = getattr(s, "line", 0) or self.line
            self.stmt = s
            here = {**env, **over[id(s)]} if id(s) in over else env
            self.printed = {id(a) for a in s.args} if isinstance(s, Print) else ()
            for operand in self.operands(s):
                self.expr(operand, here)
            self.check_statement(s, here)
            for name, t, inner in self.copies(s, scope):
                for n in statements_in(inner):
                    over.setdefault(id(n), {})[name] = t
        from .optionals import check_optionals
        check_optionals(self, env, params, body)

    def copies(self, s, scope):
        """(name, type, statements) for each copy `s` makes: a select type's case variable inside its case, `c` of
        `x is circle as c` inside the branch. (The type of the subject has been worked out by now.)"""
        if isinstance(s, SelectType) and s.var:
            subject = self.types.get(id(s.subject), UNKNOWN)
            for c in s.cases:
                if c.values is None:
                    t = subject if subject.known else UNKNOWN
                else:
                    t = Type("interface" if c.values in scope.interfaces else "struct", 0, False, c.values)
                yield s.var, t, c.body
        elif isinstance(s, If):
            for cond, body in s.branches:
                if isinstance(cond, IsType) and cond.var:
                    yield cond.var, Type("interface" if cond.type in scope.interfaces else "struct", 0, False, cond.type), body

    @staticmethod
    def operands(s):
        """The expressions that belong directly to the statement `s`."""
        for c in children(s):
            if isinstance(c, tuple(STATEMENTS)):
                continue
            if isinstance(c, Case):
                for x in children(c):
                    if not isinstance(x, tuple(STATEMENTS)):
                        yield x
            else:
                yield c

    # -- expressions --------------------------------------------------------
    def expr(self, e, env):
        if isinstance(e, list):
            return [self.expr(x, env) for x in e]
        if e is None or not hasattr(e, "__dataclass_fields__"):
            return UNKNOWN
        t = self.infer(e, env)
        self.types[id(e)] = t
        self.keep.append(e)
        return t

    def infer(self, e, env):
        k = type(e)
        if k is Num:
            if isinstance(e.value, bool):
                return LOGICAL
            if isinstance(e.value, int):
                return INT
            if isinstance(e.value, float):
                return REAL
            return UNKNOWN
        if k is Str:
            return STRING
        if k is Bool:
            return LOGICAL
        if k is Null:
            return NULL
        if k is Var:
            if e.name in env:
                return env[e.name]
            return REAL if e.name == "pi" else UNKNOWN
        if k is Unary:
            t = self.expr(e.operand, env)
            self.bare_empty([e.operand])
            if type(e.operand) is Null:                      # -null, not null
                self.error(f"'{e.op}' cannot be used with null; check with present() or use ??")
                return UNKNOWN
            if not t.known:
                return UNKNOWN
            if self.plain(t) and t.kind in ("map", "set"):
                self.error(f"a {t.kind} cannot be used with '{e.op}'", e)
            if self.plain(t) and t.kind in ("struct", "interface"):
                self.error(f"structs cannot be used with '{e.op}'; use their fields", e)
            if e.op == "not":
                self.need_logical(t)
            return LOGICAL.with_rank(t.rank) if e.op == "not" else t.unwrapped()
        if k is Binary:
            return self.binary(e, env)
        if k is Apply:
            return self.apply(e, env)
        if k is FieldAccess:
            return self.field(e, env)
        if k is ArrayLit:
            t = self.array_literal(e.items, 1, env)
            self.note_mixed(e)
            if id(e) not in self.printed and (n := null_item(e.items)):
                self.error(f"an array cannot hold null: item {n} of the array literal is null")
            for x in e.items:
                xt = self.type_of_node(x) if not isinstance(x, Gen) else UNKNOWN
                if xt.known and xt.rank >= 2:
                    self.error("array literals hold scalars and one-dimensional arrays; use reshape() to build a matrix", e)
                    break
            return t
        if k is MatrixLit:
            for row in e.rows:
                self.expr(row, env)
            self.note_mixed(e)
            bad = next(((n, m) for n, row in enumerate(e.rows, 1) for m, x in enumerate(row, 1)
                        if self.type_of_node(x).known and self.type_of_node(x).rank > 0), None)
            for n, row in enumerate(e.rows, 1):
                if id(e) not in self.printed and (m := null_item(row)):
                    self.error(f"an array cannot hold null: row {n}, item {m} of the matrix literal is null")
                    break
            if bad:
                self.error(f"a matrix literal holds single values, but row {bad[0]}, item {bad[1]} is an array; "
                           f"use reshape() or build the rows separately", e)
            return self.items_type([x for row in e.rows for x in row], 2, env, infer_items=False)
        if k is Gen:
            inner = dict(env)
            inner[e.var] = INT
            self.expr([e.lo, e.hi, e.step], env)
            for what, x in (("start", e.lo), ("end", e.hi), ("step", e.step)):     # (all three are worked out first)
                t = self.type_of_node(x) if x is not None else INT
                if not (t.known and t.rank == 0 and not t.optional):
                    break
                if t.kind not in T.INTEGERS:
                    self.error(f"the {what} of a generator must be an integer, got {t.kind}", e)
                    break
            ts = self.expr(e.body, inner)
            ts = [t for t in ts if t.kind != "null"] or ts[:1]            # (null has no kind; println shows it)
            if len(ts) == 1:
                return ts[0].unwrapped() if ts[0].optional else ts[0]      # (the body says whether the value may be missing)
            if ts and all(t.known and t.rank <= 1 for t in ts):          # `(k, -k do k = 1, 3)`: one kind
                if len({t.kind for t in ts}) == 1 and ts[0].kind != "struct":
                    return Type(ts[0].kind, 0)
                if all(t.is_number for t in ts):           # (the literal holding it says if the kinds are wrong)
                    kind = ts[0].kind
                    for t in ts[1:]:
                        kind = promote(kind, t.kind)
                    return Type(kind, 0)
            return UNKNOWN
        if k is SelectExpr:
            self.expr(e.subject, env)
            for arm in e.arms:
                self.expr(arm.values, env)
                self.expr(arm.value, env)
            self.check_select(e.subject, [arm.values for arm in e.arms], e)
            return self.select_type(e)
        if k is CollLit:
            for c in children(e):
                self.expr(c, env)
            for key in e.keys:
                kt = self.type_of_node(key)
                what = None
                if kt.known and not kt.optional and kt.rank > 0:
                    what = "an array"
                elif self.plain(kt) and kt.kind in ("map", "set"):
                    what = f"a {kt.kind}"
                elif kt.known and kt.kind == "null":
                    what = "a null"
                elif self.plain(kt) and kt.kind == "struct" and self.struct_def(kt.name) is not None:
                    name = self.struct_def(kt.name).name
                    what = ("an " if name[0] in "aeiou" else "a ") + name
                if what:
                    self.error(f"a {'key' if e.kind == 'map' else 'member'} must be a single integer or string, not {what}", e)
                    break
            return UNKNOWN
        if k is IsType:
            self.expr(e.subject, env)
            return LOGICAL
        if k is Slice:
            self.expr([e.lo, e.hi, e.step], env)
            return UNKNOWN
        if k is NamedArg:
            return self.expr(e.value, env)
        for c in children(e):                      # anything else: type what is inside, and give no type
            self.expr(c, env)
        return UNKNOWN

    def select_type(self, e):
        """The one type of the arms of a select expression (every arm must fit, also one that never runs): a number written out
        takes the kind of the others, `null` or an optional arm makes it optional, and a struct next to an interface value is
        one. Structs of several types wait for the place they are stored in (`settle_select`)."""
        nodes = [arm.value for arm in e.arms]
        known = [t for x in nodes if not isinstance(x, CollLit) and self.plain(t := self.type_of_node(x)) and t.kind in ("map", "set")]
        for x in nodes:
            if isinstance(x, CollLit) and not known:
                self.settle_collection(x)
            elif isinstance(x, CollLit):
                problem = self.collection_problem(known[0], x, UNKNOWN)
                if problem:
                    self.error(f"an arm of the select expression: {problem}", e)
                    return UNKNOWN
                self.types[id(x)] = known[0]
        self.bare_empty(nodes)
        ts = [self.type_of_node(x) for x in nodes]
        items = [self.struct_items(x) if not t.known else None for x, t in zip(nodes, ts)]
        if any(items) and all(i or t.known and t.rank > 0 and t.kind in ("struct", "interface") for i, t in zip(items, ts)):
            ranks = {(1 if isinstance(x, ArrayLit) else 2) if i else t.rank for x, i, t in zip(nodes, items, ts)}
            if len(ranks) == 1:                              # [circle(1.0), square(2.0)] in an arm: waits for the place too
                for x in nodes:
                    self.mixed_items.pop(id(x), None)
                self.mixed[id(e)] = (e, [k for i, t in zip(items, ts) for k in i or [t.element()]], ranks.pop())
                return UNKNOWN
        full = [(x, t) for x, t in zip(nodes, ts) if t.kind != "null"]
        if not full:
            self.error("every arm of the select expression is null, so nothing says what it is", e)
            return UNKNOWN
        if not all(t.known and t.rank >= 0 for t in ts):
            return UNKNOWN
        ranks = {t.rank for _, t in full}
        optional = len(full) < len(ts) or any(t.optional for t in ts)
        if len(ranks) > 1:
            self.error("the arms of a select expression must all be single values, or all arrays of the same number of dimensions", e)
            return UNKNOWN
        rank = ranks.pop()
        if optional and (rank > 0 or any(t.kind in ("map", "set", "interface") for _, t in full)):
            what = "an array" if rank else article_for(next(t.kind for _, t in full if t.kind in ("map", "set", "interface")))
            self.error(f"{what} cannot be null, so no arm of this select expression can be", e)
            return UNKNOWN
        if len({(t.kind, t.name, t.args) for _, t in full}) == 1:
            t = full[0][1]
            return Type(t.kind, rank, optional, t.name, t.args)
        if all(t.is_number for _, t in full):
            kind = self.one_kind([n for x, _ in full for n in self.number_leaves(x)], "arms of the select expression", e)
            return Type(kind, rank, optional) if kind is not None else UNKNOWN
        kinds = {t.kind for _, t in full}
        if kinds <= {"struct", "interface"}:
            names = {t.name for _, t in full if t.kind == "interface"}
            if len(names) == 1:
                target = Type("interface", rank, False, names.pop())
                problem = next((p for _, t in full if (p := self.conform_problem(target, t))), None)
                if problem is None:
                    return target
                self.error(problem, e)
                return UNKNOWN
            if not names:
                self.mixed[id(e)] = (e, [t.element() for t in ts], rank)
                return UNKNOWN
        shown = sorted({t.name or t.kind for _, t in full})
        self.error(f"the arms of a select expression have different types ({' and '.join(shown)})", e)
        return UNKNOWN

    def settle_select(self, node, target):
        """A select expression whose arms are structs of several types, stored where an interface is declared."""
        if id(node) in self.mixed and target.known and target.kind == "interface":
            _, ts, rank = self.mixed.pop(id(node))
            problem = next((p for t in ts if (p := self.conform_problem(target.element(), t)
                                              or t.kind == "interface" and t.name != target.name and f"cannot assign {t.name} to {target.name}")), None)
            if problem:
                self.error(problem, node)
            else:
                self.types[id(node)] = target.with_rank(rank)

    def struct_items(self, x):
        """The types of the items of an array literal of structs or interface values, else None."""
        items = x.items if isinstance(x, ArrayLit) else [i for row in x.rows for i in row] if isinstance(x, MatrixLit) else ()
        ts = [self.type_of_node(i) for i in items]
        return ts if ts and all(t.known and t.rank == 0 and not t.optional and t.kind in ("struct", "interface") for t in ts) else None

    @staticmethod
    def number_leaves(x):
        """The numbers an array literal is written with, or `x` itself."""
        if isinstance(x, ArrayLit) and x.items:
            return list(leaves(x.items))
        if isinstance(x, MatrixLit):
            return [n for row in x.rows for n in row]
        return [x]

    def settle_collection(self, e):
        """A map or set literal that stands alone (printed, walked by a loop, given to size(), has(), text() ...): the type it has
        from what is written in it, every key and value of one kind, as in an array literal."""
        if self.type_of_node(e).known:
            return
        t = self.literal_type(e)
        if t.known:
            self.types[id(e)] = t

    def literal_type(self, e):
        noun, whole = ("key", "map") if e.kind == "map" else ("member", "set")
        if not e.keys:
            self.error("nothing here says what '{}' holds; store it in a declared map or set first, such as 'set[int] :: s'")
            return UNKNOWN
        ks = [self.type_of_node(k) for k in e.keys]
        if not all(t.known and t.rank == 0 for t in ks):
            return UNKNOWN
        bad = next((t.kind for t in ks if t.kind != "string" and t.kind not in T.INTEGERS), None)
        if bad is not None:
            if bad in T.SCALAR_KINDS:
                self.error(f"a {noun} must be a single integer or string, not {article_for(bad)}", e)
            return UNKNOWN
        if len({t.kind == "string" for t in ks}) == 2:
            self.error(f"the {noun}s of a {whole} literal must be all whole numbers or all text", e)
            return UNKNOWN
        key = "string" if ks[0].kind == "string" else "int"
        if e.kind == "set":
            return Type("set", 0, False, "", (key,))
        inner = [self.literal_type(x) if isinstance(x, CollLit) and x.kind == "set" else self.type_of_node(x) for x in e.values]
        if any(isinstance(x, CollLit) and x.kind == "map" or t.kind == "map" for x, t in zip(e.values, inner)):
            self.error("a map cannot hold maps", e)
            return UNKNOWN
        if any(t.kind == "null" for t in inner):
            self.error("a map cannot hold null", e)
            return UNKNOWN
        if not all(t.known and t.rank >= 0 for t in inner):
            return UNKNOWN
        wrong = next((t for t in inner if t.kind in ("struct", "interface", "file")), None)
        if wrong is not None:
            self.error(f"a map holds numbers, text, logicals, sets and arrays, not {article_for(wrong.name or wrong.kind)}", e)
            return UNKNOWN
        if len({t.rank for t in inner}) > 1 or len({t.kind == "set" for t in inner}) > 1:
            self.error("the values of a map literal must all be single values, or all sets, or all arrays of the same number of dimensions", e)
            return UNKNOWN
        rank = inner[0].rank
        if inner[0].kind == "set":
            if len({t.args for t in inner}) > 1:
                self.error("the sets of a map literal must all hold whole numbers or all hold text", e)
                return UNKNOWN
            for x, t in zip(e.values, inner):
                self.types[id(x)] = t
            return Type("map", 0, False, "", (key, f"set[{inner[0].args[0]}]"))
        kinds = {t.kind for t in inner}
        if len(kinds) == 1:
            kind = kinds.pop()
        elif kinds <= set(T.INTEGERS):
            kind = "int"
        elif all(t.is_number for t in inner):
            kind = self.one_kind([n for x in e.values for n in self.number_leaves(x)], "values of the map literal", None)
            if kind is None:
                return UNKNOWN
        else:
            self.error(f"the values of a map literal have different types ({' and '.join(sorted(kinds))})", e)
            return UNKNOWN
        return Type("map", 0, False, "", (key, f"{kind}[{',' * (rank - 1)}]" if rank else kind))

    def broadcast(self, a, b):
        if a.rank < 0 or b.rank < 0:
            return -1
        return max(a.rank, b.rank)

    def binary(self, e, env):
        lt, rt = self.expr(e.left, env), self.expr(e.right, env)
        op = e.op
        if op == "??" and type(e.left) is Null:
            self.error("the left side of '??' is null, so the answer is always the right side: write that alone")
            return rt
        if op == "??" and type(e.right) is Null:
            self.error("a fallback of null changes nothing: write the left side of '??' alone")
            return lt
        if op == "??":
            if empty_literal(e.right) and isinstance(e.left, Apply) and e.left.name == "get" and e.left.args:
                mt = self.type_of_node(e.left.args[0])       # get(m, k) ?? []
                if mt.kind == "map" and len(mt.args) == 2 and mt.args[1] in ARRAY_VALUES:
                    self.settle_empty(e.right, ARRAY_VALUES[mt.args[1]])
                    rt = self.type_of_node(e.right)
            left = lt
            if isinstance(e.left, Apply) and e.left.name == "get" and "get" not in self.scope.funcs and e.left.args:
                mt = self.type_of_node(e.left.args[0])
                if mt.kind == "map" and len(mt.args) == 2 and mt.args[1] in SET_VALUES:
                    left = Type("set", 0, False, "", (mt.args[1][4:-1],))
            if left.known and rt.known and left.rank == rt.rank == 0 and "null" not in (left.kind, rt.kind) and "interface" not in (left.kind, rt.kind) \
                    and (left.kind, left.name) != (rt.kind, rt.name) and not (left.is_number and rt.is_number):
                self.error(f"the two sides of '??' must have the same type: the left side is {article_for(left.name or left.kind)}, "
                           f"the right side {article_for(rt.name or rt.kind)}")
                return UNKNOWN
            if lt.known and rt.known and lt.rank == rt.rank == 0 and lt.kind in T.INTEGERS and rt.kind in ("real", "real32", "complex"):
                self.error(f"the fallback of ??: cannot assign {rt.kind} to {lt.kind}")
                return UNKNOWN
            if left.kind == "set" and (isinstance(e.right, CollLit) or rt.kind == "set"):
                problem = self.collection_problem(left, e.right, rt)
                if problem:
                    self.error(f"the fallback of ??: {problem}")
                    return UNKNOWN
            if lt.known and rt.known and "null" not in (lt.kind, rt.kind) and min(lt.rank, rt.rank) == 0 < max(lt.rank, rt.rank):
                one, many = "a single value", "an array"     # the answer would be one or the other, known only when it runs
                self.error(f"the two sides of '??' must both be single values or both be arrays: the left side is "
                           f"{many if lt.rank else one}, the right side {many if rt.rank else one}")
            if lt.known and rt.known and lt.rank > 0 and rt.rank > 0 and lt.rank != rt.rank:       # the same for two shapes of array
                self.error(f"the two sides of '??' must have the same number of dimensions: the left side has {lt.rank}, the right side {rt.rank}")
                return UNKNOWN
            if lt.known and rt.known and lt.kind == rt.kind and lt.rank == rt.rank:
                return Type(lt.kind, lt.rank, rt.optional, lt.name)
            if lt.known and rt.known and lt.is_number and rt.is_number and lt.rank == rt.rank > 0 and self.got_array(e.left):
                return Type(lt.kind, lt.rank, rt.optional)       # an array takes the kind of the map's arrays
            if lt.known and rt.known and lt.is_number and rt.is_number and lt.rank == rt.rank == 0 \
                    and "complex" not in (lt.kind, rt.kind):
                return Type(lt.kind, 0, rt.optional)     # the fallback takes the kind of x: `real32? ?? 0.5` is a real32
            return UNKNOWN
        if op not in ("==", "/=") and (type(e.left) is Null or type(e.right) is Null):     # v + null can only stop
            self.error(f"operator '{op}' cannot be used with null; check with present() or use ??")
            return UNKNOWN
        if isinstance(e.left, CollLit) and isinstance(e.right, CollLit):
            self.settle_collection(e.left)                   # {1, 2} == {2, 1}
            lt = self.type_of_node(e.left)
        for node, other in ((e.left, rt), (e.right, lt)):    # m == {"a": []}
            if isinstance(node, CollLit) and other.kind == "map" and len(other.args) == 2 and other.args[1] in ARRAY_VALUES:
                for x in node.values or ():
                    self.settle_empty(x, ARRAY_VALUES[other.args[1]])
        if op in ("==", "/=") and ("map" in (lt.kind, rt.kind) or "set" in (lt.kind, rt.kind)):     # two collections (or a literal) compared
            self.collection_binary(e, lt, rt)
            if isinstance(e.left, CollLit) and isinstance(e.right, CollLit) and lt.known:
                self.types[id(e.right)] = lt                 # (the right one is read as the type of the left)
            return LOGICAL
        if "map" in (lt.kind, rt.kind) or "set" in (lt.kind, rt.kind):
            self.collection_binary(e, lt, rt)
        if empty_literal(e.left) and empty_literal(e.right):
            self.bare_empty([e.left])
        for node, other in ((e.left, rt), (e.right, lt)):    # v == []
            if empty_literal(node) and (op in ("==", "/=") or other.is_number and op not in ("and", "or")
                                        or other.kind == "string" and op in ("+", "<", "<=", ">", ">=")
                                        or other.kind == "logical" and op in ("and", "or")):
                self.settle_empty(node, other)
        lt, rt = self.type_of_node(e.left), self.type_of_node(e.right)
        if not (lt.known and rt.known):
            return UNKNOWN
        # a real literal next to a single is a single (as in Fortran)
        if rt.kind == "real" and self.is_literal(e.right) and lt.kind == "real32":
            rt = Type("real32", rt.rank)
        elif lt.kind == "real" and self.is_literal(e.left) and rt.kind == "real32":
            lt = Type("real32", lt.rank)
        elif rt.kind == "int" and lt.kind in NARROW_INTS and self.int_literal(e.right, lt.kind):
            rt = Type(lt.kind, rt.rank)                      # a whole-number literal next to an int32 is an int32 (int8, int16 too)
        elif lt.kind == "int" and rt.kind in NARROW_INTS and self.int_literal(e.left, rt.kind):
            lt = Type(rt.kind, lt.rank)
        if lt.kind == "null" or rt.kind == "null":
            return LOGICAL if op in ("==", "/=") else UNKNOWN
        self.check_operands(e, lt, rt)
        if lt.is_number and rt.is_number and e.op not in ("and", "or"):    # both sides are converted to the wider kind
            kind = promote(lt.kind, rt.kind)
            for node, t in ((e.left, lt), (e.right, rt)):
                self.convert(node, Type(kind), literal=self.is_literal(node))
                problem = self.division_problem(Type(kind), t, node) if op != "**" or node is e.left else None
                if problem:                                  # (a whole-number power stays whole: x ** (n / 2))
                    self.error(problem)
        rank = self.broadcast(lt, rt)
        if op in ("==", "/=", "<", "<=", ">", ">=", "and", "or"):
            return Type("logical", rank)
        if op == "+" and lt.kind == "string" and rt.kind == "string":
            return Type("string", rank)
        if lt.is_number and rt.is_number:
            return Type(promote(lt.kind, rt.kind), rank)
        return UNKNOWN

    def got_array(self, e):
        """Is `e` get(m, k) of a map of arrays (or `get(m, k) ?? get(m, j)`): an array that may be missing as a whole?"""
        if type(e) is Binary and e.op == "??":
            return self.got_array(e.left) and self.got_array(e.right)
        t = self.type_of_node(e)
        return type(e) is Apply and e.name == "get" and not e.bracket and "get" not in self.scope.funcs \
            and t.known and t.optional and t.rank > 0

    @staticmethod
    def int_literal(e, kind="int32"):
        """Is `e` a whole-number literal (or its negative) that fits in `kind` (int8, int16 or int32)?"""
        n = e.value if type(e) is Num else (-e.operand.value if type(e) is Unary and e.op == "-" and type(e.operand) is Num
                                            else None)
        lo, hi = INT_RANGE[kind]
        return isinstance(n, int) and not isinstance(n, bool) and lo <= n <= hi

    @staticmethod
    def is_literal(e):
        return type(e) is Num or (type(e) is Unary and type(e.operand) is Num)

    def settle_empty(self, node, target):
        """`[]` has no items to say what kind of array it is, so it takes the kind of the place it goes to (`target`: a
        variable, a parameter, a map's value, the other side of `==`). Always one-dimensional, as any `[...]` is."""
        if isinstance(node, (ArrayLit, MatrixLit)) and target.known:
            self.homes[id(node)] = target
            for x in leaves(node.items) if isinstance(node, ArrayLit) else ():        # [[a, b], c]
                if isinstance(x, ArrayLit) and not empty_literal(x):
                    self.settle_empty(x, target)
        if empty_literal(node) and target.known and target.kind in SETTLES and not self.type_of_node(node).known:
            self.types[id(node)] = Type(target.kind, 1, False, target.name)
            for x in node.items:                             # [[], []]
                self.settle_empty(x, target)

    def bare_empty(self, nodes):
        """`[]` among `nodes`, values of one kind (the values of a map literal, the arguments of max): it takes the kind of
        another one. When there is none (`println([])`, `sum([])`) nothing says what kind of array it is: a mistake."""
        empties = [x for x in nodes if empty_literal(x) and not self.type_of_node(x).known]
        if not empties:
            return
        others = [t for x in nodes if not empty_literal(x) and (t := self.type_of_node(x)).kind != "null"]
        for t in others:
            for x in empties:
                self.settle_empty(x, t)
        if not others:                                       # (one whose type is not known may still say it)
            self.error("nothing here says what kind of array '[]' is; store it in a declared array first, "
                       "such as 'allocatable int[] :: a'")

    def note_mixed(self, e):
        """Remember the array literal `e` when its items have more than one type (numbers of several kinds are `one_kind`'s)."""
        nodes = leaves(e.items if type(e) is ArrayLit else [x for row in e.rows for x in row])
        ts = [t for x in nodes if (t := self.type_of_node(x)).kind != "null" and not empty_literal(x)]
        if all(t.known for t in ts) and all(t.kind in ("struct", "interface", "string", "logical", *T.NUMBERS) for t in ts) \
                and len({("number" if t.kind in T.NUMBERS else t.kind, t.name) for t in ts}) > 1:
            self.mixed_items[id(e)] = (ts, self.line, self.stmt)
            self.keep.append(e)

    def mixed_literals(self):
        """An array holds one type (`[1, "a"]` is a mistake): structs of different types go together only into an array of an interface they all fit."""
        for key, (ts, line, stmt) in self.mixed_items.items():
            home = self.homes.get(key, UNKNOWN)
            name = lambda t: t.name or t.kind
            if home.kind == "interface":
                items = [replace(t, rank=0, optional=False) for t in ts]
                message = next((p for t in items if (p := self.conform_problem(home.element(), t) or self.assign_problem(home.element(), t)
                                                     or (t.kind == "interface" and t.name != home.name and f"cannot assign {t.name} to {home.name}"))), None)
            elif home.kind == "struct":
                message = f"cannot assign {next(name(t) for t in ts if t.name != home.name)} to {home.name}"
            else:
                kind = lambda t: ("number" if t.kind in T.NUMBERS else t.kind, t.name)
                first, other = ts[0], next(t for t in ts if kind(t) != kind(ts[0]))
                message = next((p for t in ts if home.known and home.kind in T.SCALAR_KINDS
                                and (p := self.assign_problem(home.element(), replace(t, rank=0, optional=False)))), None) or f"the items of the array literal have different types ({name(first)} and {name(other)})"
                if {first.kind, other.kind} <= {"struct", "interface"}:
                    message += "; only an array of an interface they fit can hold both"
            if message:
                self.line, self.stmt = line, stmt
                self.error(message)

    def alone(self, x):
        """`x` is printed, given to a built-in or walked by a loop: no place says what kind a `[]` in it is."""
        self.bare_empty(x.values or () if isinstance(x, CollLit) else [x])
        if isinstance(x, CollLit):
            self.settle_collection(x)
        if isinstance(x, ArrayLit) and not empty_literal(x):
            self.bare_empty(x.items)                         # [[], null]

    def items_type(self, items, rank, env, infer_items=True):
        ts = [self.types[id(x)] if id(x) in self.types else (self.expr(x, env) if infer_items else UNKNOWN) for x in items]
        if any(empty_literal(x) for x in items):             # [a, []]: an empty array adds nothing, so not a kind either
            rest = [x for x in items if not empty_literal(x)]
            t = self.items_type(rest, rank, env, infer_items) if rest else UNKNOWN
            for x in items:
                self.settle_empty(x, t)
            return t
        if not ts or not all(t.known for t in ts):
            return UNKNOWN
        if len({t.kind == "null" for t in ts}) == 2:         # [1, 2.5, null]: the kind of the other items (null has no kind)
            return self.items_type([x for x, t in zip(items, ts) if t.kind != "null"], rank, env, infer_items)
        if all(t.is_number and t.rank in (0, 1) for t in ts):
            kind = self.one_kind([x for x in leaves(items) if type(x) is not Null], "items of the array literal", None)
            return Type(kind, rank) if kind is not None else UNKNOWN
        kinds = {(t.kind, t.name) for t in ts}
        if len(kinds) == 1 and all(t.rank in (0, 1) for t in ts):
            kind, name = next(iter(kinds))
            return Type(kind, rank, False, name)
        return UNKNOWN

    def literal_number(self, e):
        """The value of a number literal written in the source (`4`, `-1`, `2.5`), or None."""
        if type(e) is Num and not isinstance(e.value, bool):
            return e.value
        if type(e) is Unary and e.op == "-" and type(e.operand) is Num and not isinstance(e.operand.value, bool):
            return -e.operand.value
        return None

    def one_kind(self, nodes, what, where):
        """The one kind of number of the values `nodes` (the items of an array literal, generators opened, or the arms of a
        select): every value that is not a number literal has the same kind, and a literal takes that kind if it can (as
        in Swift); with only literals, the widest of them ([1, 2.5] is real). Anything else is a mistake, and the widest
        kind is still given so that checking goes on. None if a type is not known."""
        ts = [self.types.get(id(x), UNKNOWN) for x in nodes]
        if not all(t.known and t.is_number for t in ts):
            return None
        literals = [(x, v) for x in nodes if (v := self.literal_number(x)) is not None]
        written = {}
        for x, t in zip(nodes, ts):
            if self.literal_number(x) is None:
                written.setdefault(t.kind, x)
        widest = None
        for t in ts:
            widest = t.kind if widest is None else promote(widest, t.kind)
        if len(written) > 1:
            a, b = sorted(written, key=T.NUMBERS.index)[:2]
            self.error(f"the {what} have different kinds ({a} and {b}); convert one so they match, e.g. "
                       f"{'cmplx' if b == 'complex' else b}(...)", where or placed(written[b], nodes))
            return widest
        if not written:
            return widest
        kind = next(iter(written))
        for x, v in literals:
            if not literal_fits(v, kind):
                self.error(f"the literal {self.literal_text(x)} cannot be {article_for(kind)} like the other {what}; convert them, "
                           f"e.g. {'real' if isinstance(v, float) else 'int'}(...)", where or placed(written[kind], nodes))
                return widest
        return kind

    @staticmethod
    def literal_text(e):
        return "-" + Checker.literal_text(e.operand) if type(e) is Unary else str(e.value)

    def array_literal(self, items, rank, env):
        for x in items:
            self.expr(x, env)
        return self.items_type(items, rank, env, infer_items=False)

    def index_type(self, t, args):
        """What `a[...]` is for an array (or string) type `t` and subscripts `args` (nodes)."""
        if not t.known:
            return UNKNOWN
        if t.kind == "string" and t.rank == 0:
            return STRING
        if t.rank == 0:
            return UNKNOWN
        slices = sum(1 for a in args if isinstance(a, Slice))
        vector = any(isinstance(a, Apply) or (id(a) in self.types and self.types[id(a)].rank != 0) for a in args
                     if not isinstance(a, Slice) and id(a) in self.types and self.types[id(a)].rank != 0)
        if vector:
            return UNKNOWN
        return t.element() if slices == 0 else t.with_rank(slices)

    def apply(self, e, env):
        arg_nodes = [a.value if isinstance(a, NamedArg) else a for a in e.args]
        args = [self.expr(a, env) for a in arg_nodes]
        if e.chain:
            self.expr(e.chain, env)
            mt = env.get(e.name)
            if mt is not None and e.bracket:
                self.second_subscript(e, e.name, mt, arg_nodes)
            if mt is not None and mt.kind == "map" and len(mt.args) == 2 and mt.args[1] in ARRAY_VALUES and e.bracket \
                    and len(args) == 1 and len(e.chain) == ARRAY_VALUES[mt.args[1]].rank:      # m["a"][i] or m["a"][lo:hi]: of an array in a map
                return self.index_type(ARRAY_VALUES[mt.args[1]], e.chain)
            return UNKNOWN
        name = e.name
        scope = self.scope
        narrow = [a.kind for a in args if a.kind in NARROW_INTS]
        if name not in env and narrow:                   # as in a binary operation: the widest narrow width given
            k = max(narrow, key=NARROW_INTS.index)
            args = [Type(k, a.rank) if a.kind == "int" and self.int_literal(n, k) else a
                    for a, n in zip(args, arg_nodes)]
        if name not in env and any(a.kind == "real32" for a in args):
            args = [Type("real32", a.rank) if a.kind == "real" and self.is_literal(n) else a
                    for a, n in zip(args, arg_nodes)]
        if name in env:
            t = env[name]
            if t.kind == "proc":
                self.check_procedure_values(name, arg_nodes, e)
                return self.proc_result(name, args)
            if t.kind in ("map", "set"):                      # age["ann"]: the value type, when it is a single value
                self.collection_index(e, t, args, arg_nodes)
                if t.kind == "map" and e.bracket and len(args) == 1 and len(t.args) == 2 and t.args[1] in TAKES_SCALAR:
                    return Type(t.args[1])
                if t.kind == "map" and e.bracket and len(args) == 1 and len(t.args) == 2:     # a set or array that lives in the map
                    v = t.args[1]
                    if v in SET_VALUES:
                        return Type("set", 0, False, "", (v[4:-1],))
                    if v in ARRAY_VALUES:
                        return ARRAY_VALUES[v]
                return UNKNOWN
            if t.known and t.rank == 0 and e.bracket and t.kind != "string":
                return Type(t.kind, 0, False, t.name)        # (the program stops when it gets there)
            if t.rank > 0 and e.bracket:
                for a in arg_nodes:
                    for x in ((a.step, a.lo, a.hi) if isinstance(a, Slice) else (a,)):      # (a section's step, then its ends)
                        at = self.type_of_node(x) if x is not None else INT
                        if at.known and at.rank == 0 and at.kind in ("real", "real32", "complex", "string", "logical"):
                            self.error("array index must be integer", e, len(name))
            if t.kind == "string" and t.rank == 0 and e.bracket and len(arg_nodes) == 1 and not isinstance(arg_nodes[0], Slice):
                at = self.type_of_node(arg_nodes[0])
                if at.known and at.rank == 0 and not at.optional and at.kind in ("real", "real32", "complex", "string", "logical"):
                    self.error(f"the index of '{name}' must be an integer", e, len(name))
            return self.index_type(t, arg_nodes)
        if name == "allocated" and name not in env and name not in scope.funcs and len(e.args) == 1 \
                and isinstance(e.args[0], Var) and self.alloc.get(e.args[0].name) is False:
            self.error(f"'{e.args[0].name}' is not an allocatable array", e, len(name))
            return LOGICAL
        if e.bracket and name not in env and (name in scope.funcs or name in scope.structs or name in ELEMENTAL_OR_BUILTIN()):
            self.error(f"'{name}' is not an array; call a function with parentheses: {name}(...)", e, len(name))
            return UNKNOWN
        if name not in scope.structs and any(isinstance(a, NamedArg) for a in e.args):
            self.error("named arguments are only for building structs", e, len(name))
            return UNKNOWN
        if name in scope.funcs and scope.funcs[name].is_sub:
            self.error(f"'{name}' is a subroutine; use 'call {name}(...)'", e, len(name))
            return UNKNOWN
        if name in scope.funcs:
            f = scope.funcs[name]
            problem = self.each_problem(name, f, [typ for typ, _, _ in f.params], args)
            if problem:
                self.error(problem, e, len(name))
                return UNKNOWN
        if name in scope.structs:
            if not e.bracket:
                self.construct_problem(scope.structs[name], e)
            return Type("struct", 0, False, name)
        if name in scope.funcs:
            if not scope.funcs[name].is_sub:
                self.check_call(scope.funcs[name], arg_nodes, e)
                args = [self.type_of_node(a) if empty_literal(a) else t for a, t in zip(arg_nodes, args)]
            return self.call_result(scope.funcs[name], args)
        from .values import ELEMENTAL
        if name in ELEMENTAL and name not in ("merge", "max", "min"):
            for a in args:
                if a.known and a.kind in ("string", "logical"):
                    self.error(f"{name}(): needs numbers, got {a.kind}", e, len(name))
                    break
        if name in ELEMENTAL_OR_BUILTIN():
            together = 2 if name in ("merge", "dot_product", "matmul") else len(args) if name in ELEMENTAL else 0
            self.bare_empty(arg_nodes[:together])            # max(a, []): the kind of the other
            for a in arg_nodes[together:]:
                self.alone(a)
            args = [self.type_of_node(a) if empty_literal(a) or isinstance(a, CollLit) else t for a, t in zip(arg_nodes, args)]
        self.check_builtin(name, arg_nodes, args, e)
        if name in VALUE_DEPENDENT:
            self.value_dependent.append((e.line, f"{name}() gives an int or an int32 depending on its value"))
            return UNKNOWN
        if name == "reshape" and len(arg_nodes) == 2 and isinstance(arg_nodes[1], ArrayLit) and arg_nodes[1].items \
                and args[0].known and args[0].is_array:
            return Type(args[0].kind, len(arg_nodes[1].items), False, args[0].name)     # the shape is written out: its length is the rank
        rule = BUILTIN_RULES.get(name)
        if name in self.BACK_AT and len(args) > self.DIM_AT[name] and literal_value(arg_nodes[self.DIM_AT[name]]) == 0 \
                and args[0].known and args[0].rank > 1:
            return Type("int", 1)                            # (a dimension of 0 is the whole array: its subscripts)
        if rule is not None and all(a.known for a in args):
            try:
                return rule(args)
            except (IndexError, AttributeError):
                return UNKNOWN
        return UNKNOWN

    def second_subscript(self, e, name, t, arg_nodes):
        """`x[...][...]` of anything but an array kept in a map: Boreas's words."""
        if not t.known or t.optional or t.kind in ("proc", "set"):
            return
        if t.kind != "map":
            return self.error(f"'{name}' is not a map, so it takes one subscript list: write {name}[i, j] for a matrix", e)
        if len(t.args) != 2 or len(arg_nodes) != 1 or isinstance(arg_nodes[0], Slice):
            return
        val = t.args[1]
        if val in SET_VALUES:
            self.error(f"an entry of '{name}' is a set, so test a member with has(m[key], x)", e)
        elif val in TAKES_SCALAR:
            self.error(f"an entry of '{name}' is one {val}, not an array, so it takes no second subscript", e)
        elif val in ARRAY_VALUES and len(e.chain) != ARRAY_VALUES[val].rank:
            from .values import describe_array_type
            rank = ARRAY_VALUES[val].rank
            self.error(f"this entry of '{name}' is {describe_array_type(val)}, so it takes {rank} subscript{'s' if rank != 1 else ''}, "
                       f"got {len(e.chain)}", e)

    NEEDS_STRING = ("upper", "lower", "trim", "len", "split", "fields", "repeat", "to_integer", "to_real", "to_logical")

    PLAIN = ("int", "real", "logical", "string")

    def plain(self, t):
        """A known single value (or collection) that is not optional, so that Boreas looks at it as it is."""
        return t.known and t.rank == 0 and not t.optional

    def collection_binary(self, e, lt, rt):
        """An operator next to a map or a set. Only declared collections are looked at (a literal `{}` or `{"a": 1}` is read
        as the type of the other side)."""
        if not (self.plain(lt) and self.plain(rt)) or "null" in (lt.kind, rt.kind):
            return
        if e.op not in ("==", "/="):
            first = lt if lt.kind in ("map", "set") else rt
            hint = "; maps and sets can be compared with == and /=, not ordered" if e.op in ("<", "<=", ">", ">=") else ""
            return self.error(f"a {first.kind} cannot be used with '{e.op}'{hint}", e)
        if lt.kind in ("map", "set") and rt.kind in ("map", "set"):
            if not (lt.args and rt.args):
                return
            if lt.kind != rt.kind:
                return self.error(f"cannot compare {article_for(lt.kind)} with {article_for(rt.kind)}", e)
            if lt.args != rt.args:
                return self.error(f"cannot compare {article_for(lt.kind)} with {article_for(rt.kind)}: their types differ", e)
        elif (lt.kind in ("map", "set") and lt.args and rt.kind in self.PLAIN) \
                or (rt.kind in ("map", "set") and rt.args and lt.kind in self.PLAIN):
            self.error(f"cannot compare {article_for(lt.kind)} with {article_for(rt.kind)}", e)

    def key_problem(self, want, got, who, noun="keys", node=None):
        """`the map 'age' has string keys, got int`: a key or member of the wrong kind (only whole numbers and string are ever wanted).
        A key written out (`3`) is of the declared width; any other int is converted to it by name, as where a value is stored."""
        if want in T.INTEGERS and got.known and got.rank == 0 and not got.optional and got.kind in T.INTEGERS:
            problem = self.narrowing_problem(Type(want), got, node)
            return f"{who} has {want} {noun}, got {got.kind}: write " + problem.split(": write ", 1)[1] if problem else None
        if got.known and got.rank == 0 and not got.optional and got.kind in ("int", "real", "logical", "string") \
                and got.kind != want:
            return f"{who} has {want} {noun}, got {got.kind}"
        return None

    def collection_index(self, e, t, args, arg_nodes):
        """`age["ann"]` and `seen["x"]`, read or written."""
        if t.rank != 0 or t.optional or not t.args:
            return
        name = e.name
        if t.kind == "set":
            return self.error(f"'{name}' is a set, which has no entries to index; test a member with has({name}, x)", e, len(name))
        if not e.bracket or len(arg_nodes) != 1 or isinstance(arg_nodes[0], Slice):
            return self.error(f"'{name}' is a map: look up one key with {name}[key]", e, len(name))
        problem = self.key_problem(t.args[0], args[0], f"the map '{name}'", node=arg_nodes[0])
        if problem:
            self.error(problem, e, len(name))

    def collection_builtin(self, name, args, nodes=(None, None)):
        """has, get, keys, values and size given something that is not a map or a set, or a key of the wrong kind."""
        if name not in ("has", "get", "keys", "values", "size") or not args or not self.plain(args[0]):
            return None
        c = args[0]
        if c.kind in self.PLAIN and name != "size":
            return f"{name}() needs {'a map' if name in ('get', 'values') else 'a map or a set'}, got {c.kind}"
        if c.kind not in ("map", "set") or not c.args:
            return None
        if name in ("get", "values") and c.kind == "set":
            return f"{name}() needs a map, got set"
        if name == "size":
            return "size(): a map or a set has no dimensions to pick" if len(args) == 2 else None
        if name == "values" and len(c.args) == 2 and (c.args[1].startswith("set[") or c.args[1].endswith("]")):
            return ("values() gives an array of single values, but this map's values are "
                    f"{'sets' if c.args[1].startswith('set[') else 'arrays'}; loop with do k in keys(m), or read one entry at a time")
        if name in ("has", "get") and len(args) == 2:
            if name == "get":
                return self.key_problem(c.args[0], args[1], "the map", node=nodes[1])
            return self.key_problem(c.args[0], args[1], f"a {c.kind}", "keys" if c.kind == "map" else "members", nodes[1])
        return None

    def check_collection_call(self, s, env):
        """`call add(@seen, "x")` and `call remove(@age, "ann")`, in the order Boreas looks at them."""
        from .printer import expr as show
        what = "a set" if s.name == "add" else "a map or a set"
        noun = "member" if s.name == "add" else "key"
        if len(s.args) != 2:
            return self.error(f"{s.name} expects 2 arguments: call {s.name}(set, {noun})", s)
        marks = s.marks or [False] * len(s.args)
        if not marks[0]:
            try:
                return self.error(f"{s.name} changes its first argument, so mark it: call {s.name}(@{show(s.args[0])}, ...)", s)
            except Exception:
                return None
        if marks[1]:
            return self.error(f"'@' marks what the call changes; the {noun} is not changed: remove the '@'", s)
        first = s.args[0]
        t = self.type_of_node(first)
        entry = isinstance(first, Apply) and self.entry_of(first, env) is not None          # g["a"] of a map g
        name = first.name if isinstance(first, Var) or entry else self.map_name(first) if isinstance(first, FieldAccess) else None
        if name and self.plain(t):
            wanted = ("set",) if s.name == "add" else ("map", "set")
            if t.kind in self.PLAIN + ("map", "set") and t.kind not in wanted:
                hint = "; a map gets entries with m[key] = value" if s.name == "add" and t.kind == "map" else ""
                return self.error(f"{s.name} needs {what}, but '{name}' is a {t.kind}{hint}", s)
            if t.kind in wanted and t.args:
                problem = self.key_problem(t.args[0], self.type_of_node(s.args[1]), f"the {t.kind} '{name}'",
                                           "keys" if t.kind == "map" else "members", s.args[1])
                if problem:
                    self.error(problem, s)

    @staticmethod
    def collection_name(t):
        return f"{t.kind}[{', '.join(t.args)}]"

    def collection_problem(self, target, node, value):
        """Why the value `node` (of type `value`) cannot be stored in the declared map or set `target`, in Boreas's
        words (after the place it names and a colon), or None."""
        if not (self.plain(target) and target.kind in ("map", "set") and target.args):
            return None
        typ = self.collection_name(target)
        if isinstance(node, CollLit):
            if node.kind in ("map", "set") and node.kind != target.kind and node.keys:
                return f"expected a {typ}, got a {node.kind} literal; " + (
                    "a map is written {key: value}" if target.kind == "map" else "a set is written {a, b}")
            if node.kind != target.kind:
                return None
            noun = "keys" if target.kind == "map" else "members"
            for i, k in enumerate(node.keys):
                problem = self.key_problem(target.args[0], self.type_of_node(k), f"the {target.kind} literal", noun, k)
                if problem:
                    return problem
                if target.kind == "map" and target.args[1] in SET_VALUES and isinstance(node.values[i], CollLit):
                    inner = self.collection_problem(Type("set", 0, False, "", (target.args[1][4:-1],)), node.values[i],
                                                    self.type_of_node(node.values[i]))
                    if inner:
                        return f"a value of the map literal: {inner}"
                if target.kind == "map" and target.args[1] in ARRAY_VALUES:
                    self.settle_empty(node.values[i], ARRAY_VALUES[target.args[1]])
                if target.kind == "map" and target.args[1] in (*TAKES_SCALAR, *ARRAY_VALUES):
                    v = self.type_of_node(node.values[i])
                    if target.args[1] in ARRAY_VALUES:
                        wt = ARRAY_VALUES[target.args[1]]
                        inner = self.entry_problem(target, None, node.values[i]) or \
                            (self.assign_problem(wt, v, node.values[i]) if v.rank == wt.rank else None)
                    else:
                        inner = self.assign_problem(Type(target.args[1]), v, node.values[i]) if self.plain(v) else None
                    if inner:
                        return f"a value of the map literal: {inner}"
            return None
        if value.known and value.rank > 0:
            return f"expected a {typ}, got an array"
        if not self.plain(value):
            return None
        if value.kind in self.PLAIN:
            return f"expected a {typ}, got a {value.kind}"
        if value.kind in ("map", "set") and value.args and (value.kind, value.args) != (target.kind, target.args):
            return f"expected a {typ}, got a {self.collection_name(value)}".replace("got a map[", "got a map[", 1)
        return None

    def entry_of(self, target, env):
        """The map `target` is an entry of (`g["a"] = ...`), as its type, or None."""
        if isinstance(target, Apply) and target.bracket and target.chain is None and len(target.args) == 1:
            t = env.get(target.name)
            if t is not None and self.plain(t) and t.kind == "map" and len(t.args) == 2:
                return t
        return None

    def entry_problem(self, mt, tt, value_node):
        """What stops `value_node` being stored as an entry of the map of type `mt`."""
        if mt.args[1] in ARRAY_VALUES:
            self.settle_empty(value_node, ARRAY_VALUES[mt.args[1]])
        vt = self.type_of_node(value_node)
        want = mt.args[1]
        if want in SET_VALUES and isinstance(value_node, CollLit):
            return self.collection_problem(Type("set", 0, False, "", (want[4:-1],)), value_node, vt)
        if want in self.PLAIN:
            if self.plain(vt) and (vt.kind in self.PLAIN or vt.kind == "null"):
                return self.assign_problem(Type(want), vt, value_node)
            return None
        if want in ARRAY_VALUES and vt.known and not vt.optional:
            from .values import describe_array_type
            wt = ARRAY_VALUES[want]
            if vt.rank == 0 and (vt.kind in self.PLAIN or vt.kind in T.NUMBERS or vt.kind == "null"):
                return f"expected {describe_array_type(want)}, got {'an' if vt.kind[0] in 'aeiou' else 'a'} {vt.kind}"
            if vt.rank > 0 and vt.rank != wt.rank and (vt.kind == wt.kind or vt.is_number and wt.is_number):
                return f"expected {describe_array_type(want)}, got a {vt.rank}-dimensional {vt.kind} array"
            return None
        if want.startswith("set[") and self.plain(vt):
            typ = f"{want}"
            if vt.kind in self.PLAIN:
                return f"expected a {typ}, got a {vt.kind}"
            if vt.kind in ("map", "set") and vt.args and f"{vt.kind}[{', '.join(vt.args)}]" != typ:
                return f"expected a {typ}, got a {self.collection_name(vt)}"
        return None

    def check_select(self, subject, groups, node):
        """The subject of a `select case` is a whole number, a string or a logical, and each written-out case value is
        one of the same type; a name used as a case value must be a constant. Boreas looks at every value
        as soon as it reaches the select, whichever case matches."""
        t = self.type_of_node(subject)
        if not t.known or t.optional:
            return
        if t.rank > 0:
            return self.error("select case needs an integer, string or logical value, got array", node)
        if t.kind in ("real", "struct"):
            return self.error(f"select case needs an integer, string or logical value, got "
                              f"{t.name if t.kind == 'struct' else t.kind}", node)
        if t.kind not in T.INTEGERS and t.kind not in ("string", "logical"):
            return
        want = "int" if t.kind in T.INTEGERS else t.kind
        for values in groups:
            for item in values or []:
                for x in ((item.lo, item.hi) if isinstance(item, Slice) else (item,)):
                    if x is None:
                        continue
                    if isinstance(x, Var):
                        xt = self.type_of_node(x)
                        if x.name in self.fixed and (self.fixed[x.name] != "const" or (xt.known and xt.rank > 0)) \
                                or self.intent.get(x.name) == "module" and x.name not in self.fixed:
                            return self.error(f"case value '{x.name}' is not a scalar const", node)
                        if self.fixed.get(x.name) == "const" and (known := self.const_value(x.name, node)) is None:
                            return self.error(f"case value '{x.name}' is only worked out when the program runs: a case value must be "
                                              f"known before (use an if instead)", node)
                        if self.fixed.get(x.name) != "const":
                            return
                        kind = xt.kind if xt.known else want
                        if ("int" if kind in T.INTEGERS else kind) != want:
                            return self.error(f"case value {show_value(known[0])} is {kind}, but the select value is {want}", node)
                        continue
                    v = literal_value(x)
                    if v is NOT_LITERAL:
                        return
                    if literal_type(v) != want:
                        return self.error(f"case value {show_value(v)} is {literal_type(v)}, but the select value is {want}", node)

    def const_value(self, name, node):
        """The value of the single constant `name` as the statement or expression `node` sees it, in a tuple, or None when only running the
        program gives it (it comes from a function of the program, a variable, input, ...)."""
        seen = declared_before(self.body, node, name)
        decls = [seen] if seen is not None else [d for d in self.decls if d.name == name]
        return self.linked.known_value(name, decls, self.decls, self.scope, self.locals)

    def check_builtin(self, name, arg_nodes, args, e):
        """A call of a built-in: how many arguments, and the first one of a text function being a number or logical."""
        if any(isinstance(a, (NamedArg, Slice)) for a in arg_nodes):
            return
        from .values import arity_problem, ELEMENTAL, BUILTINS
        if name == "present":
            problem = "present() takes one value" if len(arg_nodes) != 1 else None
        elif name == "allocated":
            problem = None if len(arg_nodes) == 1 and (isinstance(arg_nodes[0], Var) or self.allocatable_field(arg_nodes[0])) \
                else "allocated() needs the name of an allocatable array"
        elif name in ELEMENTAL or name in BUILTINS:
            problem = arity_problem(name, len(arg_nodes))
        else:
            return
        if problem is None and name in self.NEEDS_STRING and args and args[0].known and args[0].rank == 0 \
                and args[0].kind in ("int", "real", "logical") and not args[0].optional:
            problem = f"{name}(): needs a string, got {args[0].kind}"
        if problem is None and name in self.ARRAY_FIRST and args and args[0].known and args[0].rank == 0 \
                and args[0].kind in ("int", "real", "logical", "string") and not args[0].optional:
            problem = f"{name}() needs an array, got {args[0].kind}"
        if problem is None and name == "need" and args[0].known:
            from .values import NEED_NULL, need_problem
            problem = NEED_NULL if args[0].kind == "null" else need_problem("array") if args[0].rank > 0 \
                else need_problem(args[0].kind) if args[0].kind in ("map", "set") else None
        if problem is None:
            problem = self.argument_problem(name, arg_nodes, args)
        if problem is None and name == "merge" and len(args) == 3:
            problem = self.merge_problem(arg_nodes, args)
        if problem is None:
            problem = self.complex_problem(name, args) or self.element_kind_problem(name, arg_nodes) or self.scalar_problem(name, args) \
                or self.collection_builtin(name, args, arg_nodes) or self.dimension_problem(name, arg_nodes, args) \
                or self.array_text_problem(name, args)
        if problem:
            self.error(problem, e, len(name))

    DIMS = {**dict.fromkeys(("size", "sum", "product", "maxval", "minval", "any", "all", "count", "ubound", "lbound", "maxloc", "minloc",
                             "spread"), 1), "findloc": 2, "cshift": 2}

    def dimension_problem(self, name, arg_nodes, args):
        """A `dim` that is not a whole number, or one written out that the array does not have; two arrays of cmplx() of
        different ranks; a value no element of findloc's array can be."""
        at = self.DIMS.get(name)
        if at is not None and len(args) > at and args[0].known and args[0].rank >= (0 if name == "spread" else 1) and args[at].known:
            top = args[0].rank + (name == "spread")
            v, t = literal_value(arg_nodes[at]), args[at]
            low = 0 if name in self.BACK_AT else 1
            if t.rank > 0 or t.kind not in T.INTEGERS or isinstance(v, int) and not isinstance(v, bool) and not low <= v <= top:
                return f"{name}(): dimension must be 1..{top}"
        if name == "cmplx" and len(args) == 2 and all(a.known and a.rank > 0 for a in args) and args[0].rank != args[1].rank:
            return f"cmplx(): both arrays must have the same number of dimensions, got {args[0].rank} and {args[1].rank}"
        if name == "findloc" and len(args) >= 2 and args[0].known and args[0].rank > 0 and args[1].known and args[1].rank == 0:
            sort = lambda t: "number" if t.is_number else t.kind
            if sort(args[0]) != sort(args[1]) and {sort(args[0]), sort(args[1])} <= {"number", "string", "logical", "null"}:
                return "findloc(): an array never holds null" if args[1].kind == "null" else \
                    f"findloc(): cannot look for a {args[1].kind} in an array of {args[0].kind}s"
        return None

    ONE_TEXT = ("upper", "lower", "trim", "len", "split", "fields", "repeat", "to_integer", "to_real", "to_logical", "index", "contains",
                "starts_with", "ends_with", "replace", "adjustl", "adjustr")

    def array_text_problem(self, name, args):
        """An array given to a function of one text."""
        if name in self.ONE_TEXT and args and args[0].known and args[0].rank > 0:
            return f"{name}(): needs a string, got array"
        if name == "iachar" and args and args[0].known and args[0].rank > 0:
            return "iachar(): needs a one-character string, got an array"
        return None

    BIT_ARGS = {"iand": 2, "ior": 2, "ieor": 2, "bitnot": 1, "ishft": 2, "ibset": 2, "ibclr": 2, "ibits": 3,
                "popcnt": None, "leadz": None, "trailz": None, "bit_size": None}      # (None: Python counts them)
    DIM_AT = {"findloc": 2, "maxloc": 1, "minloc": 1, "ubound": 1, "lbound": 1, "cshift": 2}     # where `dim` is, from 0
    BACK_AT = {"findloc": 3, "maxloc": 2, "minloc": 2}

    def argument_problem(self, name, arg_nodes, args):
        """What is wrong with the arguments of a built-in, when their types (or, for a number written out, its value) settle it,
        in Boreas's words and in the order it looks at them; None when nothing is certain."""
        def plain(t):
            return t.known and t.rank == 0 and not t.optional
        def whole(t):
            return t.kind in T.INTEGERS
        if name == "read_bytes":
            if len(args) != 3:
                return f"read_bytes() takes a file, the place of the first byte and the number of bytes: read_bytes(f, 1, 100), got {len(args)} argument{'s' * (len(args) != 1)}"
            for t, good, what in zip(args, (lambda t: t.kind == "file", whole, whole), ("a file that is open for reading", "the place of the first byte as a whole number",
                                                                                        "the number of bytes as a whole number")):
                if t.known and not t.optional and (t.rank != 0 or not good(t)):
                    return f"read_bytes() needs {what}, got {'an array' if t.rank != 0 else t.name or t.kind}"
            return None
        def shown(node):                 # how Boreas describes a value written out, or None
            if isinstance(node, ArrayLit) and node.items and all(not isinstance(i, Gen) and self.type_of_node(i).known
                                                                 and self.type_of_node(i).rank == 0 for i in node.items):
                return f"an array of shape ({len(node.items)})"
            v = literal_value(node)
            return None if v is NOT_LITERAL else show_value(v)
        def count_problem(i, what):       # fixed(x, -1), left(x, [1, 2]): a whole number of 0 or more
            if len(arg_nodes) <= i:
                return None
            v, text = literal_value(arg_nodes[i]), shown(arg_nodes[i])
            if text is None or (isinstance(v, int) and not isinstance(v, bool) and v >= 0):
                return None
            return f"{name}(): {what} must be a whole number of 0 or more, got {text}"
        n = len(args)
        if name == "text" and n != 1:
            return "text(): needs one value"
        if name == "hypot" and n == 0:
            return "hypot() cannot be used with no arguments"
        if name in self.BIT_ARGS:
            want = self.BIT_ARGS[name]
            if want is not None and n != want:
                return f"{name}(): takes {want} argument{'s' if want != 1 else ''}, got {n}"
            for t in args:                # each one a whole number, in order (an array: each element)
                if not t.known or t.optional:
                    return None
                if t.kind in ("real", "real32", "complex"):
                    return f"{name}(): needs whole numbers, got {t.kind}"
            return None
        if name in ("bessel_jn", "bessel_yn") and n == 2 and plain(args[0]) and args[0].kind in ("real", "real32", "complex"):
            return f"{name}(): takes a whole-number order and a real number"
        if name == "achar" and n == 1 and isinstance(arg_nodes[0], ArrayLit) and shown(arg_nodes[0]):
            return f"achar(): needs a character code from 0 to 1114111, got {shown(arg_nodes[0])}"
        if name in ("scientific", "general") and n == 4 and isinstance(arg_nodes[3], Str) and arg_nodes[3].value != "fortran":
            return f'{name}(): {name}: the style must be "fortran" (or left off), got "{arg_nodes[3].value}"'
        if name == "fixed" and n >= 2 and plain(args[0]) and args[0].kind in T.INTEGERS + ("real", "real32"):
            return count_problem(1, "the number of decimals")
        if name in ("left", "right") and n >= 2:
            return count_problem(1, "the width")
        if name == "fields" and n == 2 and plain(args[0]) and args[0].kind == "string" and plain(args[1]) and args[1].kind != "string":
            return f"fields(): needs the extra separators as a string, got {args[1].kind}"
        if name == "join" and n == 2 and args[0].known and args[0].rank >= 1:
            if args[0].rank != 1:
                return f"join() needs a rank-1 array, got rank {args[0].rank}"
            if args[0].kind in ("int", "real", "logical"):
                return "join(): needs an array of strings"
            return None
        if name in ("maxval", "minval") and n == 1 and args[0].known and args[0].rank >= 1 and args[0].kind == "complex":
            return f"{name}() cannot be used with array"
        if not args or not args[0].known or args[0].rank < 1:
            return None
        rank = args[0].rank
        if name == "cshift":
            if rank not in (1, 2):
                return f"cshift() needs a rank-1 or 2 array, got rank {rank}"
            if n >= 2 and plain(args[1]) and not whole(args[1]):
                return f"cshift(): the shift must be an integer, got {args[1].kind}"
            if n >= 2 and not (plain(args[1]) and whole(args[1])):
                return None
        if name in ("sort", "sort_index"):
            if rank != 1:
                return f"{name}() needs a rank-1 array, got rank {rank}: {name}(flatten(a)) takes all its elements"
            if args[0].kind not in (*T.NUMBERS, "string") or args[0].kind == "complex":
                what = "complex numbers" if args[0].kind == "complex" else f"{args[0].kind}s"
                return f"{name}() needs numbers or strings that can be ordered, got {what}"
            if n == 2 and args[1].known and not args[1].optional and (args[1].rank != 0 or args[1].kind != "logical"):
                return f"{name}(): descending must be true or false, got {'an array' if args[1].rank != 0 else args[1].kind}"
            return None
        if name == "pack" and n == 2 and args[1].known and not args[1].optional:
            m = args[1]
            if m.rank == 0 and m.kind in ("int", "real", "string"):
                return f"pack() needs an array, got {m.kind}"
            if m.rank >= 1 and m.kind in ("int", "real", "string"):
                return f"pack() needs an array of logicals, got {m.kind}s"
            return None
        if name == "findloc" and n >= 2:
            if args[1].known and args[1].rank >= 1:
                return "findloc(): the value to look for must be a single value"
            if not plain(args[1]):
                return None
        at = self.BACK_AT.get(name)
        if at is not None and n > at:
            if plain(args[at]) and args[at].kind != "logical":
                return f"{name}(): back must be true or false, got {args[at].kind}"
            if not plain(args[at]):
                return None
        if name in ("maxloc", "minloc") and args[0].kind in ("logical", "complex"):
            return None                     # (the kind of the elements is looked at first: see element_kind_problem)
        at = self.DIM_AT.get(name)
        if at is not None and n > at:
            v = literal_value(arg_nodes[at])
            if isinstance(v, int) and not isinstance(v, bool) and not 1 <= v <= rank \
                    and not (v == 0 and name in self.BACK_AT):        # (findloc, maxloc, minloc: 0 is the whole array)
                return f"{name}(): dimension must be 1..{rank}"
        return None

    ARRAY_FIRST = ("sort", "sort_index", "size", "shape", "flatten", "count", "cshift", "maxloc", "minloc", "findloc", "norm2", "pack", "sum",
                   "product", "maxval", "minval", "matmul", "transpose", "dot_product", "any", "all", "ubound", "lbound",
                   "reshape")

    NOT_COMPLEX = {"int", "int8", "int16", "int32", "int64", "real32", "nint", "floor", "ceiling", "aint", "anint", "erf", "erfc",
                   "gamma", "log_gamma", "bessel_j0", "bessel_j1", "bessel_y0", "bessel_y1", "atan2", "hypot", "mod", "modulo",
                   "sign", "dim", "max", "min", "isnan", "isinf", "norm2", "maxloc", "minloc", "tf", "left", "right", "fixed",
                   "scientific", "general", "epsilon", "tiny", "huge", "cmplx", "merge", "maxval", "minval"}

    def complex_problem(self, name, args):
        """What is wrong with a complex number given to a built-in that takes none, or aimag and conjg given another number:
        a mistake by type, before running. The words are those of values.py, asked for with a sample value of each type."""
        from .values import Array, LangError
        samples = {"complex": 1 + 1j, "int": 1, "real": 1.5, "logical": True, "string": "a"}
        kinds = [a.kind for a in args]
        if not args or not all(a.known and not a.optional and a.rank >= 0 and a.kind in samples for a in args) \
                or len({a.rank for a in args if a.rank > 0}) > 1:
            return None
        if name in ("aimag", "conjg"):
            wrong = len(args) == 1 and kinds[0] in ("int", "real")
        else:
            wrong = name in self.NOT_COMPLEX and "complex" in kinds
        if not wrong:
            return None
        values = [Array((1,) * a.rank, [samples[a.kind]]) if a.rank > 0 else samples[a.kind] for a in args]
        try:
            self.linked.call_builtin(name, values, 0)
        except LangError as err:
            return re.sub(r"^line 0: ", "", str(err))
        return None

    def merge_problem(self, nodes, args):
        """merge() of two kinds of number (or of a number and a text): a number written out takes the kind of the other when it fits."""
        a, b = args[:2]
        if not all(t.known and not t.optional and t.rank >= 0 and t.kind in (*T.NUMBERS, "string", "logical") for t in (a, b)) \
                or not args[2].known:
            return None
        if args[2].kind != "logical":
            return f"merge(): the mask must be logical, got {args[2].kind}"
        if a.kind == b.kind:
            return None
        for node, t, other in ((nodes[0], a, b), (nodes[1], b, a)):
            v = self.literal_number(node)
            if v is not None and (t.kind, other.kind) == ("real", "real32") \
                    or type(v) is int and other.kind in T.INTEGERS and literal_fits(v, other.kind):
                return None
        return f"merge(): both values must have the same type, got {a.kind} and {b.kind}"

    def scalar_problem(self, name, args):
        """What is wrong with single values given to a built-in that wants others (all of them plain int, real, logical or
        string: an array might be empty, and then Boreas never looks at its elements)."""
        if name == "merge" and len(args) == 3 and all(t.known and t.kind in ("struct", "interface") for t in args[:2]) and args[0].name != args[1].name:
            return f"merge(): both values must have the same type, got {args[0].name} and {args[1].name}"
        if not args or not all(a.known and a.rank == 0 and not a.optional and a.kind in ("int", "real", "logical", "string")
                               for a in args):
            return None
        kinds = [a.kind for a in args]
        if name == "tf" and kinds[0] != "logical":
            return f"tf(): needs a logical, got {kinds[0]}"
        if name in ("epsilon", "tiny") and kinds[0] != "real":
            return f"{name}() needs a real"
        if name == "huge" and kinds[0] in ("logical", "string"):
            return f"huge() needs an integer or a real, got {kinds[0]}"
        if name in ("fixed", "scientific", "general") and kinds[0] in ("logical", "string"):
            return f"{name}(): needs a real or integer number, got {kinds[0]}"
        if name == "aimag":
            return f"aimag(): needs a complex number, got {kinds[0]}"
        if name in ("max", "min"):
            if len(kinds) < 2:
                return f"{name}(): needs at least two values (use {name}val for an array)"
            if "logical" in kinds or ("string" in kinds and len(set(kinds)) > 1):
                return f"{name}(): needs all numbers or all strings, got " + ", ".join(sorted(kinds))
        if name == "merge" and len(kinds) == 3:
            if kinds[2] != "logical":
                return f"merge(): the mask must be logical, got {kinds[2]}"
            if kinds[0] != kinds[1]:
                return f"merge(): both values must have the same type, got {kinds[0]} and {kinds[1]}"
        return None

    def element_kind_problem(self, name, arg_nodes):
        """What is wrong with the kind of the elements of an array given to a reduction (sum of logicals, count of numbers, ...):
        a mistake by type, before running, also when the array is empty (Boreas would find no element to object to)."""
        if not arg_nodes:
            return None
        if isinstance(arg_nodes[0], ArrayLit) and arg_nodes[0].items and not any(isinstance(i, Gen) for i in arg_nodes[0].items):
            kinds = {self.type_of_node(i).kind if self.type_of_node(i).known and self.type_of_node(i).rank == 0
                     and not self.type_of_node(i).optional else None for i in arg_nodes[0].items}
        else:                                   # any other array whose element kind is known
            t = self.type_of_node(arg_nodes[0])
            kinds = {t.kind if t.known and t.rank >= 1 and not t.optional else None}
        if len(kinds) != 1 or None in kinds:
            return None
        kind = kinds.pop()
        if kind not in ("int", "real", "logical", "string"):
            return None
        plural = {"int": "ints", "real": "reals", "logical": "logicals", "string": "strings"}[kind]
        if name in ("sum", "product", "maxval", "minval") and kind in ("logical", "string"):
            return f"{name}(): needs numbers, got {plural}"
        if name == "count" and kind != "logical":
            return f"count() needs an array of logicals, got {plural}"
        if name == "norm2" and kind != "real":
            return f"norm2() needs an array of reals, got {plural}"
        if name in ("maxloc", "minloc") and kind == "logical":
            return f"{name}() needs numbers or strings that can be ordered, got {plural}"
        return None

    def proc_result(self, name, args):
        proc = self.procs.get(name)
        if proc is None or proc.ret is None:
            return UNKNOWN
        if hasattr(proc.ret, "types"):
            return UNKNOWN
        return self.over_elements(parse(proc.ret, self.scope), [typ for typ, _ in proc.params], args, self.scope)

    @staticmethod
    def each_problem(name, f, types, args):
        """Why the function `f` cannot run once for each element of an array among `args` (its parameters are `types`), or None."""
        if f.ret is None or not any(isinstance(typ, str) and typ in SCALAR_TYPES() and a.known and a.rank > 0 for typ, a in zip(types, args)):
            return None
        if not isinstance(f.ret, str) or f.ret.endswith("]"):
            return f"{name} returns an array or several results, so it cannot be applied to each element of an array"
        if f.ret.endswith("?"):
            return f"{name} returns {f.ret} and an array cannot hold null, so it cannot be applied to each element of an array"
        return None

    def over_elements(self, ret, types, args, scope):
        """What a call gives when the function (its result `ret`, its parameters `types`) runs once per element: an array."""
        if not ret.known or ret.rank != 0:
            return ret
        single = [isinstance(typ, str) and typ in SCALAR_TYPES() for typ in types]
        ranks = [a.rank for a, p in zip(args, single) if p and a.known]
        if not any(ranks):
            return ret
        return Type(ret.kind, -1 if min(ranks) < 0 else max(ranks), ret.optional, ret.name)

    def call_result(self, f, args):
        scope = self.linked.scopes.get(id(f), self.scope)
        if f.ret is None or hasattr(f.ret, "types"):
            return UNKNOWN
        ret = parse(f.ret, scope)
        if not ret.known:
            return UNKNOWN
        scalar_params = [parse(typ, scope).rank == 0 and parse(typ, scope).kind in TAKES_SCALAR
                         for typ, _, _ in f.params if isinstance(typ, str)]
        if ret.rank == 0 and any(a.known and a.rank != 0 and p for a, p in zip(args, scalar_params)):
            ranks = [a.rank for a, p in zip(args, scalar_params) if p]
            return Type(ret.kind, -1 if any(r < 0 for r in ranks) else max(ranks), ret.optional, ret.name)
        return ret

    def field(self, e, env):
        bt = self.expr(e.base, env)
        arg_nodes = []
        if e.args is not None:
            arg_nodes = [a.value if isinstance(a, NamedArg) else a for a in e.args]
            self.expr(arg_nodes, env)
        if e.chain:
            self.expr(e.chain, env)
        if (e.args is None or e.bracket) and bt.known and not bt.optional and bt.kind != "interface":
            plain_base = isinstance(e.base, Var) and e.base.name in env
            section = isinstance(e.base, Apply) and e.base.bracket and e.base.name in env and not e.base.chain
            if (plain_base or section) and bt.rank > 0:
                self.error(f"'{e.base.name}' is an array; pick one element before using a field", e)
            elif plain_base and bt.rank == 0 and bt.kind in T.SCALAR_KINDS:
                self.error(f"'{e.base.name}' is not a struct", e)
        if not bt.known or bt.rank != 0 or bt.kind not in ("struct", "interface"):
            return UNKNOWN
        scope = self.scope
        if bt.kind == "interface" and self.plain_place(e.base):
            self.interface_use(e.base, bt, e.field, e.args is not None and not e.bracket, e)
        if e.args is not None and not e.bracket:                       # a struct's function: x.area(...)
            owner = (self.struct_def(bt.name) if bt.kind == "struct" else scope.interfaces.get(bt.name))
            f = owner.functions.get(e.field) if owner is not None else None
            if f is not None and f.is_sub and bt.kind == "struct" and not bt.optional:
                self.error(f"'{e.field}' is a subroutine; use 'call ...{e.field}(...)'", e)
                return UNKNOWN
            if f is not None:
                self.check_values(f, arg_nodes, e)
            if f is None or f.ret is None or hasattr(f.ret, "types"):
                return UNKNOWN
            its = self.linked.scopes.get(id(f), scope)
            return self.over_elements(parse(f.ret, its), [typ for typ, _, _ in f.params[1:]], [self.type_of_node(a) for a in arg_nodes], its)
        if bt.kind != "struct":
            return UNKNOWN
        rdef = self.struct_def(bt.name)
        if rdef is None:
            return UNKNOWN
        field = next((d for d in rdef.fields if d.name == e.field), None)
        if field is None:
            if isinstance(e.base, Var) and e.field not in rdef.functions:
                self.error(f"{bt.name} '{e.base.name}' has no field '{e.field}'", e)
            return UNKNOWN
        ft = self.decl_type(field, self.linked.owner.get(id(rdef), scope) if hasattr(self.linked, "owner") else scope)
        if e.args is not None and e.bracket and isinstance(field.type, SetType) and isinstance(e.base, Var) and not bt.optional:
            name = f"{e.base.name}.{e.field}"
            self.error(f"'{name}' is a set, which has no entries to index; test a member with has({name}, x)", e)
            return UNKNOWN
        if e.args is not None and e.bracket and e.chain and self.plain_place(e.base):
            self.second_subscript(e, f"{self.write_name(e.base)}.{e.field}", ft, arg_nodes)
        if e.args is not None and e.bracket:
            if ft.kind == "map" and ft.rank == 0 and len(ft.args) == 2 and len(arg_nodes) == 1 and not isinstance(arg_nodes[0], Slice):
                self.map_fields[id(e)] = ft
                problem = self.key_problem(ft.args[0], self.type_of_node(arg_nodes[0]),
                                           f"the map '{self.map_name(e)}'", node=arg_nodes[0])
                if problem:
                    self.error(problem, e)
            if ft.kind == "map" and len(ft.args) == 2 and len(arg_nodes) == 1 and ft.args[1] in (*SET_VALUES, *ARRAY_VALUES):
                v = ft.args[1]                                  # a set or array that lives in the map
                if e.chain:                                     # r.m["a"][i], r.m["a"][1, :]
                    return self.index_type(ARRAY_VALUES[v], e.chain) if v in ARRAY_VALUES and len(e.chain) == ARRAY_VALUES[v].rank else UNKNOWN
                return Type("set", 0, False, "", (v[4:-1],)) if v.startswith("set[") else ARRAY_VALUES[v]
            if e.chain:
                return UNKNOWN
            if ft.known and ft.rank == 0 and ft.kind not in ("map", "set", "string") and self.plain_place(e.base):
                self.error(f"field '{self.write_name(e.base)}.{e.field}' is not an array", e)
                return UNKNOWN
            if ft.kind == "map" and len(ft.args) == 2 and len(arg_nodes) == 1 and ft.args[1] in TAKES_SCALAR:
                return Type(ft.args[1])                         # a value of a map that is a field
            return self.index_type(ft, arg_nodes)
        return ft

    def array_problem(self, typ, vt):
        """For a declared array type `typ` (`int[,]`) and a value of type `vt`: "a 2-dimensional int array, not ..." when the
        value is a single value or an array of another rank (Boreas's words), else None."""
        if not (isinstance(typ, str) and typ.endswith("]")) or not vt.known or vt.optional:
            return None
        from .values import describe_array_type
        rank = typ.count(",") + 1
        if vt.rank == 0 and (vt.kind in T.SCALAR_KINDS or vt.kind in ("null", "struct")):
            return f"{describe_array_type(typ)}, not {vt}"
        if vt.rank > 0 and vt.rank != rank:
            return f"{describe_array_type(typ)}, not a {vt.rank}-dimensional array"
        return None

    @staticmethod
    def single_problem(typ, vt, f, pname=None):
        """An array given to a parameter that takes one value (`int`, `pt?`), in a call that does not run `f` once per element:
        a message, or None. (Without `pname` the message goes after the place it names.)"""
        if not isinstance(typ, str) or typ.endswith("]") or not vt.known or vt.rank <= 0 or \
                f.ret is not None and typ in SCALAR_TYPES():
            return None
        if pname is None or typ.endswith("?"):
            return f"takes a single {typ}, not an array"
        return f"'{pname}' of {f.name} is an array: declare it as {typ}[{',' * (vt.rank - 1)}] :: {pname}"

    def construct_problem(self, rdef, e):
        """`point(1.0, 2.0)` or `point(x = 1.0)`: checked in the order the linker's `construct` does: too many values, a field that
        must be given, then each value in turn (a name it does not have, a name given twice, a value its field cannot hold)."""
        from .values import fmt_shape
        pos = [a for a in e.args if not isinstance(a, NamedArg)]
        named = [a for a in e.args if isinstance(a, NamedArg)]
        if len(pos) > len(rdef.fields):
            return self.error(f"{rdef.name} has {len(rdef.fields)} field(s), got {len(pos)} value(s)", e)
        if not named and any(f.init is None and not isinstance(f.type, (MapType, SetType)) for f in rdef.fields[len(pos):]):
            return self.error(f"{rdef.name}() needs all {len(rdef.fields)} field(s) ({', '.join(f.name for f in rdef.fields)}), "
                              f"or name the ones you give (only trailing fields with a default may be left out)", e)
        scope = self.linked.owner.get(id(rdef), self.scope) if hasattr(self.linked, "owner") else self.scope
        by_name = {f.name: f for f in rdef.fields}
        given = set()
        def value_problem(field, node):
            label = f"field '{field.name}' of {rdef.name}"
            if isinstance(field.type, (MapType, SetType)):
                problem = self.collection_problem(self.decl_type(field, scope), node, self.type_of_node(node))
                return f"{label}: {problem}" if problem else None
            ft = self.decl_type(field, scope)
            self.settle_empty(node, ft)
            vt = self.type_of_node(node)
            if field.allocatable:
                if self.plain(vt) and vt.rank == 0 and vt.kind not in ("null", "map", "set") and not self.assign_problem(ft, vt, node):
                    return f"{label} is an array, so it needs one: [...]"
                problem = self.assign_problem(ft, vt, node) or self.rank_problem(ft, vt)
                return f"{label}: {problem}" if problem else None
            if isinstance(field.dims, list) and field.dims:
                if self.plain(vt) and (vt.kind in T.SCALAR_KINDS or vt.kind in ("struct", "interface")) \
                        and all(isinstance(d, Num) and isinstance(d.value, int) for d in field.dims):
                    got = self.struct_def(vt.name).name if vt.kind == "struct" and self.struct_def(vt.name) else vt.kind
                    if vt.kind != "interface":
                        return f"{label} is an array of shape {fmt_shape([d.value for d in field.dims])}, got {got}"
                problem = self.assign_problem(ft, vt) if ft.kind in ("struct", "interface") and vt.rank > 0 else None
                return f"{label}: {problem}" if problem else None
            problem = self.assign_problem(ft, vt, node) or self.conform_problem(ft, vt)
            return f"{label}: {problem}" if problem else None
        for field, a in zip(rdef.fields, pos):
            problem = value_problem(field, a)
            if problem:
                return self.error(problem, e)
            given.add(field.name)
        for a in named:
            if a.name not in by_name:
                return self.error(f"{rdef.name} has no field '{a.name}'", e)
            if a.name in given:
                return self.error(f"field '{a.name}' is given twice", e)
            given.add(a.name)
            problem = value_problem(by_name[a.name], a.value)
            if problem:
                return self.error(problem, e)

    # -- mistakes the checker is sure of -------------------------------------
    def error(self, message, node=None, length=None):
        line = getattr(node, "line", 0) or self.line
        col = getattr(node, "col", 0) or None
        item = (line, col, message, length)
        if item not in self.errors:
            self.errors.append(item)
            self.where[item] = self.stmt

    def need_logical(self, t, node=None):
        if t.known and t.kind in T.NUMBERS + ("string", "file") and t.kind != "logical":
            self.error(f"condition must be logical, got {t.kind}", node)

    def check_operands(self, e, lt, rt):
        op = e.op
        if op != "??" and lt.rank == rt.rank == 0 and {lt.kind, rt.kind} <= T.SCALAR_KINDS | {"struct", "interface"} \
                and {lt.kind, rt.kind} & {"struct", "interface"}:
            self.error(f"structs cannot be used with '{op}'; use their fields")
            return
        if op in ("and", "or"):
            self.need_logical(lt)
            self.need_logical(rt)
            return
        if op in ("==", "/=", "<", "<=", ">", ">=") and lt.known and rt.known and {lt.kind, rt.kind} <= T.SCALAR_KINDS | {"struct", "interface"} \
                and {lt.kind, rt.kind} & {"struct", "interface"}:
            self.error(f"structs cannot be used with '{op}'; use their fields")      # (arrays of them too)
            return
        if op in ("==", "/=", "<", "<=", ">", ">="):
            def category(t):
                return "string" if t.kind == "string" else "logical" if t.kind == "logical" else \
                    "number" if t.kind in T.NUMBERS else None
            a, b = category(lt), category(rt)
            if a is None or b is None:
                return
            if a != b:
                self.error(f"cannot compare {lt.kind} with {rt.kind} using '{op}'")
            elif a == "logical" and op not in ("==", "/="):
                self.error(f"logicals can be compared with == and /=, not '{op}'")
            elif "complex" in (lt.kind, rt.kind) and op not in ("==", "/="):
                self.error(f"complex numbers cannot be ordered with '{op}'; compare abs() or the parts")
            return
        if op in ("+", "-", "*", "/", "**", "+%", "-%", "*%"):
            if op == "+" and lt.kind == "string" and rt.kind == "string":
                return
            for t in (lt, rt):
                if t.kind in ("struct", "interface"):
                    self.error(f"structs cannot be used with '{op}'; use their fields")
                    return
                if t.kind in ("string", "logical", "file"):
                    self.error(f"operator '{op}' needs numbers, got {t.kind}")
                    return
            if op[-1] == "%" and all(t.known and t.is_number for t in (lt, rt)) \
                    and not (lt.kind in T.INTEGERS and rt.kind in T.INTEGERS):
                self.error(f"operator '{op}' works on integers, got {lt.kind} and {rt.kind}")

    def conform_problem(self, target, value):
        """A struct stored where an interface is declared, when it lacks a function the interface lists (or has it with another
        signature): Boreas's words, or None."""
        if not (target.known and value.known and target.kind == "interface" and value.kind == "struct" and target.rank == value.rank >= 0):
            return None
        idef, rdef = self.scope.interfaces.get(target.name), self.struct_def(value.name)
        if idef is None or rdef is None:
            return None
        from .values import conformance
        problems = conformance(rdef, idef)
        return f"{rdef.name} cannot be used as {idef.name}: {problems[0]}" if problems else None

    @classmethod
    def constant(cls, e):
        """Whether `e` is made only of number literals (`100`, `-1`, `2 * 50`, `[1, 2, 3]`, `nan()`, `-infinity()`): such a value is stored in a
        narrower kind without a conversion, as in Go and Swift, and checked against the value."""
        if type(e) in (Num, Null):                       # (null in a literal is its own mistake)
            return True
        if type(e) is Apply and e.name in ("nan", "infinity") and not e.args and not e.bracket:
            return True                                  # exact in a real32 too
        if type(e) is Apply and e.name == "reshape" and not e.bracket and e.args and all(cls.constant(a) for a in e.args):
            return True                                  # a matrix of literals written as reshape([...], [2, 2])
        if type(e) is Unary:
            return cls.constant(e.operand)
        if type(e) is Binary:
            return e.op in ("+", "-", "*", "/", "**") and cls.constant(e.left) and cls.constant(e.right)
        if type(e) is ArrayLit:
            return all(cls.constant(x) for x in e.items)
        if type(e) is MatrixLit:
            return all(cls.constant(x) for row in e.rows for x in row)
        return False

    def divides_whole(self, e):
        """Whether the whole number `e` comes from a division of whole numbers, directly or through + - * (`(a + b) / 2`,
        `a / b * 3`). What a function or a written conversion gives (`real(a / b)`, `mod(a / b, 2)`) does not count."""
        if type(e) is Unary:
            return self.divides_whole(e.operand)
        if type(e) is Binary and e.op in ("+", "-", "*", "/"):
            t = self.type_of_node(e)
            return t.known and t.kind in T.INTEGERS and (e.op == "/" or self.divides_whole(e.left) or self.divides_whole(e.right))
        return False

    def division_problem(self, target, value, node):
        """A division of whole numbers whose result becomes a real (`real :: avg = total / count`): the fraction is
        already gone by then, which is seldom meant, so what is meant is written out."""
        if node is None or not (target.known and value.known) or target.kind not in T.REALS + ("complex",) \
                or value.kind not in T.INTEGERS or not self.divides_whole(node):
            return None
        kind = "real32" if target.kind == "real32" else "real"
        if hasattr(self, "narrowings"):                      # `boreas convert` keeps what Fortran does: real(a / b)
            self.narrowings[id(node)] = kind
        from .printer import expr as text
        shown = text(node)
        advice = f"write {kind}({shown}) if that is meant" if len(shown) <= 40 else f"write {kind}(...) around it if that is meant"
        if type(node) is Binary and node.op == "/" and len(shown) <= 40:
            right = text(node.right) if not isinstance(node.right, Binary) else f"({text(node.right)})"
            advice = f"write {kind}({text(node.left)}) / {right} to keep it, or {kind}({shown}) to drop it"
        return f"dividing whole numbers drops the fraction before the result becomes a {target.kind}: {advice}"

    def narrowing_problem(self, target, value, node):
        """A whole number stored in a narrower one (`int` in an `int8`), or a `real` in a `real32`, without a conversion:
        the value might not fit or would be rounded, so it is written out (`int8(n)`, `real32(x)`), as in Go and Swift.
        Widening is quiet; so is a value made only of number literals (`node`, None when there is no expression), and,
        for now, an optional value (`int32? :: k = to_integer(s)`), since a conversion stops on null."""
        if not (target.known and value.known) or target.kind == value.kind or (node is not None and self.constant(node)):
            return None
        if value.rank > 0 and target.rank == 0:
            return None
        if value.optional:            # int32(x) stops on null, so an optional is left to the run-time check for now
            return None
        if (target.kind in T.INTEGERS and value.kind in T.INTEGERS and self.WIDTH[target.kind] < self.WIDTH[value.kind]) \
                or (target.kind == "real32" and value.kind == "real"):
            if node is not None and hasattr(self, "narrowings"):       # `boreas convert` writes the conversion in
                self.narrowings[id(node)] = target.kind
            shown = "..."
            if node is not None:
                from .printer import expr as text
                try:
                    shown = text(node)
                except Exception:
                    pass
            if len(shown) > 40:
                shown = "..."
            return f"cannot assign {value.kind} to {target.kind} without a conversion: write {target.kind}({shown})"
        return None

    def assign_problem(self, target, value, node=False):
        """Why `value` cannot be stored in `target` (a message like Boreas's), or None when it can, or when the
        checker is not sure (anything but numbers, text and logicals). Where a value is stored, `node` is its expression
        (None when there is none, as for a function's result): then a narrowing without a conversion is a problem too."""
        if node is not False:
            problem = self.assign_problem(target, value)
            if not problem and target.optional and target.kind == "struct" and value.kind == "struct" and value.rank == 0:
                problem = self.assign_problem(target.unwrapped(), value.unwrapped())
            return problem or self.narrowing_problem(target, value, node) or self.division_problem(target, value, node)
        simple = T.NUMBERS + ("string", "logical")
        if value.known and value.kind == "null" and target.known and target.kind == "interface" and target.rank == 0:
            return f"cannot assign null to {target.name} (an interface value cannot be optional)"
        if value.known and value.kind == "null" and self.plain(target):
            typ = target.kind if target.kind in T.SCALAR_KINDS else \
                self.struct_def(target.name).name if target.kind == "struct" and self.struct_def(target.name) else None
            return f"cannot assign null to {typ} (declare it '{typ}?' to allow null)" if typ else None
        if self.plain(target) and self.plain(value) and "file" in (target.kind, value.kind) and target.kind != value.kind \
                and target.kind in T.SCALAR_KINDS and value.kind in T.SCALAR_KINDS:
            return f"cannot assign {value.kind} to {target.kind}"
        if self.plain(target) and self.plain(value) and "struct" in (target.kind, value.kind) or \
                self.plain(target) and target.kind == "interface" and self.plain(value) and value.kind in T.SCALAR_KINDS:
            def shown(t):                                   # how type_of (values.py) names it
                if t.kind == "struct":
                    rdef = self.struct_def(t.name)
                    return rdef.name if rdef is not None else None
                return t.kind if t.kind in T.SCALAR_KINDS else None
            if target.kind == "struct" and value.kind == "interface" and self.struct_def(target.name) is not None:
                name = self.struct_def(target.name).name
                return f"cannot assign a {value.name} to {name}: it may be another struct; test it first (if x is {name} as y then)"
            if target.kind == "interface" or value.kind == "interface":
                return f"cannot assign {value.kind} to {target.name}" if value.kind in T.SCALAR_KINDS else None
            a, b = shown(target), shown(value)
            if a is None or b is None or (target.kind == value.kind == "struct"
                                          and self.struct_def(target.name) is self.struct_def(value.name)):
                return None
            return f"cannot assign {b} to {a}"
        if target.known and value.known and target.rank == value.rank > 0 and (
                target.kind in ("struct", "interface") and value.kind in T.SCALAR_KINDS or target.kind in T.SCALAR_KINDS and value.kind in ("struct", "interface")):
            return f"cannot assign {value.name or value.kind} to {target.name or target.kind}"
        if target.known and value.known and target.kind == value.kind == "struct" and target.rank == value.rank > 0:
            a, b = self.struct_def(target.name), self.struct_def(value.name)
            return f"cannot assign {b.name} to {a.name}" if a is not None and b is not None and a is not b else None
        if target.known and value.known and target.kind == "struct" and value.kind == "interface" and target.rank == value.rank > 0:
            return f"cannot assign an array of {value.name} to an array of {target.name}: an element may be another struct"
        if not (target.known and value.known) or target.kind not in simple or value.kind not in simple:
            return None
        if target.rank == 0 and value.rank > 0:
            return f"cannot assign array to {target.kind}"
        if target.rank < 0 or value.rank < 0:
            return None
        def category(t):
            return "number" if t.kind in T.NUMBERS else t.kind
        if category(target) != category(value):
            return f"cannot assign {value.kind} to {target.kind}"
        if target.kind in T.NUMBERS:
            if value.kind == "complex" and target.kind != "complex":
                return f"cannot assign complex to {target.kind}"
            if value.kind in T.REALS and target.kind in T.INTEGERS:
                return f"cannot assign {value.kind} to {target.kind}"
        return None

    WIDTH = {"int8": 0, "int16": 1, "int32": 2, "int": 3, "real32": 4, "real": 5, "complex": 6}

    def convert(self, node, target, literal=False):
        """Struct that the number `node` (a single value or an array) is converted to `target` where it is used: the
        emitter reads this. A narrowing (an `int` stored in an `int32`) is checked against the value when it happens, so it
        is not recorded, except for a literal next to an int32, which is an int32 from the start."""
        t = self.types.get(id(node))
        if t is not None and t.known and target.known and t.rank >= 0 and t.kind != target.kind \
                and t.kind in T.NUMBERS and target.kind in T.NUMBERS and (t.rank == target.rank or target.rank <= 0 or t.rank == 0):
            if self.WIDTH[target.kind] < self.WIDTH[t.kind] and not literal:
                return
            self.conv[id(node)] = Type(target.kind, t.rank)

    def type_of_node(self, node):
        return self.types.get(id(node), UNKNOWN)

    def write_name(self, t):
        """How Boreas names the place `t` writes: `c`, `p.x` (a field), or None when the checker is not sure."""
        if isinstance(t, Var) or (isinstance(t, Apply) and t.bracket and t.chain is None):
            return t.name
        if isinstance(t, FieldAccess) and t.chain is None:
            base = self.write_name(t.base) if isinstance(t.base, (Var, FieldAccess)) else None
            return f"{base}.{t.field}" if base else None
        return None

    def map_name(self, t):
        """How a message names the map or set `t`: `m`, `b.m`, and `bs.m` for `bs[1].m`, as Boreas does."""
        if isinstance(t, FieldAccess):
            return f"{self.map_name(t.base)}.{t.field}"
        return getattr(t, "name", "...")

    def field_of(self, e):
        """The declaration of the field `e` (`x.f`) names, or None when it is not known."""
        bt = self.type_of_node(e.base)
        rdef = self.struct_def(bt.name) if bt.known and bt.kind == "struct" and bt.rank == 0 else None
        return next((fd for fd in rdef.fields if fd.name == e.field), None) if rdef is not None else None

    def rank_problem(self, tt, vt):
        """What is wrong with storing an array of the type `vt` in an allocatable one of the type `tt`: it takes any size, but not another rank."""
        if vt.kind == "null":
            return "an array cannot be null (deallocate it instead)"
        if tt.known and vt.known and not vt.optional and vt.rank not in (0, tt.rank):
            return f"it has {tt.rank} dimension(s) but the value has {vt.rank}"
        return None

    def allocatable_field(self, e):
        """Can `e` be the argument of allocated(): a field `x.f` that is allocatable (or not known)?"""
        if not isinstance(e, FieldAccess) or e.args is not None or e.chain:
            return False
        fd = self.field_of(e)
        return fd is None or fd.allocatable

    def fixed_write(self, t, verb):
        """A write (`verb`: assigned, passed as inout, changed) into a constant or an `in` parameter, or into part of one."""
        name = self.write_name(t)
        kind = self.fixed.get(root_name(t)) if name else None
        if kind:
            part = "part of " if isinstance(t, FieldAccess) else ""
            self.error(f"'{name}' is {part}{'an ' + repr('in') + ' parameter' if kind == 'in' else 'a constant'} and cannot be {verb}", t)

    def check_fixed_writes(self, s):
        if isinstance(s, Assign):
            self.fixed_write(s.target, "assigned")
        elif isinstance(s, MultiAssign):
            for t, _ in s.targets:
                if t is not None:
                    self.fixed_write(t, "assigned")
        elif isinstance(s, (Allocate, Deallocate)) and s.place is not None:
            self.fixed_write(s.place, "allocated" if isinstance(s, Allocate) else "deallocated")
        elif isinstance(s, Do) and self.fixed.get(s.var):
            self.fixed_write(Var(s.var, s.line), "assigned")
        elif isinstance(s, Call) and s.receiver is None and s.marks:
            f = self.scope.funcs.get(s.name)
            if f is not None and f.is_sub and s.name not in self.fixed and len(f.params) == len(s.args):
                for (typ, pname, intent), a, marked in zip(f.params, s.args, s.marks):
                    if marked and intent in ("out", "inout") and not isinstance(a, NamedArg):
                        self.fixed_write(a, f"passed as {intent}")

    def plain_place(self, e):
        """A variable, an element of one, or a field of one reached through plain subscripts (numbers, names, + - * /), as the
        linker's `plain_path` takes it; a call's result is also a place that has an interface type."""
        if isinstance(e, Var):
            return True
        plain = lambda x: isinstance(x, (Num, Str, Bool, Var)) or (isinstance(x, Unary) and plain(x.operand)) \
            or (isinstance(x, Binary) and plain(x.left) and plain(x.right))
        if isinstance(e, Apply):
            return not e.bracket or all(not isinstance(a, Slice) and plain(a) for a in e.args)
        if isinstance(e, FieldAccess):
            return (e.args is None or (e.bracket and all(not isinstance(a, (Slice, NamedArg)) and plain(a) for a in e.args))) \
                and self.plain_place(e.base)
        return False

    def interface_use(self, base, bt, name, is_call, node):
        """A value declared with an interface type has only the functions the interface lists: no field, no other function."""
        owner = self.scope.interfaces.get(bt.name)
        if owner is None:
            return
        hint = ""
        if isinstance(base, Var) and base.name in getattr(self, "select_names", ()):     # case default of a select type
            hint = f"; in this case '{base.name}' may be any {bt.name}, so give the struct a case of its own to use the rest of it"
        if not is_call:
            self.error(f"'{name}' is not available through {bt.name}: a value of an interface type has only the functions it lists{hint}", node)
        elif name not in owner.functions:
            self.error(f"'{name}' is not part of {bt.name} (it lists: {', '.join(owner.functions)}){hint}", node)

    def check_each(self, s, env):
        """`do key, value in m`: a map takes two variables, a set or an array one."""
        t = self.types.get(id(s.source))
        if t is None or not t.known:
            return
        if t.kind == "map" and t.rank == 0:
            what, want, shape, hint = "a map", 2, "do key, value in m", " (to loop over the keys alone, use a set or keys(m))"
        elif t.kind == "set" and t.rank == 0:
            what, want, shape, hint = "a set", 1, "do x in s", ""
        elif t.rank > 0:
            what, want, shape, hint = "an array", 1, "do x in a", " (for the position as well, use do i = 1, size(a))"
        elif self.plain(t) and t.kind in self.PLAIN:
            return self.error(f"'do ... in' loops over a map, a set or an array, got {t.kind}", s)
        else:
            return
        if len(s.vars) != want:
            self.error(f"{what} loop takes {'two variables' if want == 2 else 'one variable'}, like '{shape}'{hint}", s)
        else:
            self.check_loop_variables(s, t, env)

    def check_loop_variables(self, s, t, env):
        """What each loop variable is given must fit it, as in an assignment. (`do x in [1, 2]` with an int8 x: every number
        written out has to fit.)"""
        whole = "array" if t.rank > 0 else t.kind
        if t.rank > 0:
            parts = [("member", t.element(), s.source)]
        elif len(t.args) != (2 if t.kind == "map" else 1):
            return
        else:
            keys, values = (s.source.keys, s.source.values) if isinstance(s.source, CollLit) else (None, None)
            parts = [("member" if t.kind == "set" else "key", Type(t.args[0]), keys)]
            if t.kind == "map":
                v = t.args[1]
                parts.append(("value", Type("set", 0, False, "", (v[4:-1],)) if v in SET_VALUES else ARRAY_VALUES.get(v, Type(v)), values))
        for name, (part, et, nodes) in zip(s.vars, parts):
            vt = env.get(name, UNKNOWN)
            if not vt.known or not et.known:
                continue
            what = f"loop variable '{name}' takes the {part} of the {whole}, but"
            if vt.rank != et.rank and vt.rank > 0:
                problem = f"it is an array: declare it as a single value, such as {et} :: {name}" if et.rank == 0 else \
                    f"it has {vt.rank} dimension{'s' if vt.rank != 1 else ''} and the value has {et.rank}"
            else:
                problem = self.assign_problem(vt, et) or self.conform_problem(vt, et)
                if not problem and self.narrowing_problem(vt, et, None):
                    lits = nodes if isinstance(nodes, list) else [nodes] if isinstance(nodes, (ArrayLit, MatrixLit)) else None
                    lits = [x for n in lits for x in leaves(n.items if isinstance(n, ArrayLit) else [x for row in n.rows for x in row]
                                                            if isinstance(n, MatrixLit) else [n])] if lits is not None else None
                    def fits(x):                             # a number written out, or a value of a kind that is no wider
                        v, xt = self.literal_number(x), self.type_of_node(x)
                        return literal_fits(v, vt.kind) if v is not None else \
                            xt.known and xt.is_number and not self.narrowing_problem(vt.element(), xt.element(), None)
                    if lits is None or not all(fits(x) for x in lits):
                        problem = f"cannot assign {et.kind} to {vt.kind}; declare it as {et} :: {name}"
            if problem:
                return self.error(f"{what} {problem}", s)

    def check_blocks(self, body, seen, coming, first, told):
        """A variable belongs to the block that declares it: it is there from its declaration to the end of the block, a new one
        each time the block runs. `seen`: the variables there so far, `coming`: those a block around this one declares further down
        (each name -> its line), `first`: every name the procedure declares, `told`: the names a use was reported for (once is enough)."""
        seen = dict(seen)
        coming = {**coming, **{d.name: d.line for d in reversed(body) if isinstance(d, Decl)}}
        for s in body:
            nested = bodies(s)
            for name in names_used_by(s, nested):
                if name not in first or name in seen or name in told or name in self.outer:
                    continue
                self.stmt = s
                if isinstance(s, Decl) and s.name == name:
                    self.error(f"'{name}' is used in its own declaration", s)
                elif name in coming:
                    self.error(f"'{name}' is used before its declaration on line {coming[name]}", s)
                else:
                    self.error(f"'{name}' is only inside the block that declares it on line {first[name][1]}; "
                               f"to use it here, declare it outside the block", s)
                told.add(name)
            if isinstance(s, Decl) and s.name not in self.outer:
                if s.name in seen:
                    self.stmt = s
                    self.error(f"'{s.name}' already declared on line {seen[s.name]}", s)
                else:
                    seen[s.name] = s.line
            for inner in nested:
                self.check_blocks(inner, seen, coming, first, told)

    def check_alias(self, s, env):
        """`call two(@x, x[1])`: a whole variable passed as out or inout, and the same variable again in the call (as itself,
        an element, a section or a field). Parts of one variable (`@a[1]`, `a[2]`) depend on the subscripts' values: not here."""
        if s.receiver is not None or not s.marks:
            return
        proc = self.procs.get(s.name) if s.name in env else None
        f = self.scope.funcs.get(s.name) if s.name not in env else None
        intents = [p[1] for p in proc.params] if proc is not None else [p[2] for p in f.params] if f is not None and f.is_sub else []
        if len(intents) != len(s.args):
            return
        names = [None if isinstance(a, NamedArg) else self.write_name(a) for a in s.args]
        roots = [None if name is None else root_name(a) for name, a in zip(names, s.args)]
        whole = [isinstance(a, Var) for a in s.args]
        for n, (intent, a, marked) in enumerate(zip(intents, s.args, s.marks)):
            if not marked or intent not in ("out", "inout") or roots[n] not in env:
                continue
            for m, b in enumerate(s.args):
                same = names[n] == names[m] and self.plain_field(a) and self.plain_field(b)      # @b.v, b.v
                if m != n and roots[m] == roots[n] and (whole[n] or whole[m] or same):
                    self.error(f"'{names[n]}' is passed as {intent} and also as another argument to {s.name}; arguments must not alias", s)
                    return

    @staticmethod
    def plain_field(e):
        """Is `e` a field reached by names alone (`b.v`, `b.home.v`)?"""
        while isinstance(e, FieldAccess) and e.args is None and not e.chain:
            e = e.base
        return isinstance(e, Var)

    def check_statement(self, s, env):
        self.check_fixed_writes(s)
        if isinstance(s, Print):
            for a in s.args:
                self.alone(a)
        for node, target in ((s.value, lambda: self.type_of_node(s.target)),) if isinstance(s, Assign) else \
                ((s.init, lambda: env.get(s.name, UNKNOWN)),) if isinstance(s, Decl) else \
                ((s.value, lambda: parse(self.func.ret, self.scope)),) if isinstance(s, Return) and self.func is not None \
                and isinstance(self.func.ret, str) else ():
            if id(node) in self.mixed:
                self.settle_select(node, target())
        for e, ts, _ in self.mixed.values():
            shown = sorted({t.name for t in ts})
            self.error(f"the arms of a select expression have different types ({' and '.join(shown)})", e)
        self.mixed.clear()
        if isinstance(s, DoEach):
            if isinstance(s.source, CollLit) and len(s.vars) == 2 and s.source.kind == "map":     # do k, v in {"a": []}
                for x in s.source.values:
                    self.settle_empty(x, env.get(s.vars[1], UNKNOWN))
            self.alone(s.source)
        if isinstance(s, Assign):
            self.settle_empty(s.value, self.type_of_node(s.target))
        elif isinstance(s, Decl) and s.init is not None:
            self.settle_empty(s.init, env.get(s.name, UNKNOWN))
        elif isinstance(s, (Return, ReturnMany)) and self.func is not None and not self.func.is_sub:
            ret = self.func.ret
            for typ, v in zip(ret.types, s.values) if isinstance(s, ReturnMany) and isinstance(ret, ResultList) else \
                    [(ret, s.value)] if isinstance(s, Return) else []:
                if isinstance(typ, str):
                    self.settle_empty(v, parse(typ, self.scope))
        if isinstance(s, Assign):
            root, name = root_name(s.target), self.write_name(s.target)
            whole = isinstance(s.target, Var)
            if name and root in self.intent and not (whole and self.alloc.get(root) is not False) \
                    and not self.fixed.get(root):                     # (a constant or an `in` parameter has its own message)
                if (self.intent[root] in ("out", "inout", "module")) != s.update:
                    self.error(f"'@' must be used exactly when assigning to an out or inout parameter or a module variable ('{name}')", s)
        if isinstance(s, Decl) and s.name in self.outer:
            self.error(f"'{s.name}' already declared", s)
        if isinstance(s, (Allocate, Deallocate)) and s.place is not None:
            fd, shown = self.field_of(s.place), self.write_name(s.place) or s.place.field
            if fd is not None and not fd.allocatable:
                self.error(f"'{shown}' is not an allocatable array", s)
            elif fd is not None and isinstance(s, Allocate) and len(fd.dims) != len(s.dims):
                self.error(f"'{shown}' has {len(fd.dims)} dimension(s) but {len(s.dims)} extent(s) were given to allocate", s)
        elif isinstance(s, (Allocate, Deallocate)) and self.alloc.get(s.name) is False:
            self.error(f"'{s.name}' is not an allocatable array", s)
        if isinstance(s, Return) and self.func is not None:
            ret = self.func.ret
            if self.func.is_sub and s.value is not None:
                self.error(f"subroutine {self.func.name} cannot return a value", s)
            elif isinstance(ret, ResultList):
                self.error(f"function {self.func.name} must return {len(ret.types)} values: return a, b", s)
            elif isinstance(ret, str) and s.value is None and not self.func.is_sub:
                self.error(f"function {self.func.name} must return a {ret}", s)
            if isinstance(s.value, Var) and s.value.name in self.procs:
                self.error(f"'{s.value.name}' is a procedure parameter; call it, or pass it on as an argument", s)
        if isinstance(s, ReturnMany) and self.func is not None and self.func.is_sub:
            self.error(f"subroutine {self.func.name} cannot return a value", s)
        if self.func is not None and not self.func.is_sub:        # an array result of the wrong rank, or a single value
            ret = self.func.ret
            pairs = [(ret, s.value)] if isinstance(s, Return) and s.value is not None and isinstance(ret, str) else \
                list(zip(ret.types, s.values)) if isinstance(s, ReturnMany) and isinstance(ret, ResultList) \
                and len(ret.types) == len(s.values) else []
            for typ, v in pairs:
                problem = self.array_problem(typ, self.type_of_node(v)) if isinstance(typ, str) else None
                if problem:
                    self.error(f"function {self.func.name} must return {problem}", s)
                    break
                rt, vt = parse(typ, self.scope), self.type_of_node(v)
                problem = self.narrowing_problem(rt, vt, v) or self.division_problem(rt, vt, v) \
                    if isinstance(s, ReturnMany) and isinstance(typ, str) else None
                if problem:
                    self.error(f"function {self.func.name}: {problem}", s)
                    break
        if isinstance(s, (Assign, Decl)):
            v = s.value if isinstance(s, Assign) else s.init
            if isinstance(v, Var) and v.name in self.procs:
                self.error(f"'{v.name}' is a procedure parameter; call it, or pass it on as an argument", s)
        if isinstance(s, MultiAssign) and isinstance(s.value, Apply) and s.value.name in self.scope.funcs \
                and s.value.name not in env:             # each result is stored as a single assignment would store it
            f = self.scope.funcs[s.value.name]
            if isinstance(f.ret, ResultList) and len(f.ret.types) == len(s.targets):
                scope = self.linked.scopes.get(id(f), self.scope)
                for (target, _), typ in zip(s.targets, f.ret.types):
                    problem = self.assign_problem(self.type_of_node(target), parse(typ, scope), None) \
                        if target is not None and isinstance(typ, str) else None
                    if target is not None and problem is None:
                        tt, vt = self.type_of_node(target), parse(typ, scope)
                        if tt.known and tt.kind in ("map", "set"):
                            inner = self.collection_problem(tt, None, vt)
                            problem = f"'{self.map_name(target)}': {inner}" if inner else None
                        elif vt.known and vt.kind in ("map", "set") and self.plain(tt) and tt.kind in T.SCALAR_KINDS:
                            problem = f"cannot assign {vt.kind} to {tt.kind}"
                    if problem:
                        self.error(problem, s)
                        break
        if isinstance(s, Call) and s.receiver is None and s.name in self.scope.funcs and s.name not in env \
                and not self.scope.funcs[s.name].is_sub:
            self.error(f"'{s.name}' is a function; use it in an expression", s)
        if isinstance(s, Call) and s.receiver is not None:
            rt = self.types.get(id(s.receiver))
            if rt is not None and self.plain(rt) and rt.kind == "struct":
                rdef = self.struct_def(rt.name)
                f = rdef.functions.get(s.name) if rdef is not None else None
                if f is not None and not f.is_sub:
                    self.error(f"'{s.name}' is a function; use it in an expression", s)
        if isinstance(s, Call) and s.receiver is None and s.name in self.scope.funcs and s.name not in env and s.marks:
            f = self.scope.funcs[s.name]
            if f.is_sub and len(f.params) == len(s.args):
                for (typ, pname, intent), a in zip(f.params, s.args):
                    if intent in ("out", "inout") and not isinstance(a, (Var, Apply, FieldAccess, NamedArg)):
                        self.error("this must be a variable or array element", s)
                        break
        if isinstance(s, Stop) and s.code is not None:
            t = self.type_of_node(s.code)
            if t.known and t.rank == 0 and not t.optional and t.kind not in T.INTEGERS:
                self.error(f"'stop' takes an integer exit code, got {t.kind}", s)
        if isinstance(s, Where):
            t = self.type_of_node(s.cond)
            if t.known and not t.optional and (t.rank == 0 or t.kind != "logical"):
                self.error("'where' needs an array of logicals, such as a > 0", s)
        if isinstance(s, DoEach):
            self.check_each(s, env)
        if isinstance(s, Call) and s.name in ("add", "remove") and s.receiver is None and s.name not in env \
                and s.name not in self.scope.funcs:
            self.check_collection_call(s, env)
        if isinstance(s, Call) and s.name == "seed" and s.receiver is None and s.name not in self.scope.funcs and s.name not in self.procs:
            t = self.type_of_node(s.args[0]) if len(s.args) == 1 else None
            if t is None:
                self.error("seed takes one whole number: call seed(42)", s)
            elif t.known and not t.optional and (t.rank != 0 or t.kind not in T.INTEGERS):
                self.error(f"seed needs a whole number, got {'an array' if t.rank != 0 else t.kind}", s)
        if isinstance(s, Call) and s.name in ("add", "remove") and s.receiver is None and s.args and s.name not in env:
            t = self.types.get(id(s.args[0]))
            kind = self.fixed.get(root_name(s.args[0])) if self.write_name(s.args[0]) else None
            if kind and t is not None and t.known and t.rank == 0 and t.kind in (("set",) if s.name == "add" else ("set", "map")):
                what = "an 'in' parameter" if kind == "in" else "a constant"
                self.error(f"'{self.write_name(s.args[0])}' is {what} and cannot be changed", s)
        if isinstance(s, Call):
            self.check_alias(s, env)
            rt = self.types.get(id(s.receiver)) if s.receiver is not None else None
            if rt is not None and rt.known and not rt.optional and rt.kind != "interface":
                if rt.rank == 0 and rt.kind == "struct":
                    rdef = self.struct_def(rt.name)
                    if rdef is not None and s.name not in rdef.functions:
                        self.error(f"struct {rdef.name} has no function '{s.name}'", s)
                elif rt.rank > 0 or rt.kind in T.SCALAR_KINDS or rt.kind in ("map", "set"):
                    self.error(f"a {'array' if rt.rank > 0 else rt.kind} has no function '{s.name}'", s)
            if rt is not None and rt.known and rt.kind == "interface" and rt.rank == 0 and self.plain_place(s.receiver):
                self.interface_use(s.receiver, rt, s.name, True, s)
            if rt is not None and rt.known and rt.kind == "struct" and rt.rank == 0 and s.receiver_mark and self.write_name(s.receiver):
                rdef = self.struct_def(rt.name)
                f = rdef.functions.get(s.name) if rdef is not None else None
                if f is not None and f.is_sub and f.params and f.params[0][2] in ("out", "inout"):
                    kind = self.fixed.get(root_name(s.receiver))
                    if kind:
                        self.error(f"'{self.write_name(s.receiver)}' is {'an ' + repr('in') + ' parameter' if kind == 'in' else 'a constant'}"
                                   f" and cannot be passed as {f.params[0][2]}", s)
        if isinstance(s, Decl) and not isinstance(s.type, (MapType, SetType)):
            from .values import DEFAULTS, base_type
            base = base_type(s.type)
            if base not in DEFAULTS and base not in self.scope.structs and base not in self.scope.interfaces:
                self.error(f"unknown type '{base}'", s)                   # Boreas's own words when the declaration runs
            elif base in self.scope.interfaces and base not in DEFAULTS:
                if s.type != base:
                    self.error(f"an interface type ('{s.type}') cannot be optional", s)
        if isinstance(s, Assign) and isinstance(s.target, FieldAccess) and (s.target.args is None or s.target.bracket) \
                and isinstance(s.target.base, Apply) and not s.target.base.bracket and s.target.base.name not in env \
                and s.target.base.name in self.scope.funcs:
            bt = self.type_of_node(s.target.base)
            if bt.known and bt.rank == 0 and bt.kind == "struct":
                return self.error("cannot assign to a field of a computed value", s)
        if isinstance(s, Assign):
            self.convert(s.value, self.type_of_node(s.target))
            tt = self.type_of_node(s.target)
            entry = self.entry_of(s.target, env)
            who = self.write_name(s.target) if isinstance(s.target, (Var, FieldAccess)) else None
            problem = None
            if entry is not None:
                inner = self.entry_problem(entry, tt, s.value)
                if inner:
                    return self.error(f"a value of '{s.target.name}': {inner}", s)
            elif self.plain(tt) and tt.kind in ("map", "set"):
                inner = self.collection_problem(tt, s.value, self.type_of_node(s.value))
                if inner:
                    entry = isinstance(s.target, FieldAccess) and s.target.args is not None       # b.g["a"] = {1}: a set in a map
                    return self.error(f"{'a value of ' if entry else ''}'{who or self.map_name(s.target)}': {inner}", s)
            problem = self.assign_problem(tt, self.type_of_node(s.value), s.value) \
                or self.conform_problem(tt, self.type_of_node(s.value))
            if problem is None and isinstance(s.target, FieldAccess) and s.target.args is None and s.target.chain is None \
                    and (fd := self.field_of(s.target)) is not None and fd.allocatable:
                problem = self.rank_problem(tt, self.type_of_node(s.value))
                problem = problem and f"'{who or s.target.field}': {problem}"
            if problem:
                self.error(problem, s)
        elif isinstance(s, Decl) and s.init is not None and not s.allocatable:
            self.convert(s.init, env.get(s.name, UNKNOWN))
            inner = self.collection_problem(env.get(s.name, UNKNOWN), s.init, self.type_of_node(s.init))
            if inner:
                return self.error(f"'{s.name}': {inner}", s)
            problem = self.assign_problem(env.get(s.name, UNKNOWN), self.type_of_node(s.init), s.init) \
                or self.conform_problem(env.get(s.name, UNKNOWN), self.type_of_node(s.init))
            if problem:
                self.error(problem, s)
        elif isinstance(s, Return) and s.value is not None and self.func is not None and self.func.ret is not None \
                and not hasattr(self.func.ret, "types"):
            ret = parse(self.func.ret, self.scope)
            self.convert(s.value, ret)
            inner = self.collection_problem(ret, s.value, self.type_of_node(s.value))
            if inner:
                return self.error(f"function {self.func.name}: {inner}", s)
            problem = self.assign_problem(ret, self.type_of_node(s.value), s.value) or self.conform_problem(ret, self.type_of_node(s.value))
            if problem:
                self.error(f"function {self.func.name}: {problem}", s)
        elif isinstance(s, Select) and not isinstance(s, SelectType):
            self.check_select(s.subject, [c.values for c in s.cases], s)
        elif isinstance(s, DoWhile):
            self.need_logical(self.type_of_node(s.cond), s)
        elif isinstance(s, If):
            for cond, _ in s.branches:
                if not isinstance(cond, IsType):
                    self.need_logical(self.type_of_node(cond), s)
        elif isinstance(s, Call) and s.receiver is None and s.name in self.scope.funcs and s.name not in env:
            f = self.scope.funcs[s.name]
            if f.is_sub:
                self.check_call(f, s.args, s)
        elif isinstance(s, Call) and s.receiver is None and s.name in self.procs:
            self.check_procedure_values(s.name, s.args, s)
        elif isinstance(s, Call) and s.receiver is not None:
            rt = self.type_of_node(s.receiver)
            owner = None if not rt.known or rt.rank != 0 else self.struct_def(rt.name) if rt.kind == "struct" else \
                self.scope.interfaces.get(rt.name) if rt.kind == "interface" else None
            f = owner.functions.get(s.name) if owner is not None else None
            if f is not None:
                self.check_values(f, s.args, s)

    def check_values(self, f, args, node):
        """A call `x.f(...)` of a struct's or an interface's function: each value goes into its parameter as in any other call."""
        if len(args) <= len(f.params) - 1:
            scope = self.linked.scopes.get(id(f), self.scope)
            self.check_passed([(typ, intent, f"argument '{pname}'", pname) for typ, pname, intent in f.params[1:]], args, scope, node, f)

    def element_problem(self, ptype, atype, a):
        """An array given to a parameter that is a single value: the function runs once per element, each converted by name
        (`g(int8(v))`) as a single one is."""
        if atype.rank <= 0:
            return None
        target = Type(ptype.kind, atype.rank)
        return self.assign_problem(target, atype) or self.narrowing_problem(target, atype, a) or self.division_problem(target, atype, a)

    def check_procedure_values(self, name, args, node):
        """A call of the procedure parameter `name`."""
        params = getattr(self.procs.get(name), "params", ())
        if len(args) != len(params):
            self.error(f"{name} expects {len(params)} arguments, got {len(args)}", node)
        else:
            self.check_passed([(typ, intent, f"argument {n + 1} of '{name}'", None) for n, (typ, intent) in enumerate(params)],
                              args, self.scope, node, self.procs[name])

    def changed_problem(self, who, a, ptype, atype):
        """Why the variable `a` cannot be passed to an `out` or `inout` parameter of type `ptype`, or None: it must have exactly
        that type (a struct's variable may also go where an interface it fits is declared). An optional one that was tested is
        no exception: the procedure works on the variable itself."""
        if not isinstance(a, (Var, Apply, FieldAccess)) or not (ptype.known and atype.known) or min(ptype.rank, atype.rank) < 0 \
                or not ({ptype.kind, atype.kind} <= {*T.SCALAR_KINDS, "struct", "interface"}) or ptype.optional:
            return None
        from .printer import expr as text
        if ptype.kind == "interface" and atype.kind == "struct" and ptype.rank == atype.rank == 0 and not atype.optional:
            rdef, idef = self.struct_def(atype.name), self.scope.interfaces.get(ptype.name)
            if rdef is None or idef is None:
                return None
            from .values import conformance
            problems = conformance(rdef, idef)
            return f"'{text(a)}' is a {atype.name}, which cannot be used as {idef.name}: {problems[0]}" if problems else None
        if (ptype.kind, ptype.name, ptype.rank, atype.optional) != (atype.kind, atype.name, atype.rank, False):
            return f"{who} is {ptype} but '{text(a)}' is {atype}"
        return None

    def check_passed(self, params, args, scope, node, f):
        """Whether each of `args` can be stored in its `in` parameter (type, intent, how a message names it, its name when the
        procedure `f` is known by its own). An array given to a single value is a mistake for a subroutine; only a function
        runs once per element."""
        problem = self.each_problem(f.name if params and params[0][3] else getattr(node, "name", "this function"), f, [p[0] for p in params],
                                    [self.type_of_node(a) for a in args])
        if problem:
            self.error(problem, node)
            return
        for (typ, intent, who, pname), a in zip(params, args):
            if isinstance(a, NamedArg):
                continue
            ptype = parse(typ, scope)
            if intent != "in":
                problem = self.changed_problem(who, a, ptype, self.type_of_node(a))
                if problem:
                    self.error(problem, node)
                continue
            if isinstance(typ, str):
                self.settle_empty(a, ptype)
            atype = self.type_of_node(a)
            problem = self.array_problem(typ, atype)
            if problem:
                self.error(f"{who}{f' of {f.name}' if pname else ''} must be {problem.replace(', not ', ', not a ', 1) if atype.rank == 0 else problem}", node)
                continue
            problem = self.single_problem(typ, atype, f, pname)
            if problem:
                self.error(problem if problem.startswith("'") else f"{who} {problem}", node)
                continue
            if isinstance(typ, (MapType, SetType)):
                problem = self.collection_problem(ptype, a, atype)     # (a literal has no type of its own)
            elif not (ptype.known and atype.known):
                continue
            elif ptype.rank == 0 and atype.rank != 0:
                problem = self.element_problem(ptype, atype, a)
            else:
                problem = self.assign_problem(ptype, atype, a) or self.conform_problem(ptype, atype)
            if problem:
                self.error(f"{who}: {problem}", node)

    def check_call(self, f, args, node):
        """A call of the user procedure `f`: how many arguments, and whether each one can be passed."""
        if any(isinstance(a, NamedArg) for a in args):
            return
        most = len(f.params)
        least = most
        while least and is_optional(f.params[least - 1][0]):
            least -= 1
        if not least <= len(args) <= most:
            count = str(most) if least == most else f"{least} to {most}"
            self.error(f"{f.name} expects {count} arguments, got {len(args)}", node)
            return
        scope = self.linked.scopes.get(id(f), self.scope)
        for (typ, _, intent), a in zip(f.params, args):
            if intent == "in" and isinstance(typ, str):
                self.settle_empty(a, parse(typ, scope))
        types = [self.type_of_node(a) for a in args]
        each = f.ret is not None and any(isinstance(typ, str) and typ in SCALAR_TYPES() and t.known and t.rank > 0
                                         for (typ, _, _), t in zip(f.params, types))
        for (typ, pname, intent), t in zip(f.params, types):     # (a function applied to each element is not bound so)
            if intent != "in":
                if not each:
                    break
                continue
            problem = self.array_problem(typ, t)
            if problem:
                problem = problem.replace(", not ", ", not a ", 1) if t.rank == 0 else problem
                self.error(f"argument '{pname}' of {f.name} must be {problem}", node)
                return
        for (typ, pname, intent), a in zip(f.params, args):
            if intent == "in" and isinstance(typ, (MapType, SetType)):
                inner = self.collection_problem(parse(typ, scope), a, self.type_of_node(a))
                if inner:
                    self.error(f"argument '{pname}': {inner}", node)
                continue
            problem = self.single_problem(typ, self.type_of_node(a), f, pname) if intent == "in" else None
            if problem:
                self.error(problem if problem.startswith("'") else f"argument '{pname}' of {f.name} {problem}", node)
                continue
            if intent == "in" and isinstance(typ, str) and typ in self.PLAIN:
                at = self.type_of_node(a)
                if self.plain(at) and at.kind in ("map", "set"):
                    self.error(f"argument '{pname}': cannot assign {at.kind} to {typ}", node)
                    continue
            if not isinstance(typ, str):
                continue
            ptype, atype = parse(typ, scope), self.type_of_node(a)
            if not (ptype.known and atype.known):
                continue
            if intent == "in":
                self.convert(a, ptype)
            if intent in ("out", "inout"):
                problem = self.changed_problem(f"argument '{pname}'", a, ptype, atype)
                if problem:
                    self.error(problem, node)
            elif ptype.rank == 0 and atype.rank > 0:
                problem = None if f.is_sub else self.element_problem(ptype, atype, a)
                if problem:
                    self.error(f"argument '{pname}': {problem}", node)
            else:
                problem = self.assign_problem(ptype, atype, a) or self.conform_problem(ptype, atype)
                if problem:
                    self.error(f"argument '{pname}': {problem}", node)


def ELEMENTAL_OR_BUILTIN():
    from .values import BUILTINS, ELEMENTAL
    return set(BUILTINS) | set(ELEMENTAL)


def SCALAR_TYPES():
    """The parameter types a `takes_scalar` built-in accepts: one number, string or logical."""
    from .values import TYPES
    return set(TYPES) - {"file"}


def typ_base(typ):
    """`acct` of `acct`, `acct?` or `acct[,]`; None for anything else."""
    m = re.fullmatch(r"(\w+)\s*(\[[,\s]*\])?\??", str(typ).strip()) if isinstance(typ, str) else None
    return m.group(1) if m else None


def infer(unit, linked):
    """The Checker for a linked program."""
    return Checker(unit, linked).run()


def type_errors(unit, linked):
    """The mistakes of type the checker is sure of, as (line, col, message, length), like `undeclared_names`."""
    return infer(unit, linked).errors


def stop_before_running(unit, linked):
    """Before a program runs or is compiled: the first mistake `boreas check` is sure of (an undeclared name, a misused call,
    a type error; by line, then column) stops it as a LangError, so nothing runs of a
    program that is certainly wrong. Returns the type checker (for the types it worked out), or None if it failed. A
    failure of either check never stops a program."""
    from .names import undeclared_names
    mistakes = []
    try:
        mistakes += undeclared_names(unit, linked)
    except Exception:
        pass
    try:
        checker = infer(unit, linked)
        mistakes += checker.errors
    except Exception:
        checker = None
    if mistakes:
        line, _, message, _ = min(mistakes, key=lambda err: (err[0] or 0, err[1] or 0))
        raise LangError(f"line {line}: {message}")
    return checker
