from dataclasses import dataclass, field, fields, is_dataclass
from .lexer import lex, LangError
from .hints import parse_hint
from .kinds import lit_int, SPELLINGS, KIND_TYPES

TYPES = {"int", "real", "logical", "string", "file", "complex", "int8", "int16", "int32", "int64", "real32", "real64"}


# --- AST ---------------------------------------------------------------
@dataclass
class Num:  value: object
@dataclass
class Str:  value: str
@dataclass
class Bool: value: bool
@dataclass
class Var:
    name: str
    line: int = field(default=0, compare=False, repr=False)   # where the name is, for `boreas check`
    col: int = field(default=0, compare=False, repr=False)
@dataclass
class Null: pass          # the absent value of an optional (`T?`) variable
@dataclass
class ArrayLit: items: list
@dataclass
class MatrixLit:
    """`[1, 2, 3; 4, 5, 6]`: rows of single values, written the way the matrix reads."""
    rows: list
    line: int = field(default=0, compare=False, repr=False)
@dataclass
class Marked:
    """An argument written `@x`. Only a call statement may have these; the parser takes the mark off."""
    expr: object; line: int = 0; col: int = 0
@dataclass
class CollLit:
    """A map or set literal: `{"a": 1}`, `{"a", "b"}` or `{}`. `kind` is "map", "set" or "empty"; `values`
    runs alongside `keys` for a map."""
    kind: str; keys: list; values: list; line: int = 0
@dataclass
class Gen:
    """A generator inside an array literal: `(value do i = lo, hi, step)`. `body` holds one or more values
    (scalars or one-dimensional arrays) that are spliced in for each i."""
    body: list; var: str; lo: object; hi: object; step: object; line: int = 0
    var_col: int = field(default=0, compare=False, repr=False)
@dataclass
class Slice: lo: object; hi: object; step: object = None   # a[lo:hi:step]
@dataclass
class Apply:   # index, slice, or call
    name: str; args: list; line: int
    col: int = field(default=0, compare=False, repr=False)
    bracket: bool = field(default=False, compare=False, repr=False)   # written name[...]: indexing, never a call
    chain: list = None         # m[key][i, j]: the second subscript, only after an entry of a map of arrays
@dataclass
class Unary: op: str; operand: object
@dataclass
class Binary: op: str; left: object; right: object
@dataclass
class Arm: values: object; value: object; line: int   # one `case ... then expr` of a select expression
@dataclass
class SelectExpr: subject: object; arms: list; line: int   # exhaustive: one arm has values None (`default`)

@dataclass
class Decl:   # dims: list of exprs or None
    type: str; name: str; dims: object; init: object; line: int; const: bool = False
    public: bool = False       # only meaningful for a module's constants
    allocatable: bool = False  # dims are then one `:` (a Slice) per dimension: the rank
    name_col: int = field(default=0, compare=False, repr=False)   # where the name is, for `boreas check`
@dataclass
class FieldAccess:    # base.field or base.field[subscripts] for an array field
    base: object; field: str; args: object; line: int
    bracket: bool = field(default=False, compare=False, repr=False)
    call: bool = field(default=False, compare=False, repr=False)      # x.area(): a struct's function, not an array field
    chain: list = None         # r.rows[key][i]: the second subscript, only after an entry of a map of arrays
@dataclass
class NamedArg: name: str; value: object     # `x = 1.0` inside a struct constructor
@dataclass
class StructDef:
    name: str
    fields: list          # [Decl], no initializers
    public: bool
    line: int
    functions: dict = field(default_factory=dict)   # name -> Function; each takes the struct first, as `self`
    implements: list = field(default_factory=list)  # `struct circle is shape`: [(interface name, line)]
@dataclass
class InterfaceDef:
    """`interface shape`: the signatures a value must have to be used as a shape. Each is a Function with
    no body whose first parameter is `self`."""
    name: str
    functions: dict       # name -> Function
    public: bool
    line: int
@dataclass
class Assign: target: object; value: object; line: int; update: bool = False
@dataclass
class If:
    branches: list; orelse: list; line: int = 0   # branches: [(cond, body)]
    lines: list = field(default=None, compare=False, repr=False)      # the line of each branch's condition (`else if` has its own)
@dataclass
class Where: cond: object; body: list; orelse: list; line: int   # where cond then ... elsewhere ... end where
@dataclass
class Do:
    var: str; lo: object; hi: object; step: object; body: list; line: int
    label: str = None          # `outer: do ...` / `end do outer`
    var_col: int = field(default=0, compare=False, repr=False)
@dataclass
class DoEach:
    """`do key, value in m` over a map, or `do x in s` over a set."""
    vars: list; source: object; body: list; line: int
    label: str = None
    cols: list = field(default_factory=list, compare=False, repr=False)
@dataclass
class DoWhile: cond: object; body: list; label: str = None; line: int = 0
@dataclass
class Case:
    values: object      # a list of constants and Slice ranges, or None for `case default`
    body: list
    line: int
    col: int = field(default=0, compare=False, repr=False)   # a select type: where the struct's name starts
@dataclass
class Select:
    subject: object
    cases: list
    line: int
    flow: bool = False  # `select case fallthrough`: a finished body continues into the next case
@dataclass
class SelectType(Select):
    """`select type x as p`: each case names a struct type (its `values` is that name, None for `case default`),
    and inside it `p` is a copy of the value, as that struct."""
    var: str = None
@dataclass
class IsType:
    """`x is circle as c` as the condition of an `if` / `else if`: true when `x` holds that struct (or a struct
    that fits that interface); `c`, if given, is a copy of the value as that type inside the branch."""
    subject: object
    type: str
    var: str | None
    line: int
    col: int = field(default=0, compare=False, repr=False)       # where the type's name starts
@dataclass
class Break: pass       # leaves the nearest enclosing select statement
@dataclass
class Print:   # print/println go to the screen, write/writeln to the file `to`; the `ln` forms end the line
    args: list; newline: bool = True; to: object = None; line: int = 0
@dataclass
class Close: file: object; line: int
@dataclass
class Stop: code: object; line: int
@dataclass
class Return: value: object
@dataclass
class ReturnMany:
    """`return a, b`: the values of a function declared `-> (type, type)`."""
    values: list
    line: int = 0
@dataclass
class MultiAssign:
    """`(q, @r, _) = f(x)`: the results of a call, each into its own target. A target is (expression, update)
    or (None, False) for `_`, which throws that result away."""
    targets: list
    value: object
    line: int
@dataclass
class Exit: label: str = None; line: int = 0      # label names an enclosing loop
@dataclass
class Cycle: label: str = None; line: int = 0
@dataclass
class ExprStmt: expr: object
@dataclass
class Call:
    name: str; args: list; line: int
    col: int = field(default=0, compare=False, repr=False)
    receiver: object = None    # `call x.grow(2.0)`: the struct `x`, which is passed first, as `self`
    marks: object = None       # which arguments carry `@` (parallel to args); None: none do
    receiver_mark: bool = False  # `call @x.grow(2.0)`: the receiver is changed
@dataclass
class Allocate:
    name: str; dims: list; line: int; update: bool = False   # allocate a[n, m]: one extent per dimension
    place: object = None       # `allocate s.p[n]`: the field `s.p` (`name` is then the variable, `s`)
@dataclass
class Deallocate:
    name: str; line: int; update: bool = False
    place: object = None       # `deallocate s.p`: the field
@dataclass
class Comment: text: str          # only produced by `boreas convert`; everything else skips it

@dataclass(frozen=True)
class MapType:
    """The type of a map: `map[string, int]`. Not a string, so nothing that reads type names by their
    shape (a trailing `]` means an array) can mistake it for one."""
    key: str
    value: object        # a type name, a SetType, or an ArrayOf

    def __str__(self):
        return f"map[{self.key}, {self.value}]"


@dataclass(frozen=True)
class ArrayOf:
    """An array type used as a map's value: `integer[]` (rank 1) or `real[,]` (rank 2). Any length."""
    elem: str
    rank: int = 1

    def __str__(self):
        return f"{self.elem}[{',' * (self.rank - 1)}]"


@dataclass(frozen=True)
class SetType:
    """The type of a set: `set[string]`."""
    elem: str

    def __str__(self):
        return f"set[{self.elem}]"


@dataclass(frozen=True)
class ResultList:
    """The results of a function that gives back several values: `-> (int :: q, int :: r)`.
    Only the types take part in comparing (a struct fits an interface when they match in order); the names
    are documentation."""
    types: tuple
    names: tuple = field(default=(), compare=False)

    def __str__(self):
        names = self.names or (None,) * len(self.types)
        return "(" + ", ".join(t + (f" :: {n}" if n else "") for t, n in zip(self.types, names)) + ")"


@dataclass(frozen=True)
class ProcType:
    """The type of a procedure parameter: `function(real :: x) -> real` or `subroutine(inout integer)`.
    Passing a procedure needs an exact match on kind, parameter types and intents, and return type;
    the names are documentation only, so they do not take part in comparing."""
    is_sub: bool
    params: tuple                                   # ((type, intent), ...)
    ret: str | None
    names: tuple = field(default=(), compare=False)    # one name or None per parameter

    def __str__(self):
        names = self.names or (None,) * len(self.params)
        parts = [("" if intent == "in" else intent + " ") + str(typ) + (f" :: {n}" if n else "")
                 for (typ, intent), n in zip(self.params, names)]
        head = ("subroutine" if self.is_sub else "function") + "(" + ", ".join(parts) + ")"
        return head + (f" -> {self.ret}" if self.ret else "")


def signature_of(f):
    """The ProcType a procedure `f` has, for matching it against a procedure parameter."""
    return ProcType(f.is_sub, tuple((t, i) for t, _, i in f.params), f.ret, tuple(n for _, n, _ in f.params))


def header_types(f):
    """The types written in the header of `f` in source order, those in the signature of a callback too (`self` counts as one)."""
    def parts(t):
        if isinstance(t, ProcType):
            for p, _ in t.params:
                yield from parts(p)
            yield from parts(t.ret)
        elif isinstance(t, ResultList):
            for p in t.types:
                yield from parts(p)
        elif t is not None:
            yield t
    return [x for t in [*(t for t, _, _ in f.params), f.ret] for x in parts(t)]


def is_optional(typ):
    return isinstance(typ, str) and typ.endswith("?")


@dataclass
class Function:
    """A function or, when is_sub is set, a subroutine."""
    name: str
    params: list          # [(type, name, intent)], intent in {"in", "out", "inout"}; type is a ProcType for a callback
    ret: object           # a type name, a ResultList for several results, or None
    body: list
    is_sub: bool = False
    comments: list = field(default_factory=list)   # printed above the header by `convert`
    uses: list = field(default_factory=list)
    public: bool = False       # only meaningful inside a module
    end_line: int = field(default=0, compare=False, repr=False)   # the line of `end function`, for `boreas check`
    type_spots: list = field(default_factory=list, compare=False, repr=False)   # (line, col) of each type in the header, as `header_types` lists them
@dataclass
class Program:
    name: str
    body: list
    comments: list = field(default_factory=list)
    uses: list = field(default_factory=list)
@dataclass
class Use: module: str; names: list; line: int
@dataclass
class Module:
    name: str
    uses: list
    decls: list           # [Decl]: the module's constants and variables, in order
    functions: dict       # name -> Function
    line: int
    comments: list = field(default_factory=list)   # printed above the header by `convert`
    structs: dict = field(default_factory=dict)    # name -> StructDef
    interfaces: dict = field(default_factory=dict) # name -> InterfaceDef
@dataclass
class Unit:
    functions: dict       # top-level procedures (outside any module)
    program: Program      # None for a library-only file
    modules: dict = field(default_factory=dict)
    structs: dict = field(default_factory=dict)    # top-level struct types
    ieee: bool = False    # `use ieee`: real arithmetic follows IEEE (NaN, Infinity) instead of stopping
    interfaces: dict = field(default_factory=dict) # top-level interfaces
    files: list = field(default_factory=list)      # the names of the other files it comes from (files.py)
    missing: dict = field(default_factory=dict)    # module name -> why its file was not found


def root_name(target):
    """The variable an assignment target writes into: `p` for `p`, `p(2)`, `p.x` and `p.v(2).y`."""
    while isinstance(target, FieldAccess):
        target = target.base
    return target.name


KEYWORDS = {"if", "then", "else", "do", "while", "end", "program", "function", "subroutine", "module",
            "struct", "interface", "const", "public", "private", "use", "call", "return", "exit", "cycle", "print", "println", "write", "writeln", "close", "stop",
            "select", "case", "default", "fallthrough", "break", "allocate", "deallocate",
            "allocatable", "in", "out", "inout", "true", "false", "null", "and", "or", "not"}


def check_constant(e, what, line):
    """A field default is built from literals, `const` names, arithmetic, array literals,
    struct constructors and built-in functions (which names are allowed is checked at link time)."""
    if isinstance(e, (Num, Str, Bool, Var, Null)):
        return
    if isinstance(e, Unary):
        check_constant(e.operand, what, line)
    elif isinstance(e, Binary):
        check_constant(e.left, what, line)
        check_constant(e.right, what, line)
    elif isinstance(e, ArrayLit):
        for x in e.items:
            check_constant(x, what, line)
    elif isinstance(e, MatrixLit):
        for row in e.rows:
            for x in row:
                check_constant(x, what, line)
    elif isinstance(e, Apply):
        for a in e.args:
            check_constant(a.value if isinstance(a, NamedArg) else a, what, line)
    else:
        raise LangError(f"line {line}: {what} must be a constant expression (literals, const names, "
                        f"arithmetic, array literals, struct constructors and built-in functions)")


def target_text(t):
    """How an assignment target reads in a message: `p.x`, `a`, `a`."""
    if isinstance(t, FieldAccess):
        return f"{target_text(t.base)}.{t.field}" + ("(...)" if t.args is not None else "")
    return t.name


def check_writes(body, params, shared=None, is_sub=True):
    shared = shared or {}
    """`@` marks exactly the writes that reach beyond the procedure: assignments to out/inout
    parameters and to module variables (`shared`, the ones declared in or imported into this
    procedure's module). `params` maps parameter name -> intent. A function stays free of side
    effects, so only a subroutine may change a module variable."""
    def reaches(name, update):
        if params.get(name) in ("out", "inout"):
            return params[name] + " parameter"
        if name in shared and name not in params:
            return "module variable" if shared[name] or update else None     # an import may be a constant
        return None

    def write(s, update, name, shown, what, imported=False, how="{} = ..."):
        if what == "module variable" and not is_sub:
            raise LangError(f"line {s.line}: a function cannot change the module variable '{name}'; "
                            f"make it a subroutine")
        if what and not update:
            raise LangError(f"line {s.line}: '{name}' is {article(what)}, so other code sees this write; "
                            f"write '{how.format('@' + shown)}'")
        if update and not what and not imported:
            kind = "an 'in' parameter" if params.get(name) == "in" else "a local variable"
            raise LangError(f"line {s.line}: '@' is for out and inout parameters and module variables, "
                            f"but '{name}' is {kind}")

    for s in body:
        if isinstance(s, list):
            check_writes(s, params, shared, is_sub)
        elif isinstance(s, Assign):
            name = root_name(s.target)
            write(s, s.update, name, target_text(s.target) if isinstance(s.target, FieldAccess) else name,
                  reaches(name, s.update), name in shared and not shared[name] and name not in params)
        elif isinstance(s, MultiAssign):
            for target, update in s.targets:
                if target is not None:
                    name = root_name(target)
                    write(s, update, name, target_text(target) if isinstance(target, FieldAccess) else name,
                          reaches(name, update), name in shared and not shared[name] and name not in params)
        elif isinstance(s, (Allocate, Deallocate)) and s.place is not None:
            write(s, s.update, s.name, target_text(s.place), reaches(s.name, s.update),
                  s.name in shared and not shared[s.name] and s.name not in params,
                  "allocate {}[...]" if isinstance(s, Allocate) else "deallocate {}")
        elif isinstance(s, Call) and s.name in ("add", "remove") and s.receiver is None and s.args \
                and isinstance(s.args[0], (Var, FieldAccess, Apply)):
            name = root_name(s.args[0])           # `call add(seen, x)` changes `seen` like an assignment would
            if name in shared and name not in params and not is_sub:
                raise LangError(f"line {s.line}: a function cannot change the module variable '{name}'; "
                                f"make it a subroutine")
        else:
            if isinstance(s, Do) and s.var in params:
                raise LangError(f"line {s.line}: loop variable '{s.var}' cannot be a parameter")
            if isinstance(s, DoEach):
                for v in s.vars:
                    if v in params:
                        raise LangError(f"line {s.line}: loop variable '{v}' cannot be a parameter")
            for b in sub_bodies(s):                 # an if, loop, where or select: look inside
                check_writes(b, params, shared, is_sub)


def article(what):
    return ("an " if what[0] in "aeiou" else "a ") + what


def sub_bodies(s):
    """The statement lists nested directly inside `s` (see tree.bodies)."""
    from .tree import bodies
    return bodies(s)


def check_no_return(body):
    """`return` leaves a function or subroutine; a program ends with `stop` (or at its last line)."""
    for s in body:
        if isinstance(s, list):
            check_no_return(s)
        elif isinstance(s, (Return, ReturnMany)):
            raise LangError(f"line {s.line}: 'return' leaves a function or subroutine; "
                            f"to end the program early, write 'stop'")
        else:
            for b in sub_bodies(s):
                check_no_return(b)


def check_loops(body, enclosing=(), looped=False):
    """`exit` / `cycle` must be inside a loop of the same procedure (or program), `exit L` / `cycle L` must name an
    enclosing loop, and a label cannot be reused by a loop inside the loop that already carries it."""
    for s in body:
        if isinstance(s, list):
            check_loops(s, enclosing, looped)
        elif isinstance(s, (Exit, Cycle)) and s.label is None and not looped:
            word = "exit" if isinstance(s, Exit) else "cycle"
            raise LangError(f"line {s.line}: '{word}' is not inside a loop; 'exit' and 'cycle' work on a do loop of the "
                            f"same procedure" + (" (to leave a select, write 'break')" if word == "exit" else ""))
        elif isinstance(s, (Exit, Cycle)) and s.label is not None and s.label not in enclosing:
            word = "exit" if isinstance(s, Exit) else "cycle"
            if enclosing:
                known = "enclosing loops are " + ", ".join(f"'{l}'" for l in enclosing)
            else:
                known = "this is not inside a labeled loop"
            raise LangError(f"line {s.line}: '{word} {s.label}' does not name an enclosing loop ({known})")
        else:
            inner = enclosing
            if isinstance(s, (Do, DoEach, DoWhile)) and s.label is not None:
                if s.label in enclosing:
                    raise LangError(f"line {s.line}: loop label '{s.label}' is already "
                                    f"used by an enclosing loop")
                inner = enclosing + (s.label,)
            loop = isinstance(s, (Do, DoEach, DoWhile))
            for b in sub_bodies(s):
                check_loops(b, inner, looped or loop)


# --- select case: checks shared by the parser, the checker and the compiler ---------
NOT_LITERAL = object()


def literal_value(e):
    """The value of a literal case value (a number, string, logical or signed number), else NOT_LITERAL."""
    if isinstance(e, (Num, Str, Bool)):
        return e.value
    if isinstance(e, Unary) and e.op in "+-" and isinstance(e.operand, Num):
        return -e.operand.value if e.op == "-" else e.operand.value
    return NOT_LITERAL


def literal_type(v):
    return "logical" if isinstance(v, bool) else "int" if isinstance(v, int) else \
           "real" if isinstance(v, float) else "string"


def show_value(v):
    return ("true" if v else "false") if isinstance(v, bool) else f'"{v}"' if isinstance(v, str) else str(v)


def show_range(lo, hi, point):
    if point:
        return show_value(lo)
    return (show_value(lo) if lo is not None else "") + ":" + (show_value(hi) if hi is not None else "")


def check_overlap(entries, line):
    """`entries` are (lo, hi, is_point) with lo/hi None for an open end; none may share a value."""
    for n, (lo1, hi1, p1) in enumerate(entries):
        for lo2, hi2, p2 in entries[n + 1:]:
            if (lo1 is None or hi2 is None or lo1 <= hi2) and (lo2 is None or hi1 is None or lo2 <= hi1):
                raise LangError(f"line {line}: case values {show_range(lo1, hi1, p1)} and "
                                f"{show_range(lo2, hi2, p2)} overlap")


def check_cases(groups):
    """Parse-time checks on the case values of one select. `groups` is [(values, line)], values
    None for `default`. Only literals can be judged here; the checker repeats the overlap
    check once `const` names have values."""
    kinds, entries = set(), []
    if sum(v is None for v, _ in groups) > 1:
        raise LangError(f"line {[l for v, l in groups if v is None][1]}: 'case default' appears more than once")
    for values, line in groups:
        for item in values or []:
            ends = [item.lo, item.hi] if isinstance(item, Slice) else [item]
            lits = [literal_value(x) for x in ends if x is not None]
            for v in lits:
                if v is not NOT_LITERAL:
                    kinds.add(literal_type(v))
            if "real" in kinds:
                raise LangError(f"line {line}: case values cannot be real")
            if len(kinds) > 1:
                raise LangError(f"line {line}: case values mix {' and '.join(sorted(kinds))}")
            if isinstance(item, Slice) and "logical" in kinds:
                raise LangError(f"line {line}: a logical case value cannot be a range")
            if NOT_LITERAL in lits:
                continue
            lo = literal_value(item.lo) if isinstance(item, Slice) and item.lo is not None else None
            hi = literal_value(item.hi) if isinstance(item, Slice) and item.hi is not None else None
            if not isinstance(item, Slice):
                lo = hi = lits[0]
            if lo is not None and hi is not None and lo > hi:
                raise LangError(f"line {line}: the range {show_range(lo, hi, False)} is empty")
            entries.append((lo, hi, not isinstance(item, Slice), line))
    for n in range(len(entries)):                          # report at the later of the two lines
        for m in range(n + 1, len(entries)):
            check_overlap([entries[n][:3], entries[m][:3]], entries[m][3])


def arm_types(arms):
    """The types of the arms that are plain literals (None for the others)."""
    out = set()
    for a in arms:
        v = literal_value(a.value)
        if v is not NOT_LITERAL:
            out.add(literal_type(v))
    return out


def _nodes(obj):
    """Every node inside `obj` (statements, expressions, lists, tuples), in source order."""
    from .tree import walk
    return walk(obj)


def check_allocs(body, params, shared=None, is_sub=True):
    """`allocate` and `deallocate` need an allocatable array of matching rank: a local one, or a module
    variable (`shared`: name -> its Decl, None for an import), which other code sees and so needs
    `update allocate`, in a subroutine. `params` is the set of parameter names (never allocated)."""
    shared = shared or {}
    decls = {d.name: d for d in _nodes(body) if isinstance(d, Decl)}
    for s in _nodes(body):
        if not isinstance(s, (Allocate, Deallocate)) or s.place is not None:      # (a field: the checker knows its type)
            continue
        word = "allocate" if isinstance(s, Allocate) else "deallocate"
        d = decls.get(s.name)
        if s.name in params:
            why = "a parameter; only a local allocatable array can be allocated or deallocated"
        elif d is None and s.name in shared:
            if not is_sub:
                raise LangError(f"line {s.line}: a function cannot {word} the module variable '{s.name}'; "
                                f"make it a subroutine")
            if not s.update:
                raise LangError(f"line {s.line}: '{s.name}' is a module variable, so other code sees this; "
                                f"write '{word} @{s.name}{'[...]' if word == 'allocate' else ''}'")
            m = shared[s.name]
            if m is not None and not m.allocatable:
                why = "not allocatable (declare it with 'allocatable')"
            elif m is not None and isinstance(s, Allocate) and len(s.dims) != len(m.dims):
                raise LangError(f"line {s.line}: '{s.name}' has {len(m.dims)} dimension(s) but "
                                f"{len(s.dims)} extent(s) were given to allocate")
            else:
                continue
        elif d is None:
            why = "not declared as a local allocatable array"
        elif not d.allocatable:
            why = ("a constant" if d.const else "not allocatable (declare it with 'allocatable')")
        elif isinstance(s, Allocate) and len(s.dims) != len(d.dims):
            raise LangError(f"line {s.line}: '{s.name}' has {len(d.dims)} dimension(s) but "
                            f"{len(s.dims)} extent(s) were given to allocate")
        else:
            if s.update:
                raise LangError(f"line {s.line}: '@' is for module variables, but '{s.name}' is a local array")
            continue
        raise LangError(f"line {s.line}: cannot {word} '{s.name}': it is {why}")


# --- Parser ------------------------------------------------------------
class Parser:
    def __init__(self, src, before=0):
        self.module_checks = []                     # one list per module being parsed: its procedures, checked at its end
        self.toks, self.i = lex(src, before), 0
        self.src_lines = src.split("\n")
        self.inside = []                  # enclosing "select" / "loop" constructs, innermost last
        self.procs = []                   # (name, result) of the functions being parsed, innermost last
        self.type_spots = []              # (line, col) of each type read since the header began

    @property
    def tok(self):
        return self.toks[self.i]

    def error(self, msg):
        better = parse_hint(self.toks, self.i, msg, self.src_lines)
        if better is not None:
            line, col, text, *length = better
            err = LangError(f"line {line}: {text}")
            err.col = col or None
            err.length = length[0] if length else None
            raise err
        err = LangError(f"line {self.tok.line}: {msg} (at {self.tok.text!r})")
        err.col = self.tok.col or None
        if self.tok.kind not in ("nl", "eof"):
            err.length = len(self.tok.text)
        raise err

    def next(self):
        t = self.tok
        self.i += 1
        return t

    def at(self, *texts):
        return self.tok.kind in ("ident", "op") and self.tok.text in texts

    def accept(self, text):
        if self.at(text):
            return self.next()

    def expect(self, text):
        if not self.at(text):
            self.error(f"expected {text!r}")
        return self.next()

    def close(self, text, listed=True):
        """The `text` that closes a parenthesis or bracket after an expression (one of a list of them, when `listed`)."""
        if self.tok.kind in ("ident", "int", "real", "str") and not self.at("then", "do"):
            self.error(f"expected an operator, ',' or {text!r}" if listed else f"expected an operator or {text!r}")
        return self.expect(text)

    def ident(self):
        if self.tok.kind != "ident":
            self.error("expected a name")
        return self.next().text

    def newline(self):
        if self.tok.kind not in ("nl", "eof"):
            self.error("expected end of line")
        while self.tok.kind == "nl":
            self.next()

    def skip_newlines(self):
        while self.tok.kind == "nl":
            self.next()

    # -- top level
    def parse(self, need_program=True):
        funcs, mods, prog, recs, ieee, ifaces = {}, {}, None, {}, False, {}
        self.skip_newlines()
        while self.tok.kind != "eof":
            if self.at("public", "private"):
                self.error("'public' is only for the contents of a module")
            if self.at("function", "subroutine"):
                f = self.procedure()
                if f.name in funcs:
                    raise LangError(f"'{f.name}' is defined more than once")
                funcs[f.name] = f
            elif self.at("struct"):
                r = self.struct_def(False)
                if r.name in recs:
                    raise LangError(f"line {r.line}: struct '{r.name}' is defined more than once")
                recs[r.name] = r
            elif self.at("interface"):
                d = self.interface_def(False)
                if d.name in ifaces:
                    raise LangError(f"line {d.line}: interface '{d.name}' is defined more than once")
                ifaces[d.name] = d
            elif self.at("module"):
                m = self.module()
                if m.name in mods:
                    raise LangError(f"line {m.line}: module '{m.name}' is defined more than once")
                mods[m.name] = m
            elif self.at("program"):
                if prog:
                    self.error("only one program allowed")
                prog = self.program()
            elif self.at("use") and self.toks[self.i + 1].text == "ieee" and self.toks[self.i + 2].kind in ("nl", "eof"):
                self.next(); self.next()
                ieee = True                                  # `use ieee`: real arithmetic gives NaN and Infinity
            else:
                self.old_record()
                self.error("expected 'use ieee', 'module', 'struct', 'interface', 'function', 'subroutine' or 'program'")
            self.skip_newlines()
        if not prog and need_program:
            raise LangError("no program found")
        return Unit(funcs, prog, mods, recs, ieee, ifaces)

    def old_record(self):
        """A struct was called a record before: `record point` and `end record` get an error that names the new word."""
        end = self.at("end")
        t, after = self.toks[self.i + end], self.toks[self.i + end + 1:][:1]
        if t.kind == "ident" and t.text == "record" and (end or after and after[0].kind == "ident"):
            self.error(f"'record' is now called 'struct': write '{'end struct' if end else 'struct ' + after[0].text}'")

    def struct_def(self, public):
        """`struct point` / one `type :: name` line per field / `end struct`."""
        line = self.expect("struct").line
        name = self.ident()
        if name in KEYWORDS or name in TYPES:
            self.error(f"'{name}' cannot be the name of a struct")
        implements = []
        if self.tok.kind == "ident" and self.tok.text == "is":           # struct circle is shape, drawable
            self.next()
            while True:
                at = self.tok.line
                implements.append((self.ident(), at))
                if not self.accept(","):
                    break
        self.newline()
        fields, functions = [], {}
        while not (self.at("end") and self.toks[self.i + 1].text == "struct"):
            if self.tok.kind == "eof":
                self.error("unexpected end of file, missing 'end struct'")
            if self.at("function", "subroutine"):
                fn_line = self.tok.line
                fn = self.procedure(owner=name)
                if fn.name in functions:
                    raise LangError(f"line {fn_line}: struct '{name}' has two functions called '{fn.name}'")
                if any(d.name == fn.name for d in fields):
                    raise LangError(f"line {fn_line}: struct '{name}' has a field and a function called '{fn.name}'")
                functions[fn.name] = fn
                self.skip_newlines()
                continue
            if self.at("const", "public", "private"):
                self.error("struct fields are plain declarations: 'type :: name'")
            self.old_record()
            f = self.decl(allocatable=bool(self.accept("allocatable")), field=True)
            if f.name in functions:
                raise LangError(f"line {f.line}: struct '{name}' has a field and a function called '{f.name}'")
            if f.init is not None:
                check_constant(f.init, f"the default of field '{f.name}'", f.line)
            fields.append(f)
            self.skip_newlines()
        self.expect("end")
        self.expect("struct")
        if self.tok.kind == "ident":
            self.next()
        self.newline()
        return StructDef(name, fields, public, line, functions, implements)

    def interface_def(self, public):
        """`interface shape` / one function or subroutine signature per line / `end interface`."""
        line = self.expect("interface").line
        name = self.ident()
        if name in KEYWORDS or name in TYPES:
            self.error(f"'{name}' cannot be the name of an interface")
        self.newline()
        functions = {}
        self.skip_newlines()
        while not (self.at("end") and self.toks[self.i + 1].text == "interface"):
            if self.tok.kind == "eof":
                self.error("unexpected end of file, missing 'end interface'")
            if not self.at("function", "subroutine"):
                self.error("an interface lists signatures: 'function name(self, ...) -> type' or 'subroutine name(self, ...)'")
            at = self.tok.line
            is_sub = self.next().text == "subroutine"
            fname = self.ident()
            self.type_spots = []
            params = self.params(is_sub, name)
            ret = None
            if not is_sub:
                if not self.accept("->"):
                    self.error("a function signature needs its result type: function area(self) -> real")
                ret = self.result_type()
            if fname in functions:
                raise LangError(f"line {at}: interface '{name}' lists '{fname}' twice")
            functions[fname] = Function(fname, params, ret, [], is_sub, type_spots=self.type_spots)
            self.newline()
            self.skip_newlines()
        self.expect("end")
        self.expect("interface")
        if self.tok.kind == "ident":
            self.next()
        self.newline()
        return InterfaceDef(name, functions, public, line)

    def program(self):
        self.expect("program")
        name = self.ident()
        self.newline()
        uses = self.uses()
        body = self.block("program")
        self.expect("program")
        if self.tok.kind == "ident":
            self.next()
        check_writes(body, {}, {n: False for n in (n for u in uses for n in u.names)})
        check_loops(body)
        check_no_return(body)
        check_allocs(body, set(), {n: None for u in uses for n in u.names})
        return Program(name, body, uses=uses)

    def uses(self):
        """`use geometry: area, pi` lines at the top of a module, procedure or program."""
        uses = []
        self.skip_newlines()
        while self.at("use"):
            line = self.next().line
            module = self.ident()
            self.expect(":")
            names = [self.ident()]
            while self.accept(","):
                names.append(self.ident())
            self.newline()
            uses.append(Use(module, names, line))
        return uses

    def module(self):
        line = self.expect("module").line
        name = self.ident()
        self.newline()
        uses = self.uses()
        decls, funcs, recs, ifaces = [], {}, {}, {}
        taken = {}                                     # name -> line, across constants, variables and procedures
        checks = []                                    # (procedure, its parameter modes): checked once every variable is known
        shared = {n: False for u in uses for n in u.names}   # names other procedures can see: imported (False) or declared here (True)
        self.module_checks.append(checks)

        def claim(n, at):
            if n in taken:
                raise LangError(f"line {at}: '{n}' is defined more than once in module '{name}'")
            taken[n] = at

        while not (self.at("end") and self.toks[self.i + 1].text == "module"):
            if self.tok.kind == "eof":
                self.error("unexpected end of file, missing 'end module'")
            if self.at("private"):
                self.error("names in a module are private unless marked 'public'")
            public = bool(self.accept("public"))
            if self.at("const"):
                self.next()
                d = self.decl(const=True)
                for x in (d if isinstance(d, list) else [d]):
                    x.public = public
                    claim(x.name, x.line)
                    decls.append(x)
            elif self.at("struct"):
                r = self.struct_def(public)
                claim(r.name, r.line)
                recs[r.name] = r
            elif self.at("interface"):
                d = self.interface_def(public)
                claim(d.name, d.line)
                ifaces[d.name] = d
            elif self.at("function", "subroutine"):
                at = self.tok.line
                f = self.procedure()
                f.public = public
                claim(f.name, at)
                funcs[f.name] = f
            elif self.at("allocatable"):
                self.next()
                x = self.decl(allocatable=True)        # a shared array: allocated only with `allocate @a[n]`
                x.public = public
                claim(x.name, x.line)
                decls.append(x)
                shared[x.name] = True
            elif self.tok.kind == "ident" and (self.tok.text in TYPES or self.typed_ahead()):
                x = self.decl()                        # a module variable: shared, changed only with `@`
                x.public = public
                claim(x.name, x.line)
                decls.append(x)
                if not x.const:
                    shared[x.name] = True
            else:
                self.old_record()
                self.error("expected a declaration, 'struct', 'interface', 'function', 'subroutine' or 'end module'")
            self.skip_newlines()
        self.expect("end")
        self.expect("module")
        self.module_checks.pop()
        if self.tok.kind == "ident":
            self.next()
        variables = {d.name: d for d in decls if not d.const}
        for f, params in checks:
            check_writes(f.body, params, {**{n: False for u in f.uses for n in u.names}, **shared}, f.is_sub)
            check_allocs(f.body, set(params), {**{n: None for u in f.uses for n in u.names},
                                               **{n: None for u in uses for n in u.names}, **variables}, f.is_sub)
        return Module(name, uses, decls, funcs, line, structs=recs, interfaces=ifaces)

    def procedure(self, owner=None):
        """A function or subroutine. Inside a struct (`owner` is the struct's name) the first parameter is
        `self`, which has the struct's type."""
        kind = self.next().text           # "function" or "subroutine"
        is_sub = kind == "subroutine"
        name = self.ident()
        self.type_spots = []
        params = self.params(is_sub, owner)
        ret = None
        if not is_sub and self.accept("->"):
            ret = self.result_type()
        spots = self.type_spots
        self.newline()
        uses = self.uses()
        self.procs.append((name, ret))
        try:
            body = self.block(kind)
        finally:
            self.procs.pop()
        end_line = self.expect(kind).line
        if self.tok.kind == "ident":
            self.next()
        f = Function(name, params, ret, body, is_sub, uses=uses, end_line=end_line, type_spots=spots)
        modes = {n: intent for _, n, intent in params}
        if self.module_checks:
            self.module_checks[-1].append((f, modes))
        else:
            check_writes(body, modes, {n: False for u in uses for n in u.names}, is_sub)
        check_loops(body)
        if not self.module_checks:                  # a module's procedures are checked when the module ends
            check_allocs(body, {n for _, n, _ in params}, {n: None for u in uses for n in u.names}, is_sub)
        return f

    def params(self, is_sub, owner=None):
        """`(real :: x, inout integer :: n)`; the mode defaults to `in`. In a struct's function the list
        starts with `self` (`(self, real :: x)`, `(inout self)`), which has the struct's type."""
        self.expect("(")
        params = []
        if owner is not None:
            intent = "in"
            if self.at("in", "out", "inout") and self.toks[self.i + 1].text == "self":
                intent = self.next().text
                if intent != "in" and not is_sub:
                    self.error("only subroutines may have out or inout parameters")
                if intent == "out":
                    self.error("'self' cannot be an out parameter")
            if not (self.tok.kind == "ident" and self.tok.text == "self"):
                self.error(f"a function in struct '{owner}' takes 'self' first: (self, ...)")
            t = self.next()
            self.type_spots.append((t.line, t.col))
            params.append((owner, "self", intent))
            if not self.at(")"):
                self.expect(",")
        if not self.at(")"):
            while True:
                intent = "in"
                if self.at("in", "out", "inout"):
                    intent = self.next().text
                    if intent != "in" and not is_sub:
                        self.error("only subroutines may have out or inout parameters")
                if self.at("function", "subroutine"):
                    if intent != "in":
                        self.error("a procedure parameter cannot be out or inout")
                    t = self.proc_type()
                else:
                    t = self.param_type()
                if is_optional(t) and intent != "in":
                    self.error("an optional ('?') parameter must be an 'in' parameter")
                self.expect("::")
                params.append((t, self.ident(), intent))
                if not self.accept(","):
                    break
        self.expect(")")
        return params

    def proc_type(self):
        """`function(real, real :: y) -> logical` or `subroutine(inout integer)`: the signature of a callback."""
        is_sub = self.next().text == "subroutine"
        self.expect("(")
        params, names = [], []
        if not self.at(")"):
            while True:
                intent = "in"
                if self.at("in", "out", "inout"):
                    intent = self.next().text
                    if intent != "in" and not is_sub:
                        self.error("only a subroutine signature may have out or inout parameters")
                if self.at("function", "subroutine"):
                    self.error("a procedure signature cannot take a procedure")
                t = self.param_type(anywhere=True)
                if is_optional(t):
                    self.error("a procedure signature cannot have an optional ('?') parameter")
                params.append((t, intent))
                names.append(self.ident() if self.accept("::") else None)
                if not self.accept(","):
                    break
        self.expect(")")
        ret = None
        if not is_sub:
            if not self.accept("->"):
                self.error("a function signature needs its result type: function(real) -> real")
            ret = self.result_type()
        return ProcType(is_sub, tuple(params), ret, tuple(names))

    def param_type(self, anywhere=False):
        """A parameter's type: a type, or an array of one with its rank (`real[]`, `real[,]`)."""
        name = self.type_name(anywhere=anywhere)
        if not self.at("["):
            return name
        if is_optional(name):
            self.error("an array parameter cannot be optional ('?')")
        return name + self.rank_suffix()

    def rank_suffix(self):
        """`[]`, `[,]`, ...: the brackets after a type, a comma for each dimension beyond the first."""
        self.expect("[")
        rank = 1
        while self.accept(","):
            rank += 1
        self.expect("]")
        return "[" + "," * (rank - 1) + "]"

    def result_type(self):
        """A function's result: a type, an array of one (`integer[]`, `real[,]`: a comma for each extra
        dimension), or a list of two or more of those, `(int :: q, int :: r)`. An array result's length
        is only known after the call."""
        if not self.at("("):
            return self.one_result()
        self.next()
        types, names = [], []
        while True:
            types.append(self.one_result())
            name = self.ident() if self.accept("::") else None
            if name is not None and name in names:
                self.error(f"the result name '{name}' is used twice")
            names.append(name)
            if not self.accept(","):
                break
        self.expect(")")
        if len(types) < 2:
            self.error("a result list needs two or more results; for one, write '-> type'")
        return ResultList(tuple(types), tuple(names) if any(names) else ())

    def one_result(self):
        name = self.type_name(anywhere=True)
        if not self.at("["):
            return name
        if is_optional(name):
            self.error("an array result cannot be optional ('?')")
        return name + self.rank_suffix()

    def typed_ahead(self, j=None):
        """Does a `::` follow the type name at token j (the current token if j is None), after an optional `?`
        and an optional `[...]`?"""
        j = self.i + 1 if j is None else j + 1
        if self.toks[j].text == "?":
            j += 1
        if self.toks[j].text == "[":
            depth = 0
            while self.toks[j].kind not in ("nl", "eof"):
                depth += (self.toks[j].text == "[") - (self.toks[j].text == "]")
                j += 1
                if depth == 0:
                    break
        return self.toks[j].text == "::"

    def collection_ahead(self):
        """`map[` or `set[` followed by a type name: a collection type. (Contextual: `map[3] :: x` is still an
        array of a struct called map, and a variable called `map` or `set` is untouched.)"""
        t = self.tok
        if not (t.kind == "ident" and t.text in ("map", "set") and self.toks[self.i + 1].text == "["
                and self.toks[self.i + 2].kind == "ident"):
            return False
        inner = self.toks[self.i + 2].text
        return inner in TYPES or (inner in ("map", "set") and self.toks[self.i + 3].text == "["
                                  and self.toks[self.i + 4].kind == "ident" and self.toks[self.i + 4].text in TYPES)

    def collection_type(self):
        """`map[string, int]` or `set[string]`. Keys are integers or strings. A map's value is a single
        value, a set (`map[string, set[string]]`) or an array (`map[string, int[]]`); not an optional or a
        map."""
        word = self.next().text
        self.expect("[")
        first = self.simple_type(f"a {word}'s " + ("key" if word == "map" else "member"), keys=True)
        if word == "set":
            self.expect("]")
            return SetType(first)
        self.expect(",")
        if self.tok.text == "set" and self.collection_ahead():
            value = self.collection_type()
        else:
            value = self.simple_type("a map's value", keys=False)
            if self.at("["):                                   # int[] or real[,]
                self.next()
                rank = 1
                while self.accept(","):
                    rank += 1
                if not self.at("]"):
                    self.error("a map's array value is written without sizes, as in 'int[]' or 'real[,]'")
                self.next()
                value = ArrayOf(value, rank)
        if self.at("?"):
            self.error("a map's value cannot be optional: get(m, key) already gives null for a missing key")
        self.expect("]")
        return MapType(first, value)

    def simple_type(self, what, keys):
        t = self.tok
        if t.kind == "ident" and t.text in ("map", "set"):
            if not keys and t.text == "map":
                self.error("a map's value cannot be another map; use a set or an array as the value")
            self.error(f"{what} must be a single value: arrays, optional values and other collections "
                       f"are not supported here")
        if t.kind != "ident" or t.text not in TYPES or t.text == "file":
            self.error(f"{what} must be a type name" + (" (int, int8, int16, int32 or string)" if keys else ""))
        name = SPELLINGS.get(t.text, t.text)
        self.next()
        if keys and name not in ("int", "int8", "int16", "int32", "string"):
            self.error(f"{what} must be a whole number or string, not {name}")
        if keys and self.at("[", "?"):
            self.error(f"{what} must be a single value: arrays, optional values and other collections "
                       f"are not supported here")
        return name

    def type_name(self, anywhere=False):
        """A built-in type, or (when a `::` follows, or `anywhere`) the name of a struct; a `?`
        right after it makes the value optional (`integer?`)."""
        t = self.tok
        self.type_spots.append((t.line, t.col))
        if self.collection_ahead():
            typ = self.collection_type()
            if self.at("?"):
                self.error(f"an optional {t.text} is not supported")
            return typ
        if t.kind == "ident" and t.text in TYPES:
            name = SPELLINGS.get(t.text, t.text)
            self.next()
        elif t.kind == "ident" and t.text not in KEYWORDS and (anywhere or self.typed_ahead()):
            if t.text == "integer":
                self.error("'integer' is now called 'int' (64-bit); write 'int32' for Fortran's 32-bit default integer")
            name = self.next().text
        else:
            self.error("expected a type (int, real, logical, string, or a struct)")
        return name + "?" if self.accept("?") else name

    # -- statements
    def block(self, *closers):
        """Parse statements until `end <closer>` / else / etc. Leaves 'end' consumed
        only when followed by one of `closers`."""
        body = []
        self.skip_newlines()
        while True:
            if self.at("end") and self.toks[self.i + 1].text in closers:
                self.next()
                return body
            if self.at("else") and "if" in closers:
                return body
            if self.tok.kind == "eof":
                self.error(f"unexpected end of file, missing 'end {closers[0]}'")
            body.append(self.statement())
            self.skip_newlines()

    def statement(self):
        line = self.tok.line
        st = self.statement_node()
        if not isinstance(st, list) and not getattr(st, "line", None):
            try:
                st.line = line                       # every statement knows its line, for runtime errors
            except AttributeError:
                pass
        return st

    def statement_node(self):
        t = self.tok
        if t.kind == "ident" and t.text == "const":
            self.next()
            if self.at("allocatable"):
                self.error("an allocatable array cannot be 'const'")
            return self.decl(const=True, local=True)
        if t.kind == "ident" and t.text == "allocatable" and self.toks[self.i + 1].text == "const":
            self.error("an allocatable array cannot be 'const'")
        if t.kind == "ident" and t.text == "allocatable" and (self.toks[self.i + 1].text in TYPES
                                                              or self.typed_ahead(self.i + 1)):
            self.next()
            return self.decl(allocatable=True, local=True)
        if t.kind == "ident" and (t.text in TYPES or self.collection_ahead()
                                  or (t.text not in KEYWORDS and self.typed_ahead())):
            return self.decl(local=True)
        self.old_record()
        if self.at("struct"):
            self.error("structs are defined at the top level or inside a module, not in a procedure")
        if t.kind == "ident" and t.text in ("allocate", "deallocate") and (
                self.toks[self.i + 1].kind == "ident" or self.toks[self.i + 1].text == "@"):
            return self.allocation()
        if t.kind == "ident" and t.text == "update" and self.toks[self.i + 1].kind == "ident":
            self.error("writes that reach the caller are marked with '@' now: '@x = ...', "
                       "'allocate @a[n]', 'deallocate @a'")
        if self.at("if"):
            return self.if_stmt()
        if self.where_ahead():
            return self.where_stmt()
        if self.at("do"):
            return self.do_stmt()
        if self.at("select"):
            if self.toks[self.i + 1].kind == "ident" and self.toks[self.i + 1].text == "type":
                return self.select_type_stmt()
            return self.select_stmt()
        if self.at("fallthrough"):
            self.error("'fallthrough' is only allowed right after 'select case'")
        if self.at("break"):
            if not self.inside:
                self.error("'break' outside a select")
            if self.inside[-1] == "loop":
                self.error("'break' leaves a select, but the nearest enclosing construct is a loop; use 'exit'")
            self.next(); self.newline()
            return Break()
        if self.at("case"):
            self.error("'case' outside a select")
        if self.at("print", "println", "write", "writeln"):
            word = self.next().text
            self.expect("(")
            to = None
            if word.startswith("write"):
                to = self.expr()
                if not self.at(")"):
                    self.expect(",")
            args = []
            if not self.at(")"):
                args.append(self.expr())
                while self.accept(","):
                    args.append(self.expr())
            self.close(")")
            self.newline()
            newline = word.endswith("ln")
            if not args and not newline:
                self.error(f"'{word}' needs at least one value")
            return Print(args, newline, to, t.line)
        if self.at("close"):
            self.next()
            f = self.expr()
            self.newline()
            return Close(f, t.line)
        if self.at("stop"):
            self.next()
            code = None if self.tok.kind == "nl" else self.expr()
            self.newline()
            return Stop(code, t.line)
        if self.at("call") and (self.toks[self.i + 2].text in (".", "[")
                                or (self.toks[self.i + 1].text == "@" and self.toks[self.i + 3].text in (".", "["))):
            self.next()                                    # call x.grow(2.0): a struct's function
            mark = bool(self.accept("@"))                  # call @x.grow(2.0): x is changed
            target = self.primary()
            if not (isinstance(target, FieldAccess) and not target.bracket and target.args is not None):
                self.error("expected a call: call struct.function(...)")
            args, marks = self.split_marks(target.args)
            self.newline()
            return Call(target.field, args, t.line, t.col, target.base, marks, mark)
        if self.at("call"):
            self.next()
            col = self.tok.col
            name = self.ident()
            args = []
            if self.accept("("):
                if not self.at(")"):
                    args.append(self.arg())
                    while self.accept(","):
                        args.append(self.arg())
                self.close(")")
            args, marks = self.split_marks(args)
            self.newline()
            return Call(name, args, t.line, col, None, marks)
        if self.at("return"):
            self.next()
            val = None if self.tok.kind == "nl" else self.expr()
            want = self.procs[-1] if self.procs else None
            if self.at(","):
                values = [val]
                while self.accept(","):
                    values.append(self.expr())
                if want is None or not isinstance(want[1], ResultList):
                    self.error("only a function declared with a result list, as in '-> (int :: q, int :: r)', "
                               "can return several values")
                if len(values) != len(want[1].types):
                    self.error(f"{want[0]} returns {len(want[1].types)} results, but {len(values)} values are given")
                self.newline()
                return ReturnMany(values, t.line)
            if val is not None and want is not None and isinstance(want[1], ResultList):
                self.error(f"{want[0]} returns {len(want[1].types)} results: write 'return a, b'")
            self.newline()
            return Return(val)
        if self.at("exit", "cycle"):
            word = self.next().text
            label = self.ident() if self.tok.kind == "ident" else None
            self.newline()
            return (Exit if word == "exit" else Cycle)(label, t.line)
        if t.kind == "ident" and self.toks[self.i + 1].text == ":" and self.toks[self.i + 2].text == "do":
            return self.do_stmt()                  # `outer: do ...`
        if self.at("("):
            return self.unpack()
        update = bool(self.accept("@"))
        e = self.expr()
        if update or self.at("="):
            if not isinstance(e, (Var, Apply, FieldAccess)):
                self.error("cannot assign to this expression")
            self.expect("=")
            v = self.expr()
            self.newline()
            return Assign(e, v, t.line, update)
        self.newline()
        return ExprStmt(e)

    def unpack(self):
        """`(q, @r, _) = f(x)`: a function's several results, each into its own variable. `@` marks a target the
        caller sees, as for a single assignment; `_` throws a result away."""
        line = self.tok.line
        self.expect("(")
        targets = []
        while True:
            update = bool(self.accept("@"))
            if self.tok.kind == "ident" and self.tok.text == "_" and self.toks[self.i + 1].text in (",", ")"):
                if update:
                    self.error("'_' throws a result away, so there is nothing to mark with '@'")
                self.next()
                targets.append((None, False))
            else:
                e = self.expr()
                if not isinstance(e, (Var, Apply, FieldAccess)):
                    self.error("cannot assign to this expression")
                targets.append((e, update))
            if not self.accept(","):
                break
        self.expect(")")
        if len(targets) < 2:
            self.error("an unpacking lists two or more targets; for one result, write 'x = f(...)'")
        self.expect("=")
        v = self.expr()
        if not ((isinstance(v, Apply) and not v.bracket) or (isinstance(v, FieldAccess) and v.args is not None and not v.bracket)):
            self.error("the right side of an unpacking is a call of a function that returns several results")
        self.newline()
        named = [t for t, _ in targets if t is not None]
        for n, t in enumerate(named):
            if t in named[:n]:
                raise LangError(f"line {line}: '{target_text(t) if isinstance(t, FieldAccess) else root_name(t)}' "
                                f"is assigned twice in one unpacking")
        return MultiAssign(targets, v, line)

    def allocation(self):
        """`allocate a[n, m]` or `deallocate a`: one array per statement."""
        t = self.next()
        update = bool(self.accept("@"))
        if self.field_ahead():
            return self.field_allocation(t, update)
        name = self.ident()
        if t.text == "deallocate":
            self.newline()
            return Deallocate(name, t.line, update)
        if self.at("("):
            self.error(f"arrays use brackets: write 'allocate {name}[...]'")
        if not self.at("["):
            self.error("expected the extents, as in 'allocate a[n]'")
        self.next()
        dims = [self.expr()]
        while self.accept(","):
            dims.append(self.expr())
        self.expect("]")
        self.newline()
        return Allocate(name, dims, t.line, update)

    def field_ahead(self):
        """Is the next thing a field, `s.p` or `s[i].p`?"""
        i, depth = self.i + 1, 0
        while self.toks[i].text == "[" or depth:
            if self.toks[i].kind in ("nl", "eof"):
                return False
            depth += {"[": 1, "]": -1}.get(self.toks[i].text, 0)
            i += 1
        return self.tok.kind == "ident" and self.toks[i].text == "."

    def field_allocation(self, t, update):
        """`allocate s.p[n]` or `deallocate s.p`: an allocatable field of a struct."""
        e = self.expr()
        what = "allocate s.p[n]" if t.text == "allocate" else "deallocate s.p"
        if not isinstance(e, FieldAccess) or e.chain or (e.args is not None and not e.bracket):
            self.error(f"expected a field, as in '{what}'")
        if t.text == "deallocate":
            if e.args is not None:
                self.error(f"expected a field, as in '{what}'")
            self.newline()
            return Deallocate(root_name(e), t.line, update, e)
        if e.args is None:
            self.error(f"expected the extents, as in '{what}'")
        if any(isinstance(a, (Slice, NamedArg)) for a in e.args):
            self.error(f"the extents are single numbers, as in '{what}'")
        self.newline()
        return Allocate(root_name(e), e.args, t.line, update, FieldAccess(e.base, e.field, None, e.line))

    def decl(self, const=False, allocatable=False, local=False, field=False):
        """A declaration. `local` is true inside a program or procedure body and `field` in a struct: the
        places a struct's fields are told apart from variables (a map or a set can be declared in either)."""
        line = self.tok.line
        if self.collection_ahead():
            return self.collection_decl(line, const, allocatable, field)
        typ = self.type_name()
        dims = None
        if self.at("["):                               # real[3] :: v, real[2, 3] :: m, allocatable real[,] :: m
            dims = self.type_dims(allocatable)
        self.expect("::")
        name_col = self.tok.col
        name = self.ident()
        if self.at("("):
            if allocatable:
                self.error(f"arrays use brackets: write 'allocatable {typ}[] :: {name}', "
                           f"with a comma for each extra dimension")
            self.error(f"arrays use brackets: write '{typ}[size] :: {name}'")
        if allocatable and dims is None:
            self.error(f"allocatable '{name}' needs its rank: write 'allocatable {typ}[] :: {name}', "
                       f"with a comma for each extra dimension")
        if typ.endswith("?") and (dims is not None or allocatable):
            self.error(f"'{name}' is an array of optional values, which is not supported")
        init = self.expr() if self.accept("=") else None
        if allocatable and init is not None:
            self.error(f"allocatable array '{name}' cannot have an initializer")
        if const and init is None:
            self.error(f"constant '{name}' needs a value")
        if self.at(","):
            self.error("declare one variable per line")
        self.newline()
        return Decl(typ, name, dims, init, line, const, allocatable=allocatable, name_col=name_col)

    def collection_decl(self, line, const, allocatable, field=False):
        word = self.tok.text
        if allocatable:
            self.error(f"a {word} cannot be 'allocatable': it is always there, and grows by itself")
        typ = self.collection_type()
        if self.at("?"):
            self.error(f"a {word} cannot be optional: it is always there, and may be empty")
        self.expect("::")
        name_col = self.tok.col
        name = self.ident()
        if self.at("["):
            self.error(f"an array of {word}s is not supported: a {word} is declared on its own")
        if field and self.at("="):
            self.error(f"a {word} field starts empty, so it has no default value")
        init = self.expr() if self.accept("=") else None      # a literal, or another collection of the same type
        if const and init is None:
            self.error(f"constant '{name}' needs a value: a literal such as {{...}}, or another {word}")
        if self.at(","):
            self.error("declare one variable per line")
        self.newline()
        return Decl(typ, name, None, init, line, const, name_col=name_col)

    def type_dims(self, allocatable):
        """The `[...]` after a type in a declaration: sizes for a fixed array (`real[2, 3]`), or only commas
        for an allocatable one (`real[,]`), where the rank is the number of commas plus one."""
        self.expect("[")
        if allocatable:
            dims = [Slice(None, None)]
            while self.accept(","):
                dims.append(Slice(None, None))
            if not self.at("]"):
                self.error("an allocatable array is declared with no sizes, as in 'real[,]'; "
                           "its sizes come from 'allocate'")
            self.next()
            return dims
        if self.at("]", ","):
            self.error("a fixed-size array needs a size, as in 'real[3]'; use 'allocatable' for one sized later")
        dims = [self.expr()]
        while self.accept(","):
            dims.append(self.expr())
        self.expect("]")
        return dims

    def condition(self):
        """An `if` condition: an expression, or the type test `x is circle [as c]`."""
        cond = self.expr()
        if self.tok.kind == "ident" and self.tok.text == "is":
            if isinstance(cond, (Unary, Binary)):
                raise LangError(f"line {self.tok.line}: an 'is' test must be the whole condition of the 'if'; to combine "
                                f"it with other conditions, nest a second 'if'")
            line = self.next().line
            col = self.tok.col
            typ = self.ident()
            var = None
            if self.tok.kind == "ident" and self.tok.text == "as":
                self.next()
                var = self.ident()
            return IsType(cond, typ, var, line, col)
        return cond

    def where_ahead(self):
        """`where` starts a statement only when the line ends in `then`; otherwise it is an ordinary name."""
        if not (self.tok.kind == "ident" and self.tok.text == "where"):
            return False
        j = self.i + 1
        while self.toks[j].kind not in ("nl", "eof"):
            j += 1
        return j > self.i + 1 and self.toks[j - 1].text == "then"

    def where_stmt(self):
        line = self.next().line
        cond = self.expr()
        self.expect("then")
        self.newline()
        body, orelse = [], []
        current = body
        self.skip_newlines()
        while True:
            if self.at("end") and self.toks[self.i + 1].text == "where":
                self.next(); self.next(); self.newline()
                return Where(cond, body, orelse, line)
            if self.tok.kind == "ident" and self.tok.text == "elsewhere" and self.toks[self.i + 1].kind == "nl":
                if current is orelse:
                    self.error("'where' has only one 'elsewhere'")
                self.next(); self.newline()
                current = orelse
            elif self.tok.kind == "eof" or self.at("end"):
                self.error("missing 'end where'")
            else:
                st = self.statement()
                if not isinstance(st, (Assign, Where, Comment)):
                    raise LangError(f"line {getattr(st, 'line', self.tok.line)}: a 'where' holds only "
                                    f"assignments and other 'where' blocks; use 'if' or a loop for anything else")
                current.append(st)
            self.skip_newlines()

    def if_stmt(self):
        line = self.tok.line
        self.expect("if")
        branches, orelse, lines = [], [], [line]
        cond = self.condition()
        self.expect("then")
        self.newline()
        branches.append((cond, self.block("if")))
        # block() stops at `else` (unconsumed) or after consuming `end`
        while self.at("else"):
            else_line = self.tok.line
            self.expect("else")
            if self.accept("if"):
                lines.append(else_line)
                cond = self.condition()
                self.expect("then")
                self.newline()
                branches.append((cond, self.block("if")))
            else:
                self.newline()
                orelse = self.block("if")
        self.expect("if")
        self.newline()
        return If(branches, orelse, line, lines)

    def do_stmt(self):
        label = None
        if self.tok.kind == "ident" and self.toks[self.i + 1].text == ":":
            label = self.next().text
            if label in ("end", "else"):
                self.error(f"'{label}' cannot be used as a loop label")
            self.next()                            # the ':'
        line = self.expect("do").line
        if self.accept("while"):
            cond = self.expr()
            self.newline()
            self.inside.append("loop")
            body = self.block("do")
            self.inside.pop()
            self.expect("do")
            self.end_label(label)
            return DoWhile(cond, body, label, line)
        var_col = self.tok.col
        var = self.ident()
        if self.at(",", "in"):
            names, cols = [var], [var_col]
            if self.accept(","):
                cols.append(self.tok.col)
                names.append(self.ident())
            self.expect("in")
            source = self.expr()
            self.newline()
            self.inside.append("loop")
            body = self.block("do")
            self.inside.pop()
            self.expect("do")
            self.end_label(label)
            return DoEach(names, source, body, line, label, cols)
        self.expect("=")
        lo = self.expr()
        self.expect(",")
        hi = self.expr()
        step = self.expr() if self.accept(",") else None
        self.newline()
        self.inside.append("loop")
        body = self.block("do")
        self.inside.pop()
        self.expect("do")
        self.end_label(label)
        return Do(var, lo, hi, step, body, line, label, var_col)

    def end_label(self, label):
        """After `end do`: a labeled loop must repeat its label, an unlabeled one must not have one."""
        if label is not None:
            if self.tok.kind != "ident" or self.tok.text != label:
                self.error(f"loop '{label}' must close with 'end do {label}'")
            self.next()
        elif self.tok.kind == "ident":
            self.error("this loop has no label, so it closes with plain 'end do'")
        self.newline()

    def at_end_select(self):
        return self.at("end") and self.toks[self.i + 1].text == "select"

    def case_values(self):
        """What follows `case`: `default` (None) or a comma-separated list of constants and ranges."""
        if self.accept("default"):
            return None
        values = [self.case_item()]
        while self.accept(","):
            values.append(self.case_item())
        return values

    def case_item(self):
        if self.accept(":"):
            return Slice(None, self.case_const())
        lo = self.case_const()
        if not self.accept(":"):
            return lo
        hi = None if self.at(",", "->") or self.tok.kind == "nl" else self.case_const()
        return Slice(lo, hi)

    def case_const(self):
        """A literal, a signed number, or a name (checked to be a `const` when the select runs)."""
        line = self.tok.line
        e = self.add()
        if not isinstance(e, Var) and literal_value(e) is NOT_LITERAL:
            raise LangError(f"line {line}: a case value must be a literal or the name of a const")
        return e

    def select_stmt(self):
        line = self.expect("select").line
        self.expect("case")
        flow = bool(self.accept("fallthrough"))
        subject = self.expr()
        self.newline()
        cases = []
        self.inside.append("select")
        while True:
            if self.at_end_select():
                self.next(); self.next()
                self.newline()
                break
            if self.tok.kind == "eof":
                self.error("unexpected end of file, missing 'end select'")
            if not self.at("case"):
                self.error("expected 'case' or 'end select' (statements belong inside a case)")
            at = self.next().line
            values = self.case_values()
            self.newline()
            body = []
            while not (self.at("case") or self.at_end_select()):
                if self.tok.kind == "eof":
                    self.error("unexpected end of file, missing 'end select'")
                body.append(self.statement())
                self.skip_newlines()
            cases.append(Case(values, body, at))
        self.inside.pop()
        if not cases:
            raise LangError(f"line {line}: a select needs at least one case")
        check_cases([(c.values, c.line) for c in cases])
        return Select(subject, cases, line, flow)

    def select_type_stmt(self):
        """`select type x as p` / `case rect` ... / `case default` / `end select`; the default is required."""
        line = self.expect("select").line
        self.next()                                              # the word `type`
        subject = self.expr()
        if not (self.tok.kind == "ident" and self.tok.text == "as"):
            self.error("select type names the variable for each case: select type x as p")
        self.next()
        var = self.ident()
        self.newline()
        cases, seen = [], set()
        self.inside.append("select")
        while True:
            if self.at_end_select():
                self.next(); self.next()
                self.newline()
                break
            if self.tok.kind == "eof":
                self.error("unexpected end of file, missing 'end select'")
            if not self.at("case"):
                self.error("expected 'case' or 'end select' (statements belong inside a case)")
            at = self.next().line
            col = self.tok.col
            if self.accept("default"):
                name = None
            else:
                name = self.ident()
            if name in seen:
                raise LangError(f"line {at}: {'case default' if name is None else 'case ' + name} appears twice in this select type")
            seen.add(name)
            self.newline()
            body = []
            while not (self.at("case") or self.at_end_select()):
                if self.tok.kind == "eof":
                    self.error("unexpected end of file, missing 'end select'")
                body.append(self.statement())
                self.skip_newlines()
            cases.append(Case(name, body, at, col))
        self.inside.pop()
        if None not in seen:
            raise LangError(f"line {line}: a select type needs a 'case default': other structs can fit the interface "
                            f"later, so say what to do with them (an empty default is fine)")
        return SelectType(subject, cases, line, False, var)

    def select_expr(self):
        line = self.expect("select").line
        self.expect("case")
        if self.at("fallthrough"):
            self.error("a select expression cannot fall through")
        subject = self.expr()
        arms = []
        while True:
            if self.tok.kind != "nl":
                self.error("expected end of line")
            self.skip_newlines()
            if self.at("end"):
                self.next()
                self.expect("select")
                break
            at = self.tok.line
            self.expect("case")
            values = self.case_values()
            if self.at("then"):
                self.error("a select expression arm is written 'case <values> -> <expression>'; use '->' instead of 'then'")
            self.expect("->")
            arms.append(Arm(values, self.expr(), at))
        if not any(a.values is None for a in arms):
            raise LangError(f"line {line}: a select expression must end with a 'case default -> ...' arm")
        check_cases([(a.values, a.line) for a in arms])
        kinds = arm_types(arms) - {"null"}
        if len(kinds) > 1 and kinds != {"int", "real"}:
            raise LangError(f"line {line}: the arms of a select expression have different types "
                            f"({' and '.join(sorted(kinds))})")
        return SelectExpr(subject, arms, line)

    # -- expressions (lowest to highest precedence)
    def expr(self):
        return self.coalesce()

    def coalesce(self):
        """`a ?? b`: a, or b when a is absent. The loosest operator, so `n ?? 0 + 1` is `n ?? (0 + 1)`."""
        e = self.or_()
        while self.accept("??"):
            e = Binary("??", e, self.or_())
        return e

    def or_(self):
        e = self.and_()
        while self.accept("or"):
            e = Binary("or", e, self.and_())
        return e

    def and_(self):
        e = self.not_()
        while self.accept("and"):
            e = Binary("and", e, self.not_())
        return e

    def not_(self):
        if self.accept("not"):
            return Unary("not", self.not_())
        return self.compare()

    def compare(self):
        e = self.add()
        while self.at("==", "/=", "<", "<=", ">", ">="):
            op = self.next().text
            e = Binary(op, e, self.add())
        return e

    def add(self):
        e = self.mul()
        while self.at("+", "-", "+%", "-%"):
            op = self.next().text
            e = Binary(op, e, self.mul())
        return e

    def mul(self):
        e = self.unary()
        while self.at("*", "/", "*%"):
            op = self.next().text
            e = Binary(op, e, self.unary())
        return e

    def unary(self):
        if self.at("-", "+"):
            op = self.next().text
            return Unary(op, self.unary())
        return self.power()

    def power(self):
        base = self.primary()
        if self.accept("**"):
            return Binary("**", base, self.unary())  # right-associative
        return base

    def collection_literal(self):
        """`{}`, a set `{a, b}` or a map `{k: v, ...}`; which one is decided by the first item."""
        line = self.next().line
        if self.accept("}"):
            return CollLit("empty", [], [], line)
        keys, values = [self.expr()], []
        kind = "set"
        if self.accept(":"):
            kind = "map"
            values.append(self.expr())
        while self.accept(","):
            if self.at("}"):
                break
            keys.append(self.expr())
            if kind == "map":
                self.expect(":")
                values.append(self.expr())
            elif self.at(":"):
                self.error("a set literal lists members only: {a, b}; for a map, write every item as key: value")
        if kind == "map" and len(values) != len(keys):
            self.error("every item of a map literal is key: value")
        self.expect("}")
        return CollLit(kind, keys, values, line)

    def matrix_literal(self, first, line):
        """The rest of `[a, b; c, d]` once the first row is read: every row has the same number of values, and a
        line break after `;` is allowed."""
        rows = [first]
        while self.accept(";"):
            self.skip_newlines()
            if self.at("]"):
                self.error("a matrix literal needs a row after ';'")
            row = [self.literal_item()]
            while self.accept(","):
                row.append(self.literal_item())
            rows.append(row)
        self.expect("]")
        for n, row in enumerate(rows, 1):
            if any(isinstance(x, Gen) for x in row):
                raise LangError(f"line {line}: a generator cannot be used in a matrix literal; use reshape()")
            if len(row) != len(rows[0]):
                raise LangError(f"line {line}: row {n} of the matrix has {len(row)} value{'s' if len(row) != 1 else ''}, "
                                f"but row 1 has {len(rows[0])}")
        return MatrixLit(rows, line)

    def literal_item(self):
        """One item of an array literal: an expression, or a parenthesized generator."""
        if self.at("(") and self.generator_ahead():
            self.next()
            body = [self.literal_item()]
            while self.accept(","):
                body.append(self.literal_item())
            g = self.generator_tail(body)
            self.expect(")")
            return g
        return self.expr()

    def generator_ahead(self):
        """Is the "(" here the start of `(value do i = ...)`? Looks for a `do` before the matching ")"."""
        depth, j = 0, self.i
        while self.toks[j].kind not in ("nl", "eof"):
            t = self.toks[j]
            if t.text in ("(", "["):
                depth += 1
            elif t.text in (")", "]"):
                depth -= 1
                if depth == 0:
                    return False
            elif t.text == "do" and depth == 1:
                return True
            j += 1
        return False

    def generator_tail(self, body):
        """`do i = lo, hi[, step]` after the values of a generator."""
        line = self.expect("do").line
        var_col = self.tok.col
        var = self.ident()
        self.expect("=")
        lo = self.expr()
        self.expect(",")
        hi = self.expr()
        step = self.expr() if self.accept(",") else None
        return Gen(body, var, lo, hi, step, line, var_col)

    def chain_subscript(self, name):
        """After `m[key]`: an optional second subscript, `m[key][i]`, that reaches into an entry that is an
        array. Only one extra subscript exists (there are no arrays of arrays), and whether the entry is an
        array is checked when the program runs."""
        if not self.accept("["):
            return None
        subs = self.call_args("]")
        if self.at("["):
            self.error(f"'{name}' takes a key and then one more subscript: write {name}[key][i, j] for a matrix entry")
        return subs

    def primary(self):
        t = self.tok
        if t.kind == "int":
            n = int(t.text)
            if n > 2 ** 63:
                self.error("this whole number does not fit in an int (64 bits)")
            self.next(); return Num(lit_int(n))
        if t.kind == "real":
            self.next(); return Num(float(t.text))
        if t.kind == "str":
            self.next(); return Str(t.text[1:-1])
        if self.accept("true"):
            return Bool(True)
        if self.accept("false"):
            return Bool(False)
        if self.accept("null"):
            return Null()
        if self.accept("("):
            e = self.expr()
            if self.at("do"):
                self.error("a generator belongs in an array literal: [(value do i = 1, n)]")
            self.close(")", listed=False)
            return e
        if self.at("{"):
            return self.collection_literal()
        if self.accept("["):
            items = []
            if not self.at("]"):
                items.append(self.literal_item())
                while self.accept(","):
                    items.append(self.literal_item())
                if self.at(";"):
                    return self.matrix_literal(items, t.line)
                if self.at("do"):                      # shorthand: [value do i = 1, n]
                    if len(items) != 1:
                        self.error("with several items, write the generator in parentheses: [x, (0.0 do i = 1, n)]")
                    items = [self.generator_tail(items)]
            self.close("]")
            return ArrayLit(items)
        if self.at("select"):
            return self.select_expr()
        if self.at("break"):
            self.error("'break' cannot be used in an expression")
        if t.kind == "ident":
            name = self.next().text
            e = Var(name, t.line, t.col)
            if self.accept("("):
                e = Apply(name, self.call_args(), t.line, t.col)
            elif self.accept("["):
                e = Apply(name, self.call_args("]"), t.line, t.col, True)
                e.chain = self.chain_subscript(name)
            while self.at("."):                    # struct fields: p.x, pts[2].pos.y, p.v[3]
                self.next()
                field = self.ident()
                if self.accept("["):
                    e = FieldAccess(e, field, self.call_args("]"), t.line, True)
                    e.chain = self.chain_subscript(field)
                else:
                    e = FieldAccess(e, field, self.call_args() if self.accept("(") else None, t.line)
            return e
        self.error("expected an expression")

    def call_args(self, close=")"):
        """The arguments after an opening parenthesis (or bracket), through the closing one."""
        args = []
        if not self.at(close):
            while True:
                args.append(self.arg(close))
                if not self.accept(","):
                    break
        self.close(close)
        named = [isinstance(a, NamedArg) for a in args]
        if named != sorted(named):
            self.error("positional arguments must come before named arguments")
        return args

    def split_marks(self, args):
        """A call statement's arguments with the `@` marks taken off: (arguments, which ones had one)."""
        if any(isinstance(a, NamedArg) for a in args):
            self.error("named arguments are only for building structs")
        return [a.expr if isinstance(a, Marked) else a for a in args], [isinstance(a, Marked) for a in args]

    def arg(self, close=")"):
        if self.at("@"):                            # call swap(@x, @y): the argument is changed by the call
            at = self.next()
            return Marked(self.arg(close), at.line, at.col)
        if self.tok.kind == "ident" and self.toks[self.i + 1].text == "=" and self.toks[self.i + 1].kind == "op":
            name = self.next().text
            self.next()
            return NamedArg(name, self.expr())
        lo = None if self.at(":", "::") else self.expr()
        if self.accept("::"):                       # a[lo::step]: the lexer reads two colons as one token
            if self.at(",", close):
                self.error("a section's step goes after the second ':', as in a[::2]")
            return Slice(lo, None, self.expr())
        if self.accept(":"):
            hi = None if self.at(",", close, ":") else self.expr()
            if self.at("::"):
                self.error("a section is lo:hi:step, with one ':' between the parts")
            if self.accept(":"):
                if self.at(",", close):
                    self.error("a section's step goes after the second ':', as in a[1:9:2]")
                return Slice(lo, hi, self.expr())
            return Slice(lo, hi)
        return lo


def parse(src, before=0, need_program=True):
    """The Unit of one file, its lines numbered from `before` + 1. See files.py for a program in several files."""
    return Parser(src, before).parse(need_program)
