"""Compiles the numeric part of Boreas to C (D76, D81).

`compile_unit(unit, linked)` returns the text of one self-contained C file: the runtime (cruntime.h), then the program.
It reads the types and conversions the type checker worked out (typecheck.py) and never works them out again. A program
that uses anything outside the subset is refused as a whole, with a message that names the construct and its line: no
partial code is ever written. Every operation is emitted as three-address code (each part into a temporary, in source
order), so the order of evaluation, and of any output or error, is Boreas's.

The subset so far: `int`, `int32`, `int16`, `int8`, `real`, `real32` and `logical` values and arrays of them (up to three dimensions, element by
element or whole), `if`, `do`, `do while`, `exit`, `cycle`, `stop`, `return`, `print`/`println`, and functions and
subroutines whose parameters are single values or arrays, passed `in` or (subroutines) `inout`."""
import os
import shutil
from types import SimpleNamespace
import sys
import subprocess
import tempfile
from math import prod
from .parser import (Close, Gen, Where, Allocate, Apply, ArrayLit, Assign, Bool, Binary, Call, CollLit, Comment, Cycle, Deallocate, Decl, Do, DoEach, DoWhile, MapType, SetType, Exit, FieldAccess, If, IsType,
                     MatrixLit, NamedArg, Num, Print, Return, Slice, Stop, Str, Unary, Var, Break, Case, SelectType, Select, SelectExpr, Arm, literal_value, NOT_LITERAL, Null, MultiAssign, ResultList, ReturnMany, ProcType, signature_of)
from .effects import CHANGES, Effects, mark_problem, root_of
from .values import NEED_NULL, TEXT, conformance, text_null
from .kinds import INT_BITS, INT_RANGE
from .lexer import FILE_LINES
from .tree import declared_before, bodies, statements_in, walk
from .typecheck import infer
from .types import Type, NULL

HERE = os.path.dirname(os.path.abspath(__file__))
KINDS = ("int", "int32", "int8", "int16", "real", "real32", "logical")
SMALL = {"int8": 8, "int16": 16}                       # the 8- and 16-bit whole numbers
WHOLE = ("int8", "int16", "int32", "int")             # every whole-number kind, narrowest first
NUMERIC = WHOLE + ("real", "real32")
CKINDS = KINDS + ("complex",)                          # the kinds of a declared value; complex opts in where it is handled
CMATH = ["sqrt", "exp", "log", "log10", "sin", "cos", "tan", "asin", "acos", "atan", "sinh", "cosh", "tanh", "asinh", "acosh", "atanh"]    # in the order of rt_cm_names
COMPLEX_OK = {*CMATH, "abs", "real", "aimag", "conjg", "cmplx", "sum", "product", "dot_product", "matmul", "transpose", "reshape", "size",
              "shape", "flatten", "text", "real64", "pack", "merge", "spread", "cshift", "findloc", "lbound", "ubound"}                      # the built-in functions that take a complex value
CSCALAR = {"int": "int64_t", "int32": "int32_t", "int8": "int8_t", "int16": "int16_t", "real": "double", "real32": "float", "logical": "bool", "string": "rt_str", "complex": "rt_cx", "file": "rt_file"}
CONVERSIONS = {"to_integer": "int", "to_real": "real", "to_logical": "logical"}      # text to an optional number or logical
MORETEXT = {"join", "field", "achar", "random", "clock"}  # text pieces, joined text, a character, a random number, the time
FILEFUNCS = {"open", "try_open", "read_line", "read_bytes"}        # a file is opened; a line (or from the input) or bytes are read from it
TEXTARR = {"split", "fields"}                         # text to an array of texts
STRFUNCS = {"trim", "upper", "lower", "len", "len_trim", "repeat", "contains", "starts_with", "ends_with", "index", "scan", "verify", "replace", "adjustl", "adjustr", "iachar"} | set(CONVERSIONS)
FORMATFUNCS = {"text", "tf", "right", "left", "fixed", "scientific", "general"}
BUILTINS = {"sqrt", "abs", "sin", "cos", "tan", "exp", "log", "log10", "mod", "min", "max", "real", "real32", "int",
            "size", "maxval", "minval", "sum", "product", "matmul", "dot_product", "allocated", "present", "need"}
ELEMENTAL1 = {"aimag", "conjg", "sqrt", "abs", "sin", "cos", "tan", "exp", "log", "log10", "real", "real32", "real64", "asin", "acos", "atan",
              "sinh", "cosh", "tanh", "asinh", "acosh", "atanh", "erf", "erfc", "gamma", "log_gamma", "floor", "ceiling", "nint", "aint", "anint",
              "int32", "int64", "int8", "int16"}
ELEMENTAL2 = {"atan2", "hypot", "sign", "modulo", "dim"}
BITFUNCS = {"iand": 2, "ior": 2, "ieor": 2, "bitnot": 1, "ishft": 2, "shiftl": 2, "shiftr": 2, "shifta": 2, "btest": 2,
            "ibset": 2, "ibclr": 2, "ibits": 3, "popcnt": 1, "leadz": 1, "trailz": 1, "bit_size": 1}   # name -> number of arguments
CONSTANTS = {"huge", "epsilon", "tiny"}
SPECIALS = {"nan", "infinity"}                       # take nothing, give a real
FLOATTESTS = {"isnan", "isinf"}
OTHERS = {"norm2"}
BESSEL = {"bessel_j0": "j0", "bessel_j1": "j1", "bessel_y0": "y0", "bessel_y1": "y1", "bessel_jn": "jn", "bessel_yn": "yn"}   # the C library's
SYSTEM = {"exists", "argument_count", "argument"}      # the file system and the command line
COLLFUNCS = {"has", "get", "keys", "values"}        # of a map or set
MOVES = {"reshape", "transpose", "flatten", "shape", "cshift", "lbound", "ubound", "pack", "spread"}      # functions that only move the elements of an array: structs too
ARRAY_FUNCTIONS = {"reshape", "transpose", "flatten", "shape", "merge", "any", "all", "count", "maxloc", "minloc", "findloc", "cshift", "lbound", "ubound", "pack", "spread", "sort", "sort_index"}
BUILTINS |= STRFUNCS | FORMATFUNCS | TEXTARR | FILEFUNCS | MORETEXT
BUILTINS |= {"cmplx"} | ELEMENTAL1 | ELEMENTAL2 | CONSTANTS | ARRAY_FUNCTIONS | set(BITFUNCS) | SPECIALS | FLOATTESTS | OTHERS | COLLFUNCS | set(BESSEL) | SYSTEM
SINGLE_LIBM = {"sin": "sinf", "cos": "cosf", "tan": "tanf", "exp": "expf", "log": "logf", "log10": "log10f", "asin": "asinf",
               "acos": "acosf", "atan": "atanf", "sinh": "sinhf", "cosh": "coshf", "tanh": "tanhf", "asinh": "asinhf",
               "acosh": "acoshf", "erf": "erff", "erfc": "erfcf", "gamma": "tgammaf", "log_gamma": "lgammaf"}
WRITERS = {"int": "rt_write_int", "int32": "rt_write_int", "int8": "rt_write_int", "int16": "rt_write_int", "real": "rt_write_real", "real32": "rt_write_real32",
           "logical": "rt_write_bool", "string": "rt_write_string", "file": "rt_write_file"}
MAX_RANK = 3
COLLECTIONS = ("map", "set")
KEYKINDS = {**{k: 0 for k in WHOLE}, "string": 1}             # the keys a compiled map or set can have, and the number the runtime knows each by
VALKINDS = {**dict.fromkeys(WHOLE, 0), "real": 1, "string": 2, "logical": 3, "real32": 7, "complex": 8}  # the values a compiled map can have
CELLS = {**dict.fromkeys(WHOLE, ("i", "rt_ki")), "real": ("d", "rt_vd"), "real32": ("d", "rt_vd"), "string": ("s", "rt_ks"),
         "logical": ("b", "rt_vb"), "complex": ("z", "rt_vz")}             # the part of the runtime's cell each kind is kept in, and what makes one
ARRAY_CELLS = {"int": 5, "real": 6, "int32": 9, "int8": 10, "int16": 11, "real32": 12, "logical": 13, "complex": 14, "string": 15}     # (arrays, by their elements)
NESTED = {"set[string]": 4, **{f"set[{k}]": 4 for k in WHOLE},                    # a value can be a set or an array: a heap object the map owns
          **{f"{k}[{',' * (r - 1)}]": n for k, n in ARRAY_CELLS.items() for r in (1, 2, 3)}}
VALKINDS.update(NESTED)
CSCALAR.update(map="rt_map", set="rt_map")
WRITERS.update(map="rt_write_collection", set="rt_write_collection", complex="rt_write_complex")


CONVERTERS = ("real", "real32", "int", "int32", "int8", "int16", "int64")
# What Boreas says when a built-in function's first argument is an absent optional value, by function.
NULL_ARG = {**{n: f"{n}() cannot be used with null" for n in (
                "abs", "acos", "acosh", "aint", "anint", "asin", "asinh", "atan", "atanh", "ceiling", "cos", "cosh", "erf", "erfc",
                "exp", "floor", "gamma", "log", "log10", "log_gamma", "nint", "sin", "sinh", "sqrt", "tan", "tanh", "cmplx")},
            **{n: f"{n}(): needs a real number, got null" for n in ("bessel_j0", "bessel_j1", "bessel_y0", "bessel_y1", "isinf", "isnan")},
            **{n: f"{n}(): needs whole numbers, got null" for n in ("bit_size", "bitnot", "leadz", "popcnt", "trailz")},
            **{n: f"{n}(): needs a string, got null" for n in ("adjustl", "adjustr", "len", "len_trim", "lower", "trim", "upper", "index", "fields")},
            "tf": "tf(): needs a logical, got null",
            **{n: f"{n}(): needs a complex number, got null" for n in ("aimag", "conjg")},
            **{n: f"{n}(): needs text or a number, got null" for n in ("left", "right")},
            "fixed": "fixed(): needs a real or integer number, got null",
            "achar": "achar(): needs a character code from 0 to 1114111, got null",
            "iachar": "iachar(): needs a one-character string, got null"}
# A built-in function of several arguments, any of which may be an absent optional value: the checks Boreas makes
# once they are all worked out, in its order, as (position, message); "types" names every argument's type, or null.
WIDTH, NUMBER = "the width must be a whole number of 0 or more, got null", "needs a real or integer number, got null"
NULL_CALL = {**{n: "types" for n in ("atan2", "hypot", "sign", "dim", "cmplx", "mod", "modulo")},
             **{n: [(i, f"{n}(): needs whole numbers, got null") for i in range(3)]
                for n in ("iand", "ior", "ieor", "ishft", "shiftl", "shiftr", "shifta", "ibset", "ibclr", "ibits")},
             "btest": [(0, "btest(): needs whole numbers, got null"), (1, "btest(): the bit position must be a whole number from 0 to 63")],
             "split": [(0, "split(): needs a string, got null"), (1, "split(): needs a separator string that is not empty")],
             "fields": [(0, "fields(): needs a string, got null"), (1, "fields(): needs the extra separators as a string, got null")],
             "repeat": [(0, "repeat(): needs a string, got null"), (1, "repeat(): the count must be a whole number of 0 or more, got null")],
             **{n: [(i, f"{n}(): needs a string, got null") for i in range(3)]
                for n in ("contains", "starts_with", "ends_with", "replace")},
             **{n: [(0, f"{n}(): needs a string, got null"), (1, f"{n}(): needs a string, got null"),
                    (2, f"{n}(): back must be true or false, got null")] for n in ("index", "scan", "verify")},
             **{n: [(1, f"{n}(): {WIDTH}"), (2, f"{n}(): the padding must be a one-character string"),
                    (0, f"{n}(): needs text or a number, got null")] for n in ("left", "right")},
             "fixed": [(0, f"fixed(): {NUMBER}"), (1, "fixed(): the number of decimals must be a whole number of 0 or more, got null"),
                       (2, f"fixed(): {WIDTH}")],
             **{n: [(0, f"{n}(): {NUMBER}"), (1, f"{n}(): the number of digits must be a whole number of 0 or more, got null"),
                    (2, f"{n}(): {WIDTH}")] for n in ("scientific", "general")},
             **{n: [(0, f"{n}(): takes a whole-number order and a real number"), (1, f"{n}(): needs a real number, got null")]
                for n in ("bessel_jn", "bessel_yn")}}
NULL_INDEX = "array index must be integer"
NULL_CONDITION = "condition must be logical, got null"
NULL_SELECT = "select case needs an integer, string or logical value, got null"
NULL_LOOP = "a do loop bound cannot be null; check with present() or use ??"     # the conversions an optional value may be given to (it must be present)
PLAIN_FIELD = (*KINDS, "string")


LATE = object()    # the value of a module variable that is worked out when the program starts


class NotCompiled(Exception):
    """The program uses something the compiler does not handle yet."""
    def __init__(self, what, line=None):
        self.what, self.line = what, line
        super().__init__(f"not supported by the compiler yet: {what}" + (f" (line {line})" if line else ""))


def c_name(name):
    return "v_" + name


def f_name(name):
    return "f_" + name


def all_functions(c):
    """Every procedure of the program that can run: the plain ones, the modules' ones, then the functions of the structs. A plain
    or module procedure whose name is never mentioned by anything that can run (the program, a procedure it mentions, a struct's
    function) is left out: it never runs, so what it holds cannot matter."""
    plain = [*c.unit.functions.values(), *[f for m in c.unit.modules.values() for f in m.functions.values()]]
    if getattr(c, "_reached", None) is None:
        by_name = {}
        for f in plain:
            by_name.setdefault(f.name, []).append(f)
        names, work = set(), [c.unit.program.body, *[s.func.body for s in c.linked.starters], *[f.body for f in c.methods.values()]]
        while work:
            for n in walk(work.pop()):
                name = getattr(n, "name", None) if isinstance(n, (Apply, Call, Var)) else getattr(n, "field", None) if isinstance(n, FieldAccess) else None
                if name is not None and name not in names:
                    names.add(name)
                    work.extend(f.body for f in by_name.get(name, ()))
        c._reached = {id(f) for f in plain if f.name in names}
    return [*[f for f in plain if id(f) in c._reached], *c.methods.values(), *(s.func for s in c.linked.starters)]


OPT = "opt__"      # the name an optional value's type goes by in C: r_opt__int, r_opt__string, r_opt__address, ...


def isrec(t):
    """Is `t` a struct or an interface (both are C structs and are copied, freed and printed the same way)? (An optional
    one is a struct of its own: see `base_name`.)"""
    return t is not None and t.kind in ("struct", "interface") and not t.optional


def base_name(t):
    """The name of a type without its `?`: the kind, or the struct's name."""
    return t.name if t.kind in ("struct", "interface") else t.kind


def skind(t):
    """The name `store` and the free/copy functions know a single value of type `t` by."""
    if t.optional:
        return OPT + base_name(t)
    return t.name if isrec(t) else t.kind


def akind(t):
    """The name of the array runtime (rt_<name>_arr, rt_alloc_<name> ...) for an array of type `t`: the kind, or ra_<struct>."""
    return f"ra_{t.name}" if isrec(t) else t.kind


def ctype(t):
    return cscalar(t) if t.rank == 0 else f"rt_{akind(t)}_arr"


def literal_number(e):
    """The value of a number written out (`4`, `-1`, `2.5`), or None: in an array literal it takes the kind of the others."""
    if type(e) is Num and not isinstance(e.value, bool):
        return e.value
    if type(e) is Unary and e.op == "-" and type(e.operand) is Num and not isinstance(e.operand.value, bool):
        return -e.operand.value
    return None


def cscalar(t):
    """The C type of a single value of type `t` (a struct is a C struct)."""
    if t.optional:
        return f"r_{OPT}{base_name(t)}"
    return f"r_{t.name}" if isrec(t) else CSCALAR[t.kind]


def c_string(text):
    out = []
    for ch in text:
        if ch in '\\"':
            out.append("\\" + ch)
        elif ch == "\n":
            out.append("\\n")
        elif 32 <= ord(ch) < 127:
            out.append(ch)
        else:
            out.extend(f"\\{b:03o}" for b in ch.encode("utf-8"))
    return '"' + "".join(out) + '"'


class ProcFn:
    """A procedure parameter (`function(real :: x) -> real :: f`) as the compiler sees a callee: what the signature says, called
    through the pointer the parameter holds."""

    def __init__(self, name, ptype):
        self.name, self.ptype = name, ptype
        self.params = [(t, f"a{i}", intent) for i, (t, intent) in enumerate(ptype.params)]
        self.ret, self.is_sub, self.body = ptype.ret, ptype.is_sub, []


class Shown(str):
    """How a message names an argument (`argument 'n'`) whose parameter is only known at run time: `name` is the C expression
    of the parameter's name, `more` what follows it."""

    def __new__(cls, name, more=""):
        s = super().__new__(cls, "argument '?'" + more)
        s.name, s.more, s.c = name, more, f"rt_arg({name}, {c_string(more)})"
        return s


def said(what, more):
    """`what` followed by `more`, in a message."""
    return Shown(what.name, what.more + more) if isinstance(what, Shown) else what + more


class Pre:
    """A value that is already computed (one result of an unpacking), standing where an expression would."""
    __slots__ = ("v",)


class V:
    """A computed value: the type the program wants it as (`t`), a C atom, and (for an array whose stored kind is not the
    wanted one) the kind its elements are stored as (`src`)."""
    __slots__ = ("t", "atom", "src")

    def __init__(self, t, atom, src=None):
        self.t, self.atom, self.src = t, atom, src


class Compiler:
    def __init__(self, unit, linked, release=False):
        self.unit, self.linked, self.release = unit, linked, release
        self.checker = infer(unit, linked)
        self.types, self.conv = self.checker.types, self.checker.conv
        self.lines, self.depth, self.n, self.line = [], 1, 0, 0
        self.loops = []                 # innermost last: (label name or None, id)
        self.func = None
        self.vars = {}                  # name -> (Type, C lvalue)
        self.arrays = []                # the local arrays of the function being written (freed at its end)
        self.module_colls = {}
        self.map_subs = {}              # the `r.m[key]` nodes seen while checking, and the map each one is
        self.entry_maps = {}            # the `g[key]` nodes (and `g[key][i]`) of a map of sets or arrays, likewise
        self.seed_calls = set()         # the `call seed(n)` statements that mean the built-in one
        self.coll_calls = set()         # the `call add(...)` and `call remove(...)` statements that mean the built-in ones
        self.checked = False            # everything has been checked: what is left is writing the C
        self.temps = []                 # array temporaries of the statement being written (freed after it)
        self.structs = {}               # the struct types the program defines (all of them are handled, or it is refused)
        self.rec_order = []             # their names, fields before the structs that hold them
        self.methods = {}               # (struct name, function name) -> Function: a struct's own functions
        self.effects = None             # what module_effects() worked out
        self.cnames = {}                # id(Function) -> the C name it is compiled under
        self.ifaces = {}                # the interfaces the program defines: name -> InterfaceDef
        self.members = {}               # interface name -> the structs that fit it (a value of the interface holds one, tagged 1, 2, ...)
        self.scope = None               # what the procedure being written can see: its own and imported procedures, constants, variables
        self.globals = {}               # id(slot) -> (C name, Type, initial value, name): the module constants and variables in use
        self.started = {id(s.func) for s in linked.starters}    # the functions that give module variables their starting values
        self.bad_globals = set()        # names in scope that are constants or variables of a kind not handled
        self.typevars = set()           # the names a select type or `is` gives to its copy
        self.tvars = {}                 # id(Case or IsType) -> (C name, Type) of that copy (declared at the start of the function)
        self.selects = []               # the select types being written (innermost last): their `break` labels
        self.type_order = []            # structs and interfaces, each after the types it is made of
        self.has_iface = {}             # name -> can a value of it hold an interface value (which may have no value yet)
        self.optionals = []             # the types of which an optional value is used
        self.last_raw = {}              # the value of each node as computed, before any conversion
        self.pres = []                  # the nodes made on the way (by_dimension), kept alive
        self.pow_ctx = None             # for a complex power: the operands before the conversion
        self.procs = {}                 # each procedure parameter's signature (a ProcType) -> its number
        self.procs_here = {}            # the procedure parameters of the procedure being written
        self.gen_ok = set()             # the generators an array literal has checked
        self.case_values = {}           # the value of each case value (a literal or a constant's value)
        self.case_errors = {}           # a select whose case values Boreas will reject when it runs -> its message
        self.where_assigns = {}         # each assignment inside a `where` -> (the plain assignment of the new array, its Pre)
        self.nested_gets = set()        # get(m, k) of a map of sets or arrays where it is handled: the left of ??, printed, compared with null
        self.entry_ins = {}             # each map entry passed as `in` next to another entry of its map -> the same
        self.entry_infos = {}           # each map entry passed as out or inout -> what entry_arg found
        self.copy_ins = set()           # `in` arguments that hold something the call may change: the procedure gets a copy
        self.alias_ins = set()          # `in` arguments `a[j]` beside an out or inout element of `a`: their address is compared too
        self.proc_errors = {}           # an argument for a procedure parameter that Boreas stops at -> its message
        self.method_errors = {}         # x.f(...) that Boreas stops at -> (whether the arguments run first, message or [(tags, message)])
        self.chain_errors = {}          # x[...][...] that Boreas stops at -> (what runs first: "key", "entry" or "array", message)
        self.multi = {}                 # each unpacking -> its (assignment, value, result number)
        self.deep = {}                  # struct name -> does it own text (so that copying and freeing it take work)
        self.size_known = set()                    # arguments of size() that are array fields of a variable: the struct says the size
        self.shape_only = set()                    # arguments of shape(), lbound() and ubound(): no element is read
        self.iface_literals = set()      # the array literals stored item by item into an array of interface values (for every body)
        self.filled = {}                 # id(field) -> (struct, field, the linker's value of its default), for fill_field
        self.opt_lits = {}               # id of an array literal with optional items -> the kind its store names, or "print"
        self.key_names = {}              # id of a key -> how a message names the map or set it is a key of
        self.lit_has = {}                # id of such a literal, once worked out -> the C flags of its optional items
        self.lit_stored = set()          # ids of array literals printed or stored (worked out there, never as "hold")
        self.null_calls = set()          # the built-in calls given optional values, worked out by null_call (for every body)
        self.null_msgs = {}             # node -> Boreas's message when it is an absent optional value (for every body)

    # -- refusing what is not handled ---------------------------------------------------------------------------
    def refuse(self, what, node=None, line=None):
        raise NotCompiled(what, line or getattr(node, "line", None) or None)

    def kind_ok(self, t):
        """Is `t` a type the compiler handles: a single value or array of a number or logical, or one struct?"""
        if t is None or not t.known:
            return False
        if t.kind in COLLECTIONS:                        # a map or set of the kinds the runtime has
            return t.rank == 0 and not t.optional and self.coll_ok(t)
        if t.optional:                                   # a single number, logical, text or struct that may be absent
            return t.rank == 0 and (t.kind in KINDS or t.kind in ("string", "complex", "file") or
                                    (t.kind == "struct" and t.name in self.structs and not self.has_iface.get(t.name)))
        if isrec(t):
            return 0 <= t.rank <= MAX_RANK and (t.name in self.structs or t.name in self.ifaces)
        if t.kind == "file":
            return t.rank == 0
        if t.kind == "string":
            return 0 <= t.rank <= MAX_RANK
        return t.kind in CKINDS and 0 <= t.rank <= MAX_RANK

    @staticmethod
    def coll_ok(t):
        """Is `t` a map or set the runtime has: whole-number or text keys, and whole-number, real, text or logical values?"""
        if t.kind == "set":
            return len(t.args) == 1 and t.args[0] in KEYKINDS
        return len(t.args) == 2 and t.args[0] in KEYKINDS and t.args[1] in VALKINDS

    @staticmethod
    def fopt(fd):
        return isinstance(fd.type, str) and fd.type.endswith("?")

    @staticmethod
    def fbase(fd):
        """The type of a field without its `?`."""
        return fd.type[:-1] if isinstance(fd.type, str) and fd.type.endswith("?") else fd.type

    @staticmethod
    def shape_of(fd):
        """The extents of the array field `fd` (written out in the struct), or None when it is a single value. Those of an
        allocatable one are not known here: None for each dimension."""
        if fd.allocatable:
            return (None,) * len(fd.dims)
        return tuple(d.value for d in fd.dims) if fd.dims else None

    def count_of(self, fd):
        """How many values the field `fd` holds: they lie one after another in the struct, the first dimension fastest."""
        return prod(self.shape_of(fd) or (1,))

    def dims_ok(self, fd):
        """Are the extents of the array field `fd` whole numbers written out, up to MAX_RANK of them?"""
        return (all(isinstance(d, Num) and type(d.value) is int and d.value >= 0 for d in fd.dims)
                and 1 <= len(fd.dims) <= MAX_RANK)

    def fcoll(self, fd):
        """The Type of a field that is a map or set of the kinds the runtime has (else None)."""
        if isinstance(fd.type, (MapType, SetType)):
            from .types import parse
            t = parse(fd.type)
            return t if self.coll_ok(t) else None
        return None

    def ftype(self, fd):
        """The name a field's type goes by in the C text: the type, or opt__<type> for an optional one."""
        if not isinstance(fd.type, str):
            return str(fd.type)
        return OPT + fd.type[:-1] if fd.type.endswith("?") else fd.type

    def field_type(self, fd):
        """The Type of one value of the field `fd`."""
        if self.fcoll(fd) is not None:
            return self.fcoll(fd)
        base = self.fbase(fd)
        kind = "struct" if base in self.structs else "interface" if base in self.ifaces else base
        return Type(kind, 0, self.fopt(fd), base if kind in ("struct", "interface") else "")

    def module_items(self, attr):
        """The structs (or interfaces) of the program and of its modules, together: a name may belong to only one."""
        out = dict(getattr(self.unit, attr))
        for mod in self.unit.modules.values():
            for name, x in getattr(mod, attr).items():
                if name in out and out[name] is not x:
                    self.refuse(f"two {attr} called '{name}'", line=getattr(x, "line", None))
                out[name] = x
        return out

    def set_scope(self, f):
        """From now on write the procedure `f` (None: the program), with what it can see."""
        self.scope = self.linked.scopes.get(id(f)) if f is not None else self.linked.program_scope
        self.procs_here = {pname: ProcFn(pname, typ) for typ, pname, _ in (f.params if f is not None else ())
                           if isinstance(typ, ProcType)}
        self.bad_globals = {name for name, slot in (self.scope.consts.items() if self.scope is not None else ())
                            if self.global_for(name, slot) is None}

    def visible(self, name, node=None):
        """A struct or interface can be named here only if this procedure (or the program) defines or imported it: anything else
        is Boreas's run-time error 'unknown type'."""
        base = name[:-1] if name.endswith("?") else name
        base = base[:-2] if base.endswith("[]") else base
        if (base in self.structs or base in self.ifaces) and self.scope is not None and \
                base not in self.scope.structs and base not in self.scope.interfaces:
            self.refuse(f"the struct or interface '{base}', which is not defined or imported here", node)

    def fn(self, name):
        """The procedure `name` stands for in the procedure being written (its own, or one it imported); a procedure parameter
        of that name comes first."""
        if name in self.procs_here:
            return self.procs_here[name]
        return self.scope.funcs.get(name) if self.scope is not None else self.unit.functions.get(name)

    @staticmethod
    def c_literal(kind, x):
        """The C text of the value `x` of a number or logical of kind `kind`, or None when it is not one the compiler writes out."""
        if kind == "logical":
            return ("true" if x else "false") if type(x) is bool else None
        if kind in WHOLE:
            if not isinstance(x, int) or isinstance(x, bool):
                return None
            return f"INT64_C({int(x)})" if kind == "int" else f"(({CSCALAR[kind]}){int(x)})"
        if kind in ("real", "real32"):
            if not isinstance(x, float) or x - x != 0:
                return None
            return repr(float(x)) if kind == "real" else f"((float){float(x)!r})"
        if kind == "complex":
            if not isinstance(x, complex) or x.real - x.real != 0 or x.imag - x.imag != 0:
                return None
            return f"rt_cx_mk({x.real!r}, {x.imag!r})"
        return None

    def global_for(self, name, slot):
        """The C variable for a module constant or variable (a slot shared by every procedure that sees it), or None when it is
        of a kind the compiler does not handle."""
        key = id(slot)
        if key in self.globals:
            return self.globals[key]
        typ, value, is_array = slot[0], slot[1], slot[2]
        if key in self.linked.late:                             # its value is worked out when the program starts (program())
            t = self.result_type(self.linked.late[key].func)
            g = self.globals[key] = (f"g{len(self.globals)}_{name}", t, LATE, name) if t is not None else None
            return g
        if isinstance(typ, (MapType, SetType)):                 # a map or set whose keys and values the runtime has
            from .values import MapValue, SetValue
            t = self.param_type(typ)
            ok = t is not None and isinstance(value, (MapValue, SetValue)) and all(self.cell_for(k, t.args[0]) is not None for k in value.data) \
                and (t.kind == "set" or all(self.entry_init(x, t.args[1]) is not None for x in value.data.values()))
            g = (f"g{len(self.globals)}_{name}", t, value, name) if ok else None
            self.globals[key] = g
            return g
        t = (Type("file", 0, True) if typ == "file?" else self.param_type(typ)) if isinstance(typ, str) and not is_array else None
        ok = t is not None and t.rank == 0 and (t.kind in CKINDS or t.kind in ("string", "file") or isrec(t) or t.optional and t.kind == "struct")
        if ok and t.optional:                               # `int? :: limit`: absent, or there with its value
            ok = self.kind_ok(t) and self.fill("g", typ, value) is not None
        elif ok and t.kind == "file":                         # only one that is not open yet (it is opened by the program)
            from .values import FileHandle
            ok = isinstance(value, FileHandle)
        elif ok and isrec(t):                               # a struct or interface value the compiler writes out (or none yet)
            ok = self.fill("g", t.name, value) is not None
        elif ok:
            ok = (t.kind == "string" and isinstance(value, str) and all(0 < ord(ch) < 128 for ch in value)) or \
                 (t.kind != "string" and self.c_literal(t.kind, value) is not None)
        elif isinstance(typ, str) and is_array and (typ in self.structs or typ in self.ifaces):
            from .values import Array                     # a fixed array of structs or interface values, written out
            if isinstance(value, Array) and 1 <= value.rank <= (1 if typ in self.ifaces else MAX_RANK) and len(slot) <= 4:
                t = Type("interface" if typ in self.ifaces else "struct", value.rank, False, typ)
                ok = all(self.fill("g", typ, x) is not None for x in value.data)
            elif value is None and len(slot) > 4 and 1 <= slot[4] <= MAX_RANK:                 # allocatable, not allocated yet
                t, ok = Type("interface" if typ in self.ifaces else "struct", slot[4], False, typ), True
        elif isinstance(typ, str) and is_array and typ in (*CKINDS, "string"):       # an array of numbers, logicals or texts: fixed, or allocatable
            from .values import Array
            rank = slot[4] if len(slot) > 4 else (value.rank if isinstance(value, Array) else 0)
            if value is None and len(slot) > 4:
                t, ok = Type(typ, rank), 1 <= rank <= MAX_RANK       # allocatable, not allocated yet
            elif isinstance(value, Array) and 1 <= value.rank <= MAX_RANK:
                t = Type(typ, value.rank)
                ok = all((self.fill("g", typ, x) if typ == "string" else self.c_literal(typ, x)) is not None for x in value.data)
        g = (f"g{len(self.globals)}_{name}", t, value, name) if ok else None
        self.globals[key] = g
        return g

    @staticmethod
    def cell_for(x, kind):
        """The runtime's cell (a map's key or value) holding `x` of the kind `kind`, or None."""
        if kind == "string":
            return f"rt_ks(RT_LIT({c_string(x)}))" if isinstance(x, str) and all(0 < ord(ch) < 128 for ch in x) else None
        if kind in WHOLE:
            return f"rt_ki(INT64_C({int(x)}))" if isinstance(x, int) and not isinstance(x, bool) else None
        if kind in ("real", "real32"):
            return f"rt_vd({float(x)!r})" if isinstance(x, float) and x - x == 0 else None
        if kind == "complex":
            return f"rt_vz(rt_cx_mk({x.real!r}, {x.imag!r}))" if isinstance(x, complex) and x - x == 0 else None
        if kind == "logical":
            return f"rt_vb({'true' if x else 'false'})" if isinstance(x, bool) else None
        return None

    def entry_init(self, x, kind):
        """The value `x` of a module's map whose values are of the kind `kind`, as the program starts with it: a cell, or for a set
        or array the C statements that build it as `x` and those that free it; None when it holds something not handled."""
        if kind not in NESTED:
            return self.cell_for(x, kind)
        nt = self.nested_type(kind)
        cells = [self.cell_for(y, nt.args[0] if nt.kind == "set" else nt.kind) for y in x.data]
        if None in cells:
            return None
        name = "rt_map" if nt.kind == "set" else f"rt_{nt.kind}_arr"
        return f"{name} x = {{0}}; " + " ".join(self.global_init(("x", nt, x, "x")).split("\n    ")), \
            "rt_map_free(&x);" if nt.kind == "set" else f"rt_free_{nt.kind}(&x);"

    def global_init(self, g):
        cname, t, v, _ = g
        if v is LATE:
            return f"/* {cname}: see below */"
        if t.optional:
            return "\n    ".join(self.fill(cname, (t.name if t.kind in ("struct", "interface") else t.kind) + "?", v))
        if t.kind in COLLECTIONS:
            lines = [f"rt_map_reset(&{cname}, {KEYKINDS[t.args[0]]}, {VALKINDS[t.args[1]] if t.kind == 'map' else -1});"]
            for k, x in v.data.items():
                if t.kind == "map" and t.args[1] in NESTED:            # a set or array: built, copied into the map, freed
                    init, free = self.entry_init(x, t.args[1])
                    lines.append(f"{{ {init} rt_map_put(&{cname}, {self.cell_for(k, t.args[0])}, rt_vp(&x), 0); {free} }}")
                    continue
                val = self.cell_for(x, t.args[1]) if t.kind == "map" else "rt_ki(0)"
                lines.append(f"rt_map_put(&{cname}, {self.cell_for(k, t.args[0])}, {val}, 0);")
            return "\n    ".join(lines)
        if t.rank > 0 and (isrec(t) or t.kind == "string"):         # each element written out as Boreas has it
            if v is None:
                return f"/* {cname}: not allocated */"
            shape = list(v.shape) + [1] * (3 - len(v.shape))
            lines = [f"rt_alloc_{akind(t)}(&{cname}, {t.rank}, {shape[0]}, {shape[1]}, {shape[2]}, 0);"]
            for i, x in enumerate(v.data):
                place = f"{cname}.data[{i}]"
                if t.kind != "string" and self.deep[t.name]:
                    lines.append(f"rt_free_rec_{t.name}(&{place});")
                lines += self.fill(place, t.name if t.kind != "string" else "string", x)
            return "\n    ".join(lines)
        if t.rank > 0:
            if v is None:
                return f"/* {cname}: not allocated */"
            shape = list(v.shape) + [1] * (3 - len(v.shape))
            lines = [f"rt_alloc_{t.kind}(&{cname}, {t.rank}, {shape[0]}, {shape[1]}, {shape[2]}, 0);"]
            if v.data:
                items = ", ".join((f"{{{x.real!r}, {x.imag!r}}}" if t.kind == "complex" else self.c_literal(t.kind, x)) for x in v.data)
                lines.append(f"{{ static const {CSCALAR[t.kind]} init[] = {{{items}}}; memcpy({cname}.data, init, sizeof init); }}")
            return "\n    ".join(lines)
        if isrec(t):                                                # (the variable starts as zeros: nothing to free)
            return "\n    ".join(self.fill(cname, t.name, v))
        if t.kind == "string":
            return f"rt_str_set(&{cname}, RT_LIT({c_string(v)}), 0);"
        if t.kind == "file":
            return f"{cname} = NULL;"
        return f"{cname} = {self.c_literal(t.kind, v)};"

    def globals_code(self):
        out = []
        for g in self.globals.values():
            if g is not None:
                t = g[1]
                ct = "rt_map" if t.kind in COLLECTIONS else ctype(t)
                out.append(f"static {ct} {g[0]}{' = {0}' if t.optional or t.rank > 0 or t.kind == 'string' or isrec(t) or t.kind in COLLECTIONS else ''};")
        return out

    def check_structs(self):
        """The structs of the program: single numbers and logicals and other structs only (no functions, arrays or
        text in them yet). Fills `self.structs` and `self.rec_order` (fields before the structs that hold them)."""
        todo = self.module_items("structs")
        self.all_ifaces = self.module_items("interfaces")
        for name, r in todo.items():
            for fname, f in r.functions.items():
                self.methods[(name, fname)] = f
                self.cnames[id(f)] = f"f_{name}__{fname}"
            for fd in r.fields:
                if not isinstance(fd.type, str):                            # a map or set field: empty at first
                    if self.fcoll(fd) is None or fd.dims is not None or fd.allocatable or fd.init is not None:
                        self.refuse(f"field '{fd.name}' of struct '{name}' ({fd.type})", line=fd.line)
                    continue
                base = self.fbase(fd)
                iface = base in self.all_ifaces
                if fd.init is not None and (base in todo or iface or fd.dims is not None and base == "string") \
                        and not (iface and self.fopt(fd)) and not fd.allocatable:
                    if fd.dims is not None and not self.dims_ok(fd):
                        self.refuse(f"field '{fd.name}' of struct '{name}' ({fd.type}[])", line=fd.line)
                    value = self.fold_default(fd, r)              # a struct, interface value or text, or an array of them:
                    if value is None:                             # worked out now, written into the struct (fill)
                        self.refuse(f"the default of field '{fd.name}'", line=fd.line)
                    self.filled[id(fd)] = (name, fd, value)
                    continue
                if fd.allocatable and (self.fopt(fd) or not 1 <= len(fd.dims) <= MAX_RANK) or (base not in CKINDS and base != "string" and base not in todo and not iface):
                    self.refuse(f"field '{fd.name}' of struct '{name}' ({fd.type})", line=fd.line)
                if self.fopt(fd) and (iface or fd.dims is not None or fd.init is not None and self.fbase(fd) not in PLAIN_FIELD):
                    self.refuse(f"field '{fd.name}' of struct '{name}' ({fd.type})", line=fd.line)
                if fd.dims is not None and not fd.allocatable:  # a fixed-size array of numbers, structs or interface values
                    if not self.dims_ok(fd) or \
                            (fd.init is not None and (iface or fd.type in todo or fd.type == "string")):
                        self.refuse(f"field '{fd.name}' of struct '{name}' ({fd.type}[])", line=fd.line)
                if iface and fd.init is not None:
                    self.refuse(f"the default of field '{fd.name}'", line=fd.line)
                if fd.init is not None:
                    self.field_default(fd, todo, r)
        visiting = set()

        def visit(name):
            if name in self.structs:
                return
            if name in visiting:
                self.refuse(f"struct '{name}' inside itself", line=todo[name].line)
            visiting.add(name)
            for fd in todo[name].fields:
                if self.fbase(fd) in todo:
                    visit(self.fbase(fd))
            visiting.discard(name)
            self.structs[name] = todo[name]
            self.rec_order.append(name)
        for name in todo:
            visit(name)
        for name in self.rec_order:                                   # holds text, directly or in a struct it holds
            self.deep[name] = any(fd.allocatable or fd.type == "string" or self.fcoll(fd) is not None or self.deep.get(fd.type) for fd in self.structs[name].fields)

    def check_interfaces(self):
        """An interface value holds one of the structs that fit the interface (tagged by its place in the list); its functions
        are called by looking at the tag."""
        for name, idef in self.all_ifaces.items():
            self.ifaces[name] = idef
            self.deep[name] = True
            self.members[name] = [r for r in self.rec_order if not conformance(self.structs[r], idef)]
            for fname, f in idef.functions.items():
                self.cnames[id(f)] = f"iv_{name}__{fname}"
                rt = self.param_type(f.ret) if isinstance(f.ret, str) else None
                if isinstance(f.ret, ResultList):
                    self.multi_types(f)                          # (refuses what it cannot handle)
                elif f.ret is not None and (rt is None or (rt.rank != 0 and (rt.kind not in (*CKINDS, "string", "struct", "interface") or rt.optional))):
                    self.refuse(f"function '{fname}' of interface '{name}' returns {f.ret}", line=idef.line)
        for name in self.structs:                                # a struct that says it fits must (Boreas checks it too)
            for iname, _ in self.structs[name].implements:
                if iname not in self.ifaces:
                    self.refuse(f"struct '{name}' fits the unknown interface '{iname}'", line=self.structs[name].line)
        self.order_types()

    def uses_optional(self):
        """The types (number kinds, text and structs) of which an optional value is used anywhere in the program."""
        from .tree import walk as _walk
        bases = set()

        def note(typ):
            if isinstance(typ, str) and typ.endswith("?"):
                base = typ[:-1]
                if base in KINDS or base in ("string", "complex", "file") or base in self.structs:
                    bases.add(base)
        for r in self.structs.values():
            for fd in r.fields:
                note(fd.type)
        for scope in [self.linked.program_scope, *self.linked.scopes.values()]:      # module variables and constants
            for slot in (scope.consts.values() if scope is not None else ()):
                note(slot[0])
        ifuncs = [f for idef in self.all_ifaces.values() for f in idef.functions.values()]
        for f in [*all_functions(self), *ifuncs]:
            for typ in (f.ret.types if isinstance(f.ret, ResultList) else [f.ret]):     # (each of several results too)
                note(typ)
            for typ, _, _ in f.params:
                note(typ)
        own = {f.name for f in all_functions(self)}
        for f in [*all_functions(self), None]:
            for n in _walk(f.body if f else self.unit.program.body):
                if isinstance(n, Decl):
                    note(n.type)
                elif isinstance(n, Apply) and n.name in CONVERSIONS and n.name not in own:
                    bases.add(CONVERSIONS[n.name])
                elif isinstance(n, Apply) and n.name in ("read_line", "field") and n.name not in own:
                    bases.add("string")
                elif isinstance(n, Apply) and n.name == "try_open" and not n.bracket and n.name not in own:
                    bases.add("file")
                elif isinstance(n, Apply) and n.name == "get" and not n.bracket and n.name not in own:
                    gt = self.types.get(id(n))
                    if gt is not None and gt.optional and gt.kind in CELLS:
                        bases.add(gt.kind)
        return sorted(bases)

    def order_types(self):
        """Structs and interfaces in the order their C types can be written: a struct after the structs and interfaces its
        fields hold, an interface after the structs it can hold. A struct that holds an interface value it can itself be (a
        `scene` with a `figure` field that fits `figure`) would be a struct inside itself: refused."""
        deps = {}
        for name, r in self.structs.items():
            deps[name] = [self.ftype(fd) for fd in r.fields
                          if self.fbase(fd) in self.structs or self.fbase(fd) in self.ifaces or self.fopt(fd)]
        for name in self.ifaces:
            deps[name] = list(self.members[name])
        self.optionals = self.uses_optional()
        for base in self.optionals:                     # the type of an optional value of each kind of struct, number and text
            deps[OPT + base] = [base] if base in self.structs else []
        done, visiting = [], set()

        def visit(n):
            if n in done:
                return
            if n in visiting:
                self.refuse(f"'{n}' holds a value that can be itself", line=getattr((self.structs.get(n) or self.ifaces.get(n)), "line", None))
            visiting.add(n)
            for d in deps[n]:
                visit(d)
            visiting.discard(n)
            done.append(n)
        for n in deps:
            visit(n)
        self.type_order = done
        for n in done:                                           # owns text or an interface value; reaches an interface value
            if n in self.ifaces:
                self.deep[n] = self.has_iface[n] = True
            elif n.startswith(OPT):
                base = n[len(OPT):]
                self.deep[n] = base == "string" or bool(self.deep.get(base))
                self.has_iface[n] = bool(self.has_iface.get(base))
            else:
                fields = self.structs[n].fields
                self.deep[n] = any(fd.allocatable or self.fbase(fd) == "string" or self.fcoll(fd) is not None or self.deep.get(self.ftype(fd)) for fd in fields)
                self.has_iface[n] = any(self.fbase(fd) in self.ifaces or self.has_iface.get(self.ftype(fd)) for fd in fields)

    def iface_function(self, iname, fname):
        return self.ifaces[iname].functions.get(fname)

    def unpacked_callee(self, call):
        """The function of `(a, b) = x.f(...)`, when `x` is a struct or an interface value (not optional) that has `f`; else None."""
        if not (self.is_method_call(call) and not call.chain):
            return None
        bt = self.types.get(id(call.base))
        if bt is None or not bt.known or bt.rank != 0 or bt.optional:
            return None
        if bt.kind == "struct":
            return self.methods.get((bt.name, call.field))
        if bt.kind == "interface":
            return self.iface_function(bt.name, call.field)
        return None

    def folded_default(self, fd, rdef):
        """The default of field `fd` worked out now by the linker, when it is made only of literals, constants and
        built-in functions (so it gives the same value every time a struct is made): a list of C texts (one value, or one per
        element of an array field), or None."""
        from .values import PURE_BUILTINS, coerce, Array
        owner = self.linked.owner.get(id(rdef)) if rdef is not None else None
        if owner is None or not isinstance(fd.type, str) or fd.type not in (*KINDS, "string", "complex"):
            return None
        for n in walk(fd.init):
            k = type(n)
            if k in (Num, Bool, Str, Unary, Binary, ArrayLit, MatrixLit) or (k is Var and n.name in owner.consts and owner.consts[n.name][3] == "const" and id(owner.consts[n.name]) not in self.linked.late) \
                    or (k is Apply and not n.bracket and not n.chain and n.name in PURE_BUILTINS and n.name not in owner.funcs
                        and n.name not in owner.structs):
                continue
            return None
        saved, self.linked.scope = self.linked.scope, owner
        try:
            value = self.linked.eval(fd.init, dict(owner.consts))
            count = self.count_of(fd)
            if isinstance(value, Array):
                if tuple(value.shape) != self.shape_of(fd):
                    return None
                values = list(value.data)
            else:
                values = [value] * count
            values = [coerce(fd.type, x, "a default") for x in values]
        except Exception:
            return None
        finally:
            self.linked.scope = saved
        out = []
        for x in values:
            if fd.type == "logical" and x is True or x is False:
                out.append("true" if x else "false")
            elif fd.type == "string" and isinstance(x, str) and all(0 < ord(ch) < 128 for ch in x):
                out.append(f"rt_str_new({c_string(x)}, {len(x)}, 0)")
            elif fd.type == "int" and type(x) is int:
                out.append(f"INT64_C({x})")
            elif fd.type in ("int32", *SMALL) and isinstance(x, int):
                out.append(f"(({CSCALAR[fd.type]}){int(x)})")
            elif fd.type == "real" and type(x) is float and x == x and abs(x) < 1e300:
                out.append(repr(x))
            elif fd.type == "real32" and isinstance(x, float) and x == x and abs(x) <= 3.4028234663852886e38:
                out.append(f"((float){float(x)!r})")
            elif fd.type == "complex" and self.c_literal("complex", x) is not None:
                out.append(self.c_literal("complex", x))
            else:
                return None
        return out

    def fold_default(self, fd, rdef):
        """The linker's value of the default of field `fd`, when it is made only of literals, constants, built-in functions
        and structs (so it is the same every time a struct is made), else None."""
        from .values import PURE_BUILTINS
        owner = self.linked.owner.get(id(rdef)) if rdef is not None else None
        if owner is None:
            return None
        for n in walk(fd.init):
            k = type(n)
            if k in (Num, Bool, Str, Unary, Binary, ArrayLit, MatrixLit, NamedArg, Null) or (k is Var and n.name in owner.consts and owner.consts[n.name][3] == "const" and id(owner.consts[n.name]) not in self.linked.late) \
                    or (k is Apply and not n.bracket and not n.chain and n.name not in owner.funcs
                        and (n.name in PURE_BUILTINS or n.name in owner.structs)):
                continue
            return None
        saved, self.linked.scope = self.linked.scope, owner
        try:
            return self.linked.eval(fd.init, dict(owner.consts))
        except Exception:
            return None
        finally:
            self.linked.scope = saved

    def fill_field(self, rec, fd, value):
        """The C statements that set field `fd` of the struct `rec` (in its d_ function, not set before) to `value`, or None."""
        from .values import Array
        path = f"{rec}.m_{fd.name}"
        if fd.dims is None:
            return self.fill(path, fd.type, value)
        if fd.allocatable:                                     # an array of its own, as large as the value
            if not isinstance(value, Array) or not 1 <= len(value.shape) <= MAX_RANK:
                return None
            ak, extents = akind(self.field_type(fd)), [*value.shape, 1, 1][:3]
            out = [f"memset(&{path}, 0, sizeof {path});", f"rt_alloc_{ak}(&{path}, {len(value.shape)}, {', '.join(map(str, extents))}, 0);"]
            for i, x in enumerate(value.data):
                part = self.fill(f"{path}.data[{i}]", fd.type, x)
                if part is None:
                    return None
                out += [self.drop_default(fd.type, f"{path}.data[{i}]"), *part]
            return out
        if not isinstance(value, Array):                       # one value for every element
            value = Array(self.shape_of(fd), [value] * self.count_of(fd))
        if tuple(value.shape) != self.shape_of(fd):
            return None
        out = []
        for i, x in enumerate(value.data):
            part = self.fill(f"{path}[{i}]", fd.type, x)
            if part is None:
                return None
            out += part
        return out

    def fill(self, path, typ, x):
        """The C statements that set `path` (not set before) of type `typ` (a field's type) to the value `x` the linker found, or None
        when it is not one the compiler writes out."""
        from .values import Struct, NULL
        if typ.endswith("?"):
            if x is NULL or x is None:
                return [f"memset(&{path}, 0, sizeof {path});"]
            inner = self.fill(f"{path}.v", typ[:-1], x)
            return None if inner is None else [f"{path}.has = true;"] + inner
        if typ in CKINDS:
            lit = self.c_literal(typ, x)
            return None if lit is None else [f"{path} = {lit};"]
        if typ == "string":
            if not (isinstance(x, str) and all(0 < ord(ch) < 128 for ch in x)):
                return None
            return [f"{path} = rt_str_new({c_string(x)}, {len(x)}, 0);"]
        if typ in self.ifaces:
            if x is None or x is NULL:
                return [f"memset(&{path}, 0, sizeof {path});"]
            if not isinstance(x, Struct) or x.rdef.name not in self.members[typ]:
                return None
            inner = self.fill(f"{path}.u.m_{x.rdef.name}", x.rdef.name, x)
            return None if inner is None else [f"{path}.tag = {self.members[typ].index(x.rdef.name) + 1};"] + inner
        if typ in self.structs:
            if not isinstance(x, Struct) or x.rdef.name != typ:
                return None
            out = [f"memset(&{path}, 0, sizeof {path});"]
            for fd in self.structs[typ].fields:
                slot = x.fields.get(fd.name)
                if fd.allocatable and slot is not None and slot[1] is None:      # not allocated: zeroed above
                    continue
                if slot is None or not isinstance(fd.type, str):
                    return None
                part = self.fill_field(path, fd, slot[1])
                if part is None:
                    return None
                out += part
            return out
        return None

    def field_default(self, fd, todo, rdef=None):
        """The C text of the default of field `fd`: a literal of the field's own kind (or a whole number for a real), or a constant
        expression the linker works out here; for an array field a list of texts, one per element."""
        if self.fopt(fd):                                   # `int? :: limit = 10`: there, with the default (or absent: `= null`)
            if isinstance(fd.init, Null):
                return f"d_{self.ftype(fd)}()"
            inner = self.field_default(SimpleNamespace(name=fd.name, type=self.fbase(fd), init=fd.init, dims=None, line=fd.line, allocatable=False), todo, rdef)
            return f"((r_{self.ftype(fd)}){{true, {inner}}})"
        if not isinstance(fd.init, (ArrayLit, MatrixLit)):
            try:
                return self.literal_default(fd)
            except NotCompiled:
                pass
        folded = self.folded_default(fd, rdef)
        if folded is None:
            self.refuse(f"the default of field '{fd.name}'", line=fd.line)
        return folded if fd.dims else folded[0]

    def literal_default(self, fd):
        e = fd.init
        if fd.type == "string":
            if not isinstance(e, Str) or not all(0 < ord(ch) < 128 for ch in e.value):
                self.refuse(f"the default of field '{fd.name}'", line=fd.line)
            return f"rt_str_new({c_string(e.value)}, {len(e.value)}, 0)"
        neg = False
        if isinstance(e, Unary) and e.op == "-" and isinstance(e.operand if hasattr(e, "operand") else None, Num):
            neg, e = True, e.operand
        if isinstance(e, Bool) and fd.type == "logical":
            return "true" if e.value else "false"
        if not isinstance(e, Num) or isinstance(e.value, bool):
            self.refuse(f"the default of field '{fd.name}'", line=fd.line)
        v = -e.value if neg else e.value
        if isinstance(v, int):
            if fd.type == "int" and -2 ** 63 < v < 2 ** 63:
                return f"INT64_C({v})"
            if fd.type in ("int32", *SMALL) and INT_RANGE[fd.type][0] <= v <= INT_RANGE[fd.type][1]:
                return f"(({CSCALAR[fd.type]}){v})"
            if fd.type == "real" and abs(v) < 2 ** 53:
                return f"{float(v)!r}"
            if fd.type == "real32" and abs(v) < 2 ** 24:
                return f"{float(v)!r}f"
        elif fd.type == "real" and v == v and abs(v) < 1e300:
            return repr(v)
        elif fd.type == "real32" and abs(v) <= 3.4028234663852886e38:       # rounded to single precision, as Boreas does
            return f"((float){v!r})"
        self.refuse(f"the default of field '{fd.name}'", line=fd.line)

    def supported(self, t, what, node=None):
        if t is None or not t.known or t.kind not in CKINDS or not 0 <= t.rank <= MAX_RANK:
            self.refuse(what if t is not None and t.known else f"an expression of unknown type", node)

    def check(self):
        u = self.unit
        if u.program is None:
            self.refuse("a file without a program")
        self.check_structs()
        self.check_interfaces()
        for name, fd, value in self.filled.values():
            if self.fill_field("r", fd, value) is None:
                self.refuse(f"the default of field '{fd.name}'", line=fd.line)
        if self.checker.errors:
            line, _, message, _ = self.checker.errors[0]
            raise NotCompiled(f"the program has a type error ({message})", line)
        for f in u.functions.values():
            self.cnames[id(f)] = f_name(f.name)
        for mod in u.modules.values():
            for f in mod.functions.values():
                self.cnames[id(f)] = f"f_{mod.name}__{f.name}"
        for k, s in enumerate(self.linked.starters):
            self.cnames[id(s.func)] = f"start{k}_{s.func.name}"
        for f in all_functions(self):
            if isinstance(f.ret, ResultList):
                self.multi_types(f)                      # (refuses what it cannot handle)
            elif f.ret is not None:
                rt = self.param_type(f.ret)
                structs = rt is not None and isrec(rt) and rt.rank >= 1 and not rt.optional       # (an array of structs or interface values)
                if id(f) in self.started:                # (a module variable can be of a few more types than a function gives back)
                    if self.result_type(f) is None:
                        self.refuse(f"the module variable '{f.name}' ({f.ret})", f.body[0])
                    continue
                if rt is None or (rt.rank != 0 and not structs and (rt.kind not in (*CKINDS, "string") or rt.optional or not isinstance(f.ret, str))):
                    self.refuse(f"function '{f.name}' returns {f.ret if isinstance(f.ret, str) else str(f.ret) if isinstance(f.ret, (MapType, SetType)) else 'several values'}")
            for typ, name, intent in f.params:
                pt = self.param_type(typ)
                if pt is None:
                    self.refuse(f"parameter '{name}' of '{f.name}' ({typ if isinstance(typ, str) else 'a procedure'})")
                if intent in ("out", "inout") and f.ret is not None:
                    self.refuse(f"{intent} parameter '{name}' of the function '{f.name}'")
                if intent == "out" and pt.kind == "struct" and pt.rank == 0:
                    if not self.out_struct_ok(pt.name):
                        self.refuse(f"out parameter '{name}' of '{f.name}' (a struct with a field that is a struct, or an array without a default)")
                    if any(f is m for m in self.methods.values()):
                        self.refuse(f"out parameter '{name}' of a struct's function '{f.name}'")
                    self.check_out_struct_uses(f, name, pt.name)
                if pt.kind == "file" and intent != "in":
                    self.refuse(f"{intent} parameter '{name}' of '{f.name}' ({'a file' if pt.kind == 'file' else 'an array of texts'})")
        for f in [*all_functions(self), None]:
            self.set_scope(f)
            if f is not None:
                for typ, _, _ in f.params:
                    if isinstance(typ, str):
                        self.visible(typ, None)
                if isinstance(f.ret, str):
                    self.visible(f.ret, None)
            self.check_body((f.body if f else u.program.body), f)

    def proc_type(self, ptype):
        """The Type of a procedure parameter: the number of its signature; None when a type in it is not handled (a procedure
        taking a procedure, a result that is not a number, array, map, set or struct, or several results that a function could not give)."""
        pf = ProcFn("", ptype)
        for typ, _, intent in pf.params:
            t = self.param_type(typ)
            if t is None or t.kind == "proc":
                return None
        if pf.ret is not None:
            if isinstance(pf.ret, ResultList):
                if not all(isinstance(x, str) and self.param_type(x) is not None and self.result_member_ok(self.param_type(x))
                           for x in pf.ret.types):
                    return None
            else:
                rt = self.param_type(pf.ret)
                if rt is None or rt.kind == "proc" or (rt.rank != 0 and (rt.kind not in (*CKINDS, "string", "struct") or rt.optional)):
                    return None
        if ptype not in self.procs:
            self.procs[ptype] = len(self.procs)
        return Type("proc", 0, False, f"pt{self.procs[ptype]}")

    @staticmethod
    def result_member_ok(t):
        """One of several results: a number, logical, text, struct or optional one of these, an interface value, a map or set, or
        an array of numbers, logicals, texts, structs or interface values (as a single result may be)."""
        if t.rank != 0:
            return t.kind in (*CKINDS, "string", "struct", "interface") and not t.optional
        return t.kind in (*CKINDS, "string", "struct", "interface", *COLLECTIONS)

    def res_name(self, f):
        """The C struct several results come back in: named by their types, so any two functions that agree on them share one."""
        return "res_" + "_".join(skind(t) if t.rank == 0 else f"{akind(t)}{t.rank}" for t in self.multi_types(f))

    def result_type(self, f):
        """The Type of what `f` gives back (one value), or None."""
        return Type("file", 0, True) if f.ret == "file?" and id(f) in self.started else self.param_type(f.ret)

    def ret_ctype(self, f):
        """The C type a procedure gives back."""
        if f.ret is None:
            return "void"
        if isinstance(f.ret, ResultList):
            return self.res_name(f)
        rt = self.result_type(f)
        return f"rt_{akind(rt)}_arr" if rt.rank != 0 else cscalar(rt)

    def callee_text(self, f):
        """The C text that calls `f` (a procedure parameter is called through its pointer)."""
        return f"{self.vars[f.name][1]}.fn" if isinstance(f, ProcFn) else self.cnames[id(f)]

    def callee_label(self, f):
        """The name a call reports (C text): the callee's own, which for a procedure parameter is only known at run time."""
        return f"{self.vars[f.name][1]}.name" if isinstance(f, ProcFn) else c_string(f.name)

    def multi_types(self, f):
        """The Types of the results of `f` (`-> (int :: q, real :: r)`): single numbers and logicals, in a function that is not a
        struct's or interface's."""
        out = []
        for t in f.ret.types:
            pt = self.param_type(t)
            if pt is None or not self.result_member_ok(pt):
                self.refuse(f"function '{f.name}' returns several values ({f.ret})")
            out.append(pt)
        return out

    def param_type(self, typ):
        """The Type of a parameter or result written `real`, `int[]`, `real[,]`, or None when it is not handled."""
        from .types import parse
        if isinstance(typ, ProcType):
            return self.proc_type(typ)
        if isinstance(typ, (MapType, SetType)):
            t = parse(typ)
            return t if self.coll_ok(t) else None
        if not isinstance(typ, str):
            return None
        if typ in self.structs:
            return Type("struct", 0, False, typ)
        if typ in self.ifaces:
            return Type("interface", 0, False, typ)
        for rank in range(1, MAX_RANK + 1):
            tail = "[" + "," * (rank - 1) + "]"
            base = typ[:-len(tail)] if typ.endswith(tail) else None
            if base in self.structs or base in self.ifaces:
                return Type("struct" if base in self.structs else "interface", rank, False, base)
        if typ.endswith("?") and typ[:-1] in self.structs:                  # an optional struct
            return Type("struct", 0, True, typ[:-1])
        t = parse(typ, None)
        if t.known and t.kind == "string" and t.rank == 0:
            return t
        if t.known and t.kind == "file" and t.rank == 0 and not t.optional:
            return t
        if t.known and t.kind == "string" and 1 <= t.rank <= MAX_RANK and not t.optional:       # an array of texts
            return t
        if t.known and t.optional:
            return t if (t.kind in KINDS or t.kind == "complex") and t.rank == 0 else None
        if not t.known or t.kind not in CKINDS or not 0 <= t.rank <= MAX_RANK:
            return None
        return t

    def check_select(self, subject, groups, node):
        """`select case`: the subject is a whole number, text or logical; every case value is a literal of that kind (a range of
        whole numbers or text, or one logical), as anything else is checked by Boreas when the select runs."""
        t = self.types.get(id(subject))
        if t is None or t.rank != 0 or t.kind not in (*WHOLE, "string", "logical"):
            self.refuse("a select case on anything but a whole number, text or logical", node)
        want = {"int": int, "int32": int, "int8": int, "int16": int, "string": str, "logical": bool}[t.kind]
        entries, dynamic = [], False
        for values in groups:
            for item in values or ():
                parts = [item.lo, item.hi] if isinstance(item, Slice) else [item]
                if isinstance(item, Slice) and (item.step is not None or t.kind == "logical"):
                    self.refuse("a range with a step, or of logicals, in a select case", node)
                got = []
                for x in parts:
                    if x is None:
                        got.append(None)
                        continue
                    v = self.case_val(x, node)
                    if v is NOT_LITERAL or (type(v) is not want and not (want is int and isinstance(v, int) and not isinstance(v, bool)))\
                            or (want is str and not all(0 < ord(ch) < 128 for ch in v)):
                        self.refuse("a case value that is not a literal or a constant of the selector's kind", node)
                    dynamic = dynamic or literal_value(x) is NOT_LITERAL
                    self.case_values[id(x)] = v
                    got.append(v)
                lo, hi = (got[0], got[0]) if not isinstance(item, Slice) else (got[0], got[1])
                entries.append((lo, hi, not isinstance(item, Slice)))
        if dynamic:        # Boreas checks the values each time the select runs (a constant has a value only then)
            from .parser import check_overlap, show_range
            from .lexer import LangError
            try:
                for lo, hi, point in entries:
                    if lo is not None and hi is not None and lo > hi:
                        raise LangError(f"line 0: the range {show_range(lo, hi, False)} is empty")
                check_overlap(entries, 0)
            except LangError as err:
                self.case_errors[id(node)] = str(err).split(": ", 1)[1]

    def case_val(self, x, node):
        """The value of a case value: a literal, or the name of a constant (a local one, or a module's)."""
        v = literal_value(x)
        if v is not NOT_LITERAL or not isinstance(x, Var):
            return v
        if x.name in self.locals_of_body:
            decls = [d for d in statements_in(self.current_body) if isinstance(d, Decl)]
            seen = declared_before(self.current_body, node, x.name)
            known = self.linked.known_value(x.name, [seen] if seen is not None else [d for d in decls if d.name == x.name], decls, self.scope, self.locals_of_body)
            return known[0] if known is not None and isinstance(known[0], (int, float, str, bool)) else NOT_LITERAL
        slot = self.scope.consts.get(x.name) if self.scope is not None else None
        if slot is not None and slot[3] == "const" and id(slot) not in self.linked.late and not slot[2] and isinstance(slot[1], (int, float, str, bool)):
            return slot[1]
        return NOT_LITERAL

    def check_type_subject(self, subject, node):
        """What a select type or `is` looks at: an interface or struct value (a variable, an element, a function's result,
        ...; a computed one is freed once its case has made the copy). A struct's case is known here; a value that is
        neither (a number, a text, an array) is Boreas's error when the program gets there."""
        t = self.types.get(id(subject))
        if t is not None and self.not_a_struct(t):
            if isinstance(node, IsType) and node.var:
                self.refuse("an `is ... as` on a value that is not a struct", node)
            if isinstance(subject, Var) and subject.name in self.out_param_names(self.cur_fn):  # (unassigned, it is another message)
                self.refuse("a select type or `is` on an out parameter that is not a struct", node)
            return
        if t is None or t.kind not in ("interface", "struct") or t.rank != 0 or t.optional:
            self.refuse("a select type or `is` on anything but an interface or struct value", node)

    @staticmethod
    def not_a_struct(t):
        """The name Boreas gives a value of the type `t` that select type and `is` cannot look at, or None."""
        if t.optional:
            return None
        if t.rank > 0:
            return "array" if t.kind in (*KINDS, "string", "complex") else None
        return t.kind if t.kind in (*KINDS, "string", "complex") else None

    def check_type_name(self, name, node):
        if name not in self.structs and name not in self.ifaces:
            self.refuse(f"a select type or `is` naming '{name}'", node)
        self.visible(name, node)

    def check_select_type(self, s):
        self.check_type_subject(s.subject, s)
        names = [c.values for c in s.cases]
        if None not in names or s.var is None:
            self.refuse("a select type without `case default` or without `as`", s)
        for c in s.cases:
            if c.values is not None:
                self.check_type_name(c.values, c)

    def check_type_test(self, e):
        self.check_type_subject(e.subject, e)
        self.check_type_name(e.type, e)

    def check_body(self, body, f):
        self.current_body = body
        self.cur_fn = f
        self.locals_of_body = {p[1] for p in f.params} if f is not None else set()
        self.locals_of_body |= {d.name for d in statements_in(body) if isinstance(d, Decl)}
        self.opt_ok = set()                                    # the nodes that may be an optional value (what is done with it is handled)
        self.coll_ok_nodes = set()                             # the nodes that may be a map or set (what is done with it is handled)
        self.vtypes = {}                                       # the type of each parameter and declared variable (None: not handled)
        if f is not None:
            for typ, pname, _ in f.params:
                self.vtypes[pname] = self.param_type(typ)
        for d in statements_in(body):
            if isinstance(d, Decl) and d.name not in self.vtypes:
                self.vtypes[d.name] = self.decl_type(d)
        self.module_colls = {}                                  # the maps and sets this procedure sees from a module, by name
        if self.scope is not None:
            for n, slot in self.scope.consts.items():
                if n not in self.locals_of_body and isinstance(slot[0], (MapType, SetType)):
                    g = self.global_for(n, slot)
                    if g is not None:
                        self.module_colls[n] = g[1]
                        self.vtypes[n] = g[1]
        self.typevars = {n.var for n in walk(body) if isinstance(n, SelectType) and n.var} | \
                        {n.var for n in walk(body) if isinstance(n, IsType) and n.var}
        self.allocs = self.allocs_of(body, f)
        self.fixed_arrays = {d.name for d in statements_in(body) if isinstance(d, Decl) and d.dims is not None and not d.allocatable
                             and all(isinstance(x, Num) and type(x.value) is int and x.value >= 1 for x in d.dims)}
        self.skip = {id(x) for d in statements_in(body) if isinstance(d, Decl) and d.allocatable for x in d.dims}
        strings = ()
        fixed = {name for typ, name, intent in f.params if intent == "in"} if f is not None else set()
        fixed |= {d.name for d in statements_in(body) if isinstance(d, Decl) and d.const}
        self.fixed_names = fixed
        for s in statements_in(body):
            kind = type(s)
            if kind is Return:
                if f is None or (s.value is None) != (f.ret is None):
                    self.refuse("a return that does not match its procedure", s)
                if f is not None and id(f) in self.started:      # (the variable itself: see st_return)
                    self.opt_ok.add(id(s.value))
                    self.coll_ok_nodes.add(id(s.value))
                    continue
                if s.value is None:                              # a plain `return` in a subroutine
                    continue
                if isinstance(f.ret, (MapType, SetType)):          # a map or set: a variable (copied out) or a literal
                    rt = self.param_type(f.ret)
                    if rt is None:
                        self.refuse("a return of a map or set of a kind not handled", s)
                    self.check_coll_value(s.value, rt, s, True)
                    continue
                if not isinstance(f.ret, str):
                    self.refuse("a return of several values", s)
                self.check_result(s.value, f.ret, s)
                continue
            if kind is Do and s.var in fixed:
                self.refuse(f"a loop over the constant or parameter '{s.var}'", s)
            if kind is If:
                for cond, _ in s.branches:
                    self.may_be_null(cond, NULL_CONDITION)
            if kind is DoWhile:
                self.may_be_null(s.cond, NULL_CONDITION)
            if kind is Do:                                     # (all three worked out first, then checked: see st_do)
                self.opt_ok.update(id(p) for p in (s.lo, s.hi, s.step) if p is not None)
            if kind in (If, Do, DoWhile, Stop, Exit, Cycle, Comment, Break):
                continue
            if kind is SelectType:
                self.check_select_type(s)
                continue
            if kind is Select:
                self.may_be_null(s.subject, NULL_SELECT)
                self.check_select(s.subject, [c.values for c in s.cases], s)
                continue
            if kind is Allocate:
                for d in s.dims:                                  # allocate a[k] with `k` optional: it must hold a value
                    self.may_be_null(d, "array extents must be non-negative integers")
            if kind in (Allocate, Deallocate) and s.place is not None:
                name = self.field_root(s.place, s)
                if not self.growing(s.place):
                    self.refuse(f"'{s.place.field}' is not an allocatable array", s)
                if self.dotted(s.place) is None or name in fixed:
                    self.refuse(f"an allocation of a field of the parameter '{name}'", s)
                continue
            if kind in (Allocate, Deallocate):
                if s.name not in self.allocs_of(body, f):
                    self.refuse(f"'{s.name}' is not an allocatable array", s)
                continue
            if kind is Decl:
                if f is not None and s.name in {p[1] for p in f.params}:
                    self.refuse(f"a declaration of the parameter '{s.name}'", s)
                t = self.decl_type(s)
                if t is None:
                    what = "allocatable " if s.allocatable else ""
                    self.refuse(f"the declaration of '{s.name}' ({what}{s.type})", s)
                if self.vars_type(s.name, body, f) != t:         # (the checker and the C keep one type a name)
                    self.refuse(f"two variables called '{s.name}' of different types", s)      # (a mistake before running)
                if isinstance(s.type, str):
                    self.visible(s.type, s)
                if s.name in self.scope.consts:                  # a module constant or variable of that name is already declared
                    self.refuse(f"a declaration of '{s.name}', a name imported here", s)
                if t.kind in COLLECTIONS:
                    if s.init is not None:
                        self.check_coll_value(s.init, t, s, True)
                    continue
                if s.init is not None and t.rank in (1, 2) and not t.optional and not isrec(t):
                    self.opt_literal(s.init, t.kind)              # int[2] :: a = [k, 1]
                if s.init is not None:
                    self.opt_ok.add(id(s.init))
                if t.optional and s.init is not None:
                    self.check_store(s.init, t, s)
                elif isrec(t) and s.init is not None:
                    self.same_struct(s.init, s.type, s, t.rank)
                elif s.init is not None and self.is_optional_value(s.init):
                    it = self.types[id(s.init)]
                    if t.rank > 0 and it.optional and it.rank == 0 and it.kind in self.FITS.get(t.kind, ()):   # it must hold a value
                        self.may_be_null(s.init, f"cannot assign null to {t.kind} (declare it '{t.kind}?' to allow null)")
                    elif t.rank > 0:
                        self.refuse("an array given a value that may be absent", s)
                    else:
                        self.check_store(s.init, t, s)
            elif kind is Assign:
                self.check_assign(s, fixed, body, f)
            elif kind is ReturnMany:
                if f is None or not isinstance(f.ret, ResultList):
                    self.refuse("a return of several values where the function does not give several", s)
                types = self.multi_types(f)
                if len(s.values) != len(types):
                    self.refuse("a return with the wrong number of values", s)
                for v, typ in zip(s.values, f.ret.types):
                    if not isinstance(typ, str):                  # a map or set
                        self.check_coll_value(v, self.param_type(typ), s, True)
                        continue
                    self.check_result(v, typ, s, many=True)
            elif kind is MultiAssign:
                self.check_multi(s, fixed, body, f)
            elif kind is Close:
                self.check_file_arg(s.file, "close", s)
            elif kind is Print:
                if s.to is not None:
                    self.check_file_arg(s.to, "write", s)
                self.opt_ok.update(id(a) for a in s.args)
                for a in s.args:
                    if self.nested_get(a):                        # println(get(m, k)): the set or array, or null
                        self.got_alone(a)
                    self.opt_literal(a, "print")                  # println([k, 1]): an absent item shows as null
                    if isinstance(a, CollLit) and self.types.get(id(a)) is not None and self.types[id(a)].known:     # println({"a": 1}): built as written
                        self.check_coll_value(a, self.types[id(a)], s)
                self.coll_ok_nodes.update(id(a) for a in s.args if self.types.get(id(a)) is not None and self.types[id(a)].kind in COLLECTIONS)
            elif kind is DoEach:
                self.check_doeach(s)
            elif kind is Where:
                self.check_where(s, fixed, body, f)
            elif kind is Call and self.is_coll_call(s):
                self.check_coll_call(s)
            elif kind is Call and s.receiver is None and s.name == "seed" and self.fn(s.name) is None:       # the built-in one
                t = self.types.get(id(s.args[0])) if len(s.args) == 1 else None
                if t is None or t.kind not in WHOLE or t.rank != 0 or t.optional:
                    self.refuse("seed of anything but a whole number", s)
                self.seed_calls.add(id(s))
            elif kind is Call:
                callee, args = self.call_target(s)          # (not `f`: that is the procedure this body belongs to)
                if callee is None:
                    self.refuse(f"the call of '{s.name}'", s)
                if mark_problem(callee, s):
                    self.refuse(f"a call of '{s.name}' that cannot be made", s)
                self.opt_ok.update(id(a) for a in args)
                self.check_aliasing(s, fixed)
            else:
                self.refuse(f"a {kind.__name__} statement", s)
        for node in walk(body):
            self.check_expr(node, strings)

    def check_file_arg(self, e, what, node):
        """The file a `close`, `write` or `writeln` names: a plain `file` value."""
        t = self.types.get(id(e))
        if t is None or t.kind != "file" or t.rank != 0 or t.optional:
            self.refuse(f"{what} of anything but a file", node)

    def default_mask(self, rn):
        """The fields of struct `rn` that have a default, as the bits of a whole number (field i is bit i)."""
        return sum(1 << i for i, fd in enumerate(self.structs[rn].fields) if fd.init is not None)

    def check_out_struct_uses(self, f, pname, rn):
        """An `out` struct starts with only the fields that have defaults given: the procedure may assign a field (`@p.x = v`), read
        one (checked when it runs) or assign the whole struct (`@p = ...`), and do nothing else with it. A field that is a
        struct with no default is tracked through its own fields (`@p.home.city = c`, `p.home.city`): it may be assigned
        whole, but not read whole; going through any other field (`p.spot.x`, `s.shape.area()`) is refused, since
        Boreas's message for a field with no value yet differs there."""
        leaves = self.out_leaves(rn)
        nodes = {p[:k] for p, _, _ in leaves for k in range(1, len(p))}      # the fields tracked through their own
        whole = {p for p, _, _ in leaves if len(p) == 1 and self.out_whole_leaf(rn, p[0])}   # structs always holding a value

        def bits(path):
            return sum(1 << i for i, (p, _, _) in enumerate(leaves) if p[:len(path)] == path or path[:len(p)] == p)
        # The leaves surely assigned before each statement of the body runs: those with a default, then each assignment
        # in an earlier statement of the body itself (not one inside an `if` or a loop) of a field, or of the whole struct.
        done, before = self.out_start_mask(rn), {}
        for s in f.body:
            for n in walk(s):
                before[id(n)] = done
            if isinstance(s, Assign) and isinstance(s.target, Var) and s.target.name == pname:
                done = (1 << len(leaves)) - 1
            elif isinstance(s, Assign) and isinstance(s.target, FieldAccess) and s.target.args is None:
                op = self.out_path(s.target, {pname})
                if op is not None:
                    done |= bits(op[1])
        allowed, targets = set(), set()
        for n in walk(f.body):
            if isinstance(n, FieldAccess) and isinstance(n.base, Var) and n.base.name == pname and (n.args is None or n.bracket) and not n.chain:
                allowed.add(id(n.base))
            elif isinstance(n, Assign) and isinstance(n.target, Var) and n.target.name == pname and n.update:
                allowed.add(id(n.target))
            if isinstance(n, Assign) and isinstance(n.target, FieldAccess):
                targets.add(id(n.target))
        for n in walk(f.body):
            through = n.base if isinstance(n, FieldAccess) else getattr(n, "receiver", None) if isinstance(n, Call) else None
            op = self.out_path(through, {pname}) if isinstance(through, FieldAccess) else None
            if op is not None and op[1] in nodes and isinstance(n, FieldAccess) and through.args is None:
                pass                                                      # `p.home.city`: home is tracked through its fields
            elif (op is not None and op[1][:1] in {(w,) for (w,) in whole} and isinstance(n, FieldAccess)
                  and through.args is None and self.out_path(n, {pname}) is not None):
                pass                                                      # `p.fin.y`: fin has a default, so a whole value
            elif isinstance(through, FieldAccess) and self.root_name(through) == pname:
                # `p.spot.x`, `s.shape.area()`, `call @s.shape.grow(2)`: the field may have no value yet
                self.refuse(f"a field or function of a field of the out struct '{pname}' of '{f.name}'", n)
            op = self.out_path(n, {pname}) if isinstance(n, FieldAccess) else None
            if op is not None and op[1] in nodes and id(n) not in targets and not any(
                    isinstance(m, FieldAccess) and m.base is n for m in walk(f.body)) and (
                    bits(op[1]) & ~before.get(id(n), 0)):
                # `p.home` read whole is allowed only once each of its leaves is surely assigned: Boreas lets a
                # copy carry the fields with no value yet along, which the compiled struct cannot
                self.refuse(f"the field '{pname}.{'.'.join(op[1])}' of the out struct '{pname}' of '{f.name}' used as a whole", n)
            if isinstance(n, (Var, Apply, Call)) and getattr(n, "name", None) == pname and id(n) not in allowed:
                self.refuse(f"the out struct '{pname}' of '{f.name}' used as a whole (only its fields, or `@{pname} = ...`)", n)
            if isinstance(n, Decl) and n.name == pname:
                self.refuse(f"a declaration of '{pname}', a parameter", n)

    def out_whole_leaf(self, rn, name):
        """Whether the field `name` of the out struct `rn` is a leaf that is a struct always holding a whole value: a
        struct (not an optional one) with a default."""
        fd = next(fd for fd in self.structs[rn].fields if fd.name == name)
        return (fd.dims is None and not fd.allocatable and fd.init is not None and not self.fopt(fd)
                and self.fbase(fd) in self.structs and self.fcoll(fd) is None)

    def plain_struct_ok(self, name):
        """A struct of only single numbers, logicals and texts."""
        r = self.structs.get(name)
        return r is not None and 0 < len(r.fields) <= 64 and all(
            fd.dims is None and not fd.allocatable and fd.type in PLAIN_FIELD for fd in r.fields)

    def out_struct_ok(self, name):
        """A struct that can be passed as `out`. Each of its leaves (see `out_leaves`) has a flag for being assigned, so each
        must start either with no value (a single number, logical or text, or an optional one, or an optional struct), or as
        Boreas's blank struct has it from the start: a default given, an empty map or set, or an interface left empty.
        A field that is a struct with no default is not a leaf: its own fields are, as Boreas tracks them."""
        leaves = self.out_leaves(name)
        return leaves is not None and 0 < len(leaves) <= 64

    def out_expands(self, fd):
        """Whether the field `fd` of an out struct is tracked through its own fields: a plain struct with no default."""
        return (fd.dims is None and not fd.allocatable and fd.init is None and not self.fopt(fd)
                and self.fbase(fd) in self.structs and self.fcoll(fd) is None)

    def out_leaves(self, name, seen=()):
        """The leaves of the out struct `name`, depth first in field order (the order Boreas checks them in): a list
        of (path of field names, starts assigned, may be missing); None when some field cannot be tracked."""
        r = self.structs.get(name)
        if r is None or name in seen or not r.fields:
            return None
        out = []
        for fd in r.fields:
            if fd.allocatable or self.fcoll(fd) is not None or self.fbase(fd) in self.ifaces:     # never missing
                out.append(((fd.name,), True, False))
                continue
            if self.out_expands(fd):
                inner = self.out_leaves(self.fbase(fd), (*seen, name))
                if inner is None:
                    return None
                out.extend(((fd.name, *p), st, miss) for p, st, miss in inner)
                continue
            if fd.dims is not None:
                if self.fbase(fd) not in (*CKINDS, "string") or self.fopt(fd):
                    return None
                if fd.init is None and self.count_of(fd) == 0:       # nothing in it to assign
                    out.append(((fd.name,), True, False))
                    continue
            elif not (self.fbase(fd) in PLAIN_FIELD or self.fopt(fd) and self.fbase(fd) in self.structs or fd.init is not None):
                return None
            out.append(((fd.name,), fd.init is not None, fd.init is None))
        return out

    def out_arrays(self, rn):
        """The array fields of the out struct `rn` that start with no values: {path: (leaf, where its words start, elements)}, and how
        many words the flags of `rn` take (see rt_out_set: the leaves' bits, then for each such array a count and a bit per element)."""
        out, at = {}, 1
        for i, (path, start, _) in enumerate(self.out_leaves(rn)):
            fields, fd = self.structs[rn].fields, None
            for name in path:
                fd = next(x for x in fields if x.name == name)
                fields = self.structs[self.fbase(fd)].fields if self.fbase(fd) in self.structs else ()
            if fd.dims is not None and not start:
                out[path] = (i, at, self.count_of(fd))
                at += 1 + (self.count_of(fd) + 63) // 64
        return out, at

    def out_array(self, e):
        """(out struct parameter, leaf, first word, elements) when `e` is an array field of an out struct that starts with no values
        (whole, or part of it), else None."""
        op = self.out_path(e)
        found = self.out_arrays(self.out_recs[op[0]])[0].get(op[1]) if op is not None else None
        return None if found is None else (op[0], *found)

    def out_start_mask(self, rn):
        """The leaves of an `out` struct `rn` that count as assigned when the call starts: those with a default, the maps
        and sets (they start empty) and the interfaces (they may be left empty)."""
        return sum(1 << i for i, (_, st, _) in enumerate(self.out_leaves(rn)) if st)

    def out_path(self, e, recs=None):
        """(out struct parameter, path of field names) for a plain chain of fields `q.a.b` of an out struct (the last may
        be subscripted); else None."""
        names, first = [], True
        while isinstance(e, FieldAccess):
            if e.chain or (e.args is not None and not first) or self.is_method_call(e):
                return None
            names.append(e.field)
            e, first = e.base, False
        if isinstance(e, Var) and e.name in (self.out_recs if recs is None else recs) and names:
            return e.name, tuple(reversed(names))
        return None

    def out_read_check(self, e):
        """Before reading the field `e`: when it is a field of an out struct, stop if a leaf it covers has no value yet."""
        op = self.out_path(e)
        arr = self.out_array(e) if op is not None and e.args is not None else None
        if arr is not None:                              # one element (its place has just been worked out)
            self.emit(f'if (!rt_out_has(set_{arr[0]}, {arr[1]}, {arr[2]}, {self.last_offset})) rt_fail({self.line}, '
                      f'"field \'{self.dotted(e)}\' is used before it is assigned");')
        elif op is not None:
            self.emit(f'if ((*set_{op[0]} & UINT64_C({self.out_bits(*op)})) != UINT64_C({self.out_bits(*op)})) rt_fail({self.line}, '
                      f'"field \'{self.dotted(e)}\' is used before it is assigned");')

    def out_mark(self, target):
        """After assigning the field `target`: when it is a field of an out struct, the leaves it covers have values."""
        op = self.out_path(target)
        arr = self.out_array(target) if op is not None and target.args is not None else None
        if arr is not None:
            self.emit(f"rt_out_set(set_{arr[0]}, {arr[1]}, {arr[2]}, {self.last_offset}, {arr[3]});")
        elif op is not None:
            self.emit(f"*set_{op[0]} |= UINT64_C({self.out_bits(*op)});")

    def out_bits(self, pname, path):
        """The bits of the leaves of the out struct `pname` under the field path `path` (or the one leaf it goes through)."""
        leaves = self.out_leaves(self.out_recs[pname])
        return sum(1 << i for i, (p, _, _) in enumerate(leaves) if p[:len(path)] == path or path[:len(p)] == p)

    @staticmethod
    def out_param_names(f):
        return {n for _, n, i in f.params if i == "out"} if f is not None else set()

    def check_multi(self, s, fixed, body, f):
        """`(q, @r, _) = f(x)`: a call of a function that gives back several numbers, each result then assigned like a single one."""
        call = s.value
        callee, nodes = self.unpacked_callee(call), None
        if callee is None and not (isinstance(call, Apply) and not call.bracket and not call.chain and self.fn(call.name) is not None
                                   and (call.name not in self.locals_of_body or isinstance(self.fn(call.name), ProcFn))):
            self.refuse("an unpacking of anything but a call of a function", s)
        if callee is None:
            callee, nodes = self.fn(call.name), call.args
        else:                                            # a struct's (or an interface value's) function: the struct goes first
            nodes = [call.base] + list(call.args)
            if len(nodes) != len(callee.params):
                self.refuse("an unpacked call of a struct's function with the wrong number of arguments", s)
        if not isinstance(callee.ret, ResultList):
            self.refuse("an unpacking of a function that does not give several results", s)
        types = self.multi_types(callee)
        if len(types) != len(s.targets):
            self.refuse("an unpacking with the wrong number of targets", s)
        if any(isinstance(a, NamedArg) for a in call.args):
            self.refuse("a named argument in an unpacked call", s)
        self.opt_ok.update(id(a) for a in call.args)
        self.check_call_args(callee, nodes, s)
        self.skip.add(id(call))                          # (its arguments are checked on their own)
        assigns = []
        for i, ((target, update), t) in enumerate(zip(s.targets, types)):
            if target is None:
                continue
            pre = Pre()
            self.types[id(pre)] = t
            a = Assign(target, pre, s.line, update)
            self.check_assign(a, fixed, body, f)
            assigns.append((a, pre, i))
        self.multi[id(s)] = assigns

    WHERE_WIDEN = {"real": NUMERIC, "int": WHOLE, "int32": ("int32", "int16", "int8"), "int16": ("int16", "int8"),
                   "complex": (*NUMERIC, "complex"), "real32": ("real32", *WHOLE)}   # (no narrowing: its error would be checked at the store)
    def check_where(self, s, fixed, body, f):
        """`where mask then ... elsewhere ... end where`: the mask is an array of logicals, and each statement inside is an assignment
        to an array (or section) of the mask's shape, or another `where`. The values are worked out whole and the chosen elements
        taken, so the new array is stored with an ordinary assignment (`Pre`)."""
        mt = self.types.get(id(s.cond))
        if mt is None or mt.kind != "logical" or mt.rank < 1 or mt.optional:
            self.refuse("a where whose mask is not an array of logicals", s)
        for st in s.body + s.orelse:
            if isinstance(st, Comment):
                continue
            if isinstance(st, Where):
                self.check_where(st, fixed, body, f)
                continue
            if not isinstance(st, Assign):
                self.refuse(f"a {type(st).__name__} statement inside where", st)
            tt, vt = self.types.get(id(st.target)), self.types.get(id(st.value))
            if tt is None or vt is None or tt.rank < 1 or tt.optional or vt.optional or tt.kind not in self.FITS \
                    or vt.rank not in (0, tt.rank) or (vt.kind not in self.WHERE_WIDEN.get(tt.kind, (tt.kind,)) and not (
                        tt.kind in WHOLE and vt.kind == "int" and self.literal_fits(st.value, tt.kind)) and not (
                        tt.kind == "real32" and vt.kind == "real" and isinstance(v := literal_number(st.value), float)
                        and abs(v) <= 3.4028234663852886e38)):   # (one too large stops on the line of the `where`)
                self.refuse("an assignment inside where that is not numbers, logicals or texts of an array", st)
            pre = Pre()
            self.types[id(pre)] = Type(tt.kind, tt.rank)
            a = Assign(st.target, pre, st.line, st.update)
            self.check_assign(a, fixed, body, f)
            self.where_assigns[id(st)] = (a, pre)

    def check_assign(self, s, fixed, body, f):
        """One assignment (`s.target = s.value`): what it needs to be handled, or the refusal."""
        root = s.target
        self.opt_ok.update((id(root), id(s.value)))
        if isinstance(root, FieldAccess) and root.chain and self.entry_map(root, True) is not None:     # r.m["a"][i] = x
            rn = self.root_name(root)
            if rn in fixed:
                self.refuse(f"an assignment to a field of the parameter '{rn}'", s)
            self.check_field_entry_element(root, s)
            if id(root) in self.chain_errors:
                return
            if any(isinstance(x, Slice) for x in root.chain):
                self.check_entry_section(root, s)
                return
            self.fits(s.value, self.nested_type(self.entry_map(root, True).args[1]).kind, "the array element", s)
            return
        if isinstance(root, FieldAccess) and (self.map_sub_type(root) is not None or self.is_coll_var(root)):
            rn = self.root_name(root)
            if rn in fixed:
                self.refuse(f"an assignment to a field of the parameter '{rn}'", s)
            if self.map_sub_type(root) is not None:             # r.m[key] = value
                self.coll_ok_nodes.add(id(root))
                mt = self.map_sub_type(root)
                self.key_ok(mt, root.args[0], s, self.named(mt, root))
                self.value_ok(mt, s.value, s, True)
            else:
                self.coll_ok_nodes.add(id(root))
                self.check_coll_value(s.value, self.types[id(root)], s, True)
            return
        if isinstance(root, FieldAccess):
            name = self.field_root(root, s)
            if self.types.get(id(root)) is None or not self.kind_ok(self.types[id(root)]):
                self.refuse("a field of a type that is not handled", s)
            ft = self.types[id(root)]
            if ft.rank != 0 and self.field_section(root):                   # x.v[2:3] = ...: numbers or logicals, one or several
                if isrec(ft):
                    self.same_struct(s.value, ft.name, s, rank=ft.rank)
                elif not self.fits_array_field(ft.kind, self.types.get(id(s.value)), (0, ft.rank)):
                    self.refuse("a value of another kind stored in a section of an array field", s)
                if self.dotted(root) is None or (isinstance(root.base, Var) and root.base.name in fixed):
                    self.refuse(f"an assignment to a field of the parameter '{self.root_name(root)}'", s)
                return
            if ft.rank != 0:
                if not self.whole_field_ok(root):
                    self.refuse("an assignment to a whole array field", s)
                if isrec(ft):                                               # q.pts = [point(1.0), point(2.0)], or one, or a copy
                    self.same_struct(s.value, ft.name, s, rank=ft.rank)
                elif not self.fits_array_field(ft.kind, self.types.get(id(s.value)), (0, ft.rank)):
                    self.refuse("a value of another kind stored in an array field", s)
                if self.dotted(root) is None or (isinstance(root.base, Var) and root.base.name in fixed):
                    self.refuse(f"an assignment to a field of the parameter '{self.root_name(root)}'", s)
                return
            if root.args is not None:
                if not self.field_element(root):
                    self.refuse("a field with subscripts", s)
            if ft.optional or self.is_optional_value(s.value):
                self.check_store(s.value, ft, s)
            elif isrec(ft):
                self.same_struct(s.value, ft.name, s)
            else:
                self.fits(s.value, ft.kind, f"the field '{root.field}'", s)
            if name in fixed:
                self.refuse(f"an assignment to a field of the parameter '{name}'", s)
            return
        if isinstance(root, Apply):
            if not root.bracket:
                self.refuse("an assignment to anything but a variable or an array element", s)
        elif not isinstance(root, Var):
            self.refuse("an assignment to anything but a variable or an array element", s)
        if root.name in fixed:
            self.refuse(f"an assignment to the constant or parameter '{root.name}'", s)
        if root.name in self.typevars:
            self.refuse(f"an assignment to '{root.name}', the copy a select type or `is` made", s)
        if root.name not in self.locals_of_body and root.name not in self.scope.consts:
            self.refuse(f"an assignment to '{root.name}', which is not declared", s)
        if root.name in self.scope.consts and root.name not in self.locals_of_body and self.scope.consts[root.name][3] == "const":
            self.refuse(f"an assignment to the constant '{root.name}'", s)
        if root.name in self.bad_globals and root.name not in self.locals_of_body:
            self.refuse(f"the module variable '{root.name}' (of a kind not handled)", s)
        if root.name in self.scope.consts and root.name not in self.locals_of_body:       # a module variable: written with `@`
            if (self.scope.consts[root.name][3] == "module") != s.update:
                self.refuse(f"an assignment to '{root.name}' with the wrong `@` mark", s)
        if self.not_an_array(root):
            return
        if isinstance(root, Apply) and root.chain:                  # m["a"][i] = x
            self.check_entry_element(root)
            if id(root) in self.chain_errors:
                return
            if any(isinstance(x, Slice) for x in root.chain):    # a section of the entry
                self.check_entry_section(root, s)
                return
            self.fits(s.value, self.nested_type(self.entry_map(root, True).args[1]).kind, "the array element", s)
            return
        tt = self.vars_type(root.name, body, f)
        if isinstance(root, Var) and tt is not None and tt.rank in (1, 2) and not tt.optional and not isrec(tt):
            self.opt_literal(s.value, tt.kind)                    # a = [k, 1]
        if tt is not None and tt.kind in COLLECTIONS:
            if isinstance(root, Apply):                  # age["ann"] = 31
                self.coll_ok_nodes.add(id(root))
                if tt.kind != "map" or len(root.args) != 1 or isinstance(root.args[0], (Slice, NamedArg)):
                    self.refuse("an assignment to part of a set or a map in any way but m[key] = value", s)
                self.key_ok(tt, root.args[0], s, self.named(tt, root))
                self.value_ok(tt, s.value, s, True)
            else:
                self.coll_ok_nodes.add(id(root))
                self.check_coll_value(s.value, tt, s, True)
            return
        vt = self.types.get(id(s.value))
        gt = tt if tt is not None else self.types.get(id(root))            # (a module's variable: what the checker says)
        held = gt is not None and not gt.optional and (tt is None or tt.rank > 0 or isinstance(root, Apply)) and vt is not None \
            and vt.optional and vt.rank == 0 and (vt.kind in self.FITS.get(gt.kind, ()) or gt.kind == vt.kind == "struct" and gt.name == vt.name)
        if held:                                              # a[i] = k, a = k with `k` optional: it must hold a value
            self.may_be_null(s.value, f"cannot assign null to {gt.kind} (declare it '{gt.kind}?' to allow null)")
        elif tt is not None and (tt.optional or self.is_optional_value(s.value)):
            if isinstance(root, Apply):
                if tt.kind == "string" and tt.rank == 0 and vt is not None and vt.kind == "string" and vt.optional:
                    self.may_be_null(s.value, "cannot assign null to string (declare it 'string?' to allow null)")
                elif tt.kind != "string" or tt.rank != 0 or self.is_optional_value(s.value):
                    self.refuse("a subscript on an optional value", s)
            if tt.rank > 0 and not tt.optional:
                self.refuse("an array given a value that may be absent", s)
            if not isinstance(root, Apply):                          # (part of an optional text: below, as for a plain one)
                self.check_store(s.value, tt, s)
        elif isrec(tt):
            if isinstance(root, Apply):
                if tt.rank == 0 or not self.struct_element(root) and not self.struct_section(root):
                    self.refuse("a subscript on a struct", s)
                self.same_struct(s.value, tt.name, s, rank=self.types[id(root)].rank)
            else:
                self.same_struct(s.value, tt.name, s, tt.rank)
        if tt is not None and tt.kind == "file":
            vt = self.types.get(id(s.value))
            if isinstance(root, Apply) or vt is None or vt.kind not in ("file", "null") or vt.rank != 0 or (vt.kind == "null" and not tt.optional):
                self.refuse("a value that is not a file stored in a file", s)
            if vt.optional or vt.kind == "null":               # a file that may be absent: kept as one, or present (else Boreas's message)
                self.opt_ok.add(id(s.value))
        elif tt is not None and tt.kind == "string" and tt.rank >= 1 and not tt.optional:         # an array of texts
            vt = self.types.get(id(s.value))
            if isinstance(root, Apply):                                  # one element: some text; a section: some text or an array of texts
                if any(isinstance(a, NamedArg) for a in root.args):
                    self.refuse("an assignment to part of an array of texts", s)
                if vt is None or vt.kind != "string" or vt.rank > 0 and not any(isinstance(a, Slice) for a in root.args) or vt.optional and not held:
                    self.refuse("a value that is not text stored in an element of an array of texts", s)
            elif isinstance(s.value, Binary) and s.value.op == "??" and self.nested_get(s.value.left) \
                    and self.nested_type(self.coll_type(s.value.left.args[0]).args[1]) == Type("string", tt.rank):
                pass                                                     # get(m, k) ?? []: a copy of the entry, or the fallback
            elif vt is None or vt.kind != "string" or vt.optional and not held:        # one text fills every element
                self.refuse("a value that is not text or an array of texts stored in an array of texts", s)
        elif tt is not None and tt.kind == "string" and (not tt.optional or isinstance(root, Apply)) and (held or not self.is_optional_value(s.value)):
            vt = self.types.get(id(s.value))
            if isinstance(root, Apply):                                  # s[i] = "x", s[lo:hi] = "..."
                a = root.args[0] if len(root.args) == 1 else None
                if a is None or isinstance(a, NamedArg):
                    self.refuse("an assignment to a part of a text written any other way than s[i] or s[lo:hi]", s)
                if root.name in self.out_param_names(f):          # (it may have no value yet)
                    self.refuse("an assignment to part of a text that is an out parameter", s)
                for x in ([a.lo, a.hi] if isinstance(a, Slice) else [a]):
                    xt = self.types.get(id(x)) if x is not None else None
                    if x is not None and (xt is None or xt.rank != 0 or xt.kind not in WHOLE):
                        self.refuse("a text index that is not a whole number", s)
            if vt is None or vt.kind != "string" or vt.rank != 0:
                self.refuse("a value that is not text stored in a text", s)

    def check_entry_section(self, root, s):
        """`m["a"][1, :] = v`: an array of the section's rank, or one value for each element."""
        et = self.nested_type(self.entry_map(root, True).args[1])
        vt = self.types.get(id(s.value))
        if vt is not None and vt.optional and vt.rank == 0:
            self.may_be_null(s.value, f"cannot assign null to {et.kind} (declare it '{et.kind}?' to allow null)")
        if vt is None or vt.optional and vt.rank or vt.rank not in (0, sum(isinstance(x, Slice) for x in root.chain)) or not self.kind_ok(vt) or not (
                vt.kind == et.kind or (vt.kind in NUMERIC and et.kind in (*NUMERIC, "complex"))):
            self.refuse("a value that is not what the map holds stored in part of a map's array", s)

    def vars_type(self, name, body, f):
        """The Type of the parameter or declared variable `name` (None if there is none)."""
        if f is not None:
            for typ, pname, _ in f.params:
                if pname == name:
                    return self.param_type(typ)
        for d in statements_in(body):
            if isinstance(d, Decl) and d.name == name:
                return self.decl_type(d)
        if name in self.module_colls:
            return self.module_colls[name]
        slot = self.scope.consts.get(name) if self.scope is not None else None
        g = self.global_for(name, slot) if slot is not None else None
        if g is not None and (isrec(g[1]) or g[1].kind == "string" and g[1].rank >= 1):     # a module struct, interface value or array of them
            return g[1]
        return None

    def is_optional_value(self, e):
        t = self.types.get(id(e))
        return t is not None and (t.optional or t.kind == "null")

    def got_alone(self, e, of=None):
        """get(m, k) of a map of sets or arrays, used where only whether it is there matters, or printed."""
        self.nested_gets.add(id(e))
        self.opt_ok.add(id(e))
        if of is not None:                                   # (the checker does not say what get() of a map of sets gives)
            self.types[id(of)] = Type("logical")

    @staticmethod
    def fallback_ok(rt, kind):
        """Can an array of type `rt` be the fallback of an array of `kind`? A number takes that kind (see nested_coalesce)."""
        return rt.kind == kind or rt.kind in WHOLE and kind in NUMERIC or {rt.kind, kind} == {"real", "real32"} \
            or rt.kind in NUMERIC and kind == "complex"

    def coalesce_ok(self, e):
        """`a ?? b`: `a` optional, and `b` of the same kind (or a literal number for a real or a narrow whole number: converted as stored)."""
        lt, rt = self.types[id(e.left)], self.types[id(e.right)]
        if base_name(lt) != base_name(rt) and not (literal_number(e.right) is not None and lt.kind in ("real", "real32", "int32", *SMALL)
                                                    and rt.kind in ("int", "real")):
            return False
        return self.types[id(e)].kind == lt.kind

    def check_store(self, value, target, node):
        """`value` can be stored in a place of type `target` when one of them may be absent: `null` only into an optional place,
        an optional value only where the base type is the same (an absent one stops the program at run time, as
        Boreas does), a plain value as it always could."""
        vt = self.types.get(id(value))
        if vt is None or vt.rank != 0 or not self.kind_ok(target):
            self.refuse("a value that does not fit an optional place", node)
        if vt.kind == "null":
            if not target.optional:
                self.refuse("null stored in a plain place", node)
            return
        if vt.optional:
            numbers = vt.kind in KINDS and target.kind in CKINDS and vt.kind in self.FITS.get(target.kind, ())   # converted as stored
            if not numbers and (base_name(vt) != base_name(target) or (target.kind not in ("struct", "interface") and vt.kind != target.kind)):
                self.refuse("an optional value of another type", node)
            return
        if target.kind == "struct":
            self.same_struct(value, target.name, node)
        else:
            self.fits(value, target.kind, "an optional place", node)

    def same_struct(self, value, name, node, rank=0):
        """`value` must be a struct of the type `name` (anything else is Boreas's runtime error: refused). Stored in an
        array of structs (of that rank) it may also be a single one, which fills the array."""
        t = self.types.get(id(value))
        if name in self.ifaces and rank and (rank == 2 and isinstance(value, MatrixLit) or rank == 1 and isinstance(value, ArrayLit)
                                             and value.items):      # ss = [circle(1.0), square(2.0)]: each one fits
            for x in opened(lit_items(value)):
                xt = self.types.get(id(x))
                self.same_struct(x, name, node, rank=1 if isinstance(x, ArrayLit) or xt is not None and xt.rank == 1 else 0)
            self.check_generators(value.items if isinstance(value, ArrayLit) else (), value)
            self.iface_literals.add(id(value))
            return
        if name in self.ifaces and rank and t is not None and t.known and 1 <= t.rank <= MAX_RANK and not t.optional \
                and (t.kind == "interface" and t.name == name or t.kind == "struct" and t.name in self.members[name]):                                       # ss = tt: same shape, every element copied
            return
        if name in self.ifaces:
            ok = t is not None and t.rank == 0 and ((t.kind == "struct" and t.name in self.members[name]) or
                                                   (t.kind == "interface" and t.name == name))
            if not ok:
                self.refuse(f"a value that is not a {name} (or a struct that fits it)", node)
            return
        if t is None or t.kind != "struct" or t.name != name or t.rank and not (rank and 1 <= t.rank <= MAX_RANK):
            self.refuse(f"a value that is not a {name}", node)

    FITS = {"complex": (*NUMERIC, "complex"), **{k: WHOLE for k in WHOLE}, "real": NUMERIC,
            "real32": NUMERIC, "logical": ("logical",), "string": ("string",)}

    def check_result(self, value, typ, node, many=False):
        """`value` can be given back as a result declared `typ` (one of a function's several results when `many`, or its only one)."""
        self.opt_ok.add(id(value))
        if typ.endswith("?") or self.is_optional_value(value):
            self.check_store(value, self.param_type(typ), node)
        elif typ in self.structs or typ in self.ifaces:
            self.same_struct(value, typ, node)
        elif self.param_type(typ).kind == "interface":            # an array of interface values: of structs that fit
            rt, vt = self.param_type(typ), self.types.get(id(value))
            self.same_struct(value, rt.name, node, rank=rt.rank)
            if id(value) not in self.iface_literals and vt.rank != rt.rank:
                self.refuse(f"a result that is not a {typ}", node)
        elif self.param_type(typ).kind == "struct":               # an array of structs: one of the same struct
            vt = self.types.get(id(value))
            if vt is None or vt.kind != "struct" or vt.name != self.param_type(typ).name or vt.rank != self.param_type(typ).rank:
                self.refuse(f"a result that is not a {typ}", node)
        elif self.param_type(typ).rank != 0:                      # an array: the rank the header says, elements that fit its kind
            rt, vt = self.param_type(typ), self.types.get(id(value))
            if vt is None or vt.rank != rt.rank or vt.kind not in self.FITS.get(rt.kind, ()) or vt.optional:
                self.refuse(f"a result that is not a {typ}", node)
        elif many:
            self.fits(value, self.param_type(typ).kind, "a result", node)

    def fits(self, value, kind, what, node):
        """A single value of the kind `value` has can be stored in `what` (a field) of `kind`, as Boreas does."""
        t = self.types.get(id(value))
        if t is None or t.rank != 0 or t.kind not in self.FITS.get(kind, ()):
            self.refuse(f"a value that does not fit {what}", node)

    @staticmethod
    def is_method_call(e):
        return isinstance(e, FieldAccess) and e.args is not None and not e.bracket

    def field_source(self, e, node):
        """What a chain of fields `a.b.c` read starts at: a variable (its name), or a call that gives a struct."""
        while isinstance(e, FieldAccess) and not self.is_method_call(e):
            if e.chain or (e.args is not None and not self.field_element(e) and not self.field_section(e)):
                self.refuse("a field with subscripts", node)
            e = e.base
        if isinstance(e, Var):
            return e.name
        if self.is_method_call(e) or (isinstance(e, Apply) and not e.bracket):
            return None
        if self.struct_element(e):
            return None
        self.refuse("a field of an element", node)

    def struct_element(self, e):
        """Is `e` one element `a[i]` of an array of structs (a variable `a`, no subscript a range)?"""
        if not (isinstance(e, Apply) and e.bracket and not e.chain and e.args and not any(isinstance(a, (Slice, NamedArg)) for a in e.args)):
            return False
        t = self.types.get(id(e))
        return isrec(t) and t.rank == 0

    def struct_section(self, e):
        """Is `e` a section `a[2:3]`, `a[1, :]` of an array of structs or interface values?"""
        t, at = self.types.get(id(e)), self.vtypes.get(e.name) if isinstance(e, Apply) else None
        if at is None and isinstance(e, Apply) and e.name not in self.vtypes and self.scope is not None and e.name in self.scope.consts:
            g = self.global_for(e.name, self.scope.consts[e.name])                # (a module's array)
            at = g[1] if g is not None else None
        return (isinstance(e, Apply) and e.bracket and not e.chain and t is not None and isrec(t) and not t.optional
                and not any(isinstance(a, NamedArg) for a in e.args) and at is not None and isrec(at) and at.rank == len(e.args)
                and t.rank == sum(isinstance(a, Slice) for a in e.args) >= 1)

    def whole_field_ok(self, e):
        """Is `e` a whole array field `a.f` (no subscript) of a struct that is a variable or an element of an array, an array of
        numbers or logicals with its size written in the struct?"""
        t = self.types.get(id(e))
        return (isinstance(e, FieldAccess) and e.args is None and not e.chain and not e.call and t is not None and t.rank >= 1
                and not t.optional and (t.kind in (*CKINDS, "string") or isrec(t)) and self.field_array(e))

    def field_element(self, e):
        """Is `e` one element `a.f[i]` or `a.f[i, j]` of an array field (no subscript is a range)? With the wrong number of
        subscripts it is one that stops the program when it gets there."""
        return (isinstance(e, FieldAccess) and e.args is not None and e.bracket and not e.chain and len(e.args) >= 1
                and not any(isinstance(a, (Slice, NamedArg)) for a in e.args) and self.field_array(e)
                and (len(e.args) == len(self.field_shape(e)) or self.dotted(e) is not None))

    def fits_array_field(self, kind, vt, ranks=(0, 1)):
        """Can the value of type `vt` be stored in an array field of `kind` (numbers, logicals or texts), as Boreas does?"""
        if vt is None or vt.optional or vt.rank not in ranks or not self.kind_ok(vt):
            return False
        if kind == "string" or vt.kind == "string":
            return kind == vt.kind
        if kind == "complex" or vt.kind == "complex":
            return vt.kind in self.FITS.get(kind, ())
        return vt.kind in KINDS and (vt.kind == "logical") == (kind == "logical")

    def field_section(self, e):
        """Is `e` a section `a.f[lo:hi:step]` or `a.f[i, :]` of an array field of numbers, logicals or texts of a struct?"""
        t = self.types.get(id(e))
        return (isinstance(e, FieldAccess) and e.args is not None and e.bracket and not e.chain and not e.call
                and any(isinstance(a, Slice) for a in e.args) and not any(isinstance(a, NamedArg) for a in e.args)
                and self.field_array(e) and len(e.args) == len(self.field_shape(e))
                and t is not None and t.rank == sum(isinstance(a, Slice) for a in e.args) and not t.optional
                and t.kind in (*CKINDS, "string", "struct", "interface"))

    def field_array(self, e):
        """Is the field `e` names an array field of a struct (its size is written in the struct)?"""
        bt = self.types.get(id(e.base))
        return bt is not None and bt.kind == "struct" and bt.rank == 0 and self.field_shape(e) is not None

    def field_root(self, e, node):
        """The variable a chain of fields `a.b.c` starts at (anything but a plain variable is refused)."""
        while isinstance(e, FieldAccess):
            if e.call or e.chain or (e.args is not None and not self.field_element(e) and not self.field_section(e)):
                self.refuse("a field with subscripts or a struct's function", node)
            e = e.base
        if self.struct_element(e):
            return e.name
        if not isinstance(e, Var):
            self.refuse("a field of a computed value or of an element", node)
        return e.name

    def method_error(self, e, bt, f):
        """For `x.f(...)` on a struct or interface variable that Boreas stops at when it gets there: (whether the
        arguments are worked out first, the message, or for an interface [(tags, message)] by the struct it holds); else None."""
        t = self.types.get(id(e))
        if not isinstance(e.base, Var) or e.chain or bt is None or bt.optional or bt.rank != 0 \
                or (t is not None and t.known and (t.rank != 0 or t.optional or t.kind not in (*KINDS, "string"))):
            return None
        name, field = e.base.name, e.field
        if bt.kind == "interface":
            idef = self.ifaces[bt.name]
            if f is not None:
                return self.count_error(e, f)
            listed = f"'{field}' is not part of {bt.name} (it lists: {', '.join(idef.functions)})"
            missing = f"'{field}' is not available through {bt.name}: a value of an interface type has only the functions it lists"
            members = self.members.get(bt.name, [])
            has = [i + 1 for i, r in enumerate(members) if (r, field) in self.methods]
            hasnt = [i + 1 for i, r in enumerate(members) if (r, field) not in self.methods]
            return False, [(has, listed), (hasnt, missing)]
        if f is None:
            fd = next((x for x in self.structs[bt.name].fields if x.name == field), None)
            if fd is None:
                return False, f"{bt.name} '{name}' has no field or function '{field}'"
            if self.fcoll(fd) is not None:
                return None
            if fd.dims is None and not fd.allocatable:
                return False, f"field '{name}.{field}' is not an array"
            return False, f"index with brackets: write {field}[...], not {field}(...)"
        if f.ret is None:
            return False, f"'{field}' is a subroutine; use 'call ...{field}(...)'"
        return self.count_error(e, f)

    def count_error(self, e, f):
        """For `x.f(...)` with the wrong number of arguments: what `method_error` gives, else None."""
        if not isinstance(f.ret, str) or any(self.param_type(p[0]) is None or self.param_type(p[0]).kind == "proc" for p in f.params[1:]):
            return None
        from .parser import is_optional
        most = least = len(f.params)
        while least and is_optional(f.params[least - 1][0]):
            least -= 1
        got = len(e.args) + 1
        if least <= got <= most:
            return None
        count = str(most) if least == most else f"{least} to {most}"
        return True, f"{f.name} expects {count} arguments, got {got}"

    def check_proc_arg(self, a, want, f, pname, node):
        """What a call passes for a procedure parameter: the name of a procedure (or of a procedure parameter of its own) whose
        signature is exactly the parameter's, as Boreas requires. Anything else stops the program when the call gets
        to that argument, with Boreas's message (kept in `proc_errors`)."""
        from .values import BUILTINS as RUN_BUILTINS, ELEMENTAL as RUN_ELEMENTAL
        where = f"argument '{pname}' of {f.name}"
        if not isinstance(a, Var):
            self.proc_errors[id(a)] = f"{where} must be the name of a procedure"
            return
        params = {p[1]: p for p in self.cur_fn.params} if self.cur_fn is not None else {}
        src = self.fn(a.name)
        if a.name in self.locals_of_body or a.name in params:              # a variable of the procedure wins over a function's name
            if not isinstance(src, ProcFn):
                if a.name in params and self.param_type(params[a.name][0]) is None:
                    self.refuse("an argument for a procedure parameter that is not the name of a procedure", node)
                self.proc_errors[id(a)] = f"{where} must be a procedure, but '{a.name}' is a variable"
                return
        elif self.scope is not None and a.name in self.scope.consts:      # a module's constant or variable
            self.refuse("an argument for a procedure parameter that is not the name of a procedure", node)
        if src is None:
            self.proc_errors[id(a)] = f"{where}: '{a.name}' is a built-in; write a small function that calls it and pass that" \
                if a.name in RUN_BUILTINS or a.name in RUN_ELEMENTAL else f"{where}: '{a.name}' is not a procedure"
            return
        sig = src.ptype if isinstance(src, ProcFn) else signature_of(src)
        if sig != want:
            self.proc_errors[id(a)] = f"{where} is {want}, but '{a.name}' is {sig}"
        self.skip.add(id(a))

    ELEMENT_KINDS = (*CKINDS, "string")

    def elementwise_ok(self, f, args):
        """Is this a call of a function that takes single numbers or logicals, given an array of them (or several of one shape) in some place?
        The function is then called for each element, and the answer is an array."""
        if f.ret is None or not isinstance(f.ret, str) or not self.arity_ok(f, len(args)):
            return False
        rt = self.param_type(f.ret)
        if rt is None or rt.rank != 0 or rt.optional or rt.kind not in (*self.ELEMENT_KINDS, "struct", "interface"):
            return False
        return any(self.per_element(a, self.param_type(typ), intent) for a, (typ, _, intent) in zip(args, f.params))

    def per_element(self, a, pt, intent="in"):
        """Is `a` an array given to a parameter that takes one number, logical or text?"""
        at = self.types.get(id(a))
        return at is not None and at.known and at.rank > 0 and not at.optional and intent == "in" and pt is not None and pt.rank == 0 \
            and not pt.optional and pt.kind in self.ELEMENT_KINDS and at.kind in self.FITS[pt.kind]

    def check_call_args(self, f, args, node):
        elementwise = self.elementwise_ok(f, args)
        for a, (typ, pname, intent) in zip(args, f.params):
            at, pt = self.types.get(id(a)), self.param_type(typ)
            if elementwise and self.per_element(a, pt, intent):
                continue
            if pt is not None and (pt.optional or self.is_optional_value(a)):
                if intent != "in":
                    self.refuse(f"the call of '{f.name}' with an optional value passed as {intent}", node)
                self.check_store(a, pt, node)
                continue
            if pt is not None and pt.kind == "proc":             # a procedure parameter: the bare name of a procedure of exactly that signature
                self.check_proc_arg(a, typ, f, pname, node)
                continue
            if pt is not None and pt.kind in COLLECTIONS:        # a map or set: a variable (or, for `in`, a literal) of the same type
                if intent == "in":
                    self.check_coll_value(a, pt, node, True)
                elif not self.is_coll_var(a) or at is None or at.kind != pt.kind or at.args != pt.args or self.root_name(a) in self.fixed_names:
                    self.refuse(f"the call of '{f.name}' with an argument that is not a variable of the type the parameter takes", node)
                else:
                    self.coll_ok_nodes.add(id(a))
                continue
            if pt is not None and (pt.kind == "string" or (at is not None and at.kind == "string")):
                if at is None or at.kind != pt.kind or at.rank != pt.rank:
                    self.refuse(f"the call of '{f.name}' with an argument that is not what the parameter takes", node)
                continue
            if pt is not None and pt.kind == "interface":
                if pt.rank:                                      # a whole array: the same interface, or structs that fit it
                    if intent == "in" and (isinstance(a, MatrixLit) and pt.rank == 2 or isinstance(a, ArrayLit) and pt.rank == 1 and a.items):
                        self.same_struct(a, pt.name, node, pt.rank)
                        continue
                    ok = at is not None and at.rank == pt.rank and (at.kind == "interface" and at.name == pt.name or
                                                              at.kind == "struct" and at.name in self.members[pt.name] and intent == "in")
                else:
                    ok = at is not None and at.rank == 0 and ((at.kind == "struct" and at.name in self.members[pt.name]) or
                                                              (at.kind == "interface" and at.name == pt.name))
                if not ok:
                    self.refuse(f"the call of '{f.name}' with an argument that is not a {pt.name} (or a struct that fits it)", node)
                continue
            if pt is not None and pt.kind == "struct":
                if at is None or at.kind != "struct" or at.name != pt.name or at.rank != pt.rank:
                    self.refuse(f"the call of '{f.name}' with an argument that is not a {pt}", node)
                continue
            if at is None or pt is None or (at.rank != pt.rank) or (at.kind != pt.kind and at.rank > 0
                                                                     and (intent != "in" or at.kind not in self.FITS.get(pt.kind, ()))):
                self.refuse(f"the call of '{f.name}' with an argument that is not what the parameter takes", node)

    def call_target(self, s):
        """The procedure a call statement runs and its arguments (a struct's function gets the struct first, as `self`)."""
        if s.receiver is None:
            return self.fn(s.name), list(s.args)
        rt = self.types.get(id(s.receiver))
        if rt is None or not isrec(rt) or rt.rank != 0:
            return None, []
        f = self.iface_function(rt.name, s.name) if rt.kind == "interface" else self.methods.get((rt.name, s.name))
        return f, [s.receiver] + list(s.args)

    @staticmethod
    def arity_ok(f, n):
        """A call gives every parameter a value, except that optional ones at the end may be left off."""
        return n == len(f.params) or (n < len(f.params) and all(isinstance(typ, str) and typ.endswith("?") for typ, _, _ in f.params[n:]))

    def callees(self, s, owner):
        """Every procedure the call statement `s` (in the procedure `owner`) may run, or None when that cannot be told (it calls
        a procedure parameter)."""
        if s.receiver is not None:
            rt = self.types.get(id(s.receiver))
            if rt is None or not isrec(rt):
                return None
            names = self.members.get(rt.name, ()) if rt.kind == "interface" else (rt.name,)
            return [g for n in names if (g := self.methods.get((n, s.name))) is not None]
        if owner is not None and any(pname == s.name and isinstance(typ, ProcType) for typ, pname, _ in owner.params):
            return None
        scope = self.linked.scopes[id(owner)] if owner is not None else self.linked.program_scope
        g = scope.funcs.get(s.name)
        return [g] if g is not None else []

    def module_effects(self):
        """For each procedure, the module variables (by the id of their slot) that running it may assign, itself or through what
        it calls. None in a set stands for "any of them"."""
        if self.effects is None:
            effects = Effects(self.linked)
            procs = [f for f in all_functions(self) if id(f) in self.linked.scopes]
            calls, writes = {}, {}
            for f in procs:
                effects.scan(f)
                shared = effects.module_vars(f, self.linked.scopes[id(f)])
                writes[id(f)], calls[id(f)] = set(effects.direct[id(f)]), []
                for n in walk(f.body):
                    if not isinstance(n, Call) or n.receiver is None and (n.name in ("add", "remove") or n.name == "seed"
                            and n.name not in self.linked.scopes[id(f)].funcs and all(p[1] != n.name for p in f.params)):
                        continue
                    targets = self.callees(n, f)
                    if targets is None:
                        writes[id(f)].add(None)
                        continue
                    args = ([n.receiver] if n.receiver is not None else []) + list(n.args)
                    for g in targets:
                        calls[id(f)].append(g)
                        writes[id(f)] |= {id(shared[root_of(a)]) for (_, _, intent), a in zip(g.params, args)
                                          if intent in CHANGES and root_of(a) in shared}
            changed = True
            while changed:
                changed = False
                for f in procs:
                    for g in calls[id(f)]:
                        more = writes.get(id(g), set()) - writes[id(f)]
                        if more:
                            writes[id(f)] |= more
                            changed = True
            self.effects = writes
        return self.effects

    def check_module_arguments(self, s, f, args):
        """A module variable (or part of one) handed to a procedure that could tell it from the parameter. One that uses the variable
        it is given as `inout` or `out` was a mistake before running (shared.py); an `in` parameter keeps the value it was given, so when the procedure may assign the variable it is given a
        copy (`copy_ins`). (A single number or logical passed `in` is a copy in both.)"""
        targets = None if isinstance(f, ProcFn) else self.callees(s, self.cur_fn)
        changed = {root_of(a) for a, (_, _, intent) in zip(args, f.params) if intent in CHANGES}      # what this very call hands over to be changed

        def touched(name):
            """May the call assign the module variable `name`?"""
            if name in self.locals_of_body or self.scope is None or name not in self.scope.consts or self.scope.consts[name][3] != "module":
                return False
            found = self.module_effects()
            slots = set().union(set(), *found.values()) if targets is None else \
                set().union(set(), *(found.get(id(g), {None}) for g in targets))
            return id(self.scope.consts[name]) in slots or None in slots
        for a, (typ, _, intent) in zip(args, f.params):
            pt, root = self.param_type(typ), root_of(a)
            if intent not in CHANGES and pt is not None and pt.kind not in ("proc", "file") and not (pt.rank == 0 and pt.kind in CKINDS):
                names = {n.name for n in walk(a) if isinstance(n, Var) or isinstance(n, Apply) and n.bracket}
                if any(touched(name) for name in names) or root is None and names & changed:
                    self.copy_ins.add(id(a))

    def field_entry(self, a):
        """Is `a` an entry of a map that is a field (`r.m[k]`), or an element of an array that is one (`r.m[k][i]`)?"""
        return isinstance(a, FieldAccess) and (self.map_sub_type(a) is not None or bool(a.chain) and self.entry_map(a, True) is not None)

    def check_aliasing(self, s, fixed=()):
        f, args = self.call_target(s)
        if not self.arity_ok(f, len(args)):
            self.refuse(f"a call of '{s.name}' with missing arguments", s)
        self.check_call_args(f, args, s)
        self.check_module_arguments(s, f, args)
        roots = [self.root_name(a) for a in args]
        for a, (typ, pname, intent) in zip(args, f.params):
            if intent in ("out", "inout") and not isinstance(a, (Var, FieldAccess, Apply)):
                self.refuse(f"a computed value passed as {intent}", s)
            if self.field_entry(a) and intent in ("out", "inout"):
                self.field_root(a.base, s)                   # an entry of a map that is a field: only its struct must be a plain variable
            elif intent == "out" and isinstance(a, FieldAccess) and self.root_name(a) in self.out_param_names(self.cur_fn):
                self.refuse("a field of an out parameter passed as out", s)
            elif intent in ("out", "inout") and isinstance(a, FieldAccess):
                self.field_root(a, s)
            pk = self.param_type(typ) or Type("int")
            if intent == "out" and pk.kind == "struct" and pk.rank == 0:
                if not self.out_struct_ok(pk.name):
                    self.refuse(f"a struct passed as out with a field that is a struct, or an array without a default ({pk.name})", s)
                root = self.root_name(a)
                if not (isinstance(a, (Var, FieldAccess)) or self.struct_element(a)) or root not in self.locals_of_body \
                        or root in self.out_param_names(self.cur_fn):
                    self.refuse("a struct passed as out that is not a variable of this procedure", s)
            if intent in ("out", "inout") and pk.kind == "interface" \
                    and (self.types.get(id(a)) is None or self.types[id(a)].kind != "interface"):
                at_ = self.types.get(id(a))
                if not (isinstance(a, Var) and at_ is not None and at_.kind == "struct" and at_.rank == 0 and not at_.optional
                        and pk.rank == 0 and at_.name in self.members.get(pk.name, ()) and a.name in self.locals_of_body
                        and a.name not in self.out_param_names(self.cur_fn)):
                    self.refuse(f"a struct passed as {intent} where an interface is wanted", s)
            if intent in ("out", "inout") and (
                    (isinstance(a, Apply) and a.bracket and a.name in self.vtypes and self.vtypes[a.name].kind in COLLECTIONS)
                    or self.field_entry(a)) and not (intent == "inout" and self.is_coll_var(a)):
                self.check_entry_arg(a, typ, intent, s)
            if intent in ("out", "inout") and self.field_section(a):          # @x.v[1:2]: a copy, written back after the call
                at_ = self.types[id(a)]
                if pk.kind != at_.kind or pk.name != at_.name or pk.rank != at_.rank or pk.optional or self.dotted(a) is None:
                    self.refuse(f"a section of the field '{self.dotted(a) or a.field}' passed as {intent}", s)
            if intent in ("out", "inout") and isinstance(a, Apply) and any(isinstance(x, Slice) for x in a.args) \
                    and not self.section_arg_ok(a, pk):
                self.refuse(f"a section of '{a.name}' passed as {intent}", s)
        for (typ, pname, intent), root in zip(f.params, roots):
            if intent in ("out", "inout") and (root in fixed or (root is not None and root not in self.locals_of_body and self.scope is not None
                                                                  and root in self.scope.consts and self.scope.consts[root][3] == "const")):
                self.refuse(f"the constant or parameter '{root}' passed as {intent}", s)
            if intent in ("out", "inout") and root is not None and roots.count(root) > 1 and not self.entries_of_one_map(args, root, f.params) \
                    and not self.places_of_one_variable(args, root, f.params) and not self.sections_of_one_variable(args, root, f.params):
                self.refuse(f"'{root}' passed as {intent} and as another argument of the same call", s)

    def entry_part(self, vt, chain):
        """What `m[k][chain]` is, of the map type `vt`: (vt, "element") or (vt, "section"), or None when it is neither."""
        if vt.args[1] not in NESTED or vt.args[1].startswith("set[") or len(chain) != self.nested_type(vt.args[1]).rank \
                or any(isinstance(x, NamedArg) for x in chain):
            return None
        return vt, "section" if any(isinstance(x, Slice) for x in chain) else "element"

    def entry_arg(self, a):
        """For an argument that is an entry of a map (`m[k]`, `r.m[k]`) or an element of an array that is one (`m[k][i]`): the map's
        Type and what it is: "value" (a whole number, real, logical or text), "array", "element" or "section"
        (`m[k][lo:hi]`); else None."""
        if isinstance(a, Apply) and a.bracket and a.name in self.vtypes and self.vtypes[a.name].kind == "map" \
                and len(a.args) == 1 and not isinstance(a.args[0], (Slice, NamedArg)):
            vt = self.vtypes[a.name]
            if a.chain is not None:
                return self.entry_part(vt, a.chain)
        elif isinstance(a, FieldAccess) and a.chain:                     # r.m[k][i]
            vt = self.entry_map(a, True)
            return self.entry_part(vt, a.chain) if vt is not None else None
        elif isinstance(a, FieldAccess) and not a.chain:
            vt = self.map_sub_type(a)
            if vt is None:
                return None
        else:
            return None
        want = vt.args[1]
        if want in CELLS:
            return vt, "value"
        if want.startswith("set["):
            return vt, "set"
        return (vt, "array") if want in NESTED else None

    def check_entry_arg(self, a, typ, intent, s):
        """An entry of a map passed as out or inout: it is copied in and written back afterwards (Boreas's way), so it must
        be what the parameter takes exactly (Boreas stops anything else)."""
        info = self.entry_arg(a)
        if info is None:
            self.refuse(f"an entry of a map passed as {intent}", s)
        self.entry_infos[id(a)] = info                      # (what the checker found; the emitter's tables are another procedure's)
        vt, how = info
        pt = self.param_type(typ)
        want = vt.args[1]
        if how == "set":                                    # @g["b"] for an out set: it starts empty and is stored after the call
            nt = self.nested_type(want)
            if intent != "out" or pt is None or pt.kind != "set" or pt.args != nt.args or pt.optional or pt.rank != 0:
                self.refuse(f"an entry of a map passed as {intent} to a parameter of another type", s)
            self.key_ok(vt, a.args[0], s, self.named(vt, a))
            return
        nt = Type(want) if how == "value" else self.nested_type(want)
        rank = nt.rank if how == "array" else sum(isinstance(x, Slice) for x in a.chain) if how == "section" else 0
        if pt is None or pt.kind != nt.kind or pt.rank != rank or pt.optional:
            self.refuse(f"an entry of a map passed as {intent} to a parameter of another type", s)
        self.key_ok(vt, a.args[0], s, self.named(vt, a))
        for x in [y for sub in a.chain or () for y in ([sub.lo, sub.hi, sub.step] if isinstance(sub, Slice) else [sub])]:
            it = self.types.get(id(x)) if x is not None else None
            if x is not None and (it is None or it.rank != 0 or it.optional or it.kind not in WHOLE):
                self.refuse("an element subscript that is not a whole number", s)
        if how == "value" and want == "string" and intent == "out":
            self.refuse("a struct or text passed as out", s)

    def map_id(self, a):
        """Which map the entry argument `a` belongs to (a name, as messages show it), or None."""
        if isinstance(a, Apply):
            return a.name
        d = self.dotted(a.base) if isinstance(a, FieldAccess) else None
        return None if d is None else f"{d}.{a.field}"

    def section_arg_ok(self, a, pt):
        """`@a[1:9:2]`, `@m[2, :]` for an inout or out array parameter: a section of a local array or parameter of numbers,
        logicals or texts, of the parameter's kind and rank. It goes in as a copy and is written back after the call, as
        Boreas does (an out array starts as a copy too)."""
        t = self.vtypes.get(a.name)
        params = {p[1] for p in self.cur_fn.params} if self.cur_fn is not None else set()
        if t is None or t.rank == 0 or t.optional or t.kind not in (*CKINDS, "string", "struct", "interface") or a.chain is not None or not a.bracket \
                or len(a.args) != t.rank or any(isinstance(x, NamedArg) for x in a.args) \
                or (a.name not in self.locals_of_body and a.name not in params):
            return False
        return pt is not None and pt.kind == t.kind and pt.name == t.name and not pt.optional and pt.rank == sum(isinstance(x, Slice) for x in a.args)

    def sections_of_one_variable(self, args, root, params):
        """Are all the arguments of a call that start at `root` sections of it passed as inout or out? Whether two of them share an
        element is settled when the call runs, from the subscripts."""
        return all((isinstance(a, Apply) and any(isinstance(x, Slice) for x in a.args) or self.plain_field_section(a))
                   and intent in ("inout", "out") for a, (_, _, intent) in zip(args, params) if self.root_name(a) == root)

    def plain_field_section(self, a):
        """`x.v[lo:hi]` or `x.p.v[lo:hi]`: a section of an array field reached through fields alone (no element of an array of
        structs), so that two of them are the same array exactly when they name the same field."""
        if not self.field_section(a):
            return False
        e = a.base
        while isinstance(e, FieldAccess):
            if e.args is not None or e.chain or self.is_method_call(e):
                return False
            e = e.base
        return isinstance(e, Var)

    def plain_element(self, a):
        """`a[j]`, `a[i, 2]`: an element of a local array of numbers, logicals or texts whose subscripts are variables or whole numbers
        written out (looked at again to find its address, as Boreas does, with nothing to work out twice)."""
        t = self.vtypes.get(a.name) if isinstance(a, Apply) else None
        return t is not None and a.bracket and a.chain is None and t.rank == len(a.args) and not t.optional and a.name not in self.allocs \
            and t.kind in (*KINDS, "string") and a.name in self.locals_of_body \
            and all(isinstance(x, Num) or (isinstance(x, Var) and x.name in self.vtypes and self.vtypes[x.name].rank == 0) for x in a.args)

    def places_of_one_variable(self, args, root, params):
        """Are all the arguments of a call that start at `root` single out or inout places inside it: elements of an array, fields, elements of an
        array of structs? They are passed by address, so whether two are the same place is settled when the call runs."""
        for a, (typ, _, intent) in zip(args, params):
            if self.root_name(a) != root:
                continue
            pt = self.param_type(typ)
            if intent == "in" and self.plain_place(a):            # call two(@a[1], a[2]): the same element only if the subscripts agree
                self.alias_ins.add(id(a))
                continue
            if intent not in ("out", "inout") or pt is None or pt.rank != 0 or pt.kind not in (*CKINDS, "string", "struct"):
                return False
            if id(a) in self.entry_infos or self.field_entry(a):
                return False
            if isinstance(a, Apply):
                if not a.bracket or a.chain is not None or any(isinstance(x, (Slice, NamedArg)) for x in a.args):
                    return False
            elif isinstance(a, FieldAccess):
                x = a
                while isinstance(x, FieldAccess):
                    if self.is_method_call(x) or (x.args is not None and not x.args) or (x.chain):
                        return False
                    x = x.base
                if not (isinstance(x, Var) or (isinstance(x, Apply) and x.bracket and x.chain is None)):
                    return False
            elif not isinstance(a, Var):
                return False
        group = [a for a in args if self.root_name(a) == root]
        if any(self.types.get(id(a)) is None for a in group):
            return False
        return all(self.holders(b, self.types[id(a)]) is not None for a in group for b in group if a is not b)

    def plain_place(self, a):
        """Is `a` an element (`a[j]`) or a field (`p.x`, `a[j].x`, `a[j].v[k]`) whose place can be worked out a second time?"""
        if self.plain_element(a):
            return True
        t = self.types.get(id(a))
        if t is None or t.rank != 0 or t.optional or t.kind not in (*CKINDS, "string", "struct"):
            return False
        x = a
        while isinstance(x, FieldAccess):
            if self.is_method_call(x) or x.chain or self.map_sub_type(x) is not None or x.args is not None and not self.plain_subscripts(x.args):
                return False
            x = x.base
        if getattr(x, "name", None) not in self.locals_of_body or x.name in self.out_param_names(self.cur_fn):
            return False
        vt = self.vtypes.get(x.name)
        if vt is None or vt.kind in COLLECTIONS or vt.optional:
            return False
        return isinstance(x, Var) or isinstance(x, Apply) and x.bracket and x.chain is None and self.plain_subscripts(x.args)

    def plain_subscripts(self, args):
        return bool(args) and all(isinstance(x, Num) or isinstance(x, Var) and x.name in self.vtypes and self.vtypes[x.name].rank == 0
                                  and not self.vtypes[x.name].optional for x in args)

    def holders(self, b, t):
        """The parts of the path to the place `b` that are structs of the type `t`, so that a struct at one place may hold `b`:
        for `a[1].home.x`, `a[1]` or `a[1].home`. None when a subscript on the way cannot be worked out a second time."""
        found, x = [], b
        while isinstance(x, FieldAccess):
            x = x.base
            xt = self.types.get(id(x))
            if xt is None:
                return None
            if t.kind == "struct" and xt.kind == "struct" and xt.rank == 0 and xt.name == t.name:
                found.append(x)
        for x in found:
            while isinstance(x, FieldAccess):
                if x.args is not None and not self.plain_subscripts(x.args):
                    return None
                x = x.base
            if isinstance(x, Apply) and not self.plain_subscripts(x.args):
                return None
        return found

    def entries_of_one_map(self, args, root, params):
        """Do all the arguments of a call that start at `root` stand for entries of one map passed as out or inout (whole values or
        arrays, or elements of arrays: `m[k][i]`)? Then they only clash if they are one place (equal keys; an element of an array
        entry and that entry; two elements at one index), which the program checks when it runs."""
        group = [(a, p[2]) for a, p in zip(args, params) if self.root_name(a) == root]
        ids = set()
        for a, intent in group:
            info = self.entry_arg(a)
            if info is None or (info[1] == "set" and intent != "out"):    # (an inout set works in place: no key to compare)
                return False
            if intent == "in":                                             # looked at again to find its place: nothing to work out twice
                subs = [y for x in (*a.args, *(a.chain or ())) for y in ([x.lo, x.hi, x.step] if isinstance(x, Slice) else [x])]
                if not all(x is None or isinstance(x, (Num, Str)) or isinstance(x, Var) and x.name in self.vtypes
                           and self.vtypes[x.name].rank == 0 and not self.vtypes[x.name].optional for x in subs):
                    return False
                self.entry_ins[id(a)] = info
            ids.add(self.map_id(a))
        return len(ids) == 1 and None not in ids

    @staticmethod
    def root_name(a):
        while isinstance(a, FieldAccess):
            a = a.base
        return getattr(a, "name", None)

    def decl_type(self, d):
        if isinstance(d.type, (MapType, SetType)):                          # a map or set: empty at first, copied when assigned
            from .types import parse
            t = parse(d.type)
            return t if d.dims is None and not d.allocatable and self.coll_ok(t) else None
        if not isinstance(d.type, str):
            return None
        if d.type.endswith("?"):                                            # `int? :: n`, `address? :: home`
            base = d.type[:-1]
            if d.dims is not None or d.allocatable or d.const:
                return None
            if base in KINDS or base in ("string", "complex", "file"):
                return Type(base, 0, True)
            return Type("struct", 0, True, base) if base in self.structs else None
        if d.type in self.ifaces:
            if d.dims is not None and len(d.dims) <= MAX_RANK:                 # fixed in size, or allocatable
                return Type("interface", len(d.dims), False, d.type)
            return None if d.dims is not None or d.allocatable else Type("interface", 0, False, d.type)
        if d.type in self.structs:
            if d.dims is not None and len(d.dims) <= MAX_RANK:                 # an array of structs: fixed in size, or allocatable
                return Type("struct", len(d.dims), False, d.type)
            return None if d.dims is not None or d.allocatable else Type("struct", 0, False, d.type)
        if d.type == "file":
            return None if d.dims is not None or d.allocatable or d.const else Type("file")
        if d.type == "string":
            if d.dims is not None and len(d.dims) <= MAX_RANK:                 # a text array: fixed in size, or allocatable
                return Type("string", len(d.dims))
            return None if d.dims is not None or d.allocatable else Type("string")
        if d.type not in CKINDS:
            return None
        rank = len(d.dims) if d.dims is not None else 0
        if rank > MAX_RANK:
            return None
        return Type(d.type, rank)

    STATEMENTS = (Close, Where, MultiAssign, ReturnMany, Decl, Assign, If, Do, DoEach, DoWhile, Print, Call, Return, Stop, Exit, Cycle, Comment, Allocate, Deallocate, SelectType, Select, Break)

    def allocs_of(self, body, f):
        mine = {d.name for d in statements_in(body) if isinstance(d, Decl) and d.allocatable}
        shadowed = {d.name for d in statements_in(body) if isinstance(d, Decl)} | ({n for _, n, _ in f.params} if f is not None else set())
        if self.scope is not None:                           # a module's allocatable array
            mine |= {n for n, slot in self.scope.consts.items() if n not in shadowed and slot[2] and len(slot) > 4}
        return mine

    # -- maps and sets ----------------------------------------------------------------------------------------------
    def chain_ok(self, b):
        """Is `b` a plain variable of this procedure holding a struct, or a chain of plain struct fields of one?"""
        while isinstance(b, FieldAccess):
            bt = self.types.get(id(b))
            if b.args is not None or b.chain or bt is None or bt.optional or bt.kind != "struct" or bt.rank != 0:
                return False
            b = b.base
        bt = self.types.get(id(b))
        if self.struct_element(b):                       # shelf[i].stock: an element of an array of structs of this procedure
            at = self.vtypes.get(b.name)
            return b.name in self.locals_of_body and b.name not in self.typevars and at is not None and at.kind == "struct" \
                and at.rank == 1 and not at.optional
        return isinstance(b, Var) and b.name in self.locals_of_body and b.name not in self.typevars and bt is not None \
            and bt.kind == "struct" and bt.rank == 0 and not bt.optional

    def is_coll_var(self, e):
        """Is `e` a map or set that is a parameter or declared variable of this procedure, or a field of one of its structs?"""
        em = self.entry_map(e)
        if em is not None:                               # g[key]: a set that lives in the map
            return em.args[1].startswith("set[")
        if isinstance(e, FieldAccess):
            t = self.types.get(id(e))
            return e.args is None and not e.chain and t is not None and t.kind in COLLECTIONS and t.rank == 0 \
                and not t.optional and self.chain_ok(e.base)
        return isinstance(e, Var) and (e.name in self.locals_of_body or e.name in self.module_colls) and self.vtypes.get(e.name) is not None \
            and self.vtypes[e.name].kind in COLLECTIONS

    def is_coll_result(self, e):
        """Is `e` a call of a function that gives back a map or set, a literal that stands alone, or a select expression of them?"""
        if isinstance(e, (CollLit, SelectExpr)):
            t = self.types.get(id(e))
            return t is not None and t.known and t.kind in COLLECTIONS
        if not (isinstance(e, Apply) and not e.bracket and self.fn(e.name) is not None and self.fn(e.name).ret is not None):
            return False
        t = self.param_type(self.fn(e.name).ret)
        return t is not None and t.kind in COLLECTIONS

    def nested_get(self, e):
        """Is `e` get(m, k) of a map variable whose values are sets or arrays?"""
        if not (isinstance(e, Apply) and not e.bracket and e.name == "get" and self.fn("get") is None and "get" not in self.vtypes
                and len(e.args) == 2 and not any(isinstance(a, NamedArg) for a in e.args)
                and (self.is_coll_var(e.args[0]) or isinstance(e.args[0], (CollLit, SelectExpr)) and self.is_coll_result(e.args[0]))):
            return False
        ct = self.coll_type(e.args[0])
        return ct is not None and ct.kind == "map" and ct.args[1] in NESTED

    def coll_type(self, e):
        if isinstance(e, (CollLit, SelectExpr)):
            return self.types[id(e)]
        if self.is_coll_result(e):
            return self.param_type(self.fn(e.name).ret)
        if self.entry_map(e) is not None:
            return self.nested_type(self.entry_map(e).args[1])
        return self.types[id(e)] if isinstance(e, FieldAccess) else self.vtypes[e.name]

    @staticmethod
    def nested_type(vs):
        """The Type of what a map's entries are when they are sets or arrays (`set[string]`, `int[]`)."""
        return Type("set", 0, False, "", (vs[4:-1],)) if vs.startswith("set[") else Type(vs[:vs.index("[")], vs.count(",") + 1)

    def entry_map(self, e, chained=False):
        """For `g[key]` or `r.m[key]` (with `[i]` after it, if `chained`) where the map's entries are sets or arrays: the map's
        Type, else None. (Worked out when the procedure is checked, where its variables are known; remembered for when it is written.)"""
        if self.checked:
            return self.entry_maps.get((id(e), chained))
        vt = self.entry_map_work(e, chained)
        if vt is not None:
            self.entry_maps[(id(e), chained)] = vt
        return vt

    def entry_map_work(self, e, chained):
        if isinstance(e, Apply) and e.bracket and (e.chain is not None) == chained \
                and (e.name in self.locals_of_body or e.name in self.module_colls) and len(e.args) == 1 and not isinstance(e.args[0], (Slice, NamedArg)):
            vt = self.vtypes.get(e.name)
        elif isinstance(e, FieldAccess) and not chained:
            vt = self.map_sub_type(e)
        elif isinstance(e, FieldAccess) and e.chain is not None:     # r.m[key][i]
            vt = self.map_sub_work(e, chained=True)
        else:
            return None
        return vt if vt is not None and vt.kind == "map" and vt.args[1] in NESTED else None

    def map_sub_type(self, e):
        """For `r.m[key]` (a subscripted map field of a struct): the map's Type, else None. (Worked out when the procedure is
        checked, where its variables are known; remembered for when it is written.)"""
        if self.checked:
            return self.map_subs.get(id(e))
        t = self.map_sub_work(e)
        if t is not None:
            self.map_subs[id(e)] = t
            return t
        return self.map_subs.get(id(e))

    def map_sub_work(self, e, chained=False):
        if not (isinstance(e, FieldAccess) and e.bracket and e.args is not None and bool(e.chain) == chained and len(e.args) == 1
                and not isinstance(e.args[0], (Slice, NamedArg))):
            return None
        bt = self.types.get(id(e.base))
        if bt is None or bt.kind != "struct" or bt.rank != 0 or bt.optional or not self.chain_ok(e.base):
            return None
        for fd in self.structs[bt.name].fields:
            if fd.name == e.field:
                t = self.fcoll(fd)
                return t if t is not None and t.kind == "map" else None
        return None

    def key_ok(self, ct, node, where, who=None):
        """The key `node` is of the kind the collection `ct` takes (anything else is a run-time error in Boreas). An
        optional key of that kind is unwrapped where Boreas's message for an absent one is known: `who` is how it
        names the collection ("the map 'm'", "a set", ...)."""
        kt = self.types.get(id(node))
        want = ct.args[0]
        self.key_names[id(node)] = who or ""
        if who is not None and kt is not None and kt.rank == 0 and kt.optional \
                and (kt.kind in WHOLE if want in WHOLE else kt.kind == "string"):
            self.may_be_null(node, f"{who} has {want} {'members' if ct.kind == 'set' else 'keys'}, got null")
            return
        if kt is None or kt.rank != 0 or kt.optional or not (kt.kind in WHOLE if want in WHOLE else kt.kind == "string"):
            self.refuse(f"a key that is not {'text' if want == 'string' else 'a whole number'}", where)

    def value_ok(self, ct, node, where, named=False):
        """The value `node` can be stored in the map `ct` (a whole number goes into a real map as a real). `named`: the message for a
        whole number too large for the map's kind is known (see store_cell); elsewhere only a literal that fits is taken."""
        vt = self.types.get(id(node))
        want = ct.args[1]
        if want in NESTED:
            nt = self.nested_type(want)
            if nt.kind == "set":
                self.check_coll_value(node, nt, where, named)
            elif vt is None or vt.rank != nt.rank or vt.optional or not self.array_goes_in(vt, nt, node, named):
                self.refuse(f"a value that is not what the map holds ({want})", where)
            return
        ok = vt is not None and vt.rank == 0 and (
            vt.kind in WHOLE and (named or WHOLE.index(vt.kind) <= WHOLE.index(want) or self.literal_fits(node, want)) if want in WHOLE else
            vt.kind in NUMERIC if want in ("real", "real32") else vt.kind in CKINDS and vt.kind != "logical" if want == "complex" else vt.kind == want)
        if ok:                                              # (one that is not surely there was a mistake before running)
            self.may_be_null(node, f"cannot assign null to {want} (declare it '{want}?' to allow null)")
        if not ok:
            self.refuse(f"a value that is not what the map holds ({want})", where)

    def array_goes_in(self, vt, nt, node, named):
        """An array of type `vt` can be stored as an `nt`: `named`, as for a single value, when a number that does not fit can be reported."""
        if nt.kind in WHOLE and vt.kind in WHOLE:
            items = [node] if not isinstance(node, (ArrayLit, MatrixLit)) else \
                node.items if isinstance(node, ArrayLit) else [x for row in node.rows for x in row]
            return bool(named) or WHOLE.index(vt.kind) <= WHOLE.index(nt.kind) or all(self.literal_fits(x, nt.kind) for x in items)
        return vt.kind == nt.kind or (nt.kind in ("real", "real32") and vt.kind in NUMERIC) or (nt.kind == "complex" and vt.kind in NUMERIC)

    def check_coll_value(self, e, target, where, named=False):
        """`e` stored in, compared with or passed as a collection of type `target`: a variable of exactly that type, or a literal."""
        if isinstance(e, CollLit):
            self.coll_ok_nodes.add(id(e))
            if (e.kind == "map" and target.kind == "set") or (e.kind == "set" and target.kind == "map"):
                self.refuse(f"a {e.kind} literal where a {target.kind} is needed", where)
            for k in e.keys:                                 # an optional key: present, or Boreas's message
                kt, want = self.types.get(id(k)), target.args[0]
                if kt is not None and kt.rank == 0 and kt.optional and (kt.kind in WHOLE if want in WHOLE else kt.kind == "string"):
                    self.opt_ok.add(id(k))                   # (checked once every key is worked out: see coll_value)
                    continue
                self.key_ok(target, k, where)
                if want in WHOLE and WHOLE.index(kt.kind) > WHOLE.index(want) and not (named or self.literal_fits(k, want)):
                    self.refuse(f"a key that may not fit in {want}", where)
            if target.kind == "map":
                for x in e.values:
                    self.value_ok(target, x, where, named)
            return
        if isinstance(e, Apply) and not e.bracket and self.fn(e.name) is not None:      # what a function gives back
            t = self.param_type(self.fn(e.name).ret) if self.fn(e.name).ret is not None else None
            if t is None or t.kind != target.kind or t.args != target.args:
                self.refuse("a map or set that is not a variable of the same type", where)
            self.coll_ok_nodes.add(id(e))
            return
        t = self.coll_type(e) if self.is_coll_var(e) else self.types.get(id(e)) if isinstance(e, (SelectExpr, Pre)) else None
        if t is None or t.kind != target.kind or t.args != target.args:
            self.refuse("a map or set that is not a variable of the same type", where)
        self.coll_ok_nodes.add(id(e))

    def is_coll_call(self, s):
        if self.checked:
            return id(s) in self.coll_calls
        found = s.receiver is None and s.name in ("add", "remove") and self.fn(s.name) is None and s.name not in self.vtypes
        if found:
            self.coll_calls.add(id(s))
        return found

    def check_entry_element(self, e):
        """`m["a"][i]`, `m["a"][1, :]`: an element or a section of an array that lives in a map."""
        em = self.entry_map(e, True)
        rank = self.nested_type(em.args[1]).rank if em is not None and em.args[1] in NESTED and not em.args[1].startswith("set[") else 0
        if not rank or len(e.chain) != rank or any(isinstance(x, NamedArg) for x in e.chain):
            stop = self.chain_error(e)
            if stop is None:
                self.refuse("a chained subscript", e)
            self.chain_errors[id(e)] = stop
            return
        self.null_subscripts(e.chain)
        parts = [x for sub in e.chain for x in ([sub.lo, sub.hi, sub.step] if isinstance(sub, Slice) else [sub])]
        for x in parts:                                                            # `m["a"][2:3]`: a section of the entry
            it = self.types.get(id(x)) if x is not None else None
            if x is not None and (it is None or it.rank != 0 or it.kind not in WHOLE):
                self.refuse("an array subscript that is not a whole number", e)
        self.key_ok(em, e.args[0], e, self.named(em, e))

    def check_field_entry_element(self, e, where):
        """`r.m["a"][i]`, `r.m["a"][1:2]`: an element or a section of an array that lives in a map field."""
        em = self.entry_map(e, True)
        rank = self.nested_type(em.args[1]).rank if em.args[1] in NESTED and not em.args[1].startswith("set[") else 0
        if not rank or len(e.chain) != rank or any(isinstance(x, NamedArg) for x in e.chain):
            stop = self.chain_error(e)
            if stop is None:
                self.refuse("a chained subscript of a map field", where)
            self.chain_errors[id(e)] = stop
            return
        self.null_subscripts(e.chain)
        for x in [y for sub in e.chain for y in ([sub.lo, sub.hi, sub.step] if isinstance(sub, Slice) else [sub])]:
            it = self.types.get(id(x)) if x is not None else None
            if x is not None and (it is None or it.rank != 0 or it.kind not in WHOLE):
                self.refuse("an array subscript that is not a whole number", where)
        self.key_ok(em, e.args[0], where, self.named(em, e))

    def chain_error(self, e):
        """For `x[...][...]` that Boreas stops at: (what it works out first, the message), else None. A map whose values
        are not arrays (its key first), a map of arrays of another rank (the key, then the entry), an array (whether it is
        allocated, nothing else)."""
        from .values import describe_array_type
        params = {p[1] for p in self.cur_fn.params} if self.cur_fn is not None else set()
        if isinstance(e, FieldAccess) and self.entry_map(e, True) is not None and self.shown_name(e) is not None:
            vt, name = self.entry_map(e, True), self.shown_name(e)
            if vt.args[1].startswith("set["):
                return "key", f"an entry of '{name}' is a set, so test a member with has(m[key], x)"
            rank = self.nested_type(vt.args[1]).rank
            return None if len(e.chain) == rank else ("entry", f"this entry of '{name}' is {describe_array_type(vt.args[1])}, so it takes {rank} "
                                                      f"subscript{'s' if rank != 1 else ''}, got {len(e.chain)}")
        if not isinstance(e, Apply) or not e.bracket or any(isinstance(x, NamedArg) for x in (*e.args, *e.chain)) \
                or (e.name not in self.locals_of_body and e.name not in params):
            return None
        vt, name = self.vtypes.get(e.name), e.name
        if vt is None or vt.optional:
            return None
        if vt.kind == "map":
            if len(e.args) != 1 or isinstance(e.args[0], Slice):
                return None
            val = vt.args[1]
            if val.startswith("set["):
                return "key", f"an entry of '{name}' is a set, so test a member with has(m[key], x)"
            if val in CELLS:
                return "key", f"an entry of '{name}' is one {val}, not an array, so it takes no second subscript"
            if val.endswith("]") and val[:val.index("[")] in ARRAY_CELLS:
                rank = val.count(",") + 1
                if len(e.chain) != rank:
                    return "entry", (f"this entry of '{name}' is {describe_array_type(val)}, so it takes {rank} "
                                     f"subscript{'s' if rank != 1 else ''}, got {len(e.chain)}")
            return None
        if vt.kind in COLLECTIONS or vt.rank == 0:
            return None
        return "array", f"'{name}' is not a map, so it takes one subscript list: write {name}[i, j] for a matrix"

    def not_an_array(self, e):
        """`v[1]` of a single number, logical or struct: the program stops when it gets there."""
        vt = self.vtypes.get(e.name) if isinstance(e, Apply) and e.bracket and not e.chain else None
        if vt is None or vt.rank != 0 or vt.kind in (*COLLECTIONS, "string", "proc") or not vt.known:
            return False
        self.chain_errors[id(e)] = "array", f"'{e.name}' is not an array"
        return True

    def chain_fail(self, e):
        """Work out what Boreas does before it stops at `x[...][...]`, then stop with its message."""
        how, msg = self.chain_errors[id(e)]
        if how == "array":
            if e.name in self.allocs:
                self.emit(f'rt_need_alloc({self.vars[e.name][1]}.data, "{e.name}", {self.line});')
        elif how == "entry":
            self.map_read(e)
        else:
            vt, _, _ = self.map_of(e)
            self.key_of(e.args[0], vt)
        self.emit(f'rt_fail({self.line}, "%s", {c_string(msg)});')

    def check_coll_call(self, s):
        """`call add(@seen, x)` and `call remove(@age, key)`: a variable of this procedure (not an `in` parameter) is changed."""
        marks = s.marks or [False] * len(s.args)
        if len(s.args) != 2 or not marks[0] or marks[1]:
            self.refuse(f"a call of '{s.name}' that cannot be made", s)
        first = s.args[0]
        if not self.is_coll_var(first) or self.root_name(first) in self.fixed_names:
            self.refuse(f"'{s.name}' of anything but a map or set variable that this procedure may change", s)
        ct = self.coll_type(first)
        if s.name == "add" and ct.kind != "set":
            self.refuse("add of a map (a map gets entries with m[key] = value)", s)
        self.coll_ok_nodes.add(id(first))
        self.key_ok(ct, s.args[1], s, self.named(ct, first))

    def check_doeach(self, s):
        """`do key, value in m`, `do x in set` and `do x in array`: the loop variables are declared with exactly the kinds they take."""
        src = s.source
        st = self.types.get(id(src))
        nested = None                                       # the Type of the values, when they are sets or arrays
        if self.is_coll_var(src):
            ct = self.coll_type(src)
            if ct.kind == "map" and ct.args[1] in NESTED:
                nested = self.nested_type(ct.args[1])
            self.coll_ok_nodes.add(id(src))
            kinds_ = [ct.args[0]] + ([ct.args[1]] if ct.kind == "map" else [])
        elif isinstance(src, CollLit) and st is not None and st.known:   # do k in {"u", "v"}: the literal is built first
            if len(s.vars) == len(st.args):                  # built with the kinds of the loop variables, where every key and value goes in
                kinds_ = [self.loop_kind(want, getattr(self.vtypes.get(v), "kind", None), nodes)
                          for want, v, nodes in zip(st.args, s.vars, (src.keys, src.values))]
                st = Type(st.kind, 0, False, "", tuple(kinds_))
            if st.kind == "map" and st.args[1] in NESTED:
                nested = self.nested_type(st.args[1])
            self.types[id(src)] = st
            self.check_coll_value(src, st, s)
            kinds_ = [st.args[0]] + ([st.args[1]] if st.kind == "map" else [])
        elif st is not None and st.known and st.kind in COLLECTIONS and st.args:      # what a function or a select expression gives
            if st.kind == "map" and st.args[1] in NESTED:
                nested = self.nested_type(st.args[1])
            self.coll_ok_nodes.add(id(src))
            kinds_ = [st.args[0]] + ([st.args[1]] if st.kind == "map" else [])
        elif st is not None and st.rank >= 1 and (st.kind in (*CKINDS, "string") or isrec(st)):
            kinds_ = [st.kind]
        else:
            self.refuse("a do ... in loop over anything but a map or set variable or an array", s)
        if len(s.vars) != len(kinds_) or len(set(s.vars)) != len(s.vars):
            self.refuse("a do ... in loop with the wrong number of variables", s)
        for i, (name, want) in enumerate(zip(s.vars, kinds_)):
            vt = self.vtypes.get(name)
            plain = name in self.locals_of_body and name not in self.fixed_names and name not in self.typevars and vt is not None \
                and name not in self.allocs
            if nested is not None and i == 1:               # a set of the same type, or an array (not allocatable) of the same kind
                plain = plain or name in self.allocs and name in self.locals_of_body and name not in self.fixed_names
                ok = plain and not vt.optional and vt.rank == nested.rank and vt.kind == nested.kind and (nested.kind != "set" or vt.args == nested.args)
                if not ok:
                    self.refuse(f"the loop variable '{name}', which is not declared as a set or a fixed-size array the values fit", s)
            elif not (plain and vt.rank == 0 and self.loop_takes(vt, Type(want, 0, False, st.name if isrec(st) else ""))):
                self.refuse(f"the loop variable '{name}', which cannot hold a {want}", s)

    def loop_takes(self, vt, t):
        """Can a loop variable of type `vt` be given the elements of type `t` (converted as an assignment would)?"""
        if vt.kind == "interface":
            return t.kind == "struct" and t.name in self.members[vt.name] or t.kind == "interface" and t.name == vt.name
        if isrec(vt) or isrec(t):
            return (vt.kind, vt.name) == (t.kind, t.name)
        return t.kind in self.FITS.get(vt.kind, ())

    def loop_kind(self, want, kind, nodes):
        """The kind the whole numbers `nodes` of a literal walked by a loop are kept in: the loop variable's (`kind`), when each
        is no wider or is written out and fits; else `want`."""
        if want not in WHOLE or kind not in WHOLE:
            return want
        return kind if all(WHOLE.index(self.types[id(x)].kind) <= WHOLE.index(kind) or self.literal_fits(x, kind) for x in nodes) else want

    def check_coll_builtin(self, e):
        name = e.name
        need = {"has": 2, "get": 2, "keys": 1, "values": 1, "size": 1}[name]
        if len(e.args) != need or not (self.is_coll_var(e.args[0]) or self.is_coll_result(e.args[0])):
            self.refuse(f"{name}() of anything but a map or set variable", e)
        ct = self.coll_type(e.args[0]) if not isinstance(e.args[0], (CollLit, SelectExpr)) else self.types[id(e.args[0])]
        if isinstance(e.args[0], CollLit):
            self.check_coll_value(e.args[0], ct, e)
        self.coll_ok_nodes.add(id(e.args[0]))
        if name in ("get", "values") and ct.kind != "map":
            self.refuse(f"{name}() of a set", e)
        if name in ("get", "values") and ct.args[1] in NESTED and id(e) not in self.nested_gets:
            self.refuse(f"{name}() of a map whose values are sets or arrays", e)
        if name in ("has", "get"):
            self.key_ok(ct, e.args[1], e, f"a {ct.kind}" if name == "has" else "the map")

    def check_expr(self, e, strings):
        kind = type(e)
        if id(e) in self.skip or id(e) in self.proc_errors:   # the `:` of an allocatable array's declaration; a procedure
            return                                            # argument Boreas stops at (never evaluated)
        if kind in self.STATEMENTS:
            return
        t0 = self.types.get(id(e))
        if t0 is not None and (t0.optional or t0.kind == "null") and id(e) not in self.opt_ok:
            self.refuse("an optional value (or null) where a plain value is needed", e)
        if kind in (ArrayLit, MatrixLit) and id(e) not in self.lit_stored:   # [k, 1] used anywhere else: an absent item stops it at once
            self.opt_literal(e, "hold")
        if kind is Str:
            if not all(0 < ord(ch) < 128 for ch in e.value):
                self.refuse("text with a character outside ASCII", e)
            return
        if kind in (Var, Apply) and e.name in self.bad_globals and e.name not in self.locals_of_body and (kind is Var or e.bracket):
            self.refuse(f"the module constant or variable '{e.name}' (of a kind not handled)", e)
        if kind is Slice:                               # the parts of a section: checked as the expressions they are
            return
        if kind in (Case, Arm):                         # a case of a select (checked with the statement or expression)
            return
        if kind is SelectExpr:
            t = self.types.get(id(e))
            if not self.kind_ok(t):
                self.refuse(f"a select expression of type {t if t is not None else 'unknown'}", e)
            for a in e.arms:                                # (each converted as an assignment would)
                if t.kind in COLLECTIONS:
                    self.check_coll_value(a.value, t, e)
                    continue
                self.opt_ok.add(id(a.value))
                at = self.types.get(id(a.value))
                if isrec(t) and isinstance(a.value, (ArrayLit, MatrixLit)) and t.kind == "interface":
                    self.same_struct(a.value, t.name, e, t.rank)
                elif isrec(t):
                    if at is None or at.kind != "null" and (at.rank != t.rank or not self.loop_takes(t.element(), at.element())):
                        self.refuse("an arm of a select expression of another type", e)
                elif at is None or at.kind != "null" and (at.rank != t.rank or at.kind not in self.FITS.get(t.kind, (t.kind,))):
                    self.refuse("an arm of a select expression of another kind", e)
            self.check_select(e.subject, [a.values for a in e.arms], e)
            return
        if kind is IsType:
            self.check_type_test(e)
            return
        if kind is NamedArg:                            # `x = 1.0` in a struct's constructor: its value is checked itself
            return
        if kind is FieldAccess and e.args is not None and not e.bracket:          # x.area(): a struct's function
            bt = self.types.get(id(e.base))
            f = None
            if bt is not None and bt.optional:
                self.refuse("a function called on a struct that may be absent", e)
            if bt is not None and bt.rank == 0 and bt.kind == "struct":
                f = self.methods.get((bt.name, e.field))
            elif bt is not None and bt.rank == 0 and bt.kind == "interface":
                f = self.iface_function(bt.name, e.field)
            if f is None or f.ret is None or not self.arity_ok(f, len(e.args) + 1) or e.chain:
                stop = self.method_error(e, bt, f)
                if stop is None:
                    self.refuse(f"the call of '{e.field}' on a struct", e)
                self.method_errors[id(e)] = stop
                return
            self.opt_ok.update(id(a) for a in e.args)
            self.check_call_args(f, [e.base] + list(e.args), e)
            t = self.types.get(id(e))
            if not self.kind_ok(t):
                self.refuse(f"a result of type {t if t is not None else 'unknown'}", e)
            return
        if kind is FieldAccess and e.chain and self.entry_map(e, True) is not None:     # r.m[key][i]
            self.check_field_entry_element(e, e)
            return
        if kind is FieldAccess and self.map_sub_type(e) is not None:             # r.m[key]
            self.key_ok(self.map_sub_type(e), e.args[0], e, self.named(self.map_sub_type(e), e))
            return
        if kind is FieldAccess and t0 is not None and t0.kind in COLLECTIONS:     # r.m (used where its place is handled)
            if not self.is_coll_var(e):
                self.refuse("a map or set field of anything but a variable's struct", e)
            if id(e) not in self.coll_ok_nodes:
                self.refuse("a map or set used in an expression", e)
            return
        if kind is FieldAccess and not self.is_method_call(e) and self.types.get(id(e.base)) is not None and self.types[id(e.base)].optional:
            if self.dotted(e.base) is None:
                self.refuse("a field of an optional struct that is not a variable or a field of one", e)
            self.opt_ok.add(id(e.base))
        if kind is FieldAccess:
            src = self.field_source(e, e)
            t = self.types.get(id(e))
            if self.kind_ok(t) and t.rank != 0 and self.whole_field_ok(e):
                return                                  # a whole array field, read as an array in place
            if self.kind_ok(t) and self.field_section(e):
                self.null_subscripts(e.args)            # (r.v[1:k?])
                return                                  # a section of an array field: its bounds are checked as expressions
            if not self.kind_ok(t) or t.rank != 0:
                if id(e) not in self.skip:
                    self.refuse(f"a field of type {t if t is not None else 'unknown'}", e)
                return
            if e.args is not None:                      # one element of an array field: the subscript is a whole number
                self.null_subscripts(e.args)            # (r.v[k?])
                for a in e.args:
                    at = self.types.get(id(a))
                    if at is None or at.rank != 0 or at.kind not in WHOLE:
                        self.refuse("an array field subscript that is not a whole number", e)
            if t.kind == "interface" and self.dotted(e) is None:
                self.refuse("an interface field of a computed value", e)
            return
        if kind is Null:
            return
        if kind is CollLit:                              # a literal is checked where it is stored, compared or passed
            if id(e) not in self.coll_ok_nodes:
                self.refuse("a map or set literal where its type is not known", e)
            return
        if kind is Binary and e.op == "??" and self.nested_get(e.left):     # get(g, "a") ?? s: the entry, or the fallback, copied
            ct = self.coll_type(e.left.args[0])
            nt = self.nested_type(ct.args[1])
            if nt.kind == "set":
                if id(e) not in self.nested_gets:                # (in a chain: seen to already)
                    self.check_coll_value(e.right, nt, e)
            else:
                rt = self.types.get(id(e.right))
                if self.nested_get(e.right) and rt is not None and (rt.kind, rt.rank) == (nt.kind, nt.rank) and id(e) in self.nested_gets:
                    self.opt_ok.add(id(e.right))                     # (the first two of get(m, k) ?? get(m, j) ?? v)
                elif rt is None or rt.rank != nt.rank or rt.optional or not self.fallback_ok(rt, nt.kind):
                    self.refuse(f"a fallback of ?? that is not what the map holds ({ct.args[1]})", e)
            self.nested_gets.add(id(e.left))
            self.opt_ok.add(id(e.left))
            return
        if kind is Binary and e.op == "??" and isinstance(e.left, Binary) and e.left.op == "??" and self.nested_get(e.left.left):     # get(m, k) ?? get(m, j) ?? v
            nt = self.nested_type(self.coll_type(e.left.left.args[0]).args[1])
            if nt.kind == "set" and self.nested_get(e.left.right) and self.coll_type(e.left.right.args[0]).args[1] == f"set[{nt.args[0]}]":
                self.check_coll_value(e.right, nt, e)
                self.nested_gets.update((id(e.left), id(e.left.left), id(e.left.right)))
                self.opt_ok.update((id(e.left), id(e.left.left), id(e.left.right)))
                return
            lt, rt = self.types.get(id(e.left)), self.types.get(id(e.right))
            if not self.nested_get(e.left.right) or lt is None or not lt.known or rt is None or rt.rank != lt.rank or rt.optional \
                    or not self.fallback_ok(rt, lt.kind):
                self.refuse("a chain of ?? of anything but arrays or sets of maps", e)
            self.opt_ok.update((id(e.left), id(e.left.right)))
            self.nested_gets.update((id(e.left), id(e.left.right)))
            return
        if kind is Binary and e.op in ("==", "/=") and (self.nested_get(e.left) and type(e.right) is Null or self.nested_get(e.right) and type(e.left) is Null):
            self.got_alone(e.left if type(e.right) is Null else e.right, e)       # get(m, k) == null
            self.opt_ok.update((id(e.left), id(e.right)))
            return
        if kind is Binary:                               # two maps or sets compared (either side may be a literal)
            lt, rt = self.types.get(id(e.left)), self.types.get(id(e.right))
            lcoll = (lt is not None and lt.kind in COLLECTIONS) or isinstance(e.left, CollLit)
            rcoll = (rt is not None and rt.kind in COLLECTIONS) or isinstance(e.right, CollLit)
            if (lcoll or rcoll) and e.op in ("==", "/=") and "null" in {t.kind for t in (lt, rt) if t is not None}:       # m == null: it is always there
                e_, t_ = (e.left, lt) if lcoll else (e.right, rt)
                if t_ is not None and t_.kind in COLLECTIONS:
                    self.check_coll_value(e_, t_, e, True)
                    self.opt_ok.add(id(e.right if lcoll else e.left))
                    return
            if lcoll or rcoll:
                tgt = lt if lt is not None and lt.kind in COLLECTIONS else rt
                if e.op not in ("==", "/=") or tgt is None or tgt.kind not in COLLECTIONS or not self.kind_ok(tgt):
                    self.refuse(f"a map or set with the operator '{e.op}'", e)
                self.check_coll_value(e.left, tgt, e, True)
                self.check_coll_value(e.right, tgt, e, True)
                return
        if kind is Gen:
            if id(e) not in self.gen_ok:                     # (only inside the array literal that checked it)
                self.refuse("a generator outside a one-dimensional array literal", e)
            return
        if kind not in (Num, Bool, Var, Unary, Binary, Apply, ArrayLit, MatrixLit):
            if kind is IsType:
                self.refuse("a type test", e)
            self.refuse(f"a {kind.__name__}", e)
        if kind in (Unary, Binary):
            operands = (e.operand,) if kind is Unary else (e.left, e.right)
            if any(self.is_optional_value(x) for x in operands):             # which operators take an optional operand
                kinds_ = {self.types[id(x)].kind for x in operands}
                numeric = all(self.types[id(x)].kind in NUMERIC for x in operands)
                withcx = all(self.types[id(x)].kind in (*NUMERIC, "complex") for x in operands)
                if kind is Unary:
                    ok = e.op in ("-", "not") and self.types[id(e.operand)].kind != "null"
                elif e.op == "??":
                    ok = self.types[id(e.left)].optional and self.types[id(e.right)].kind != "null" and \
                        self.coalesce_ok(e)
                elif e.op in ("==", "/="):
                    ok = "null" in kinds_ or withcx or kinds_ in ({"string"}, {"logical"})
                else:
                    ok = (e.op in ("+", "-", "*", "/", "**", "+%", "-%", "*%", "<", "<=", ">", ">=") and numeric) \
                        or (e.op in ("+", "-", "*", "/", "**") and withcx) \
                        or (e.op in ("and", "or") and kinds_ == {"logical"}) \
                        or (e.op in ("+", "<", "<=", ">", ">=") and kinds_ == {"string"})
                if not ok:
                    self.refuse(f"an optional operand of '{e.op}'", e)
                self.opt_ok.update(id(x) for x in operands)
            for x in ((e.operand,) if kind is Unary else (e.left, e.right)):
                xt = self.types.get(id(x))
                if isrec(xt) and e.op in ("==", "/=") and any((t := self.types.get(id(y))) is not None and t.kind == "null" for y in operands):
                    continue                                 # (`p == null` of one that is always there)
                if isrec(xt) and e.op != "??":
                    self.refuse(f"a struct with the operator '{e.op}'", e)
            kinds = {self.types[id(x)].kind if self.types.get(id(x)) is not None else None
                     for x in ((e.operand,) if kind is Unary else (e.left, e.right))}
            if any((x_t := self.types.get(id(x))) is not None and x_t.kind == "string" and x_t.rank > 0
                   for x in ((e.operand,) if kind is Unary else (e.left, e.right))) and \
                    (kind is Unary or e.op not in ("+", "==", "/=", "<", "<=", ">", ">=")):
                self.refuse(f"an array of texts with the operator '{e.op}'", e)
            if "string" in kinds:                       # text: joined with +, compared; anything else is the checker's error
                ok = kind is Binary and e.op in ("+", "==", "/=", "<", "<=", ">", ">=", "??") and (kinds == {"string"} or (e.op in ("==", "/=", "??") and kinds <= {"string", "null"}))
                if not ok:
                    self.refuse(f"text with the operator '{e.op}'", e)
        if kind is Unary and e.op not in ("-", "+", "not"):
            self.refuse(f"the operator '{e.op}'", e)
        if kind is Binary and e.op not in ("+", "-", "*", "/", "**", "==", "/=", "<", "<=", ">", ">=", "and", "or", "??", "+%", "-%", "*%"):
            self.refuse(f"the operator '{e.op}'", e)
        if kind is Binary and e.op in ("+%", "-%", "*%"):             # they wrap around, so only whole numbers
            if any(self.types.get(id(x)) is None or self.types[id(x)].kind not in WHOLE for x in (e, e.left, e.right)):
                self.refuse(f"the operator '{e.op}' on anything but whole numbers", e)
        if kind in (ArrayLit, MatrixLit):
            items = e.items if kind is ArrayLit else [x for row in e.rows for x in row]
            if kind is ArrayLit and any(isinstance(x, Gen) or (self.types.get(id(x)) is not None and self.types[id(x)].rank == 1) for x in items):
                self.check_dynamic_literal(e)
            elif kind is ArrayLit and self.text_literal(e):
                pass
            elif not items and self.types[id(e)].known:
                pass                                         # `[]`: it has the kind of the place it goes to
            elif any(self.types.get(id(x)) is None or self.types[id(x)].rank != 0 or isinstance(x, Gen)
                     or self.types[id(x)].kind == "string" and not (kind is MatrixLit and self.types[id(e)].kind == "string")
                     for x in items) or not items:
                self.refuse("an array literal of anything but single values", e)
        if kind is Apply and not e.bracket and e.name in NULL_CALL and self.fn(e.name) is None and e.name not in self.vtypes \
                and len(e.args) > 1 and not any(isinstance(a, NamedArg) for a in e.args):
            ts = [self.types.get(id(a)) for a in e.args]        # mod(k?, 3), left(s, k?): all worked out, then Boreas's checks
            if all(t is not None and t.rank == 0 for t in ts):
                self.opt_ok.update(id(a) for a, t in zip(e.args, ts) if t.optional)
                if any(t.optional for t in ts):
                    self.null_calls.add(id(e))
        elif kind is Apply and not e.bracket and e.name in NULL_ARG and self.fn(e.name) is None and e.name not in self.vtypes \
                and e.args and not any(isinstance(a, NamedArg) for a in e.args) and all(self.simple(a) for a in e.args[1:]):
            self.may_be_null(e.args[0], NULL_ARG[e.name])        # sqrt(x?), len(s?): present, or Boreas's message
        if kind is Apply and not e.bracket and e.name in ("min", "max") and self.fn(e.name) is None and e.name not in self.vtypes \
                and len(e.args) >= 2 and not any(isinstance(a, NamedArg) for a in e.args):
            for a in e.args:                                   # min(k?, 2): all worked out, then present, or the message
                at = self.types.get(id(a))
                if at is not None and at.optional and at.rank == 0 and at.kind in NUMERIC:
                    self.opt_ok.add(id(a))
        if kind is Apply and not e.bracket and e.name == "text" and self.fn(e.name) is None and e.name not in self.vtypes \
                and len(e.args) == 1 and not isinstance(e.args[0], NamedArg):
            at = self.types.get(id(e.args[0]))
            if at is not None and (at.kind == "null" or at.optional and at.rank == 0 and at.kind in (*KINDS, "string", "complex", "struct")):     # text(x?): "null" when absent
                self.opt_ok.add(id(e.args[0]))
        if kind is Apply and e.bracket and not e.chain and (
                self.vtypes[e.name] is not None and self.vtypes[e.name].rank > 0 and self.vtypes[e.name].kind not in COLLECTIONS
                if e.name in self.vtypes else self.scope is not None and e.name in self.scope.consts and self.scope.consts[e.name][2]):
            self.null_subscripts(e.args)                    # (an array of this procedure, or a module's)
        if kind is Apply and e.bracket and not e.chain and len(e.args) == 1 and self.text_name(e.name):
            if not isinstance(e.args[0], Slice):                # w[k?]: present, or Boreas's message
                self.may_be_null(e.args[0], f"the index of '{e.name}' must be an integer")
            elif e.args[0].step is None:                       # w[k?:k? + 1]: both ends worked out, then checked (string_part)
                for x in (e.args[0].lo, e.args[0].hi):
                    t = self.types.get(id(x)) if x is not None else None
                    if t is not None and t.optional and t.rank == 0 and t.kind in WHOLE:
                        self.opt_ok.add(id(x))
        if kind is Apply and e.name in CONVERTERS and not e.bracket and self.fn(e.name) is None and e.name not in self.vtypes \
                and len(e.args) == 1 and not isinstance(e.args[0], NamedArg):
            at = self.types.get(id(e.args[0]))
            if at is not None and at.optional and at.rank == 0 and (at.kind in KINDS or (at.kind == "complex" and e.name in ("real", "real32"))):      # real(x?), int(x?): x must be present
                self.opt_ok.add(id(e.args[0]))
        if kind is Apply:
            if e.chain:
                self.check_entry_element(e)
                if id(e) in self.chain_errors:
                    return
            if any(isinstance(a, Slice) for a in e.args) and not e.bracket:
                self.refuse("part of an array", e)
            if self.not_an_array(e):
                return
            vt = self.vtypes.get(e.name) if (e.name in self.locals_of_body or e.name in self.module_colls) else None
            if e.bracket and vt is not None and vt.kind in COLLECTIONS:        # age["ann"]
                if vt.kind != "map" or len(e.args) != 1 or isinstance(e.args[0], (Slice, NamedArg)):
                    self.refuse("a set, or a map with more than one key, subscripted", e)
                self.key_ok(vt, e.args[0], e, self.named(vt, e))
            elif e.bracket:
                if e.name not in self.vtypes and not (self.scope is not None and e.name in self.scope.consts):    # sqrt[4.0]: Boreas's error
                    self.refuse(f"'{e.name}' with square brackets, which is not a variable", e)
                rt = self.types.get(id(e))
                if isrec(rt) and not self.struct_element(e) and not self.struct_section(e):
                    self.refuse("part of an array of structs", e)
                at = vt
                if at is None and e.name not in self.vtypes and self.scope is not None and e.name in self.scope.consts:
                    g = self.global_for(e.name, self.scope.consts[e.name])            # (a module's array)
                    at = g[1] if g is not None else None
                if at is not None and at.kind == "string" and at.rank >= 1:           # an element or a section of an array of texts
                    if any(isinstance(a, NamedArg) for a in e.args):
                        self.refuse("a part of an array of texts", e)
                    for a in e.args:
                        xt = self.types.get(id(a))
                        if not isinstance(a, Slice) and (xt is None or xt.rank != 0 or xt.kind not in WHOLE):
                            self.refuse("a subscript that is not a whole number", e)
                elif rt is not None and rt.kind == "string":                  # s[i] or s[lo:hi] of a text variable
                    a = e.args[0] if len(e.args) == 1 else None
                    if a is None or isinstance(a, NamedArg):            # (a step is Boreas's error, made when it runs)
                        self.refuse("a part of a text written any other way than s[i] or s[lo:hi]", e)
                    for x in ([a.lo, a.hi] if isinstance(a, Slice) else [a]):
                        xt = self.types.get(id(x)) if x is not None else None
                        if x is not None and (xt is None or xt.rank != 0 or xt.kind not in WHOLE):
                            self.refuse("a text index that is not a whole number", e)
            elif e.name in self.structs:
                self.visible(e.name, e)
                self.opt_ok.update(id(a.value if isinstance(a, NamedArg) else a) for a in e.args)
                self.check_constructor(e)
            elif self.fn(e.name) is not None:
                self.opt_ok.update(id(a) for a in e.args)
                self.check_call_args(self.fn(e.name), e.args, e)
            elif e.name not in BUILTINS:
                self.refuse(f"the function '{e.name}'", e)
            elif e.name == "present" and len(e.args) == 1 and self.nested_get(e.args[0]):
                self.got_alone(e.args[0], e)
            elif e.name == "present":
                if len(e.args) != 1 or self.types.get(id(e.args[0])) is None or self.types[id(e.args[0])].rank != 0:
                    self.refuse("present() of anything but one single value", e)
                self.opt_ok.add(id(e.args[0]))
            elif e.name == "need":
                at = self.types.get(id(e.args[0])) if len(e.args) == 1 else None
                if at is None or at.rank != 0 or at.kind in ("interface", "null", *COLLECTIONS):
                    self.refuse("need() of anything but one single value", e)
                self.opt_ok.add(id(e.args[0]))
            else:
                for a in e.args:
                    at = self.types.get(id(a))
                    if isrec(at) and at.rank >= 1 and e.name == "size" or e.name == "text" and at is not None and self.shown_text(at):
                        continue
                    if at is not None and at.kind == "file" and not (e.name in ("read_line", "read_bytes", "present") and at.rank == 0):
                        self.refuse(f"a file as an argument of '{e.name}'", e)
                    if e.name in ("max", "min", "merge") and self.text_pick(e):
                        continue
                    if e.name == "allocated":
                        continue                                    # (check_builtin looks at it)
                    if at is not None and at.kind == "string" and at.rank > 0:
                        if e.name not in ("size", "join", "maxloc", "minloc", "findloc", "cshift", "text", "reshape", "transpose",
                                          "flatten", "shape", "lbound", "ubound", "pack", "spread", "sort", "sort_index"):
                            self.refuse(f"an array of texts as an argument of '{e.name}'", e)
                        continue
                    if e.name in ("findloc", "spread") and at is not None and at.kind == "string" and at.rank == 0 and not at.optional:
                        continue                                    # (the text to look for in an array of texts, or to copy)
                    if isrec(at) and not at.optional and e.name == "merge" and a is not e.args[-1]:
                        continue
                    if isrec(at) and not at.optional and at.rank >= (0 if e.name == "spread" else 1) and a is e.args[0] and e.name in MOVES:
                        continue
                    if at is not None and (isrec(at) or (at.kind == "string" and e.name not in STRFUNCS | FORMATFUNCS | COLLFUNCS | SYSTEM | TEXTARR | FILEFUNCS | MORETEXT)):
                        self.refuse(f"{'a struct' if at.kind == 'struct' else 'text'} as an argument of '{e.name}'", e)
                if any(isinstance(a, NamedArg) for a in e.args):
                    self.refuse(f"a named argument of {e.name}()", e)
                self.check_builtin(e)
        if id(e) in self.nested_gets:                     # get(g, k) ?? s: a set or array that may be absent, used there alone
            return
        t = self.types.get(id(e))
        if t is not None and t.kind in COLLECTIONS and id(e) not in self.coll_ok_nodes:
            self.refuse("a map or set used in an expression", e)
        if id(e) in self.iface_literals:                  # (structs of several types, stored item by item: st_assign)
            return
        if kind in (ArrayLit, MatrixLit, Gen) and t is not None and t.kind == "null" and (kind is Gen or id(e) in self.opt_lits):
            return                                        # println([null, null])
        if not self.kind_ok(t):
            self.refuse(f"an expression of type {t if t is not None else 'unknown'}", e)

    def check_constructor(self, e):
        """`point(1.0, 2.0)` / `point(x = 1.0)`: only the calls that cannot go wrong at run time (every field given
        once, or left to its default) are compiled."""
        r = self.structs[e.name]
        pos = [a for a in e.args if not isinstance(a, NamedArg)]
        named = [a for a in e.args if isinstance(a, NamedArg)]
        names = [f.name for f in r.fields]
        if len(pos) > len(r.fields) or (not named and any(f.init is None and not isinstance(f.type, (MapType, SetType)) for f in r.fields[len(pos):])):
            self.refuse(f"a call of {e.name}() with the wrong number of values", e)
        given = names[:len(pos)]
        for a in named:
            if a.name not in names or a.name in given:
                self.refuse(f"a call of {e.name}() naming a field wrongly", e)
            given.append(a.name)
        by_name = {f.name: f for f in r.fields}
        for fname, a in zip(given, pos + named):
            value = a.value if isinstance(a, NamedArg) else a
            fc = self.fcoll(by_name[fname])
            if fc is not None:
                self.check_coll_value(value, fc, e, True)
                continue
            ft = self.fbase(by_name[fname])
            if by_name[fname].dims is not None:
                ftp = self.field_type(by_name[fname])
                vt = self.types.get(id(value))
                if isrec(ftp) and not ftp.optional:
                    rank = len(by_name[fname].dims)
                    if (vt is None or not vt.known or vt.rank != rank and not 1 <= vt.rank * (vt.kind == "struct") <= MAX_RANK) and id(value) not in self.iface_literals:
                        if ftp.kind != "interface" or not isinstance(value, (ArrayLit, MatrixLit)):
                            self.refuse(f"a call of {e.name}() giving the array field '{fname}'", e)
                    self.same_struct(value, ftp.name, e, rank=vt.rank if vt is not None and vt.known and vt.rank else rank)    # an array of the structs (or a literal of ones that fit)
                    continue
                if ftp.kind not in (*CKINDS, "string") or ftp.optional \
                        or not self.fits_array_field(ftp.kind, vt, ranks=(1, 2, 3)):
                    self.refuse(f"a call of {e.name}() giving the array field '{fname}'", e)
                continue
            if self.fopt(by_name[fname]) or self.is_optional_value(value):
                if not self.fopt(by_name[fname]):
                    self.refuse(f"a call of {e.name}() giving an optional value to the plain field '{fname}'", e)
                self.check_store(value, self.field_type(by_name[fname]), e)
            elif ft in self.structs or ft in self.ifaces:
                self.same_struct(value, ft, e)
            else:
                self.fits(value, ft, f"the field '{fname}'", e)

    def check_string_function(self, e):
        """The text functions: the arguments must be exactly what the function takes (anything else is a run-time error
        the compiler does not reproduce)."""
        name = e.name
        if name in CONVERSIONS and len(e.args) == 1:                       # (text that may be absent gives an absent number)
            self.opt_ok.add(id(e.args[0]))
        kinds = [self.types[id(a)].kind if self.types.get(id(a)) is not None and self.types[id(a)].rank == 0 else None for a in e.args]
        shapes = {"trim": ["string"], "upper": ["string"], "lower": ["string"], "len": ["string"], "len_trim": ["string"],
                  "repeat": ["string", WHOLE], "contains": ["string", "string"], "starts_with": ["string", "string"],
                  "ends_with": ["string", "string"], "index": ["string", "string"],
                  "to_integer": ["string"], "to_real": ["string"], "to_logical": ["string"], "adjustl": ["string"],
                  "adjustr": ["string"], "iachar": ["string"], "scan": ["string", "string"], "verify": ["string", "string"],
                  "replace": ["string", "string", "string"]}[name]
        if name in ("index", "scan", "verify") and len(e.args) == 3:
            shapes = shapes + ["logical"]
        if len(kinds) != len(shapes) or any(k is None or k not in ((w,) if isinstance(w, str) else w) for k, w in zip(kinds, shapes)):
            self.refuse(f"{name}() of anything but what it takes", e)

    @staticmethod
    def shown_text(t):
        """Is text() of a value of the type `t` made by printing it (a struct, a map or set, null)?"""
        return t.kind in ("struct", "interface", "null", *COLLECTIONS)

    def check_format_function(self, e):
        """text, tf, right, left, fixed, scientific, general: single values of the kinds each one takes."""
        name, args = e.name, e.args
        kinds = [self.types[id(a)].kind if self.types.get(id(a)) is not None and self.types[id(a)].rank == 0 else None for a in args]
        ints, numbers = WHOLE, NUMERIC
        shown = (*KINDS, "string")
        if name == "text" and len(args) == 1 and not isinstance(args[0], NamedArg) and self.types.get(id(args[0])) is not None:
            at = self.types[id(args[0])]                     # text(z), text(a): written as println writes them
            if (at.rank == 0 and at.kind == "complex" or 1 <= at.rank <= 3 and at.kind in (*KINDS, "string", "complex")):
                return
            if self.shown_text(at):
                if at.kind in COLLECTIONS:
                    self.check_coll_value(args[0], at, e)
                return
        shapes = {"text": [shown], "tf": [("logical",)], "right": [shown, ints, ("string",)], "left": [shown, ints, ("string",)],
                  "fixed": [numbers, ints, ints], "scientific": [numbers, ints, ints, ("string",)],
                  "general": [numbers, ints, ints, ("string",)]}[name]
        least = {"text": 1, "tf": 1, "right": 2, "left": 2, "fixed": 2, "scientific": 2, "general": 2}[name]
        if not least <= len(args) <= len(shapes) or any(k not in w for k, w in zip(kinds, shapes)):
            self.refuse(f"{name}() of anything but what it takes", e)
        if name in ("scientific", "general") and len(args) == 4 and not (isinstance(args[3], Str) and args[3].value == "fortran"):
            self.refuse(f"{name}() with a style other than \"fortran\"", e)

    def check_cmplx(self, e):
        """cmplx(re, im) or cmplx(re) or cmplx(z): single numbers (a complex only alone), or arrays taken element by element."""
        ts = [self.types[id(a)] for a in e.args]
        if not 1 <= len(ts) <= 2 or any(t.optional and (id(a) not in self.opt_ok or t.rank != 0) for a, t in zip(e.args, ts)) \
                or any(t.rank != 0 for t in ts) and not self.each_element_ok(e) or any(isinstance(a, NamedArg) for a in e.args):
            self.refuse("cmplx() of anything but one or two numbers (or arrays of one rank)", e)
        if len(ts) == 2 and not all(t.kind in NUMERIC for t in ts):
            self.refuse("cmplx() of two values that are not real numbers", e)
        if len(ts) == 1 and ts[0].kind not in (*NUMERIC, "complex"):
            self.refuse("cmplx() of something that is not a number", e)

    def text_literal(self, e):
        """`["a", name, first + "!"]`: at least one item, every one a single text that is certainly there."""
        t = self.types.get(id(e))
        return bool(e.items) and t is not None and t.kind == "string" and t.rank == 1 and all(
            (x := self.types.get(id(item))) is not None and x.kind in ("string", "null") and x.rank == 0
            and (not absent_ok(x) or id(e) in self.opt_lits)
            for item in e.items)                         # (an optional one only where it is stored or printed: see opt_literal)

    def strung(self, e):
        """Does the array literal `e` have a generator or an array in it, so that its length is only known when it has run?"""
        return isinstance(e, ArrayLit) and any(isinstance(x, Gen) or (t := self.types.get(id(x))) is not None and t.rank == 1 for x in e.items)

    def check_generators(self, nodes, e):
        """The generators among the items `nodes` of the array literal `e`."""
        for x in nodes:
            if isinstance(x, Gen):
                self.gen_ok.add(id(x))
                for part in (x.lo, x.hi, x.step):
                    pt = self.types.get(id(part)) if part is not None else None
                    if part is not None and (pt is None or pt.rank != 0 or pt.optional or pt.kind not in WHOLE):
                        self.refuse("a generator whose bounds are not whole numbers", e)
                self.check_generators(x.body, e)

    def check_dynamic_literal(self, e):
        """`[x, (0.0 do i = 1, n)]`, `[a, 9]`, `[(k, -k do k = 1, 3)]`: single values, one-dimensional arrays and generators strung
        together; the literal's length is only known when it has run."""
        lt = self.types.get(id(e))
        if id(e) in self.iface_literals:                                        # (same_struct has looked at its items)
            return
        if isrec(lt) and lt.rank == 1 and not lt.optional:
            for x in opened(e.items):
                t = self.types.get(id(x))
                if t is None or (t.kind, t.name) != (lt.kind, lt.name) or t.rank > 1 or t.optional:
                    self.refuse("an array literal with items that are not structs of one type", e)
            self.check_generators(e.items, e)
            return
        if lt is None or lt.rank != 1 or lt.optional or lt.kind not in (*CKINDS, "string") \
                and not (lt.kind == "null" and id(e) in self.opt_lits):
            self.refuse("an array literal with a generator or an array in it whose type is not known", e)

        def widens(kind):                  # (every item that is not a number written out has the literal's kind: see one_kind)
            return kind == lt.kind or (lt.kind == "real" and kind in ("int", "real")) or (lt.kind == "complex" and kind in ("int", "real", "complex"))

        self.check_generators(e.items, e)

        def items(nodes):
            for x in opened(nodes):
                t = self.types.get(id(x))
                written = literal_number(x) is not None and t is not None and t.rank == 0
                if absent_ok(t) and id(e) in self.opt_lits and (t.kind == "null" or widens(t.kind)):
                    continue                          # null, or an optional value (see opt_literal)
                if t is None or t.rank > 1 or t.optional or t.kind not in (*CKINDS, "string") \
                        or not (widens(t.kind) or written):
                    self.refuse("an array literal with items that are not numbers, logicals or texts of one kind", e)

        items(e.items)

    def check_system_function(self, e):
        """bessel_*, exists, argument and argument_count: exactly the arguments each takes (anything else is a run-time error)."""
        name, ts = e.name, [self.types[id(a)] for a in e.args]
        if any(t.rank != 0 or (t.optional and id(a) not in self.opt_ok) for a, t in zip(e.args, ts)):   # (bessel_jn(n, x?): checked)
            self.refuse(f"{name}() of an array or an optional value", e)
        whole = lambda t: t.kind in WHOLE
        if name in BESSEL:
            need = 2 if name in ("bessel_jn", "bessel_yn") else 1
            if len(ts) != need or not all(t.kind in (*WHOLE, "real") for t in ts) or (need == 2 and not whole(ts[0])):
                self.refuse(f"{name}() with arguments that are not a whole-number order and a real number", e)
        elif name == "exists":
            if len(ts) != 1 or ts[0].kind != "string":
                self.refuse("exists() of anything but a text", e)
        elif name == "argument_count":
            if ts:
                self.refuse("argument_count() with an argument", e)
        elif len(ts) != 1 or not (isinstance(e.args[0], Num) and type(e.args[0].value) is int and e.args[0].value >= 1):
            self.refuse("argument() of anything but a literal position from 1 (argument(0) is the program's name, which differs)", e)

    def check_builtin(self, e):
        name = e.name
        if name == "allocated":
            a = e.args[0] if len(e.args) == 1 else None
            if isinstance(a, FieldAccess) and self.whole_field_ok(a) and self.growing(a) and self.dotted(a) is not None:
                return
            if not isinstance(a, Var) or a.name not in self.allocs:
                self.refuse("allocated() of anything but the name of an allocatable array", e)
            return
        if name in COLLFUNCS or (name == "size" and e.args and (isinstance(e.args[0], CollLit) or (self.types.get(id(e.args[0])) is not None
                                 and self.types[id(e.args[0])].kind in COLLECTIONS) or self.is_coll_var(e.args[0]) or self.is_coll_result(e.args[0]))):
            self.check_coll_builtin(e)
            return
        ranks = [self.types[id(a)].rank for a in e.args]
        if any(self.types[id(a)].kind == "complex" for a in e.args) and name not in COMPLEX_OK:
            self.refuse(f"{name}() of a complex number", e)
        if name in ("aimag", "conjg") and (len(e.args) != 1 or self.types[id(e.args[0])].kind != "complex"):
            self.refuse(f"{name}() of anything but a complex number", e)
        if name == "cmplx":
            self.check_cmplx(e)
            return
        if name in BESSEL or name in SYSTEM:
            self.check_system_function(e)
            return
        if name in MORETEXT:
            ts = [self.types[id(a)] for a in e.args]
            whole = lambda t: t.kind in WHOLE and t.rank == 0 and not t.optional
            plain = lambda t: t.kind == "string" and t.rank == 0 and not t.optional
            if name in ("random", "clock"):
                ok = not ts
            elif name == "achar":                             # (an optional one: present, or Boreas's message)
                ok = len(ts) == 1 and (whole(ts[0]) or ts[0].kind in WHOLE and ts[0].rank == 0)
            elif name == "join":
                ok = len(ts) == 2 and ts[0].kind == "string" and ts[0].rank == 1 and not ts[0].optional and plain(ts[1])
            else:                                          # field(text, piece, extra)
                ok = len(ts) in (2, 3) and ts[0].kind == "string" and ts[0].rank == 0 and whole(ts[1]) and (len(ts) == 2 or plain(ts[2]))
                if ok:
                    self.opt_ok.add(id(e.args[0]))
            if not ok or any(isinstance(a, NamedArg) for a in e.args):
                self.refuse(f"{name}() of anything but what it takes", e)
            return
        if name in FILEFUNCS:
            kinds = [self.types[id(a)] for a in e.args]
            if name == "read_bytes":
                if len(kinds) != 3 or any(t.rank != 0 or t.optional or isinstance(a, NamedArg) for t, a in zip(kinds, e.args)) \
                        or kinds[0].kind != "file" or any(t.kind not in WHOLE for t in kinds[1:]):
                    self.refuse("read_bytes() of anything but a file, a place and a number of bytes", e)
                return
            want = ("string", "string") if name in ("open", "try_open") else ("file",)
            if len(kinds) not in ((2,) if name in ("open", "try_open") else (0, 1)) \
                    or any(t.kind != w or t.rank != 0 or t.optional or isinstance(a, NamedArg) for t, a, w in zip(kinds, e.args, want)):
                self.refuse(f"{name}() of anything but what it takes", e)
            return
        if name in TEXTARR:
            kinds = [self.types[id(a)] for a in e.args]
            if len(kinds) not in ((2,) if name == "split" else (1, 2)) \
                    or any(t.kind != "string" or t.rank != 0 or (t.optional and id(a) not in self.opt_ok) or isinstance(a, NamedArg)
                           for t, a in zip(kinds, e.args)):        # (an optional text: present, or Boreas's message)
                self.refuse(f"{name}() of anything but what it takes", e)
            return
        if name in STRFUNCS:
            self.check_string_function(e)
            return
        if name in FORMATFUNCS:
            self.check_format_function(e)
            return
        if name == "atan" and len(e.args) == 2:
            if any(r != 0 for r in ranks):
                self.refuse("atan() of an array and a second argument", e)
        elif name in ELEMENTAL1:
            if len(e.args) != 1:
                self.refuse(f"{name}() with {len(e.args)} arguments", e)
        elif name in ELEMENTAL2:
            if len(e.args) != 2 or any(r != 0 for r in ranks) and not self.each_element_ok(e):
                self.refuse(f"{name}() of anything but two single values (or arrays of one rank)", e)
        elif name in ARRAY_FUNCTIONS:
            self.check_array_function(e, ranks)
        elif name == "norm2":
            if len(e.args) != 1 or ranks[0] < 1 or self.types[id(e.args[0])].kind not in ("real", "real32"):
                self.refuse("norm2() of anything but one array of reals", e)
        elif name in SPECIALS:
            if e.args:
                self.refuse(f"{name}() with arguments", e)
        elif name in FLOATTESTS:
            if len(e.args) != 1 or self.types[id(e.args[0])].kind not in NUMERIC:
                self.refuse(f"{name}() of anything but a number or an array of numbers", e)
        elif name in BITFUNCS:
            if len(e.args) != BITFUNCS[name] or any(r != 0 for r in ranks) and not self.each_element_ok(e):
                self.refuse(f"{name}() of anything but {BITFUNCS[name]} single value{'s' if BITFUNCS[name] > 1 else ''} (or arrays of one rank)", e)
            if any(self.types[id(a)].kind not in WHOLE for a in e.args):
                self.refuse(f"{name}() of anything but whole numbers", e)
        elif name in CONSTANTS:
            if len(e.args) != 1 or ranks[0] != 0 or (name != "huge" and self.types[id(e.args[0])].kind not in ("real", "real32")):
                self.refuse(f"{name}() of anything but a single real{' or whole number' if name == 'huge' else ''}", e)
        elif name == "size":
            if len(e.args) not in (1, 2) or ranks[0] < 1 or (len(e.args) == 2 and not self.dim_ok(e.args[1])):
                self.refuse("size() of anything but an array and a dimension", e)
            a = e.args[0]
            if isinstance(a, FieldAccess) and (self.entry_map(a) is not None or a.chain and self.entry_map(a, True) is not None):
                pass                                                        # size(r.m[k]): an array in a map
            elif isinstance(a, FieldAccess) and not self.is_method_call(a) and not self.field_section(a):     # the array field of a struct: its size is in the struct
                if a.args is not None or not self.field_array(a):
                    self.refuse("size() of anything but a whole array field", e)
                if not self.growing(a) and self.field_source(a, e) is not None and not self.types[id(a.base)].optional:
                    self.skip.add(id(a))
                    self.size_known.add(id(a))          # (what a call gives, an element or an optional struct is worked out first)
        elif name in ("maxval", "minval", "sum", "product"):
            if len(e.args) not in (1, 2) or ranks[0] < 1 or (len(e.args) == 2 and not self.dim_ok(e.args[1])):
                self.refuse(f"{name}() of anything but a whole array (and a dimension)", e)
        elif name in ("matmul", "dot_product"):
            ts = [self.types[id(a)] for a in e.args]
            ok = len(ts) == 2 and all(t.kind in (*NUMERIC, "complex") for t in ts)
            if name == "dot_product":
                ok = ok and ts[0].rank == 1 and ts[1].rank == 1
            else:
                ok = ok and ts[0].rank in (1, 2) and ts[1].rank in (1, 2)
            if not ok:
                self.refuse(f"{name}() of anything but two arrays of numbers of the right rank", e)
        elif any(r != 0 for r in ranks) and not (name == "int" and len(e.args) == 1 or name in ("max", "min") and (self.text_pick(e) or self.number_pick(e))
                                                 or name == "mod" and len(e.args) == 2 and self.each_element_ok(e)):
            self.refuse(f"{name}() of an array", e)
        if name in ("mod", "min", "max", "int", "sign", "modulo", "dim", "atan2", "atan") and any(self.types[id(a)].kind in ("logical",) for a in e.args):
            self.refuse(f"{name}() of a logical", e)

    def each_element_ok(self, e):
        """A function of single values (mod, modulo, iand ...) given arrays, all of one rank, and perhaps single values
        beside them: it is worked out for each element."""
        ts = [self.types.get(id(a)) for a in e.args]
        if any(t is None or t.optional or isinstance(a, NamedArg) for t, a in zip(ts, e.args)) \
                or any(self.is_optional_value(a) for a in e.args):
            return False
        return len({t.rank for t in ts if t.rank > 0}) == 1

    def number_pick(self, e):
        """max or min of two or more numbers where some are arrays (all of one rank), taken element by element."""
        ts = [self.types.get(id(a)) for a in e.args]
        if len(ts) < 2 or any(t is None or t.optional or t.kind not in NUMERIC for t in ts) \
                or any(self.is_optional_value(a) for a in e.args):
            return False
        return len({t.rank for t in ts if t.rank > 0}) == 1

    def text_pick(self, e):
        """max or min of texts, or merge of two texts: single ones or arrays."""
        ts = [self.types.get(id(a)) for a in e.args]
        if any(t is None or t.optional for t in ts) or any(self.is_optional_value(a) for a in e.args):
            return False
        if e.name == "merge":
            return len(ts) == 3 and ts[0].kind == ts[1].kind == "string" and ts[2].kind == "logical"
        return 2 <= len(ts) and all(t.kind == "string" for t in ts) and sum(t.rank > 0 for t in ts) <= 3

    @staticmethod
    def literal_fits(e, kind):
        """Is `e` a whole number written out (`5`, `-5`) that a value of the whole-number `kind` can hold?"""
        v = literal_number(e)
        lo, hi = INT_RANGE[kind]
        return type(v) is int and lo <= v <= hi

    def merge_kind(self, e):
        """The kind merge(a, b, mask) gives, or None when a and b differ (a real literal next to a real32 is a real32, a
        whole-number literal next to a narrower whole number one of that width, as anywhere in a call)."""
        a, b = e.args[0], e.args[1]
        ka, kb = self.types[id(a)].kind, self.types[id(b)].kind
        if ka == kb:
            return ka if not isrec(self.types[id(a)]) or self.types[id(a)].name == self.types[id(b)].name else None
        for lit, other, kl, ko in ((a, b, ka, kb), (b, a, kb, ka)):
            if literal_number(lit) is not None and (kl, ko) == ("real", "real32"):
                return ko
            if kl == "int" and ko in WHOLE and self.literal_fits(lit, ko):
                return ko
        return None

    @staticmethod
    def literal_dim(x):
        """A dimension written out as a whole number (one out of range is Boreas's error when it is reached)."""
        return isinstance(x, Num) and type(x.value) is int

    def dim_ok(self, x):
        """A dimension: a single whole number, written out or not (see `by_dimension`; an absent one stops there)."""
        t = self.types.get(id(x))
        if t is None or t.rank != 0 or t.kind not in WHOLE or isinstance(x, NamedArg):
            return False
        if t.optional:
            self.opt_ok.add(id(x))
        return True

    def check_loc_options(self, e, rest, ts, ranks):
        """The optional `dim` (a whole number written out: 0 for the whole array) and `back` (a logical) of maxloc, minloc, findloc."""
        if rest and not self.dim_ok(rest[0]):
            self.refuse(f"{e.name}() with a dimension that is not a whole number", e)
        if len(rest) == 2 and (ts[1].kind != "logical" or ts[1].rank != 0 or ts[1].optional):
            self.refuse(f"{e.name}() with a back that is not a logical", e)

    def check_array_function(self, e, ranks):
        name, ts = e.name, [self.types[id(a)] for a in e.args]
        out = self.types[id(e)]
        if name == "reshape":
            if len(e.args) != 2 or not isinstance(e.args[1], ArrayLit) or ranks[0] < 1 or not 1 <= out.rank <= MAX_RANK \
                    or ts[1].kind not in WHOLE or any(isinstance(x, Gen) or self.types[id(x)].rank != 0 for x in e.args[1].items):
                self.refuse("reshape() of anything but an array and a shape written out as a list of whole numbers (at most three)", e)
        elif name == "transpose":
            if len(e.args) != 1 or ranks[0] != 2:
                self.refuse("transpose() of anything but a matrix", e)
        elif name in ("flatten", "shape"):
            if name == "shape":
                self.shape_only.add(id(e.args[0]) if e.args else None)
            if len(e.args) != 1 or ranks[0] < 1:
                self.refuse(f"{name}() of anything but an array", e)
        elif name in ("lbound", "ubound"):
            self.shape_only.add(id(e.args[0]) if e.args else None)
            if len(e.args) not in (1, 2) or ranks[0] < 1:
                self.refuse(f"{name}() of anything but an array", e)
            if len(e.args) == 2 and not self.dim_ok(e.args[1]):
                self.refuse(f"{name}() with a dimension that is not a whole number", e)
        elif name == "merge":
            if len(e.args) != 3 or ts[2].kind != "logical" or self.merge_kind(e) is None:
                self.refuse("merge() of values of different types", e)
        elif name in ("any", "all", "count"):
            if len(e.args) not in (1, 2) or ranks[0] < 1 or ts[0].kind != "logical" \
                    or (len(e.args) == 2 and not self.dim_ok(e.args[1])):
                self.refuse(f"{name}() of anything but a whole array of logicals (and a dimension)", e)
        elif name in ("maxloc", "minloc"):
            if not 1 <= len(e.args) <= 3 or not 1 <= ranks[0] <= MAX_RANK or ts[0].kind in ("logical", "complex"):
                self.refuse(f"{name}() of anything but an array of numbers or texts", e)
            self.check_loc_options(e, e.args[1:], ts[1:], ranks)
        elif name == "pack":
            if len(e.args) != 2 or not 1 <= ranks[0] <= MAX_RANK or ts[1].kind != "logical" \
                    or ranks[1] not in (0, ranks[0]):
                self.refuse("pack() of anything but an array and a mask of logicals", e)
        elif name == "spread":
            if len(e.args) != 3 or not 0 <= ranks[0] < MAX_RANK or ranks[1] != 0 or ranks[2] != 0 \
                    or any(t.kind not in WHOLE for t in ts[1:]):
                self.refuse("spread() of anything but a value or array, a dimension and a number of copies", e)
            for i, message in ((1, f"dimension must be 1..{ranks[0] + 1}"), (2, "the number of copies must be a non-negative integer")):
                self.may_be_null(e.args[i], f"spread(): {message}")
        elif name == "findloc":
            numbers = all(t.kind in (*NUMERIC, "complex") for t in ts[:2])
            if not 2 <= len(e.args) <= 4 or not 1 <= ranks[0] <= MAX_RANK or ranks[1] != 0 or ts[0].kind != ts[1].kind and not numbers:
                self.refuse("findloc() of anything but an array and one value of the same sort", e)
            if ts[1].optional:
                self.opt_ok.add(id(e.args[1]))                       # (an absent one is nowhere)
            self.check_loc_options(e, e.args[2:], ts[2:], ranks)
        elif name in ("sort", "sort_index"):
            if len(e.args) not in (1, 2) or ranks[0] != 1 or ts[0].kind not in (*NUMERIC, "string") \
                    or len(e.args) == 2 and (ts[1].kind != "logical" or ranks[1] != 0 or ts[1].optional):
                self.refuse(f"{name}() of anything but a vector of numbers or texts", e)
        elif name == "cshift":
            if len(e.args) not in (2, 3) or ranks[0] not in (1, 2) or ranks[1] != 0 or ts[1].kind not in WHOLE:
                self.refuse("cshift() of anything but a vector or matrix and a whole-number shift", e)
            if len(e.args) == 3 and not self.dim_ok(e.args[2]):
                self.refuse("cshift() with a dimension that is not a whole number", e)

    # -- the generated text -----------------------------------------------------------------------------------------
    def emit(self, text):
        self.lines.append("    " * self.depth + text)

    def tmp(self, ctype_, expr):
        self.n += 1
        name = f"t{self.n}"
        self.emit(f"{ctype_} {name} = {expr};")
        return name

    def tmp_str(self, expr):
        """A new text temporary that owns what `expr` gives, freed after the statement."""
        self.n += 1
        name = f"t{self.n}"
        self.emit(f"rt_str {name} = {expr};")
        self.temps.append(("str", name))
        return name

    def cond(self, e):
        """The condition `e` as a C boolean variable. Its temporaries live (and are freed) in a block of their own, because
        the conditions of an `elif` or a `do while` are evaluated in places the statement's own cleanup cannot reach."""
        self.n += 1
        name = f"c{self.n}"
        self.emit(f"bool {name};")
        self.emit("{")
        self.depth += 1
        saved, self.temps = self.temps, []
        if isinstance(e, IsType):
            self.emit(f"{name} = {self.type_test(e)};")
        else:
            self.emit(f"{name} = {self.scalar(e, 'logical')};")
        for k, t in self.temps:
            self.emit(f"rt_free_{k}(&{t});")
        self.temps = saved
        self.depth -= 1
        self.emit("}")
        return name

    @staticmethod
    def extents(v):
        """The three extents rt_alloc_... takes for an array of the shape of the array value `v`."""
        return ", ".join(f"{v.atom}.shape[{d}]" if d < v.t.rank else "1" for d in range(3))

    def tmp_array(self, kind, rank):
        """A new array temporary of the given kind and rank (allocated by the caller), freed after the statement."""
        self.n += 1
        name = f"t{self.n}"
        self.emit(f"rt_{kind}_arr {name} = {{0}};")
        self.temps.append((kind, name))
        return name

    def cast(self, atom, kind, to):
        if kind == to or to is None:
            return atom
        if to == "complex" and kind in (*WHOLE, "real", "real32"):        # (a real part and an imaginary part of zero)
            return f"rt_cx_mk((double){atom}, 0.0)"
        if to == "real" and kind in (*WHOLE, "real32"):
            return f"((double){atom})"
        if to == "real32" and kind in WHOLE:         # through a double, as Boreas does (not int64 to float)
            return f"((float)(double){atom})"
        if kind in WHOLE and to in WHOLE and WHOLE.index(to) > WHOLE.index(kind):          # a narrower whole number widens as it is
            return f"(({CSCALAR[to]}){atom})"
        if to == "real32" and kind == "real":                    # a literal next to a real32, or a real stored in one: checked
            return f"rt_r32({atom}, {self.line})"
        if to == "int" and kind == "int32":
            return f"((int64_t){atom})"
        if to in ("int8", "int16", "int32") and kind == "int":     # only a literal next to one (the checker says so)
            return f"(({CSCALAR[to]}){atom})"
        raise NotCompiled(f"a conversion from {kind} to {to}")

    def narrow(self, atom, kind, to, line, what=""):
        """A whole number stored where an int32 is wanted is checked against its value."""
        if kind in WHOLE and to in WHOLE and WHOLE.index(to) < WHOLE.index(kind):
            if what.startswith("line "):          # Boreas's own message already starts with the line
                what = ""
            return f"rt_narrow{INT_BITS[to]}((int64_t){atom}, {line}, {getattr(what, 'c', None) or c_string(what)})"
        if (kind, to) == ("real", "real32"):
            return f"rt_r32({atom}, {line})"
        return self.cast(atom, kind, to)

    # -- values ---------------------------------------------------------------------------------------------------------
    def adapt_literal_args(self, nodes, vals, line):
        """Boreas's rule for a built-in function: a whole-number literal next to an int32 argument is an int32 (if it
        fits), and a real literal next to a real32 argument is a real32 (stopping if it is too large for one)."""
        kinds = {self.last_raw[id(a)].t.kind for a in nodes if id(a) in self.last_raw}
        out = []
        for a, v in zip(nodes, vals):
            number = a if isinstance(a, Num) else a.operand if isinstance(a, Unary) and isinstance(a.operand, Num) else None
            if number is not None and v.t.rank == 0:
                raw = self.last_raw[id(a)].t.kind
                signed = -number.value if number is not a and a.op == "-" else number.value
                narrow = [k for k in ("int32", "int16", "int8") if k in kinds]     # the widest narrow width given
                lo, hi = INT_RANGE[narrow[0]] if narrow else (0, -1)
                if narrow and raw == "int" and lo <= signed <= hi:
                    v = V(Type(narrow[0]), self.tmp(CSCALAR[narrow[0]], f"(({CSCALAR[narrow[0]]}){v.atom})"))
                elif "real32" in kinds and raw == "real":
                    v = V(Type("real32"), self.tmp("float", f"rt_r32({self.last_raw[id(a)].atom}, {line})"))
            out.append(v)
        return out

    def value(self, e, exact=False):
        """The value of `e` (after the conversion the checker recorded for it). `exact`: a whole number that the checker
        converts to real32 stays a whole number, because Boreas works `int op real32` out in double precision
        and rounds once (16777217 + 0.5 is 16777218.0, not 16777216.0)."""
        v = self.raw(e)
        if v.t.optional and id(e) in self.null_msgs:       # an optional value where a plain one is needed: present, or the message
            msg = self.null_msgs[id(e)]
            v = self.unwrap(v, msg)
        self.last_raw[id(e)] = v                           # (before the checker's conversion: a complex power shows its operands as written)
        return self.converted(e, v, exact)

    def converted(self, e, v, exact=False):
        """The value `v` of `e` after the conversion the checker recorded for `e` (none for an optional value)."""
        target = self.conv.get(id(e))
        if v.t.optional or v.t.kind == "null":
            return v
        if exact and target is not None and target.kind == "real32" and v.t.kind in WHOLE:
            return v
        if target is not None and target.kind != v.t.kind:
            if v.t.rank == 0:
                return V(Type(target.kind), self.cast(v.atom, v.t.kind, target.kind))
            return V(Type(target.kind, v.t.rank), v.atom, v.src or v.t.kind)
        return v

    def scalar(self, e, to=None, what=""):
        """The scalar value of `e` as a C atom, converted to the kind `to` (a whole number into an int32 is checked)."""
        v = self.value(e)
        if v.t.rank != 0:
            raise NotCompiled("an array where a single value is needed", self.line)
        if to is not None and v.t.kind != to:
            return self.narrow(v.atom, v.t.kind, to, self.line, what)
        return v.atom

    def elem(self, v, k):
        """Element `k` of the array value `v` as a C expression, in the kind the program wants."""
        stored = v.src or v.t.kind
        return self.cast(f"{v.atom}.data[{k}]", stored, v.t.kind)

    def raw(self, e):
        t = type(e)
        if t is Pre:
            return e.v
        if t is Num:
            if isinstance(e.value, float):
                return V(Type("real"), repr(e.value))
            return V(Type("int"), f"INT64_C({e.value})")
        if t is Bool:
            return V(Type("logical"), "true" if e.value else "false")
        if t is Null:
            return V(NULL, "0")
        if t is Str:
            return V(Type("string"), f"RT_LIT({c_string(e.value)})")
        if t is Var:
            if e.name == "pi" and "pi" not in self.vars:         # the language's own, until a program declares one
                return V(Type("real"), "3.141592653589793")
            if e.name in self.allocs:
                self.emit(f'rt_need_alloc({self.vars[e.name][1]}.data, "{e.name}", {self.line});')
            if e.name in self.outs:
                self.emit(f'if (!*set_{e.name}) rt_fail({self.line}, "\'{e.name}\' is used before it is assigned");')
            if self.vars[e.name][0].kind == "interface" and self.vars[e.name][0].rank == 0:
                self.check_assigned(self.vars[e.name][1], e.name, False)
            return V(self.vars[e.name][0], self.vars[e.name][1])
        if t is Unary:
            return self.unary(e)
        if t is Binary:
            return self.binary(e)
        if t is Apply:
            return self.apply(e)
        if t is FieldAccess and id(e) in self.method_errors:              # a call Boreas stops at
            run_args, stop = self.method_errors[id(e)]
            base = self.value(e.base)
            if run_args:
                for a in e.args:
                    self.value(a)
            if isinstance(stop, str):
                self.emit(f'rt_fail({self.line}, "%s", {c_string(stop)});')
            else:
                for tags, msg in stop:
                    if tags:
                        cond = " || ".join(f"{base.atom}.tag == {k}" for k in tags)
                        self.emit(f'if ({cond}) rt_fail({self.line}, "%s", {c_string(msg)});')
            rt = self.types.get(id(e))
            rt = rt if rt is not None and rt.known else Type("int")
            return V(rt, 'RT_LIT("")' if rt.kind == "string" else self.tmp(CSCALAR[rt.kind], "0"))
        if t is FieldAccess and e.args is not None and not e.bracket:
            bt = self.types[id(e.base)]
            f = self.iface_function(bt.name, e.field) if bt.kind == "interface" else self.methods[(bt.name, e.field)]
            nodes = [e.base] + list(e.args)
            return self.elementwise_call(f, nodes, self.line) if self.elementwise_ok(f, nodes) else self.call_function(f, nodes, self.line)
        if t is FieldAccess and id(e) in self.chain_errors:                          # Boreas stops here
            self.chain_fail(e)
            rt = self.types.get(id(e))
            return V(rt, "0") if rt is not None and rt.known and rt.rank == 0 and rt.kind in KINDS else V(Type("int"), "0")
        if t is FieldAccess and e.chain and self.entry_map(e, True) is not None and any(isinstance(x, Slice) for x in e.chain):
            return self.section(self.entry_view(e))                                  # r.m["a"][1:2]
        if t is FieldAccess and e.chain and self.entry_map(e, True) is not None:     # r.m["a"][i]
            arr, i = self.map_element(e)
            return V(Type(arr.t.kind), self.tmp(CSCALAR[arr.t.kind], f"{arr.atom}.data[{i} - 1]"))
        if t is FieldAccess and self.map_sub_type(e) is not None:
            return self.map_read(e)
        if t is FieldAccess and self.types[id(e)].kind in COLLECTIONS:         # r.m: the map itself, in place
            return V(self.types[id(e)], self.field_lvalue(e))
        if t is FieldAccess and self.field_section(e):              # x.v[1:2]: a copy of the section
            return self.section(self.field_section_view(e))
        if t is FieldAccess and self.types[id(e)].rank >= 1:         # a whole array field: a view of it, in place
            return V(self.types[id(e)], self.field_view(e))
        if t is FieldAccess:
            ft = self.types[id(e)]
            if self.field_source(e, e) is None:                    # a field of what a call gives
                base = self.value(e.base)
                place = f"{base.atom}.m_{e.field}" if e.args is None else self.field_item(base.atom, e)
                res = self.tmp(cscalar(ft), place)
            else:
                place = self.field_lvalue(e) if e.args is not None else None
                self.out_read_check(e)                                      # a field of an out struct: assigned yet?
                res = self.tmp(cscalar(ft), place or self.field_lvalue(e))
            if ft.kind == "interface":                              # a field that was never given a value
                self.emit(f'if ({res}.tag == 0) rt_fail({self.line}, "field \'{self.dotted(e)}\' is used before it is assigned");')
            return V(ft, res)
        if t in (ArrayLit, MatrixLit):
            return self.array_literal(e)
        if t is SelectExpr:
            return self.select_expr(e)
        if t is CollLit:
            return V(self.types[id(e)], self.coll_value(e, self.types[id(e)]))
        raise NotCompiled(f"a {t.__name__}", getattr(e, "line", None))

    # -- operators ------------------------------------------------------------------------------------------------------
    def scalar_op(self, op, kind, la, ra, flags, line):
        """The C expression for `la op ra` on two single values of the same `kind` (int, int32 or real)."""
        if op in ("+%", "-%", "*%"):                          # wraps around: worked out unsigned, which C defines
            bits = INT_BITS[kind]
            return f"((int{bits}_t)((uint{bits}_t)({la}) {op[0]} (uint{bits}_t)({ra})))"
        if kind == "int":
            call = {"+": "rt_add", "-": "rt_sub", "*": "rt_mul", "/": "rt_div", "**": "rt_ipow"}[op]
            if op != "**" and flags & 3 != 3:                  # an int next to a narrower whole number: Boreas words an overflow another way
                call += "_m"
            return f"{call}({la}, {ra}, {line})"
        if kind in ("int32", *SMALL):
            call = {"+": "add", "-": "sub", "*": "mul", "/": "div", "**": "pow"}[op] + str(INT_BITS[kind])
            return f"rt_{call}({la}, {ra}, {line})"
        call = {"+": "rt_fadd", "-": "rt_fsub", "*": "rt_fmul", "/": "rt_fdiv", "**": "rt_fpow"}[op]
        return f"{call}({la}, {ra}, {(flags | flags >> 2) & 3}, {line})"

    def unary(self, e):
        if e.op == "-" and isinstance(e.operand, Num) and e.operand.value == 2 ** 63 and self.types[id(e)].kind == "int":
            return V(Type("int"), "INT64_MIN")                  # the lowest int is written as a minus and a number that does not fit
        v = self.value(e.operand)
        line = self.line
        if v.t.optional:
            v = self.unwrap(v, f"'{e.op}' cannot be used with null; check with present() or use ??")
        kind = v.t.kind
        if v.t.rank == 0:
            if e.op == "not":
                return V(Type("logical"), self.tmp("bool", f"!{v.atom}"))
            if e.op == "+":
                return v
            call = {"int": f"rt_neg({v.atom}, {line})", "int32": f"rt_neg32({v.atom}, {line})", "int8": f"rt_neg8({v.atom}, {line})",
                    "int16": f"rt_neg16({v.atom}, {line})", "real": f"-{v.atom}",
                    "real32": f"-{v.atom}", "complex": f"rt_cx_neg({v.atom})"}[kind]
            return V(Type(kind), self.tmp(CSCALAR[kind], call))
        out_kind = "logical" if e.op == "not" else kind
        res = self.array_like(v, out_kind)
        k = self.loop_var()
        x = self.elem(v, k)
        expr = {("not", "logical"): f"!{x}", ("+", kind): x, ("-", "real"): f"-{x}", ("-", "real32"): f"-{x}",
                ("-", "int"): f"rt_neg({x}, {line})", ("-", "int32"): f"rt_neg32({x}, {line})",
                ("-", "int8"): f"rt_neg8({x}, {line})", ("-", "int16"): f"rt_neg16({x}, {line})",
                ("-", "complex"): f"rt_cx_neg({x})", ("+", "complex"): x}[(e.op, kind)]
        self.emit(f"for (int64_t {k} = 0; {k} < {res}.n; {k}++) {res}.data[{k}] = {expr};")
        return V(Type(out_kind, v.t.rank), res)

    def loop_var(self):
        self.n += 1
        return f"k{self.n}"

    def own_copy(self, x, t):
        """A temporary that owns a copy of the single value or collection `x` (as an argument of the type `t` is passed)."""
        if t.kind in COLLECTIONS:
            res = self.tmp("rt_map", "{0}")
            self.temps.append(("map", res))
            self.emit(f"rt_map_copy(&{res}, (const rt_map *)({x}), {self.line});")
            return "&" + res
        if t.kind == "string" and not t.optional:
            return self.tmp_str(f"rt_str_copy({x}, {self.line})")
        if (isrec(t) or t.optional) and self.deep[skind(t)]:
            res = self.tmp(cscalar(t), f"rt_copy_rec_{skind(t)}({x})")
            self.temps.append((f"rec_{skind(t)}", res))
            return res
        return x

    def own_array(self, v):
        """A temporary array that owns a copy of the array value `v`."""
        res = self.tmp_array(akind(v.t), v.t.rank)
        self.keep_array(res, v)
        return res

    def keep_array(self, res, v):
        """Make the (empty) array `res` a copy of the array value `v`."""
        kind, k = akind(v.t), self.loop_var()
        self.emit(f"rt_alloc_{kind}(&{res}, {v.t.rank}, {self.extents(v)}, {self.line});")
        src = self.elem(v, k)
        put = f"rt_set_rec_{v.t.name}(&{res}.data[{k}], {src});" if isrec(v.t) and self.deep[v.t.name] else \
            f"rt_str_set(&{res}.data[{k}], {src}, {self.line});" if v.t.kind == "string" else f"{res}.data[{k}] = {src};"
        self.emit(f"for (int64_t {k} = 0; {k} < {res}.n; {k}++) {put}")

    def array_like(self, v, kind):
        """A new temporary array of `kind` with the shape of the array value `v`."""
        res = self.tmp_array(kind, v.t.rank)
        if kind.startswith("ra_"):
            self.emit(f"rt_alloc_{kind}(&{res}, {v.t.rank}, {self.extents(v)}, {self.line});")
            return res
        self.emit(f"rt_like_{kind}(&{res}, {v.atom}.shape, {v.atom}.rank, {self.line});")
        return res

    def binary(self, e):
        op, line = e.op, self.line
        if op == "??":
            return self.coalesce(e)
        for got, other in ((e.left, e.right), (e.right, e.left)):
            if id(got) in self.nested_gets and type(other) is Null:                # get(m, k) == null
                return V(Type("logical"), self.tmp("bool", f"({self.got_entry(got)} {op.replace('/', '!')} NULL)"))
        lt, rt = self.types.get(id(e.left)), self.types.get(id(e.right))
        if (lt is not None and lt.kind in COLLECTIONS) or (rt is not None and rt.kind in COLLECTIONS):      # two collections compared
            tgt = lt if lt is not None and lt.kind in COLLECTIONS else rt
            if "null" in (lt and lt.kind, rt and rt.kind):
                self.coll_value(e.left if lt.kind in COLLECTIONS else e.right, tgt, "comparison")
                return V(Type("logical"), "false" if op == "==" else "true")
            a, b = self.coll_value(e.left, tgt, "comparison"), self.coll_value(e.right, tgt, "comparison")
            same = f"rt_map_equal(&{a}, &{b})"
            return V(Type("logical"), self.tmp("bool", same if op == "==" else f"!{same}"))
        if op in ("and", "or") and lt.rank == rt.rank == 0:
            return self.short_circuit(e, line)
        kinds = self.types[id(e.left)].kind, self.types[id(e.right)].kind       # 1, 2: that side is an int; 4, 8: a narrower whole number
        flags = sum((n if k == "int" else 4 * n if k in WHOLE else 0) for n, k in zip((1, 2), kinds))
        lv, rv = self.value(e.left, exact=True), self.value(e.right, exact=True)
        if op == "**" and "complex" in (lv.t.kind, rv.t.kind):
            self.pow_ctx = tuple(self.present_part(v) for v in (self.last_raw.get(id(e.left), lv), self.last_raw.get(id(e.right), rv)))
        try:
            if any(v.t.optional or v.t.kind == "null" for v in (lv, rv)):
                return self.optional_binary(op, lv, rv, flags, line)
            return self.binary_values(op, lv, rv, flags, line)
        finally:
            self.pow_ctx = None

    @staticmethod
    def present_part(v):
        """The value in the optional `v`, for where it surely has one (any other value as it is)."""
        return V(Type(v.t.kind, 0, False, v.t.name), f"{v.atom}.v") if v.t.optional else v

    def short_circuit(self, e, line):
        """`a and b`, `a or b` of single values: `b` is only worked out when `a` does not settle the answer."""
        lv = self.value(e.left)
        settles = f"!{lv.atom}" if e.op == "and" else lv.atom
        if lv.t.optional:                                      # (an absent `a` settles nothing: it stops, after `b`)
            settles = f"({lv.atom}.has && {'!' if e.op == 'and' else ''}{lv.atom}.v)"
        res = self.tmp("bool", "false" if e.op == "and" else "true")
        self.emit(f"if (!({settles})) {{")
        self.depth += 1
        saved, self.temps = self.temps, []
        rv = self.value(e.right)
        both = self.optional_binary if lv.t.optional or rv.t.optional else self.binary_values
        self.emit(f"{res} = {both(e.op, lv, rv, 0, line).atom};")
        for k, name in self.temps:
            self.emit(f"rt_free_{k}(&{name});")
        self.temps = saved
        self.depth -= 1
        self.emit("}")
        return V(Type("logical"), res)

    def optional_binary(self, op, lv, rv, flags, line):
        """An operator with an optional operand: `==` and `/=` say whether both are absent or both are present and equal (next
        to an array, for each element: none equals an absent value); any other stops when an operand is absent."""
        has = lambda v: f"{v.atom}.has" if v.t.optional else ("false" if v.t.kind == "null" else "true")
        plain = self.present_part
        if op in ("==", "/=") and (lv.t.rank > 0 or rv.t.rank > 0) and "null" not in (lv.t.kind, rv.t.kind):
            return self.binary_values(op, plain(lv), plain(rv), flags, line, has(lv if lv.t.optional else rv))
        if op in ("==", "/="):
            res = self.tmp("bool", "false")
            self.emit(f"if ({has(lv)} && {has(rv)}) {{")
            self.depth += 1
            if lv.t.kind != "null" and rv.t.kind != "null":
                inner = self.binary_values(op, plain(lv), plain(rv), flags, line)
                self.emit(f"{res} = {inner.atom};")
            self.depth -= 1
            self.emit(f"}} else {{ {res} = ({has(lv)} {'==' if op == '==' else '!='} {has(rv)}); }}")
            return V(Type("logical"), res)
        need = " && ".join(f"{v.atom}.has" for v in (lv, rv) if v.t.optional)
        self.emit(f'if (!({need})) rt_fail({line}, {c_string(f"operator {op!r} cannot be used with null; check with present() or use ??")});')
        return self.binary_values(op, plain(lv), plain(rv), flags, line)

    def coalesce(self, e):
        """`a ?? b`: `a` when it has a value, else `b` (which is only worked out then)."""
        rt, line = self.types[id(e)], self.line
        if id(e.left) in self.nested_gets:
            return self.nested_coalesce(e)                     # (a chain of them starts with one)
        lv = self.value(e.left)
        if not lv.t.optional:                                  # a plain value is never absent
            return lv
        self.n += 1
        res = f"t{self.n}"
        sk = skind(rt)
        self.emit(f"{cscalar(rt)} {res} = {{0}};")
        if rt.kind == "string" and not rt.optional:
            self.temps.append(("str", res))
        elif self.deep.get(sk):
            self.temps.append((f"rec_{sk}", res))
        self.emit(f"if ({lv.atom}.has) {{")
        self.depth += 1
        self.store(res, lv.atom if rt.optional else f"{lv.atom}.v", sk)
        self.depth -= 1
        self.emit("} else {")
        self.depth += 1
        saved, self.temps = self.temps, []
        self.store(res, self.coerce(self.value(e.right), rt, "the fallback of ??"), sk)
        for k, name in self.temps:
            self.emit(f"rt_free_{k}(&{name});")
        self.temps = saved
        self.depth -= 1
        self.emit("}")
        return V(rt, res)

    def got_entry(self, g):
        """The entry `get(m, k)` finds in a map of sets or arrays (a C pointer: NULL when the key is not there)."""
        ct, m, _ = self.coll_ref(g.args[0])
        return self.tmp("rt_entry *", f"rt_map_get(&{m}, {self.key_of(g.args[1], ct)})")

    def nested_coalesce(self, e):
        """get(g, k) ?? s of a map of sets or arrays: a copy of the entry when the key is there, else of `s` (only then worked out).
        `s` may itself be `get(g, j)` with a fallback of its own to the right (get(g, k) ?? get(g, j) ?? s)."""
        line, items = self.line, [e.right]
        while isinstance(e.left, Binary):
            e = e.left
            items.insert(0, e.right)
        nt = self.nested_type(self.coll_type(e.left.args[0]).args[1])
        if nt.kind == "set":
            res = self.tmp("rt_map", "{0}")
            self.temps.append(("map", res))
            copy = lambda src: f"rt_map_copy(&{res}, (const rt_map *)({src}), {line});"
        else:
            res = self.tmp_array(nt.kind, nt.rank)
            copy = lambda src: f"rt_nested_into_{nt.kind}(&{res}, (const rt_{nt.kind}_arr *)({src}), {line});"

        def either(first, rest):
            if not rest:                                       # the last one: any value
                v = V(nt, self.coll_value(first, nt)) if nt.kind == "set" else self.value(first)
                have = v.src or v.t.kind
                if have == nt.kind:
                    self.emit(copy(f"&{v.atom}"))
                    return
                self.emit(f"rt_like_{nt.kind}(&{res}, {v.atom}.shape, {v.atom}.rank, {line});")
                k = self.loop_var()                              # numbers of another kind take the kind of the map's
                item = self.narrow(f"{v.atom}.data[{k}]", have, nt.kind, line, "the fallback of ??")
                self.emit(f"for (int64_t {k} = 0; {k} < {res}.n; {k}++) {res}.data[{k}] = {item};")
                return
            ent = self.got_entry(first)
            self.emit(f"if ({ent}) {copy(f'{ent}->val.p')}")
            self.emit("else {")
            self.depth += 1
            saved, self.temps = self.temps, []
            either(rest[0], rest[1:])
            for k, name in self.temps:
                self.emit(f"rt_free_{k}(&{name});")
            self.temps = saved
            self.depth -= 1
            self.emit("}")
        either(e.left, items)
        return V(nt, res)

    def binary_values(self, op, lv, rv, flags, line, has=None):
        """`has` (only for `==` and `/=` next to an array): whether the single operand has a value, as a C expression."""
        compare = op in ("==", "/=", "<", "<=", ">", ">=")
        logic = op in ("and", "or")
        if lv.t.kind == "string":
            if lv.t.rank == 0 and rv.t.rank == 0:
                if op == "+":
                    return V(Type("string"), self.tmp_str(f"rt_str_cat({lv.atom}, {rv.atom}, {line})"))
                return V(Type("logical"), self.tmp("bool", f"(rt_str_cmp({lv.atom}, {rv.atom}) {'!=' if op == '/=' else op} 0)"))
            return self.text_elementwise(op, lv, rv, line, has)
        if lv.t.rank == 0 and rv.t.rank == 0:
            la, ra = lv.atom, rv.atom
            if logic:                                    # (short_circuit has seen to the order)
                return V(Type("logical"), self.tmp("bool", f"({la} {'&&' if op == 'and' else '||'} {ra})"))
            if compare and "complex" in (lv.t.kind, rv.t.kind):
                if op not in ("==", "/="):
                    raise NotCompiled(f"complex numbers ordered with '{op}'", line)
                return V(Type("logical"), self.tmp("bool", self.complex_compare(op, lv.t.kind, la, rv.t.kind, ra)))
            if compare:
                if lv.t.kind != rv.t.kind:                # whole numbers next to reals compare as reals
                    kind = "real" if {"real", "real32"} & {lv.t.kind, rv.t.kind} else "int"
                    la, ra = self.cast(la, lv.t.kind, kind), self.cast(ra, rv.t.kind, kind)
                return V(Type("logical"), self.tmp("bool", f"({la} {'!=' if op == '/=' else op} {ra})"))
            kind = lv.t.kind if lv.t.kind == rv.t.kind else self.widest(lv.t.kind, rv.t.kind)
            return V(Type(kind), self.tmp(CSCALAR[kind], self.arith(op, kind, lv.t.kind, la, rv.t.kind, ra, flags, line)))
        # whole arrays, element by element: the shapes must agree, then each operation runs over every element
        arrays = [v for v in (lv, rv) if v.t.rank > 0]
        if len(arrays) == 2:
            self.emit(f"rt_same_shape({lv.atom}.shape, {lv.atom}.rank, {rv.atom}.shape, {rv.atom}.rank, 0, {line});")
        shape_of = arrays[0]
        if logic or compare:
            kind = "logical"
        else:
            kind = lv.t.kind if lv.t.kind == rv.t.kind else self.widest(lv.t.kind, rv.t.kind)
        res = self.array_like(shape_of, kind)
        k = self.loop_var()
        la = self.elem(lv, k) if lv.t.rank > 0 else lv.atom
        ra = self.elem(rv, k) if rv.t.rank > 0 else rv.atom
        if logic:
            expr = f"({la} {'&&' if op == 'and' else '||'} {ra})"
        elif compare and "complex" in (lv.t.kind, rv.t.kind):
            expr = self.complex_compare(op, lv.t.kind, la, rv.t.kind, ra)
        elif compare:
            lk, rk = lv.t.kind, rv.t.kind
            if lk != rk:
                common = "real" if {"real", "real32"} & {lk, rk} else "int"
                la, ra = self.cast(la, lk, common), self.cast(ra, rk, common)
            expr = f"({la} {'!=' if op == '/=' else op} {ra})"
        else:
            expr = self.arith(op, kind, lv.t.kind, la, rv.t.kind, ra, flags, line)
        if has:
            expr = f"({has} ? {expr} : {'true' if op == '/=' else 'false'})"
        self.emit(f"for (int64_t {k} = 0; {k} < {res}.n; {k}++) {res}.data[{k}] = {expr};")
        return V(Type(kind, shape_of.t.rank), res)

    def text_elementwise(self, op, lv, rv, line, has=None):
        """`+` or a comparison where one side (or both) is an array of texts: a single text goes with every element, two arrays
        must have the same shape."""
        arrays = [v for v in (lv, rv) if v.t.rank > 0]
        if len(arrays) == 2:
            self.emit(f"rt_same_shape({lv.atom}.shape, {lv.atom}.rank, {rv.atom}.shape, {rv.atom}.rank, 0, {line});")
        kind = "string" if op == "+" else "logical"
        res = self.array_like(arrays[0], kind)
        k = self.loop_var()
        la = f"{lv.atom}.data[{k}]" if lv.t.rank > 0 else lv.atom
        ra = f"{rv.atom}.data[{k}]" if rv.t.rank > 0 else rv.atom
        expr = f"rt_str_cat({la}, {ra}, {line})" if op == "+" else f"(rt_str_cmp({la}, {ra}) {'!=' if op == '/=' else op} 0)"
        if has:
            expr = f"({has} ? {expr} : {'true' if op == '/=' else 'false'})"
        self.emit(f"for (int64_t {k} = 0; {k} < {res}.n; {k}++) {res}.data[{k}] = {expr};")
        return V(Type(kind, arrays[0].t.rank), res)

    def arith(self, op, kind, lk, la, rk, ra, flags, line):
        """The C expression for `la op ra` where the operands are of kinds `lk` and `rk` and the answer is of `kind`."""
        if kind == "complex":
            return self.complex_op(op, lk, la, rk, ra, line)
        if kind != "real32":
            return self.scalar_op(op, kind, self.cast(la, lk, kind), self.cast(ra, rk, kind), flags, line)
        if op == "**":                                       # to a whole number, or to a real32
            if rk in WHOLE:
                return f"rt_spow_i({la}, (int64_t){ra}, {line})"
            return f"rt_spow_f((double){la}, {ra}, {1 if lk in WHOLE else 0}, {line})"
        # worked out in double precision (exact for two singles, as is a whole number), then rounded to single once
        d = self.scalar_op(op, "real", self.cast(la, lk, "real"), self.cast(ra, rk, "real"), flags, line)
        return f"rt_r32({d}, {line})"

    def complex_op(self, op, lk, la, rk, ra, line):
        """`la op ra` where at least one operand is complex: Python's own arithmetic, the other operand widened (a real part,
        an imaginary part of zero)."""
        x, y = self.cast(la, lk, "complex"), self.cast(ra, rk, "complex")
        if op == "+":
            return f"rt_cx_add({x}, {y})"
        if op == "-":
            return f"rt_cx_sub({x}, {y})"
        if op == "*":
            return f"rt_cx_mul({x}, {y})"
        if op == "/":
            return f"rt_cx_div({x}, {y}, {line})"
        if op == "**":
            lo, ro = self.pow_ctx or (None, None)
            if lo is not None and lo.t.rank == 0:               # a single operand: as it was written, not as widened
                lk, la = lo.t.kind, lo.atom
            if ro is not None and ro.t.rank == 0:
                rk, ra = ro.t.kind, ro.atom
            code = lambda k: 2 if k == "complex" else 1 if k in WHOLE else 0
            ia = f"(int64_t){la}" if lk in WHOLE else "0"
            ib = f"(int64_t){ra}" if rk in WHOLE else "0"
            return f"rt_cx_pow({x}, {y}, {code(lk)}, {code(rk)}, {ia}, {ib}, {line})"
        raise NotCompiled(f"the operator '{op}' on a complex number", line)

    def complex_compare(self, op, lk, la, rk, ra):
        """`==` or `/=` where one side is complex (Python compares a real or a whole number with the complex's real part and a zero
        imaginary part)."""
        if lk != "complex":                                   # (symmetric: put the complex first)
            lk, la, rk, ra = rk, ra, lk, la
        if rk == "complex":
            test = f"rt_cx_eq({la}, {ra})"
        elif rk in ("real", "real32"):
            test = f"rt_cx_eq_real({la}, (double){ra})"
        else:
            test = f"rt_cx_eq_int({la}, (int64_t){ra})"
        return f"(!{test})" if op == "/=" else test

    @staticmethod
    def zero(kind):
        """What a value of `kind` is before it is given one."""
        return "false" if kind == "logical" else "rt_cx_mk(0.0, 0.0)" if kind == "complex" else "0"

    @staticmethod
    def widest(a, b):
        order = ["int8", "int16", "int32", "int", "real32", "real", "complex"]
        return order[max(order.index(a), order.index(b))]

    # -- array literals and elements ----------------------------------------------------------------------------------
    def array_literal(self, e):
        rank = 1 if isinstance(e, ArrayLit) else 2
        kind = self.types[id(e)].kind
        if kind in ("struct", "interface"):
            name = self.types[id(e)].name
            if self.is_dynamic(e):
                return self.dynamic_structs(e, self.types[id(e)])
            rows = [[x] for x in e.items] if rank == 1 else e.rows
            cols = 1 if rank == 1 else len(rows[0])
            res = self.tmp_array(f"ra_{name}", rank)
            self.emit(f"rt_alloc_ra_{name}(&{res}, {rank}, {len(rows)}, {cols}, 1, {self.line});")
            for i, row in enumerate(rows):                                  # worked out in order, then each stored as a copy
                for j, x in enumerate(row):
                    atom = self.value(x).atom
                    self.store(f"{res}.data[{i + j * len(rows)}]", atom, name)
            return V(Type(kind, rank, False, name), res)
        if isinstance(e, ArrayLit) and any(isinstance(x, Gen) or self.types[id(x)].rank == 1 for x in e.items):
            return self.dynamic_literal(e, kind)
        if isinstance(e, ArrayLit):
            items, rows, cols = e.items, len(e.items), 1
        else:
            items, rows, cols = [x for row in e.rows for x in row], len(e.rows), len(e.rows[0])
        res = self.tmp_array(kind, rank)
        shape = f"{rows}, {cols}, 1" if rank == 2 else f"{rows}, 1, 1"
        self.emit(f"rt_alloc_{kind}(&{res}, {rank}, {shape}, {self.line});")
        place = lambda n: f"{res}.data[{n if rank == 1 else (n // cols) + (n % cols) * rows}]"
        if kind == "string":
            for n, x in enumerate(items):                 # each copied at once: a later item may change what it came from
                self.emit(self.put(place(n), kind, self.lit_item(e, x, kind)))
            self.lit_hold_check(e)
            return V(Type(kind, rank), res)
        values = [self.lit_item(e, x, kind) for x in items]       # in order, then stored
        self.lit_hold_check(e)
        for n, atom in enumerate(values):
            self.emit(f"{place(n)} = {atom};")
        return V(Type(kind, rank), res)

    def put(self, place, kind, atom):
        """The C statement that stores `atom` in an array's element `place`, which keeps its own copy of a text."""
        if kind.startswith("ra_") and self.deep[kind[3:]]:
            return f"rt_set_rec_{kind[3:]}(&{place}, {atom});"
        return f"rt_str_set(&{place}, {atom}, {self.line});" if kind == "string" else f"{place} = {atom};"

    def lit_item(self, e, x, kind):
        """An item of the array literal `e` as a value of `kind`. An optional one (in a literal that is stored or printed) is
        held with its flag (in `lit_has`), and is the zero value when absent."""
        xt = self.types[id(x)]
        if id(e) not in self.opt_lits or not absent_ok(xt):
            return self.scalar(x, kind)
        zero = 'RT_LIT("")' if kind == "string" else self.zero(kind)
        if xt.kind == "null":                                     # `null` written in the literal: never there
            self.lit_has.setdefault(id(e), []).append("false")
            return zero
        v = self.raw(x)
        held = self.tmp(cscalar(v.t), v.atom)
        self.lit_has.setdefault(id(e), []).append(f"{held}.has")
        return f"({held}.has ? {self.cast(held + '.v', xt.kind, kind) if kind != 'string' else held + '.v'} : {zero})"

    def lit_hold_check(self, e):
        """After every item of a literal that is not printed or stored is worked out: the first absent one stops it, as an array
        never holds null."""
        if self.opt_lits.get(id(e)) != "hold":
            return
        flags = iter(self.lit_has.pop(id(e), []))
        cols = len(e.rows[0]) if isinstance(e, MatrixLit) else 0
        for n, x in enumerate(lit_items(e), 1):
            if absent_ok(self.types[id(x)]):
                where = f"row {(n - 1) // cols + 1}, item {(n - 1) % cols + 1} of the matrix literal" if cols else \
                    f"item {n} of the array literal"
                self.emit(f'if (!{next(flags)}) rt_fail({self.line}, "an array cannot hold null: {where} '
                          f'has no value (check with present() or use ?\\?)");')

    def lit_null_check(self, e, line):
        """After a literal with optional items is checked against the shape of where it goes: an absent item stops the store."""
        flags = self.lit_has.pop(id(e), None)
        if flags:
            kind = self.opt_lits[id(e)]
            self.emit(f'if (!({" && ".join(flags)})) rt_fail({line}, "cannot assign null to {kind} (declare it \'{kind}?\' to allow null)");')

    def is_dynamic(self, e):
        """An array literal whose length is only known when it has run: a generator or an array is among its items."""
        return isinstance(e, ArrayLit) and any(isinstance(x, (Gen, ArrayLit)) or self.types[id(x)].rank == 1 for x in e.items)

    def dynamic_structs(self, e, t):
        """Such a literal of structs, or of the interface values `t` says: an array that grows by one copy at a time."""
        res = self.tmp_array(akind(t), 1)
        self.emit(f"rt_alloc_{akind(t)}(&{res}, 1, 0, 1, 1, {self.line});")
        self.splice(e.items, res, akind(t), t)
        return V(Type(t.kind, 1, False, t.name), res)

    def splice_struct(self, x, arr, t):
        """Add the struct or the array of structs `x` to the end of the growing array `arr`."""
        one, xt = t.element(), self.types.get(id(x))
        own = (lambda atom: f"rt_copy_rec_{t.name}({atom})") if self.deep[t.name] else (lambda atom: atom)
        if not isinstance(x, ArrayLit) and xt.rank == 0:
            self.emit(f"rt_push_{akind(t)}(&{arr}, {own(self.convert(self.value(x), one))}, {self.line});")
            return
        v = self.struct_array(x, t) if t.kind == "interface" else self.value(x)
        k = self.loop_var()
        self.emit(f"for (int64_t {k} = 0; {k} < {v.atom}.n; {k}++) rt_push_{akind(t)}(&{arr}, {own(f'{v.atom}.data[{k}]')}, {self.line});")

    def dynamic_literal(self, e, kind):
        """An array literal with generators or arrays in it: every value is pushed on a list in order, then the array is made."""
        line = self.line
        vec, has = self.strung_items(e, kind)
        if has is not None:
            k = self.loop_var()
            self.emit(f'for (int64_t {k} = 0; {k} < {has}.n; {k}++) if (!{has}.p[{k}]) rt_fail({line}, "an array cannot hold null: '
                      f'item %lld of the array literal has no value (check with present() or use ?\\?)", (long long)({k} + 1));')
        res = self.tmp_array(kind, 1)
        if kind == "string":
            self.emit(f"rt_vec_to_string(&{res}, &{vec}, {line});")
            return V(Type(kind, 1), res)
        self.emit(f"rt_alloc_{kind}(&{res}, 1, {vec}.n, 1, 1, {line});")
        self.emit(f"if ({vec}.n) memcpy({res}.data, {vec}.p, (size_t){vec}.n * sizeof({res}.data[0]));")
        return V(Type(kind, 1), res)

    def strung_items(self, e, kind):
        """The values of the array literal `e` pushed on a list in order; and, when some may be absent, a list that says for
        each whether it is there (an absent one is a zero value in the first)."""
        vec = self.tmp(f"rt_vec_{kind}", "{0}")
        self.temps.append((f"vec_{kind}", vec))
        has = None
        if id(e) in self.opt_lits:
            has = self.tmp("rt_vec_logical", "{0}")
            self.temps.append(("vec_logical", has))
        self.splice(e.items, vec, kind, has)
        return vec, has

    def splice(self, nodes, vec, kind, has=None):
        """Push the items `nodes` on the list `vec` (`has`: for structs, the Type of the array)."""
        zero = 'RT_LIT("")' if kind == "string" else self.zero(kind)
        for x in nodes:
            if isinstance(x, Gen):
                self.generator(x, vec, kind, has)
                continue
            if isinstance(has, Type):
                self.splice_struct(x, vec, has)
                continue
            t = self.types[id(x)]
            if absent_ok(t):
                there, value = "false", zero
                if t.kind != "null":
                    v = self.raw(x)
                    held = self.tmp(cscalar(v.t), v.atom)
                    there = f"{held}.has"
                    value = f"({there} ? {held + '.v' if kind == 'string' else self.cast(held + '.v', t.kind, kind)} : {zero})"
                self.emit(f"rt_push_{kind}(&{vec}, {value}, {self.line});")
                self.emit(f"rt_push_logical(&{has}, {there}, {self.line});")
                continue
            if t.rank == 0:
                if has is not None:
                    self.emit(f"rt_push_{kind}(&{vec}, {self.scalar(x, kind)}, {self.line});")
                    self.emit(f"rt_push_logical(&{has}, true, {self.line});")
                    continue
                self.emit(f"rt_push_{kind}(&{vec}, {self.scalar(x, kind)}, {self.line});")
                continue
            v = self.value(x)
            k = self.loop_var()
            self.emit(f"for (int64_t {k} = 0; {k} < {v.atom}.n; {k}++) rt_push_{kind}(&{vec}, "
                      f"{f'{v.atom}.data[{k}]' if kind == 'string' else self.cast(self.elem(v, k), v.t.kind, kind)}, {self.line});")
            if has is not None:
                k = self.loop_var()
                self.emit(f"for (int64_t {k} = 0; {k} < {v.atom}.n; {k}++) rt_push_logical(&{has}, true, {self.line});")

    def generator(self, g, vec, kind, has=None):
        """`(value do i = lo, hi, step)`: the bounds are worked out (in that order) and checked, then the body runs for each i,
        which exists only inside and hides any variable of the same name."""
        line = g.line or self.line
        lo = self.tmp("int64_t", self.scalar(g.lo, "int"))
        hi = self.tmp("int64_t", self.scalar(g.hi, "int"))
        step = self.tmp("int64_t", self.scalar(g.step, "int")) if g.step is not None else "INT64_C(1)"
        if g.step is not None:
            self.emit(f'if ({step} == 0) rt_fail({line}, "generator step cannot be zero");')
        self.n += 1
        name = f"gi{self.n}"
        self.emit(f"for (int64_t {name} = {lo}; {step} > 0 ? {name} <= {hi} : {name} >= {hi}; {name} += {step}) {{")
        self.depth += 1
        saved = self.vars.get(g.var)
        self.vars[g.var] = (Type("int"), name)
        saved_temps, self.temps = self.temps, []
        self.splice(g.body, vec, kind, has)
        for k_, name_ in self.temps:
            self.emit(f"rt_free_{k_}(&{name_});")
        self.temps = saved_temps
        if saved is None:
            del self.vars[g.var]
        else:
            self.vars[g.var] = saved
        self.depth -= 1
        self.emit("}")

    def subscripts(self, e, arr):
        """The offset of element `e` of the array `arr` (a C lvalue of an array struct), with every subscript checked
        as soon as it is evaluated."""
        rank = self.vars[e.name][0].rank
        if e.name in self.allocs:                      # checked before the subscripts are evaluated
            self.emit(f'rt_need_alloc({arr}.data, "{e.name}", {self.line});')
        if len(e.args) != rank:                        # Boreas stops here, before any subscript is evaluated
            self.emit(f'rt_fail({self.line}, "\'{e.name}\' has {rank} dimension(s) but {len(e.args)} subscript(s) were given");')
            return "0"
        idx = []
        for d, a in enumerate(e.args):
            i = self.tmp("int64_t", self.scalar(a, "int"))
            self.emit(f"rt_check_index({i}, {arr}.shape[{d}], {d + 1}, {rank}, {self.line});")
            idx.append(i)
        off = f"({idx[-1]} - 1)"
        for d in range(rank - 2, -1, -1):
            off = f"(({idx[d]} - 1) + {arr}.shape[{d}] * {off})"
        return self.tmp("int64_t", off)

    def section_plan(self, e):
        """Evaluate and check the subscripts of the section `e` (one dimension at a time, as Boreas does) and say what
        each dimension picks: ("i", index) for a whole number, ("s", start, step, count) for a range."""
        arr = self.vars[e.name][1]
        rank, line = self.vars[e.name][0].rank, self.line
        if e.name in self.allocs:
            self.emit(f'rt_need_alloc({arr}.data, "{e.name}", {line});')
        plan = []
        if len(e.args) != rank:
            raise NotCompiled(f"a section of '{e.name}' with the wrong number of subscripts", line)
        for d, a in enumerate(e.args):
            n = f"{arr}.shape[{d}]"
            if isinstance(a, Slice):
                step = self.tmp("int64_t", self.scalar(a.step, "int")) if a.step is not None else "INT64_C(1)"
                if a.step is not None:
                    self.emit(f"rt_check_step_nonzero({step}, {line});")
                    if a.lo is None or a.hi is None:
                        self.emit(f'rt_check_backwards({step}, "{getattr(e, "msg_name", e.name)}", {n}, {line});')
                lo = self.tmp("int64_t", self.scalar(a.lo, "int")) if a.lo is not None else "INT64_C(1)"
                hi = self.tmp("int64_t", self.scalar(a.hi, "int")) if a.hi is not None else self.tmp("int64_t", n)
                count = self.tmp("int64_t", f"rt_slice_count({lo}, {hi}, {step}, {n}, {d + 1}, {rank}, {1 if a.step is not None else 0}, {line})")
                plan.append(("s", lo, step, count))
            else:
                i = self.tmp("int64_t", self.scalar(a, "int"))
                self.emit(f"rt_check_index({i}, {n}, {d + 1}, {rank}, {line});")
                plan.append(("i", i))
        return plan

    def section_loops(self, e, plan, body):
        """Emit loops over the picked elements in the section's own column-major order; `body(source_offset, k)` writes
        the statement for one element (`k` counts them from 0)."""
        arr = self.vars[e.name][1]
        strides, stride = [], "1"
        for d in range(len(plan)):
            strides.append(stride)
            stride = f"({stride} * {arr}.shape[{d}])"
        slices = [d for d, p in enumerate(plan) if p[0] == "s"]
        fixed = " + ".join(f"({plan[d][1]} - 1) * {strides[d]}" for d, p in enumerate(plan) if p[0] == "i") or "0"
        js = {d: self.loop_var() for d in slices}
        k = self.loop_var()
        self.emit(f"int64_t {k} = 0;")
        for d in reversed(slices):                       # the last dimension is the outermost loop, the first the fastest
            self.emit(f"for (int64_t {js[d]} = 0; {js[d]} < {plan[d][3]}; {js[d]}++) {{")
            self.depth += 1
        pos = " + ".join([f"({fixed})"] + [f"({plan[d][1]} + {js[d]} * {plan[d][2]} - 1) * {strides[d]}" for d in slices])
        body(pos, k)
        self.emit(f"{k}++;")
        for _ in slices:
            self.depth -= 1
            self.emit("}")

    def section(self, e):
        return self.section_from(e, self.section_plan(e))

    def section_from(self, e, plan):
        t = self.vars[e.name][0]
        slices = [p for p in plan if p[0] == "s"]
        part = getattr(e, "out_part", None)
        if part is not None:
            self.section_loops(e, plan, lambda pos, k: self.emit(
                f'if (!rt_out_has(set_{part[0]}, {part[1]}, {part[2]}, {pos})) rt_fail({self.line}, "field \'{e.field_of}\' is used before it is assigned");'))
        res = self.tmp_array(akind(t), len(slices))
        counts = [p[3] for p in slices] + ["1"] * (3 - len(slices))
        self.emit(f"rt_alloc_{akind(t)}(&{res}, {len(slices)}, {', '.join(counts)}, {self.line});")
        arr = self.vars[e.name][1]
        if t.kind == "string":                                          # every text copied
            self.section_loops(e, plan, lambda pos, k: self.emit(f"rt_str_set(&{res}.data[{k}], {arr}.data[{pos}], {self.line});"))
        elif isrec(t):
            self.section_loops(e, plan, lambda pos, k: self.store(f"{res}.data[{k}]", f"{arr}.data[{pos}]", t.name))
        else:
            self.section_loops(e, plan, lambda pos, k: self.emit(f"{res}.data[{k}] = {arr}.data[{pos}];"))
        return V(Type(t.kind, len(slices), False, t.name), res)

    def element(self, e):
        if any(isinstance(a, Slice) for a in e.args):
            return self.section(e)
        t = self.vars[e.name][0]
        arr = self.vars[e.name][1]
        off = self.subscripts(e, arr)
        if isrec(t):                                                # a view of the element, not a copy
            if t.kind == "interface":
                self.check_assigned(f"{arr}.data[{off}]", e.name, True)
            return V(Type(t.kind, 0, False, t.name), self.tmp(f"r_{t.name}", f"{arr}.data[{off}]"))
        return V(Type(t.kind), self.tmp(CSCALAR[t.kind], f"{arr}.data[{off}]"))

    # -- calls and built-in functions -----------------------------------------------------------------------------------
    def shown_param(self, f, n, args, given):
        """How a message names parameter `n` of the procedure `f` that is called with `args` (the C text of the ones worked out so
        far is `given`): (text for a format, C arguments of the format, `argument '...'`). A procedure parameter's own procedure,
        and the struct an interface value holds, are only known when the program runs."""
        name = f.params[n][1]
        if isinstance(f, ProcFn):
            c = f"{self.vars[f.name][1]}.params[{n}]"
        else:
            bt = self.types.get(id(args[0])) if args else None
            if bt is None or bt.kind != "interface" or n == 0 or self.iface_function(bt.name, f.name) is not f:
                return name, "", f"argument '{name}'"
            names = [self.methods[r, f.name].params[n][1] for r in self.members[bt.name]]
            if set(names) <= {name}:
                return name, "", f"argument '{name}'"
            tag = f"{given[0][1:]}.tag" if given[0].startswith("&") else f"{given[0]}.tag"
            c = f"((const char *const[]){{{', '.join(c_string(x) for x in names)}}})[{tag} - 1]"
        return "%s", f", {c}", Shown(c)

    def all_held(self, atom, name, where=""):
        """An array of interface values that is stored (`where`: how a message names the place) must hold one in every element."""
        k = self.loop_var()
        self.emit(f"for (int64_t {k} = 0; {k} < {atom}.n; {k}++) if ({atom}.data[{k}].tag == 0) "
                  f'rt_fail({self.line}, "{where}cannot assign ? to {name}");')

    def struct_array(self, a, t):
        """The value `a` for a place of the type `t`, an array of structs or interface values: an array of structs becomes one
        of interface values (each a copy with its tag); a single struct is left as it is."""
        if id(a) in self.iface_literals and self.is_dynamic(a):
            return self.dynamic_structs(a, t)
        if id(a) in self.iface_literals:                      # [circle(1.0), square(2.0)]
            it = Type("interface", 0, False, t.name)
            items = [self.tmp(f"r_{t.name}", f"rt_copy_rec_{t.name}({self.convert(self.value(x), it)})") for x in lit_items(a)]
            rank, rows = (1, len(items)) if isinstance(a, ArrayLit) else (2, len(a.rows))
            cols = len(items) // rows
            res = self.tmp_array(akind(t), rank)
            self.emit(f"rt_alloc_{akind(t)}(&{res}, {rank}, {rows}, {cols}, 1, {self.line});")
            for i, c in enumerate(items):
                at = f"{res}.data[{i // cols + i % cols * rows}]"
                self.emit(f"rt_free_rec_{t.name}(&{at}); {at} = {c};")
            return V(Type("interface", rank, False, t.name), res)
        v = self.value(a)
        if v.t.rank == 0 or v.t.name == t.name:
            return v
        k, res = self.loop_var(), self.tmp_array(akind(t), v.t.rank)
        self.emit(f"rt_alloc_{akind(t)}(&{res}, {v.t.rank}, {self.extents(v)}, {self.line});")
        one = self.convert(V(v.t.element(), f"{v.atom}.data[{k}]"), t.element())
        self.emit(f"for (int64_t {k} = 0; {k} < {res}.n; {k}++) rt_set_rec_{t.name}(&{res}.data[{k}], {one});")
        return V(Type(t.kind, v.t.rank, False, t.name), res)

    def array_arg(self, a, pt, what):
        """The array `a` for a parameter of type `pt`: as it is, or a copy whose elements have the parameter's kind."""
        if isrec(pt):
            v = self.struct_array(a, pt)
            return self.own_array(v) if id(a) in self.copy_ins else v.atom
        v = self.value(a)
        if (v.src or v.t.kind) == pt.kind:
            return self.own_array(v) if id(a) in self.copy_ins else v.atom
        res = self.array_like(v, pt.kind)
        self.copy_into(res, pt.kind, v, self.line, what)
        return res

    def call_args(self, f, args, each=None):
        """The C arguments of a call of `f`: values for `in`, addresses for an `inout` or `out` single value (an `out` one
        with a flag that the callee sets when it assigns it), arrays as they are. Also sets `self.after_call`: what to do
        once the call has returned (the out parameters that were never assigned are an error then). `each`, when given,
        gets the arrays whose elements the function takes one at a time: position -> value (the caller fills those places in)."""
        out = []
        after = []                                           # (kept here until the end: an argument may hold a call of its own)
        entries = []                                         # the arguments that are entries of a map: (node, position, map type, key, intent)
        places = [None] * len(args)                          # the address of each out or inout single value passed by address
        in_place = []                                        # arrays in a map and elements of them, worked on where they are: (position, node, entry, element address)
        sections = []                                        # sections passed as inout: (position, node, plan)
        for n, (a, (typ, pname, intent)) in enumerate(zip(args, f.params)):
            pt = self.param_type(typ)
            if pt.kind == "proc":                            # the function's address with its name (or the parameter passed on)
                if id(a) in self.proc_errors:                # Boreas stops here: what follows never runs
                    self.emit(f'rt_fail({self.line}, "%s", {c_string(self.proc_errors[id(a)])});')
                    out.append(f"(({pt.name}){{0}})")
                    continue
                src = self.fn(a.name)
                if isinstance(src, ProcFn):
                    out.append(self.vars[a.name][1])
                else:
                    out.append(f"(({pt.name}){{&{self.cnames[id(src)]}, {c_string(src.name)}, "
                               f"(const char *const[]){{{', '.join(c_string(p[1]) for p in src.params) or '0'}}}}})")
                continue
            if each is not None and self.per_element(a, pt, intent):
                each[n] = self.value(a)
                out.append("")
                continue
            shown, shown_c, what = self.shown_param(f, n, args, out)
            info = self.entry_infos.get(id(a)) if intent == "out" else None
            if info is not None and info[1] == "set":         # @g["b"] as an out set: a new one, put in the map after the call
                vt = info[0]
                _, m, _ = self.map_of(a)
                self.n += 1
                kn = f"ek{self.n}"
                self.emit(f"rt_cell {kn} = {self.key_of(a.args[0], vt)};")
                res = self.tmp("rt_map", "{0}")
                self.temps.append(("map", res))
                self.emit(f"{res}.kk = {KEYKINDS[pt.args[0]]}; {res}.vk = -1;")
                after.append(f"rt_map_put(&{m}, {kn}, rt_vp(&{res}), {self.line});")
                entries.append((a, n, vt, kn, intent))
                out.append("&" + res)
                continue
            if pt.kind in COLLECTIONS:                       # passed by address (an `in` literal is built first)
                x = "&" + (self.coll_value(a, pt, what) if intent == "in" else self.coll_ref(a)[1])
                out.append(self.own_copy(x, pt) if id(a) in self.copy_ins else x)
                continue
            info = self.entry_infos.get(id(a)) if intent in ("inout", "out") else None
            if info is not None and info[1] == "array":                   # an array in a map: the callee works on it where it is
                out.append(self.map_read(a).atom)
                in_place.append((n, a, self.last_entry, None))
                continue
            whole = a
            if info is not None and info[1] == "section":                 # m[k][lo:hi]: a section of the array under the key
                a = self.entry_view(a)
                ent = self.last_entry
            if intent in ("inout", "out") and self.field_section(a):     # x.v[lo:hi]: a section of the struct's array field
                a = self.field_section_view(a)
            if intent in ("inout", "out") and isinstance(a, Apply) and any(isinstance(x, Slice) for x in a.args):    # a section: a copy, written back
                plan = self.section_plan(a)
                v = self.section_from(a, plan)
                out.append(v.atom)
                if whole is a or info is None:
                    sections.append((n, a, plan))
                else:
                    in_place.append((n, whole, ent, plan))
                arr = self.vars[a.name][1]
                start = len(self.lines)
                if pt.kind == "interface":
                    self.all_held(v.atom, pt.name)
                self.section_loops(a, plan, lambda pos, k: self.store(f"{arr}.data[{pos}]", f"{v.atom}.data[{k}]", v.t.name) if isrec(v.t) else self.emit(
                    f"rt_str_set(&{arr}.data[{pos}], {v.atom}.data[{k}], {self.line});" if v.t.kind == "string" else f"{arr}.data[{pos}] = {v.atom}.data[{k}];"))
                after += [line.strip() for line in self.lines[start:]]
                del self.lines[start:]
                continue
            if intent in ("inout", "out") and pt.rank == 0:
                if isinstance(a, Var) and a.name in self.outs and intent == "inout":     # an unassigned out parameter is read
                    self.emit(f'if (!*set_{a.name}) rt_fail({self.line}, "\'{a.name}\' is used before it is assigned");')
                op = self.out_path(a) if intent == "inout" and isinstance(a, FieldAccess) else None
                inner = self.out_array(a) if op is not None else None
                if op is not None and inner is None:                                        # a field of an out struct with no value yet is read
                    bits = self.out_bits(*op)
                    self.emit(f'if ((*set_{op[0]} & UINT64_C({bits})) != UINT64_C({bits})) rt_fail({self.line}, '
                              f'"\'{self.dotted(a)}\' is used before it is assigned");')
                store = None
                if info is not None and info[1] == "element":
                    arr, i = self.map_element(a)
                    lv = f"{arr.atom}.data[{i} - 1]"
                    in_place.append((n, a, self.element_entry, [("i", x) for x in self.element_at]))
                elif info is not None:                                    # a value in a map: copied in, written back after the call
                    vt = info[0]
                    _, m, mname = self.map_of(a)
                    self.n += 1
                    kn = f"ek{self.n}"
                    self.emit(f"rt_cell {kn} = {self.key_of(a.args[0], vt)};")
                    want = vt.args[1]
                    if intent == "inout":
                        ent = f'rt_map_at(&{m}, {kn}, "{mname}", {self.line})'
                        lv = self.tmp_str(f"rt_str_copy({ent}->val.s, {self.line})") if want == "string" else \
                            self.tmp(CSCALAR[want], f"{ent}->val.{CELLS[want][0]}")
                    else:
                        lv = self.tmp(CSCALAR[want], "{0}" if want == "complex" else "0")
                    store = f"rt_map_put(&{m}, {kn}, {CELLS[want][1]}({lv}), {self.line});"
                    entries.append((a, n, vt, kn, intent))
                else:
                    lv = self.lvalue(a)
                    if inner is not None:
                        self.emit(f'if (!rt_out_has(set_{inner[0]}, {inner[1]}, {inner[2]}, {self.last_offset})) rt_fail({self.line}, '
                                  f'"\'{self.dotted(a)}\' is used before it is assigned");')
                at_ = self.types.get(id(a))
                if intent in ("out", "inout") and pt.kind == "interface" and at_ is not None and at_.kind == "struct":
                    iname, rn = pt.name, at_.name           # a struct where an interface is wanted: it goes in wrapped, and must come back the same kind
                    tag = self.members[iname].index(rn) + 1
                    self.n += 1
                    wrapped = f"ci{self.n}"
                    self.emit(f"r_{iname} {wrapped} = {{0}};")
                    self.temps.append((f"rec_{iname}", wrapped))
                    self.emit(f"rt_set_rec_{iname}(&{wrapped}, ((r_{iname}){{.tag = {tag}, .u.m_{rn} = {lv}}}));")
                    out.append("&" + wrapped)
                    if intent == "out":
                        self.n += 1
                        flag = f"set{self.n}"
                        self.emit(f"bool {flag} = true;")
                        out.append("&" + flag)
                    names = ", ".join(c_string(m) for m in self.members[iname])
                    word = "an" if False else "a"
                    after.append(
                        f'if ({wrapped}.tag != {tag}) {{ static const char *kinds[] = {{{names}}}; rt_fail({self.line}, '
                        f'"\'{a.name}\' is a {rn}, but {f.name} put a %s in \'{shown}\': a {intent} parameter of an interface type can change the '
                        f'value, not what kind of struct it is", kinds[{wrapped}.tag - 1]{shown_c}); }}')
                    after.append(f"rt_set_rec_{rn}(&{lv}, {wrapped}.u.m_{rn});" if self.deep[rn] else f"{lv} = {wrapped}.u.m_{rn};")
                    continue
                if pt.kind == "interface" and intent != "out":
                    self.check_assigned(lv, getattr(a, "name", None), isinstance(a, Apply))
                ref = "&" + lv
                if pt.kind in (*CKINDS, "string", "struct") and info is None:
                    places[n] = ref
                if intent == "out" and pt.kind == "struct":                 # it starts with only the defaults given
                    rn = pt.name
                    fields = self.structs[rn].fields
                    self.n += 1
                    mask = f"mask{self.n}"
                    self.emit(f"rt_set_rec_{rn}(&{lv}, d_{rn}());" if self.deep[rn] else f"{lv} = d_{rn}();")
                    self.emit(f"uint64_t {mask}[{self.out_arrays(rn)[1]}] = {{UINT64_C({self.out_start_mask(rn)})}};")
                    out.append(ref)
                    out.append(mask)
                    for i, (path, _, miss) in enumerate(self.out_leaves(rn)):
                        if not miss:                                              # a default, or a map, set or interface
                            continue
                        after.append(f'if (!({mask}[0] & (UINT64_C(1) << {i}))) rt_fail({self.line}, '
                                               f'"out parameter \'{shown}\' was not fully assigned in {f.name}: \'{".".join((shown, *path))}\' has no value"{shown_c * 2});')
                    continue
                if intent == "out" and pt.kind == "interface":           # it starts as it is, if it has a value
                    self.n += 1
                    flag = f"set{self.n}"
                    self.emit(f"bool {flag} = ({lv}.tag != 0);")
                    out.append(ref)
                    out.append("&" + flag)
                    after.append(f'if (!{flag}) rt_fail({self.line}, "out parameter \'{shown}\' was never assigned in {f.name}"{shown_c});')
                    if isinstance(a, Var) and a.name in self.outs:
                        after.append(f"*set_{a.name} = true;")
                    continue
                if intent == "out":
                    self.n += 1
                    flag = f"set{self.n}"
                    self.emit(f"bool {flag} = false;")
                    out.append(ref)
                    out.append("&" + flag)
                    after.append(f'if (!{flag}) rt_fail({self.line}, "out parameter \'{shown}\' was never assigned in {f.name}"{shown_c});')
                    if isinstance(a, Var) and a.name in self.outs:                       # now assigned in this function too
                        after.append(f"*set_{a.name} = true;")
                else:
                    out.append(ref)
                if store is not None:
                    after.append(store)
            elif pt.rank == 0:
                x = self.typed(a, pt, what)
                out.append(self.own_copy(x, pt) if id(a) in self.copy_ins else x)
                if id(a) in self.alias_ins:                               # its address, to compare with the out or inout ones
                    places[n] = "&" + self.lvalue(a)
            elif intent == "in":
                out.append(self.array_arg(a, pt, what))
            else:
                v = self.value(a)
                out.append(v.atom)
                if pt.kind == "interface":
                    start = len(self.lines)
                    self.all_held(v.atom, pt.name)
                    after.append(self.lines.pop(start).strip())
        for typ, pname, intent in f.params[len(args):]:               # optional parameters left off arrive absent
            out.append(f"(({cscalar(self.param_type(typ))}){{0}})")
        for n, (a, p) in enumerate(zip(args, f.params)):              # an entry passed as `in`: which one it is, to compare
            if id(a) not in self.entry_ins or p[2] != "in":
                continue
            vt, how = self.entry_ins[id(a)]
            if how in ("value", "set"):
                entries.append((a, n, vt, self.key_of(a.args[0], vt), "in"))
            elif how == "array":
                self.map_read(a)
                in_place.append((n, a, self.last_entry, None))
            elif how == "element":
                self.map_element(a)
                in_place.append((n, a, self.element_entry, [("i", x) for x in self.element_at]))
            else:
                view = self.entry_view(a)
                ent = self.last_entry
                in_place.append((n, a, ent, self.section_plan(view)))
        checks = []                                                   # (position, C statement): Boreas looks at the arguments in order
        alias = f"is passed as %s and also as another argument to {f.name}; arguments must not alias"
        places = [(n, a, p) for n, (a, p) in enumerate(zip(args, places)) if p is not None]
        for n, a, p in places:                                        # two places of one variable passed by address are one place when their addresses are
            for m, b, q in places:
                if m != n and self.root_name(a) == self.root_name(b) and f.params[n][2] != "in":
                    name = a.name if not isinstance(a, FieldAccess) else self.dotted(a)
                    same = [f"(const void *){p} == (const void *){q}"]
                    same += [f"(const void *){p} == (const void *)&{self.lvalue(x)}" for x in self.holders(b, self.types[id(a)]) or ()]
                    same += [f"(const void *){q} == (const void *)&{self.lvalue(x)}" for x in self.holders(a, self.types[id(b)]) or ()]
                    checks.append((n, f'if ({" || ".join(same)}) rt_fail({self.line}, '
                                      f'"\'{name}\' {alias % f.params[n][2]}");'))
        for a, n, vt, kn, intent in entries:                          # two entries of one map are the same place when their keys are equal
            for b, m_, vt2, kn2, _ in entries:
                if m_ != n and intent != "in" and self.map_id(a) == self.map_id(b):
                    checks.append((n, f'if (rt_key_eq({KEYKINDS[vt.args[0]]}, {kn}, {kn2})) rt_fail({self.line}, '
                                      f'"\'{self.map_id(a)}\' {alias % intent}");'))
        pick = lambda p: (p[1], "INT64_C(1)", "INT64_C(1)") if p[0] == "i" else p[1:]
        meet = lambda xs, ys: " && ".join(f"rt_picks_meet({', '.join(pick(x))}, {', '.join(pick(y))})" for x, y in zip(xs, ys))
        for n, a, ent, el in in_place:                                # an array in a map (by its entry), an element or a section of one (by its subscripts)
            if f.params[n][2] == "in":
                continue
            mname = self.map_id(a)
            if el is None:
                shown, extra = mname, ""
            else:                                                     # Boreas names the entry by its key: m["a"]
                shown, extra = f"{mname}[%s]", f", rt_key_show({KEYKINDS[(self.entry_infos.get(id(a)) or self.entry_ins[id(a)])[0].args[0]]}, {ent}->key)"
            for m_, b, ent2, el2 in in_place:
                if m_ != n and self.map_id(a) == self.map_id(b):
                    same = f"{ent} == {ent2}" + (f" && {meet(el, el2)}" if el is not None and el2 is not None else "")
                    checks.append((n, f'if ({same}) rt_fail({self.line}, "\'{shown}\' {alias % f.params[n][2]}"{extra});'))
        for n, a, plan in sections:                                   # two sections of one array that share an element
            for m_, b, plan2 in sections:
                shown = getattr(a, "field_of", a.name)                # x.v for a section of a field (its view has a name of its own)
                if m_ != n and shown == getattr(b, "field_of", b.name):
                    checks.append((n, f'if ({meet(plan, plan2)}) rt_fail({self.line}, "\'{shown}\' {alias % f.params[n][2]}");'))
        for _, c in sorted(checks, key=lambda c: c[0]):
            self.emit(c)
        self.after_call = after
        return out

    def dotted(self, e):
        """`sc.items` for the field `items` of the variable `sc`, however it is subscripted (what Boreas calls such a
        field in a message); None when the chain does not start at a variable or an element of one."""
        names = []
        while isinstance(e, FieldAccess):
            if self.is_method_call(e):
                return None
            names.append(e.field)
            e = e.base
        if isinstance(e, Var) or (isinstance(e, Apply) and e.bracket):
            return ".".join([e.name] + names[::-1])
        return None

    def store_whole(self, view, ft, v, line):
        """The value `v` (one value for every element, or an array of the same shape) stored in the array `view`."""
        if v.t.rank == 0 and ft.kind == "string":                       # each element gets its own copy of the text
            one = self.tmp_str(f"rt_str_copy({v.atom}, {line})")           # (it may be an element of this array, replaced as we go)
            k = self.loop_var()
            self.emit(f"for (int64_t {k} = 0; {k} < {view}.n; {k}++) rt_str_set(&{view}.data[{k}], {one}, {line});")
        elif v.t.rank == 0:
            atom = self.narrow(v.atom, v.t.kind, ft.kind, line, f"line {line % FILE_LINES}")
            k = self.loop_var()
            self.emit(f"for (int64_t {k} = 0; {k} < {view}.n; {k}++) {view}.data[{k}] = {atom};")
        else:
            self.emit(f"rt_same_shape({view}.shape, {view}.rank, {v.atom}.shape, {v.atom}.rank, 1, {line});")
            self.copy_into(view, ft.kind, v, line, f"line {line % FILE_LINES}")

    def need_field(self, e, arr):
        """Stop when the allocatable field `e`, whose array is the C lvalue `arr`, is not allocated."""
        self.emit(f'rt_need_alloc({arr}.data, "{self.dotted(e) or e.field}", {self.line});')

    def field_item(self, base, e):
        """The C lvalue of the element `a.f[i, j]`, where `base` is `a` in C."""
        arr = f"{base}.m_{e.field}"
        if not self.growing(e):
            return f"{arr}[{self.field_offset(e)}]"
        self.need_field(e, arr)
        return f"{arr}.data[{self.field_offset(e, arr)}]"

    def field_offset(self, e, arr=None):
        """Where the element `a.f[i, j]` lies in the array field `a.f`, each subscript checked as soon as it is worked out.
        `arr` is the C lvalue of the array of an allocatable field, which knows its own extents."""
        shape = self.field_shape(e)
        if arr is not None:
            shape = [f"{arr}.shape[{d}]" for d in range(len(shape))]
        if len(e.args) != len(shape):                                  # Boreas stops before any subscript is worked out
            self.emit(f'rt_fail({self.line}, "\'{self.dotted(e)}\' has {len(shape)} dimension(s) but {len(e.args)} subscript(s) were given");')
            return "0"
        off, stride = [], 1
        for d, (a, n) in enumerate(zip(e.args, shape)):
            i = self.tmp("int64_t", self.scalar(a, "int"))
            self.emit(f"rt_check_index({i}, {n}, {d + 1}, {len(shape)}, {self.line});")
            off.append(f"({i} - 1)" if stride == 1 else f"({i} - 1) * {stride}")
            stride = n if stride == 1 else f"{stride} * {n}" if arr is not None else stride * n
        return " + ".join(off)

    def view_of(self, place, shape):
        """The C initializer of an array descriptor over the values at `place` (which it does not own)."""
        return f"{{ {place}, {{ {', '.join(map(str, shape))} }}, {len(shape)}, {prod(shape)} }}"

    def field_view(self, e, read=True):
        """An array descriptor that points at the array field `e` (not owning it: it is never freed), to read it or to store in it."""
        ft = self.types[id(e)]
        if read and id(e) not in self.shape_only:
            self.out_read_check(e)                                              # a field of an out struct: assigned yet?
        if self.is_method_call(e.base) or (isinstance(e.base, Apply) and not e.base.bracket):       # a field of what a call gives
            place = f"{self.value(e.base).atom}.m_{e.field}"
        else:
            place = self.field_lvalue(e)
        self.n += 1
        name = f"t{self.n}"
        if self.growing(e):
            self.need_field(e, place)
            self.emit(f"rt_{akind(ft)}_arr {name} = {place};")
            return name
        self.emit(f"rt_{akind(ft)}_arr {name} = {self.view_of(place, self.field_shape(e))};")
        return name

    def field_section_view(self, e):
        """`x.v[2:3]`: the array field as a variable of its own that the section code can work on, as `entry_view` does for a
        map's entry. Boreas's messages name the field (`x.v`)."""
        whole = FieldAccess(e.base, e.field, None, e.line)
        t = Type(self.types[id(e)].kind, len(e.args), False, self.types[id(e)].name)
        self.types[id(whole)] = t
        part = self.out_array(e)                         # (of an out struct: each element picked is checked, not the whole array)
        view = self.field_view(whole, read=part is None)
        self.types.pop(id(whole), None)                  # (`whole` is gone after this: its id may be another node's later)
        self.n += 1
        name = f"$field{self.n}"
        self.vars[name] = (t, view)
        node = Apply(name, e.args, e.line, 0, True)
        node.msg_name = node.field_of = self.dotted(e)
        node.out_part = part
        return node

    def field_lvalue(self, e):
        """The C lvalue of `a.b.c` (a chain of fields of a variable)."""
        if isinstance(e, Var):
            return self.vars[e.name][1]
        if isinstance(e, Apply):                                      # an element of an array of structs
            return self.lvalue(e)
        base = self.field_lvalue(e.base)
        if self.types[id(e.base)].optional:                           # a field of a struct that may be missing
            message = f"'{self.dotted(e.base)}' is null, so it has no fields (check with present())"
            self.emit(f"if (!{base}.has) rt_fail({self.line}, {c_string(message)});")
            base += ".v"
        if e.args is not None and self.growing(e):
            return self.field_item(base, e)
        if e.args is not None:                                        # an element of an array field: checked against its size
            off = self.field_offset(e)
            if self.out_array(e) is not None:
                off = self.last_offset = self.tmp("int64_t", off)
            return f"{base}.m_{e.field}[{off}]"
        return f"{base}.m_{e.field}"

    def constructor(self, e):
        """`point(1.0, 2.0)`: the defaults, then the given fields in order (positional ones first), each stored as
        Boreas stores it (checked when it has to be)."""
        r = self.structs[e.name]
        self.n += 1
        res = f"t{self.n}"
        self.emit(f"r_{e.name} {res} = d_{e.name}();")
        pos = [a for a in e.args if not isinstance(a, NamedArg)]
        named = [a for a in e.args if isinstance(a, NamedArg)]
        names = [f.name for f in r.fields]
        by_name = {f.name: f for f in r.fields}
        for fname, a in zip(names[:len(pos)] + [a.name for a in named], pos + named):
            value = a.value if isinstance(a, NamedArg) else a
            ftp = self.field_type(by_name[fname])
            if ftp.kind in COLLECTIONS:
                src = self.coll_value(value, ftp, f"field '{fname}' of {e.name}")
                self.emit(f"rt_map_set(&{res}.m_{fname}, &{src}, {self.line});")
                continue
            if by_name[fname].allocatable:
                self.grow_array(f"{res}.m_{fname}", fname, Type(ftp.kind, len(by_name[fname].dims), False, ftp.name), value, self.line)
                continue
            if by_name[fname].dims is not None and isrec(ftp):     # an array field of structs: an array of its size
                view = self.view_of(f"{res}.m_{fname}", self.shape_of(by_name[fname]))
                self.store_structs(lambda: self.tmp(f"rt_{akind(ftp)}_arr", view),
                                   ftp, value, self.line, (fname, e.name))
                continue
            if by_name[fname].dims is not None:                     # an array field: a value, or an array of its size
                shape = self.shape_of(by_name[fname])
                self.n += 1
                view = f"t{self.n}"
                v = self.value(value)
                self.emit(f"rt_{akind(Type(ftp.kind, 1))}_arr {view} = {self.view_of(f'{res}.m_{fname}', shape)};")
                self.emit(f'rt_check_field_shape({view}.shape, {len(shape)}, {v.atom}.shape, {v.atom}.rank, "{fname}", "{e.name}", {self.line});')
                self.copy_into(view, ftp.kind, v, self.line, f"line {self.line % FILE_LINES}")
                continue
            atom = self.typed(value, ftp, f"field '{fname}' of {e.name}")
            self.store(f"{res}.m_{fname}", atom, skind(ftp))
        if self.deep[e.name]:
            self.temps.append((f"rec_{e.name}", res))
        return V(Type("struct", 0, False, e.name), res)

    def convert(self, v, target):
        """The C value of `v` for a place of type `target`: a struct that goes into an interface is wrapped with its tag
        (a view of the struct, which the store then copies)."""
        if target.kind == "interface" and v.t.kind == "struct":
            tag = self.members[target.name].index(v.t.name) + 1
            return f"((r_{target.name}){{.tag = {tag}, .u.m_{v.t.name} = {v.atom}}})"
        return v.atom

    def typed(self, e, target, what=""):
        """The C value of `e` for a place of type `target`."""
        return self.coerce(self.value(e), target, what)

    def coerce(self, v, target, what=""):
        """The C value of `v` for a place of type `target`: an optional place takes a value (wrapped), `null` or an optional
        value of its own type; a plain place takes a value, or an optional one that must not be absent."""
        if target.optional:
            ct = cscalar(target)
            if v.t.kind == "null":
                return f"(({ct}){{0}})"
            if v.t.optional and v.t.kind != target.kind and v.t.kind in KINDS:      # another kind of number: converted if present
                held = self.tmp(cscalar(v.t), v.atom)
                return f"({held}.has ? (({ct}){{true, {self.narrow(held + '.v', v.t.kind, target.kind, self.line, what)}}}) : (({ct}){{0}}))"
            if v.t.optional:
                return v.atom
            atom = v.atom if v.t.kind == target.kind else self.narrow(v.atom, v.t.kind, target.kind, self.line, what)
            return f"(({ct}){{true, {atom}}})"
        if v.t.optional:
            name = base_name(target)
            prefix = what + ": " if what.startswith(("function ", "argument ")) else ""
            v = self.unwrap(v, f"{prefix}cannot assign null to {name} (declare it '{name}?' to allow null)",
                            "call_line" if what.startswith("function ") else None)       # (a result is checked at the call)
        if isrec(target):
            return self.convert(v, target)
        if v.t.rank != 0:
            raise NotCompiled("an array where a single value is needed", self.line)
        if v.t.kind != target.kind:
            return self.narrow(v.atom, v.t.kind, target.kind, self.line, what)
        return v.atom

    def named(self, ct, e):
        """"the map 'bx.m'": the collection `ct` of `e` (`m`, `m[key]`, `bx.m[key]`) as Boreas's messages name it (None
        when it is not made of names and fields)."""
        shown = self.shown_name(e)
        return None if shown is None else f"the {ct.kind} '{shown}'"

    def shown_name(self, e):
        """`bx.m` for the map field of `bx.m[key]`, as Boreas names it (None when it is not names and fields)."""
        if isinstance(e, (Var, Apply)):
            return e.name
        if isinstance(e, FieldAccess) and not e.call:
            base = self.shown_name(e.base)
            return None if base is None else f"{base}.{e.field}"
        return None

    def text_name(self, name):
        """Is `name` a single text (declared here, a parameter, or a module's)?"""
        if name in self.vtypes:
            t = self.vtypes[name]
            return t is not None and t.kind == "string" and t.rank == 0
        slot = self.scope.consts.get(name) if self.scope is not None and name not in self.locals_of_body else None
        return slot is not None and slot[0] in TEXT and not slot[2]

    def null_call(self, e):
        """`mod(k?, 3)`, `left(s, k?)`: every argument worked out in order, then Boreas's checks in its order (an
        absent value stops with its message), then the call with the values inside. A name or a literal is left to the call."""
        name, line = e.name, self.line
        keep = [self.simple(a) and not self.types[id(a)].optional for a in e.args]
        vals = [None if k else self.raw(a) for a, k in zip(e.args, keep)]
        spec = NULL_CALL[name]
        if spec == "types":
            kinds = [self.types[id(a)].kind for a in e.args]
            shown = [f'({v.atom}.has ? "{k}" : "null")' if v is not None and v.t.optional else f'"{k}"' for v, k in zip(vals, kinds)]
            need = " && ".join(f"{v.atom}.has" for v in vals if v is not None and v.t.optional)
            self.emit(f'if (!({need})) rt_fail({line}, "{name}() cannot be used with {", ".join(["%s"] * len(vals))}", {", ".join(shown)});')
        else:
            for i, message in spec:
                if i < len(vals) and vals[i] is not None and vals[i].t.optional:
                    self.emit(f"if (!{vals[i].atom}.has) rt_fail({line}, {c_string(message)});")
        args = []
        for a, v in zip(e.args, vals):
            if v is None:
                args.append(a)
                continue
            pre = Pre()
            pre.v = V(Type(v.t.kind, 0, False, v.t.name), f"{v.atom}.v") if v.t.optional else v
            self.types[id(pre)] = pre.v.t
            self.conv.pop(id(pre), None)                       # (a Pre of an earlier call may have had this id)
            if id(a) in self.conv:
                self.conv[id(pre)] = self.conv[id(a)]
            args.append(pre)
        plain = Apply(name, args, e.line, e.col, False)
        self.types[id(plain)] = self.types[id(e)]
        return self.builtin(plain)

    def opt_literal(self, e, use):
        """`[k, 1]` with `k` optional, stored in a plain array (`use` is the target's kind: an absent item stops the store with
        Boreas's message, after the shape is checked) or printed (`use` "print": an absent item shows as null).
        Anywhere else (`use` "hold") an absent item stops the literal itself, once every item is worked out."""
        if use != "hold":
            self.lit_stored.add(id(e))
        t = self.types.get(id(e))
        if not (isinstance(e, (ArrayLit, MatrixLit)) and lit_items(e) and t is not None and not t.optional
                and t.rank == (1 if isinstance(e, ArrayLit) else 2)
                and (t.kind in (*CKINDS, "string") or t.kind in ("null", "struct") and use == "print")):
            return
        if t.kind == "struct":                               # println([p, null]) of structs that may be absent
            its = [self.types.get(id(x)) for x in lit_items(e)]
            if any(absent_ok(xt) for xt in its) and all(xt is not None and xt.rank == 0 and (xt.kind == "null" or (xt.kind, xt.name) == ("struct", t.name))
                                                        for xt in its):
                self.opt_lits[id(e)] = use
                self.opt_ok.update(id(x) for x, xt in zip(lit_items(e), its) if absent_ok(xt))
            return
        items = opened(lit_items(e))
        its = [self.types.get(id(x)) for x in items]
        if any(xt is None or xt.rank not in (0, 1) or xt.rank == 1 and xt.optional for xt in its) or not any(absent_ok(xt) for xt in its):
            return
        if any(xt.kind != "null" and ((xt.kind == "string") != (t.kind == "string") or xt.kind == "complex" and t.kind != "complex") for xt in its):
            return
        if use != "print" and self.strung(e):
            use = "hold"                 # (a value the program has tested: the checker reports any other)
        if use != "print" and ((t.kind in WHOLE and use in WHOLE and WHOLE.index(use) < WHOLE.index(t.kind))
                               or (t.kind == "real" and use == "real32")):
            return          # (an item that does not fit would be Boreas's error before a later absent one)
        self.opt_lits[id(e)] = use
        self.opt_ok.update(id(x) for x, xt in zip(items, its) if absent_ok(xt))
        self.opt_ok.update(id(g) for g in walk(e) if isinstance(g, Gen))

    def may_be_null(self, node, message):
        """`node` may be an optional value where a plain one is needed: it is unwrapped when worked out, and stops with
        Boreas's `message` when absent."""
        t = self.types.get(id(node))
        if t is not None and t.optional and t.rank == 0:
            self.opt_ok.add(id(node))
            self.null_msgs[id(node)] = message

    def simple(self, e):
        """Is `e` worked out without side effects or errors of its own (a name, a literal, or a field of a struct that is there)?"""
        if isinstance(e, FieldAccess) and e.args is None and not e.call and not e.chain:
            bt = self.types.get(id(e.base))
            return bt is not None and bt.kind == "struct" and bt.rank == 0 and not bt.optional and self.simple(e.base)
        return isinstance(e, (Var, Num, Str, Bool)) or (isinstance(e, Unary) and e.op == "-" and isinstance(e.operand, Num))

    def null_subscripts(self, args, message=NULL_INDEX):
        """`a[k?]`, `a[1:k?]`: an optional subscript must be present (else Boreas's message). Only when nothing after
        it does anything of its own: Boreas checks a section's bounds after working them all out, so a call there
        (`a[k:f(3)]`) would come first."""
        parts = [x for a in args for x in ((a.lo, a.hi, a.step) if isinstance(a, Slice) else (a,)) if x is not None]
        optional = [i for i, x in enumerate(parts) if self.types.get(id(x)) is not None and self.types[id(x)].optional]
        if optional and all(self.simple(x) for x in parts[optional[0] + 1:]):
            for x in parts:
                self.may_be_null(x, message)

    def unwrap(self, v, message, line=None):
        """The value inside the optional value `v`, after stopping with `message` if there is none."""
        self.emit(f"if (!{v.atom}.has) rt_fail({line or self.line}, {c_string(message)});")
        return V(Type(v.t.kind, 0, False, v.t.name), f"{v.atom}.v")

    def check_assigned(self, lv, name, element):
        """An interface value that was never given one cannot be used."""
        what = f"an element of '{name}'" if element else f"'{name}'"
        self.emit(f'if ({lv}.tag == 0) rt_fail({self.line}, "{what} is used before it is assigned");')

    def store(self, lv, atom, kind, line=0):
        """`lv = atom` for something of kind `kind` (a kind name, or a struct name): a text or a struct that owns text is
        copied, and what `lv` held is freed."""
        if kind == "string":
            self.emit(f"rt_str_set(&{lv}, {atom}, {line or self.line});")
        elif self.deep.get(kind):
            self.emit(f"rt_set_rec_{kind}(&{lv}, {atom});")
        else:
            self.emit(f"{lv} = {atom};")

    def lvalue(self, target):
        """A C lvalue for a variable or an array element (evaluating and checking its subscripts first)."""
        if isinstance(target, Var):
            return self.vars[target.name][1]
        if isinstance(target, FieldAccess):
            return self.field_lvalue(target)
        arr = self.vars[target.name][1]
        return f"{arr}.data[{self.subscripts(target, arr)}]"

    def apply(self, e):
        line = self.line
        vt = self.vars[e.name][0] if e.name in self.vars else None
        if id(e) in self.chain_errors:                                   # Boreas stops here
            self.chain_fail(e)
            rt = self.types.get(id(e))
            rt = rt if rt is not None and rt.known and rt.rank == 0 and not rt.optional and rt.kind in (*KINDS, "string") else Type("int")
            return V(rt, 'RT_LIT("")' if rt.kind == "string" else self.tmp(CSCALAR[rt.kind], "0"))
        if e.bracket and vt is not None and vt.kind in COLLECTIONS and e.chain and any(isinstance(x, Slice) for x in e.chain):
            return self.section(self.entry_view(e))
        if e.bracket and vt is not None and vt.kind in COLLECTIONS and e.chain:
            arr, i = self.map_element(e)
            return V(Type(arr.t.kind), self.tmp(CSCALAR[arr.t.kind], f"{arr.atom}.data[{i} - 1]"))
        if e.bracket and vt is not None and vt.kind in COLLECTIONS:
            return self.map_read(e)
        if e.bracket and self.types[id(e)].kind == "string" and not (vt is not None and vt.kind == "string" and vt.rank >= 1):
            return self.string_part(e)
        if e.bracket:
            return self.element(e)
        if e.name in self.structs:
            return self.constructor(e)
        if self.fn(e.name) is not None:
            if self.elementwise_ok(self.fn(e.name), e.args):
                return self.elementwise_call(self.fn(e.name), e.args, line)
            return self.call_function(self.fn(e.name), e.args, line)
        return self.builtin(e)

    def text_base(self, name):
        """The text of the variable `name` as a C place, for `name[i]` or `name[lo:hi]` (an optional one must hold a value)."""
        t, atom = self.vars[name][:2]
        if not t.optional:
            return atom
        self.emit(f"if (!{atom}.has) rt_fail({self.line}, {c_string(text_null(name))});")
        return f"{atom}.v"

    def string_part(self, e):
        """`s[i]` (one character) or `s[lo:hi]` (either end may be left off) of a text variable."""
        line = self.line
        base = self.text_base(e.name)
        a = e.args[0]
        if isinstance(a, Slice) and a.step is not None:
            self.emit(f'rt_fail({line}, "a substring has no step; write {e.name}[lo:hi]");')
            return V(Type("string"), "RT_LIT(\"\")")
        if not isinstance(a, Slice):
            i = self.scalar(a, "int")
            return V(Type("string"), self.tmp_str(f"rt_str_char({base}, {i}, {line})"))
        lo, hi = self.text_ends(e.name, a, base)
        return V(Type("string"), self.tmp_str(f'rt_str_part({base}, {lo}, {hi}, "{e.name}", {line})'))

    def text_ends(self, name, a, base):
        """The two ends of `name[lo:hi]` (the text at `base`), each one there or the whole text's. An optional end: both are
        worked out, then Boreas's check."""
        line = self.line
        ends = [self.value(x) if x is not None else None for x in (a.lo, a.hi)]
        absent = [v for v in ends if v is not None and v.t.optional]
        if absent:
            need = " && ".join(f"{v.atom}.has" for v in absent)
            self.emit(f'if (!({need})) rt_fail({line}, {c_string(f"substring bounds of {name!r} must be integers")});')
            ends = [self.converted(x, V(Type(v.t.kind), f"{v.atom}.v")) if v is not None and v.t.optional else v for x, v in zip((a.lo, a.hi), ends)]
        return tuple(self.tmp("int64_t", default if v is None else v.atom if v.t.kind == "int" else self.narrow(v.atom, v.t.kind, "int", line, ""))
                     for v, default in zip(ends, ("INT64_C(1)", f"{base}.n")))

    def as_text(self, v):
        """(the text a single value shows as, whether the value was text)."""
        k, a, line = v.t.kind, v.atom, self.line
        if k == "string":
            return a, True
        call = f"rt_text_int({a}, {line})" if k in WHOLE else {
            "real": f"rt_text_real({a}, {line})", "real32": f"rt_text_real32({a}, {line})", "logical": f"rt_text_bool({a}, {line})"}[k]
        return self.tmp_str(call), False

    def format_function(self, e):
        """text, tf, right, left, fixed, scientific, general: the arguments are all worked out first, in order."""
        name, line = e.name, self.line
        fortran = len(e.args) == 4
        if name == "text" and self.shown_text(self.types[id(e.args[0])]):      # printed, but into memory
            pre = Pre()
            pre.v = self.value(e.args[0])
            self.types[id(pre)] = pre.v.t
            self.pres.append(pre)
            out = self.tmp("rt_capture", "{0}")
            self.st_print(SimpleNamespace(args=[pre], to=None, newline=False), f"rt_capture_start(&{out}, {line});")
            return V(Type("string"), self.tmp_str(f"rt_capture_end(&{out}, {line})"))
        v = [self.value(a) for a in e.args[:3]]               # (a fourth argument is the style, a literal)
        if name == "text" and v[0].t.optional:                 # absent: "null", as Boreas shows it
            plain = V(Type(v[0].t.kind), f"{v[0].atom}.v")
            k, a = plain.t.kind, plain.atom
            shown = {"int": f"rt_text_int({a}, {line})", "int32": f"rt_text_int({a}, {line})", "int8": f"rt_text_int({a}, {line})",
                     "int16": f"rt_text_int({a}, {line})", "real": f"rt_text_real({a}, {line})",
                     "real32": f"rt_text_real32({a}, {line})", "logical": f"rt_text_bool({a}, {line})",
                     "string": f"rt_str_copy({a}, {line})", "complex": f"rt_text_complex({a}, {line})"}[k]
            return V(Type("string"), self.tmp_str(f'{v[0].atom}.has ? {shown} : rt_str_cstr("null", {line})'))
        if name == "text" and v[0].t.kind == "complex" and v[0].t.rank == 0:
            return V(Type("string"), self.tmp_str(f"rt_text_complex({v[0].atom}, {line})"))
        if name == "text" and v[0].t.rank > 0:                  # an array: what println writes, kept as text
            a, kind = v[0], v[0].t.kind
            arr = a.atom
            if a.src is not None and a.src != kind:             # stored as another kind: converted first
                arr = self.tmp_array(kind, a.t.rank)
                self.emit(f"rt_like_{kind}(&{arr}, {a.atom}.shape, {a.atom}.rank, {line});")
                k = self.loop_var()
                self.emit(f"for (int64_t {k} = 0; {k} < {arr}.n; {k}++) {arr}.data[{k}] = {self.elem(a, k)};")
            return V(Type("string"), self.tmp_str(f"rt_text_{kind}_arr(&{arr}, {line})"))
        if name == "text":
            t, is_text = self.as_text(v[0])
            return V(Type("string"), self.tmp_str(f"rt_str_copy({t}, {line})") if is_text else t)
        if name == "tf":
            return V(Type("string"), self.tmp_str(f'rt_str_cstr({v[0].atom} ? "T" : "F", {line})'))
        if name in ("right", "left"):
            t, is_text = self.as_text(v[0])
            width = self.cast(v[1].atom, v[1].t.kind, "int")
            fill = v[2].atom if len(v) == 3 else 'RT_LIT(" ")'
            return V(Type("string"), self.tmp_str(f'rt_pad("{name}", {t}, {"true" if is_text else "false"}, {width}, {fill}, {"true" if name == "right" else "false"}, {line})'))
        x = self.cast(v[0].atom, v[0].t.kind, "real")
        count = self.cast(v[1].atom, v[1].t.kind, "int")
        width = self.cast(v[2].atom, v[2].t.kind, "int") if len(v) > 2 else "INT64_MIN"
        if name == "fixed":
            return V(Type("string"), self.tmp_str(f"rt_fixed({x}, {count}, {width}, {line})"))
        return V(Type("string"), self.tmp_str(f"rt_{name}({x}, {count}, {width}, {'true' if fortran else 'false'}, {line})"))

    def string_function(self, e):
        """trim, upper, lower, repeat, len, len_trim, contains, starts_with, ends_with, index of text."""
        name, line = e.name, self.line
        v = [self.value(a) for a in e.args]
        if name in CONVERSIONS:
            t = Type(CONVERSIONS[name], 0, True)
            ct = cscalar(t)
            r = self.tmp(ct, f"(({ct}){{0}})")
            parse = f"rt_parse_{'int' if name == 'to_integer' else name[3:]}"
            if v[0].t.optional:
                self.emit(f"{r}.has = {v[0].atom}.has && {parse}({v[0].atom}.v, &{r}.v);")
            else:
                self.emit(f"{r}.has = {parse}({v[0].atom}, &{r}.v);")
            return V(t, r)
        if name in ("trim", "upper", "lower"):
            return V(Type("string"), self.tmp_str(f"rt_str_{name}({v[0].atom}, {line})"))
        if name in ("adjustl", "adjustr"):
            return V(Type("string"), self.tmp_str(f"rt_str_adjust({v[0].atom}, {'true' if name == 'adjustr' else 'false'}, {line})"))
        if name == "replace":
            return V(Type("string"), self.tmp_str(f"rt_str_replace({v[0].atom}, {v[1].atom}, {v[2].atom}, {line})"))
        if name == "iachar":
            return V(Type("int"), self.tmp("int64_t", f"rt_iachar({v[0].atom}, {line})"))
        if name in ("scan", "verify"):
            back = v[2].atom if len(v) == 3 else "false"
            return V(Type("int"), self.tmp("int64_t", f"rt_str_scan({v[0].atom}, {v[1].atom}, {back}, {'true' if name == 'verify' else 'false'})"))
        if name == "repeat":
            return V(Type("string"), self.tmp_str(f"rt_str_repeat({v[0].atom}, {self.cast(v[1].atom, v[1].t.kind, 'int')}, {line})"))
        if name == "len":
            return V(Type("int"), self.tmp("int64_t", f"{v[0].atom}.n"))
        if name == "len_trim":
            return V(Type("int"), self.tmp("int64_t", f"rt_len_trim({v[0].atom})"))
        if name == "contains":
            return V(Type("logical"), self.tmp("bool", f"(rt_str_index({v[0].atom}, {v[1].atom}, false) > 0)"))
        if name in ("starts_with", "ends_with"):
            return V(Type("logical"), self.tmp("bool", f"rt_str_{'starts' if name == 'starts_with' else 'ends'}({v[0].atom}, {v[1].atom})"))
        back = v[2].atom if len(v) == 3 else "false"
        return V(Type("int"), self.tmp("int64_t", f"rt_str_index({v[0].atom}, {v[1].atom}, {back})"))

    def elementwise_call(self, f, nodes, line):
        """`f(v, 2.0)` where `f` takes single values and `v` is an array: `f` is called for each element (the arrays must be of one shape;
        single values are used for every element), and the answer is an array of the results."""
        rt, each = self.param_type(f.ret), {}
        args = self.call_args(f, nodes, each)
        arrays = list(each.values())
        first = arrays[0]
        for w in arrays[1:]:
            self.emit(f'rt_elem_shapes({self.callee_label(f)}, {first.atom}.shape, {first.atom}.rank, {w.atom}.shape, {w.atom}.rank, {line});')
        res = self.array_like(first, akind(rt))
        k = self.loop_var()
        for n, v in each.items():
            args[n] = self.narrow(self.elem(v, k), v.t.kind, self.param_type(f.params[n][0]).kind, line, self.shown_param(f, n, nodes, args)[2])
        self.emit(f"for (int64_t {k} = 0; {k} < {res}.n; {k}++) {{")
        self.emit(f"rt_call_in({line}, {self.callee_label(f)});")
        if isrec(rt) and self.deep[rt.name]:
            self.emit(f"rt_free_rec_{rt.name}(&{res}.data[{k}]);")
        self.emit(f"{res}.data[{k}] = {self.callee_text(f)}({', '.join(args)});")
        self.emit("rt_call_out();")
        self.emit("}")
        return V(Type(rt.kind, first.t.rank, False, rt.name), res)

    def call_function(self, f, nodes, line):
        """A call of the function `f` (a struct's function gets the struct first) as a value."""
        if not self.arity_ok(f, len(nodes)):
            raise NotCompiled(f"a call of '{f.name}' with missing arguments", line)
        args = self.call_args(f, nodes)
        self.emit(f'rt_call_in({line}, {self.callee_label(f)});')
        rt = self.param_type(f.ret)
        call = f"{self.callee_text(f)}({', '.join(args)})"
        if rt.rank != 0:                                           # an array: a temporary that owns it
            result = self.tmp_array(akind(rt), rt.rank)
            self.emit(f"{result} = {call};")
        else:
            result = self.tmp_str(call) if rt.kind == "string" and not rt.optional else self.tmp(cscalar(rt), call)
        if rt.kind in COLLECTIONS:
            self.temps.append(("map", result))
        elif rt.rank == 0 and (isrec(rt) or rt.optional) and self.deep[skind(rt)]:     # (an array of structs is freed as an array)
            self.temps.append((f"rec_{skind(rt)}", result))
        self.emit("rt_call_out();")
        return V(rt, result)

    def elemental(self, name, x, kind, was_int, line):
        """The C expression of the one-argument function `name` of the single value `x` (of `kind`), and its result kind."""
        if kind == "complex":
            if name == "abs":
                return "real", f"rt_cx_abs({x}, {line})"
            if name in ("real", "real64"):
                return "real", f"({x}).re"
            if name == "aimag":
                return "real", f"({x}).im"
            if name == "conjg":
                return "complex", f"rt_cx_conj({x})"
            if name in CMATH:
                return "complex", f"rt_cm_call({CMATH.index(name)}, {x}, {line})"
            raise NotCompiled(f"{name}() of a complex number", line)
        if name in ("aimag", "conjg"):
            raise NotCompiled(f"{name}() of anything but a complex number", line)
        if name == "abs":
            if kind == "int":
                return "int", f"rt_abs({x}, {line})"
            if kind in ("int32", *SMALL):
                return kind, f"rt_abs{INT_BITS[kind]}({x}, {line})"
            if kind == "real32":
                return "real32", f"fabsf({x})"
            return "real", f"fabs({x})"
        if name == "real32":
            return "real32", f"rt_r32({x}, {line})" if kind == "real" else self.cast(x, kind, "real32")
        if name in ("floor", "ceiling", "nint"):             # a whole number stays as it is; a real gives an int (an int32 for a real32)
            if kind in WHOLE:
                return kind, x
            op = ("floor", "ceiling", "nint").index(name)
            if kind == "real32":
                return "int32", f"((int32_t)rt_whole((double){x}, {op}, 32, {line}))"
            return "int", f"rt_whole({x}, {op}, 64, {line})"
        if name in ("int8", "int16", "int32", "int64", "int"):
            target = "int" if name == "int64" else name
            if kind in WHOLE:
                if WHOLE.index(kind) <= WHOLE.index(target):
                    return target, self.cast(x, kind, target)
                return target, f'rt_narrow{INT_BITS[target]}({self.cast(x, kind, "int")}, {line}, "{name}()")'
            if target == "int":
                return "int", f'rt_to_whole({self.cast(x, kind, "real")}, 64, "{name}", {line})'
            if name == "int32":
                return "int32", f'((int32_t)rt_to_whole({self.cast(x, kind, "real")}, 32, "int32", {line}))'
            return target, f'(({CSCALAR[target]})rt_to_small({self.cast(x, kind, "real")}, {INT_BITS[target]}, "{name}", {line}))'
        r = self.cast(x, kind, "real")
        if name in ("real", "real64"):
            return "real", r
        if name in ("aint", "anint"):
            call = f"rt_{name}({r}, {line})"
            return ("real32", f"((float){call})") if kind == "real32" else ("real", call)
        if kind == "real32":                                 # single precision: sqrt is exact in double then rounded; the
            if name == "sqrt":                               # rest are the C library's sinf, expf, ... (as in values.py)
                return "real32", f"((float)rt_sqrt({r}, 0, {line}))"
            if name in ("log", "log10"):
                return "real32", f'rt_logf({x}, {SINGLE_LIBM[name]}, "{name}", {line})'
            if name == "atanh":
                return "real32", f"rt_atanhf({x}, {line})"
            if name in ("gamma", "log_gamma"):
                return "real32", f'rt_gammaf({"true" if name == "log_gamma" else "false"}, {SINGLE_LIBM[name]}({x}), {x}, {line})'
            return "real32", f'rt_math1f("{name}", {SINGLE_LIBM[name]}({x}), {x}, {line})'
        if name in ("gamma", "log_gamma"):
            return "real", f'rt_gamma_call({"true" if name == "log_gamma" else "false"}, {r}, {was_int}, {line})'
        if name == "atanh":
            return "real", f"rt_atanh({r}, {was_int}, {line})"
        if name == "sqrt":
            return "real", f"rt_sqrt({r}, {was_int}, {line})"
        if name == "exp":
            return "real", f"rt_exp({r}, {was_int}, {line})"
        if name in ("log", "log10"):
            return "real", f'rt_log({r}, {name}, "{name}", {was_int}, {line})'
        return "real", f'rt_math1("{name}", {name}({r}), {r}, {was_int}, {line})'

    def array_function(self, e, vals, line):
        name = e.name
        out = self.types[id(e)]
        a = vals[0]
        if name in ("lbound", "ubound"):                 # the bounds of an array start at 1: the size of each dimension is the top
            if len(vals) == 2:
                d = e.args[1].value
                if not 1 <= d <= a.t.rank:
                    self.emit(f'rt_fail({line}, "{name}(): dimension must be 1..{a.t.rank}");')
                    return V(Type("int"), self.tmp("int64_t", "0"))
                return V(Type("int"), self.tmp("int64_t", "1" if name == "lbound" else f"{a.atom}.shape[{d - 1}]"))
            res = self.tmp_array("int", 1)
            self.emit(f"rt_alloc_int(&{res}, 1, {a.t.rank}, 1, 1, {line});")
            for d in range(a.t.rank):
                self.emit(f"{res}.data[{d}] = {'1' if name == 'lbound' else a.atom + '.shape[' + str(d) + ']'};")
            return V(Type("int", 1), res)
        if name == "reshape":
            shp = vals[1]
            r = out.rank
            kind = akind(a.t)
            dims = [self.tmp("int64_t", self.cast(f"{shp.atom}.data[{d}]", shp.t.kind, "int")) for d in range(r)]
            self.n += 1
            sh = f"rs{self.n}"
            self.emit(f"int64_t {sh}[3] = {{{', '.join(dims + ['1'] * (3 - r))}}};")
            self.emit(f"rt_reshape_check({sh}, {r}, {a.atom}.n, {line});")
            res = self.tmp_array(kind, r)
            self.emit(f"rt_alloc_{kind}(&{res}, {r}, {sh}[0], {sh}[1], {sh}[2], {line});")
            k = self.loop_var()
            self.emit(f"for (int64_t {k} = 0; {k} < {res}.n; {k}++) {self.put(f'{res}.data[{k}]', kind, self.elem(a, k))}")
            return V(Type(a.t.kind, r, False, a.t.name), res)
        if name in ("transpose", "flatten", "shape"):
            kind = "int" if name == "shape" else akind(a.t)
            if name == "shape":
                res = self.tmp_array("int", 1)
                self.emit(f"rt_alloc_int(&{res}, 1, {a.t.rank}, 1, 1, {line});")
                for d in range(a.t.rank):
                    self.emit(f"{res}.data[{d}] = {a.atom}.shape[{d}];")
                return V(Type("int", 1), res)
            res = self.tmp_array(kind, 1 if name == "flatten" else 2)
            if name == "flatten":
                self.emit(f"rt_alloc_{kind}(&{res}, 1, {a.atom}.n, 1, 1, {line});")
                k = self.loop_var()
                self.emit(f"for (int64_t {k} = 0; {k} < {res}.n; {k}++) {self.put(f'{res}.data[{k}]', kind, self.elem(a, k))}")
                return V(Type(a.t.kind, 1, False, a.t.name), res)
            self.emit(f"rt_alloc_{kind}(&{res}, 2, {a.atom}.shape[1], {a.atom}.shape[0], 1, {line});")
            i, j = self.loop_var(), self.loop_var()
            src = self.elem(V(a.t, a.atom, a.src), f"({i} + {j} * {a.atom}.shape[0])")
            self.emit(f"for (int64_t {j} = 0; {j} < {a.atom}.shape[1]; {j}++) for (int64_t {i} = 0; {i} < {a.atom}.shape[0]; {i}++) "
                      + self.put(f"{res}.data[{j} + {i} * {a.atom}.shape[1]]", kind, src))
            return V(Type(a.t.kind, 2, False, a.t.name), res)
        if name in ("any", "all", "count"):
            return self.reduction(name, e, vals, line)
        if name == "pack":
            mask, kind, k = vals[1], akind(a.t), self.loop_var()
            keep = f"{mask.atom}.data[{k}]" if mask.t.rank > 0 else mask.atom
            count, at = self.tmp("int64_t", "0"), self.tmp("int64_t", "0")
            if mask.t.rank > 0:
                self.emit(f"rt_pack_check({a.atom}.shape, {a.atom}.rank, {mask.atom}.shape, {mask.atom}.rank, {line});")
            self.emit(f"for (int64_t {k} = 0; {k} < {a.atom}.n; {k}++) if ({keep}) {count}++;")
            res = self.tmp_array(kind, 1)
            self.emit(f"rt_alloc_{kind}(&{res}, 1, {count}, 1, 1, {line});")
            self.emit(f"for (int64_t {k} = 0; {k} < {a.atom}.n; {k}++) if ({keep}) {{ {self.put(f'{res}.data[{at}]', kind, self.elem(a, k))} {at}++; }}")
            return V(Type(a.t.kind, 1, False, a.t.name), res)
        if name == "spread":
            kind, r = akind(a.t), a.t.rank
            dim = self.tmp("int64_t", self.cast(vals[1].atom, vals[1].t.kind, "int"))
            copies = self.tmp("int64_t", self.cast(vals[2].atom, vals[2].t.kind, "int"))
            self.emit(f'if ({dim} < 1 || {dim} > {r + 1}) rt_fail({line}, "spread(): dimension must be 1..{r + 1}");')
            self.emit(f'if ({copies} < 0) rt_fail({line}, "spread(): the number of copies must be a non-negative integer");')
            self.n += 1
            ns = f"ns{self.n}"                                   # the new shape: the copies go in at place `dim`
            self.emit(f"int64_t {ns}[3] = {{1, 1, 1}};")
            for d in range(r + 1):
                src = f"{a.atom}.shape[{d}]" if d < r else "1"
                before = f"{a.atom}.shape[{d - 1}]" if d >= 1 else "1"
                self.emit(f"{ns}[{d}] = {d + 1} < {dim} ? {src if r else '1'} : {d + 1} == {dim} ? {copies} : {before};")
            res = self.tmp_array(kind, r + 1)
            self.emit(f"rt_alloc_{kind}(&{res}, {r + 1}, {ns}[0], {ns}[1], {ns}[2], {line});")
            o, rest, at, stride, d = (self.loop_var() for _ in range(5))
            pick = self.elem(a, at) if r else a.atom
            self.emit(f"for (int64_t {o} = 0; {o} < {res}.n; {o}++) {{")
            self.emit(f"    int64_t {rest} = {o}, {at} = 0, {stride} = 1;")
            self.emit(f"    for (int {d} = 0; {d} < {r + 1}; {d}++) {{ int64_t i = {rest} % {ns}[{d}]; {rest} /= {ns}[{d}]; "
                      f"if ({d} != {dim} - 1) {{ {at} += i * {stride}; {stride} *= {ns}[{d}]; }} }}")
            self.emit("    " + self.put(f"{res}.data[{o}]", kind, pick))
            self.emit("}")
            return V(Type(a.t.kind, r + 1, False, a.t.name), res)
        if name in ("maxloc", "minloc", "findloc"):
            return self.locate(name, e, vals, line)
        if name == "merge":
            b, mask = vals[1], vals[2]
            kind = akind(a.t) if isrec(a.t) else self.merge_kind(e)
            arrays = [v for v in vals if v.t.rank > 0]
            if isrec(a.t) and not arrays:
                res = self.tmp(cscalar(a.t), "{0}")
                if self.deep.get(a.t.name):
                    self.temps.append((f"rec_{a.t.name}", res))
                self.store(res, f"({mask.atom} ? {a.atom} : {b.atom})", a.t.name)
                return V(a.t, res)
            if kind == "string":
                return self.pick_text(vals, arrays, line, lambda at: f"{at(mask, mask.t.rank)} ? {at(a, a.t.rank)} : {at(b, b.t.rank)}")
            if not arrays:
                return V(Type(kind), self.tmp(CSCALAR[kind], f"({mask.atom} ? {self.cast(a.atom, a.t.kind, kind)} : {self.cast(b.atom, b.t.kind, kind)})"))
            if len(arrays) == 2:
                self.emit(f"rt_same_shape({arrays[0].atom}.shape, {arrays[0].atom}.rank, {arrays[1].atom}.shape, {arrays[1].atom}.rank, 0, {line});")
            elif len(arrays) == 3:
                self.emit(f"rt_same_shape3({', '.join(f'{v.atom}.shape, {v.atom}.rank' for v in arrays)}, {line});")
            res = self.array_like(arrays[0], kind)
            k = self.loop_var()
            pick = lambda v: (lambda x: x if isrec(v.t) else self.cast(x, v.t.kind, kind))(self.elem(v, k) if v.t.rank > 0 else v.atom)
            m = f"{mask.atom}.data[{k}]" if mask.t.rank > 0 else mask.atom
            self.emit(f"for (int64_t {k} = 0; {k} < {res}.n; {k}++) " + self.put(f"{res}.data[{k}]", kind, f"({m} ? {pick(a)} : {pick(b)})"))
            return V(Type(a.t.kind if isrec(a.t) else kind, arrays[0].t.rank, False, a.t.name), res)
        if name in ("sort", "sort_index"):
            kind, down = akind(a.t), vals[1].atom if len(vals) > 1 else "false"
            data = a.atom
            if name == "sort" or a.src and a.src != a.t.kind:            # a copy of its own, in the kind that is wanted
                data, k = self.array_like(V(a.t, a.atom), kind), self.loop_var()
                self.emit(f"for (int64_t {k} = 0; {k} < {data}.n; {k}++) " + self.put(f"{data}.data[{k}]", kind, self.elem(a, k)))
            if name == "sort":
                self.emit(f"rt_sort_{kind}({data}.data, {data}.n, {down}, {line});")
                return V(Type(a.t.kind, 1), data)
            res = self.tmp_array("int", 1)
            self.emit(f"rt_alloc_int(&{res}, 1, {data}.n, 1, 1, {line});")
            self.emit(f"rt_sort_index_{kind}({data}.data, {data}.n, {res}.data, {down}, {line});")
            return V(Type("int", 1), res)
        if name == "cshift":
            shift = self.cast(vals[1].atom, vals[1].t.kind, "int")
            dim = e.args[2].value if len(e.args) == 3 else 1
            if not 1 <= dim <= a.t.rank:
                self.emit(f'rt_fail({line}, "cshift(): dimension must be 1..{a.t.rank}");')
                return V(a.t, a.atom, a.src)
            kind = akind(a.t)
            res = self.array_like(V(a.t, a.atom), kind)
            n = f"{a.atom}.shape[{dim - 1}]"
            stride = "1" if dim == 1 else f"{a.atom}.shape[0]"
            k = self.loop_var()
            src = self.elem(V(a.t, a.atom, a.src), f"rt_cshift_source({k}, {shift}, {n}, {stride})")
            self.emit(f"if ({n} > 0) for (int64_t {k} = 0; {k} < {res}.n; {k}++) " + self.put(f"{res}.data[{k}]", kind, src))
            return V(a.t, res)
        raise NotCompiled(f"{name}()", line)

    def pick_text(self, vals, arrays, line, choose):
        """A text (or an array of texts) chosen from `vals`, element by element: `choose(at)` gives the C expression of the chosen one,
        where `at(value, rank)` is an argument's value for the element at hand. The answer is a copy."""
        if not arrays:
            chosen = choose(lambda v, rank: v.atom)
            return V(Type("string"), self.tmp_str(f"rt_str_copy({chosen}, {line})"))
        if len(arrays) == 2:
            self.emit(f"rt_same_shape({arrays[0].atom}.shape, {arrays[0].atom}.rank, {arrays[1].atom}.shape, {arrays[1].atom}.rank, 0, {line});")
        elif len(arrays) == 3:
            self.emit(f"rt_same_shape3({', '.join(f'{v.atom}.shape, {v.atom}.rank' for v in arrays)}, {line});")
        res = self.array_like(arrays[0], "string")
        k = self.loop_var()
        self.emit(f"for (int64_t {k} = 0; {k} < {res}.n; {k}++) {{")
        chosen = choose(lambda v, rank: (f"{v.atom}.data[{k}]" if rank > 0 else v.atom))
        self.emit(f"rt_str_set(&{res}.data[{k}], {chosen}, {line});")
        self.emit("}")
        return V(Type("string", arrays[0].t.rank), res)

    def locate(self, name, e, vals, line):
        """maxloc, minloc and findloc of an array, with the optional `dim` (written out; 0 is the whole array) and `back` (the last of equal
        ones, not the first). The whole array gives a position (a vector) or the subscripts (a matrix); a dimension gives one position per
        line along it."""
        a = vals[0]
        r = a.t.rank
        first = 2 if name == "findloc" else 1
        dim = e.args[first].value if len(e.args) > first else 0
        back = vals[first + 1].atom if len(e.args) > first + 1 else "false"
        k = self.loop_var()
        if name != "findloc":
            self.emit(f'rt_check_nonempty({a.atom}.n, "{name}", {line});')
        if dim != 0 and not 1 <= dim <= r:
            self.emit(f'rt_fail({line}, "{name}(): dimension must be 1..{r}");')
            return V(Type("int", 0 if r == 1 else r - 1), self.tmp("int64_t", "0")) if r == 1 else \
                V(Type("int", r - 1), self.tmp_array("int", r - 1))
        if name == "findloc":
            maybe = vals[1]
            if maybe.t.optional:
                vals = [a, V(Type(maybe.t.kind), f"{maybe.atom}.v"), *vals[2:]]
            kinds_ = (a.t.kind, vals[1].t.kind)
            if "complex" in kinds_:
                same = lambda idx: self.complex_compare("==", a.t.kind, self.elem(a, idx), vals[1].t.kind, vals[1].atom)
            elif any(k in WHOLE for k in kinds_) and any(k in ("real", "real32") for k in kinds_):     # compared exactly, as a complex is
                x, xk = (vals[1].atom, kinds_[1]) if kinds_[0] in WHOLE else (None, kinds_[0])
                same = (lambda idx: self.complex_compare("==", "complex", self.cast(x, xk, "complex"), a.t.kind, self.elem(a, idx))) if x is not None \
                    else (lambda idx: self.complex_compare("==", "complex", self.cast(self.elem(a, idx), xk, "complex"), kinds_[1], vals[1].atom))
            elif a.t.kind in WHOLE:
                want = self.cast(vals[1].atom, vals[1].t.kind, "int")
                same = lambda idx: f"((int64_t){self.elem(a, idx)} == {want})"
            elif a.t.kind == "logical":
                want = vals[1].atom
                same = lambda idx: f"({self.elem(a, idx)} == {want})"
            elif a.t.kind == "string":
                want = vals[1].atom
                same = lambda idx: f"(rt_str_cmp({self.elem(a, idx)}, {want}) == 0)"
            else:
                want = self.cast(vals[1].atom, vals[1].t.kind, "real")
                same = lambda idx: f"((double){self.elem(a, idx)} == {want})"
            if maybe.t.optional:
                plain = same
                same = lambda idx: f"({maybe.atom}.has && {plain(idx)})"

            def scan(idx, count, step, base, out):
                """`out` = the place (from 1) of the first (or, with back, last) element `base + j * step` that equals the value, else 0"""
                j = self.loop_var()
                at = lambda: f"({base} + {j} * {step})"
                self.emit(f"{out} = 0;")
                self.emit(f"if ({back}) {{ for (int64_t {j} = {count} - 1; {j} >= 0; {j}--) if ({same(at())}) {{ {out} = {j} + 1; break; }} }}")
                self.emit(f"else {{ for (int64_t {j} = 0; {j} < {count}; {j}++) if ({same(at())}) {{ {out} = {j} + 1; break; }} }}")
        else:
            op = ">" if name == "maxloc" else "<"

            def scan(idx, count, step, base, out):
                j = self.loop_var()
                best = f"({base} + {out} * {step})"
                x = f"({base} + {j} * {step})"
                self.emit(f"{out} = 0;")
                if a.t.kind == "string":                            # texts in the order of their characters
                    c = f"rt_str_cmp({self.elem(a, x)}, {self.elem(a, best)})"
                    self.emit(f"for (int64_t {j} = 1; {j} < {count}; {j}++) if ({c} {op} 0 || ({back} && {c} == 0)) {out} = {j};")
                else:
                    self.emit(f"for (int64_t {j} = 1; {j} < {count}; {j}++) if ({self.elem(a, x)} {op} {self.elem(a, best)} || ({back} && {self.elem(a, x)} == {self.elem(a, best)})) {out} = {j};")
                self.emit(f"{out} += 1;")
        if dim == 0:
            best = self.tmp("int64_t", "0")
            scan(None, f"{a.atom}.n", "1", "0", best)
            if name == "findloc":
                self.emit(f"{best} = {best} - 1;")
            else:
                self.emit(f"{best} = {best} - 1;")
            if r == 1:
                return V(Type("int"), self.tmp("int64_t", f"{best} + 1"))
            res = self.tmp_array("int", 1)                       # a matrix gives its subscripts, all 0 when nothing was found
            self.emit(f"rt_alloc_int(&{res}, 1, {r}, 1, 1, {line});")
            rest = self.tmp("int64_t", best)
            for d in range(r):
                self.emit(f"if ({rest} >= 0) {{ {res}.data[{d}] = {rest} % {a.atom}.shape[{d}] + 1; {rest} /= {a.atom}.shape[{d}]; }} else {res}.data[{d}] = 0;")
            return V(Type("int", 1), res)
        count = f"{a.atom}.shape[{dim - 1}]"
        step = "1" if dim == 1 else " * ".join(f"{a.atom}.shape[{d}]" for d in range(dim - 1))
        if r == 1:
            out = self.tmp("int64_t", "0")
            scan(None, count, "1", "0", out)
            return V(Type("int"), out)
        others = [d for d in range(r) if d != dim - 1]
        shape = [f"{a.atom}.shape[{d}]" for d in others] + ["1"] * (3 - len(others))
        res = self.tmp_array("int", r - 1)
        self.emit(f"rt_alloc_int(&{res}, {r - 1}, {shape[0]}, {shape[1]}, {shape[2]}, {line});")
        o = self.loop_var()
        rest, base, out = (self.tmp("int64_t", "0") for _ in range(3))
        self.emit(f"for (int64_t {o} = 0; {o} < {res}.n; {o}++) {{")
        self.depth += 1
        self.emit(f"{rest} = {o}; {base} = 0;")
        stride = "1"
        for d in range(r):
            if d == dim - 1:
                stride = f"{stride} * {a.atom}.shape[{d}]"
                continue
            self.emit(f"{base} += ({rest} % {a.atom}.shape[{d}]) * ({stride}); {rest} /= {a.atom}.shape[{d}];")
            stride = f"{stride} * {a.atom}.shape[{d}]"
        scan(None, count, f"({step})", base, out)
        self.emit(f"{res}.data[{o}] = {out};")
        self.depth -= 1
        self.emit("}")
        return V(Type("int", r - 1), res)

    def constant(self, e):
        """huge(x), epsilon(x), tiny(x): a constant of the kind of x (which is still evaluated)."""
        name, kind = e.name, self.types[id(e.args[0])].kind
        self.value(e.args[0])
        if name == "huge":
            text = {"int": "INT64_MAX", "int32": "INT32_MAX", "int8": "INT8_MAX", "int16": "INT16_MAX", "real": repr(sys.float_info.max),
                    "real32": "3.4028234663852886e+38f"}.get(kind)
        elif name == "epsilon":
            text = {"real": repr(sys.float_info.epsilon), "real32": "1.1920928955078125e-07f"}.get(kind)
        else:
            text = {"real": repr(sys.float_info.min), "real32": "1.1754943508222875e-38f"}.get(kind)
        if text is None:
            raise NotCompiled(f"{name}() of a {kind}", self.line)
        return V(Type(kind), self.tmp(CSCALAR[kind], text))

    def bit_function(self, name, vals, line):
        """iand, ishft, btest, popcnt ...: the bits of a whole number, of the width of its kind (the wider kind of the
        two for iand, ior and ieor)."""
        ks = [v.t.kind for v in vals]
        kind = max(ks, key=WHOLE.index) if name in ("iand", "ior", "ieor") else ks[0]       # (the wider of the two)
        w = INT_BITS[kind]
        a = [self.cast(v.atom, k, "int") for v, k in zip(vals, ks)]
        if name in ("iand", "ior", "ieor"):
            code = f"rt_{name}({a[0]}, {a[1]}, {w})"
        elif name == "bitnot":
            code = f"rt_bitnot({a[0]}, {w})"
        elif name == "ishft":
            code = f"rt_ishft({a[0]}, {a[1]}, {w}, {line})"
        elif name in ("shiftl", "shiftr", "shifta"):
            code = f"rt_shift('{name[5]}', \"{name}\", {a[0]}, {a[1]}, {w}, {line})"
        elif name == "btest":
            return V(Type("logical"), self.tmp("bool", f"rt_btest({a[0]}, {a[1]}, {w}, {line})"))
        elif name in ("ibset", "ibclr"):
            code = f"rt_{name}({a[0]}, {a[1]}, {w}, {line})"
        elif name == "ibits":
            code = f"rt_ibits({a[0]}, {a[1]}, {a[2]}, {w}, {line})"
        else:                                                   # popcnt, leadz, trailz, bit_size: a plain int
            code = {"bit_size": f"(void){a[0]}, (int64_t){w}"}.get(name, f"rt_{name}({a[0]}, {w})")
            return V(Type("int"), self.tmp("int64_t", f"({code})"))
        return V(Type(kind), self.tmp(CSCALAR[kind], f"({CSCALAR[kind]}){code}"))

    def elemental2(self, name, e, vals, line):
        """atan2, sign, modulo and dim of two single values."""
        (a, b), kinds = vals, [v.t.kind for v in vals]
        out = self.types[id(e)].kind
        was = [1 if k in WHOLE else 0 for k in kinds]
        ints = all(k in WHOLE for k in kinds)
        d = [self.cast(v.atom, v.t.kind, "real") for v in vals]
        if name == "hypot":
            if kinds == ["real32", "real32"]:
                return V(Type("real32"), self.tmp("float", f"rt_hypotf({a.atom}, {b.atom}, {line})"))
            r = f"rt_hypot({d[0]}, {d[1]})"
            return V(Type(out), self.tmp(CSCALAR[out], f"rt_r32({r}, {line})" if out == "real32" else r))
        if name == "atan2":
            if kinds == ["real32", "real32"]:
                return V(Type("real32"), self.tmp("float", f"atan2f({a.atom}, {b.atom})"))
            r = f"atan2({d[0]}, {d[1]})"
            return V(Type(out), self.tmp(CSCALAR[out], f"rt_r32({r}, {line})" if out == "real32" else r))
        if ints:
            ia, ib = (self.cast(v.atom, v.t.kind, "int") for v in vals)
            if out in SMALL:
                if name != "modulo":                  # (worked out as an int, then checked to fit)
                    r = f"rt_sign_int({ia}, {ib}, false, {line})" if name == "sign" else f"rt_dim_int({ia}, {ib}, 64, {line})"
                    return V(Type(out), self.tmp(CSCALAR[out], f'rt_narrow{INT_BITS[out]}({r}, {line}, "{name}()")'))
                return V(Type(out), self.tmp(CSCALAR[out], f"(({CSCALAR[out]})rt_modulo({ia}, {ib}, {line}))"))
            if out == "int32":
                if name == "sign":
                    return V(Type("int32"), self.tmp("int32_t", f"rt_sign_int32({a.atom}, {b.atom}, {line})"))
                if name == "dim":
                    return V(Type("int32"), self.tmp("int32_t", f"((int32_t)rt_dim_int({ia}, {ib}, 32, {line}))"))
                return V(Type("int32"), self.tmp("int32_t", f"((int32_t)rt_modulo({ia}, {ib}, {line}))"))
            mixed = kinds != ["int", "int"]       # (Boreas then words an overflow another way)
            if name == "sign":
                return V(Type("int"), self.tmp("int64_t", f"rt_sign_int({ia}, {ib}, {'true' if mixed else 'false'}, {line})"))
            if name == "dim":
                return V(Type("int"), self.tmp("int64_t", f"rt_dim_int({ia}, {ib}, {0 if mixed else 64}, {line})"))
            return V(Type("int"), self.tmp("int64_t", f"rt_modulo({ia}, {ib}, {line})"))
        if name == "sign":
            r = f"copysign(fabs({d[0]}), {d[1]})"
        elif name == "dim":
            r = f"rt_dim_real({d[0]}, {d[1]})"
        else:
            r = f"rt_fmodulo({d[0]}, {d[1]}, {was[0]}, {was[1]}, {line})"
        if out == "real32":
            return V(Type("real32"), self.tmp("float", f"rt_r32({r}, {line})"))
        return V(Type("real"), self.tmp("double", r))

    def system_function(self, e):
        name, line = e.name, self.line
        vals = [self.value(a) for a in e.args]
        if name == "exists":
            return V(Type("logical"), self.tmp("bool", f"rt_exists({vals[0].atom})"))
        if name == "argument_count":
            return V(Type("int"), self.tmp("int64_t", "(int64_t)(rt_argc - 1)"))
        if name == "argument":
            return V(Type("string"), self.tmp_str(f"rt_argument({e.args[0].value}, {line})"))
        x = vals[-1]
        xd = self.cast(x.atom, x.t.kind, "real")
        was = 1 if x.t.kind in WHOLE else 0
        if len(vals) == 2:                                        # jn(n, x): n as a C int, as Boreas passes it
            n = self.tmp("int64_t", self.cast(vals[0].atom, vals[0].t.kind, "int"))
            call = f"rt_fp_{BESSEL[name]}((int){n}, {xd})"
            has_n = "true"
        else:
            n, call, has_n = "0", f"rt_fp_{BESSEL[name]}({xd})", "false"
        r = f'rt_bessel("{name}", {call}, {"true" if name[7] == "y" else "false"}, {has_n}, {n}, {xd}, {was}, {line})'
        return V(Type("real"), self.tmp("double", r))

    DIM_AT = {"size": 1, "sum": 1, "product": 1, "maxval": 1, "minval": 1, "any": 1, "all": 1, "count": 1, "lbound": 1, "ubound": 1,
              "maxloc": 1, "minloc": 1, "findloc": 2, "cshift": 2}           # the functions with a dimension, and where it is

    def by_dimension(self, e, at):
        """`sum(a, i)` with a dimension only known when it runs: the call is written once for each dimension the array has
        (and one it has not, which stops with the message), and the one that is meant is taken."""
        first = e.args[0]
        rank = self.types[id(first)].rank
        args = []
        for i, a in enumerate(e.args):                         # everything is worked out first, once, in order
            if i == 0 and id(a) in self.size_known:
                args.append(a)                                  # (the size of a field is in the struct: nothing to work out)
                continue
            v, pre = self.value(a), Pre()
            if i == at:
                d = self.tmp("int64_t", f"({v.atom}.has ? (int64_t){v.atom}.v : -1)" if v.t.optional else self.cast(v.atom, v.t.kind, "int"))
            pre.v = v
            self.types[id(pre)] = v.t
            self.pres.append(pre)                               # (kept, so that no later node gets its id)
            args.append(pre)
        rt = self.types[id(e)]
        res = self.tmp_array(rt.kind, rt.rank) if rt.rank else self.tmp(CSCALAR[rt.kind], "0")
        whole = e.name in ("maxloc", "minloc", "findloc") and rank < 3         # (0 is the whole array: another shape for three)
        values = list(range(0 if whole else 1, rank + 1)) + [rank + 1]
        for n, k in enumerate(values):
            other = k > rank
            self.emit(("} else " if n else "") + ("{" if other else f"if ({d} == {k}) {{"))
            self.depth += 1
            saved, self.temps = self.temps, []
            num = Num(k)
            self.types[id(num)] = Type("int")
            self.pres.append(num)
            call = Apply(e.name, args[:at] + [num] + args[at + 1:], e.line, e.col, False)
            self.types[id(call)] = rt
            self.pres.append(call)
            v = self.builtin(call)
            if not other:
                self.keep_array(res, v) if rt.rank else self.emit(f"{res} = {v.atom};")
            for kind, name in self.temps:
                self.emit(f"rt_free_{kind}(&{name});")
            self.temps = saved
            self.depth -= 1
        self.emit("}")
        return V(rt, res)

    def builtin(self, e):
        line, name = self.line, e.name
        if id(e) in self.null_calls:
            return self.null_call(e)
        at = self.DIM_AT.get(name)
        if at is not None and len(e.args) > at and not self.literal_dim(e.args[at]):
            return self.by_dimension(e, at)
        if name in CONVERTERS and len(e.args) == 1 and self.types[id(e.args[0])].optional:    # present, or Boreas's error
            pre = Pre()
            pre.v = self.unwrap(self.value(e.args[0]), f"{name}() cannot be used with null")
            plain = Apply(name, [pre], e.line, e.col, False)
            self.types[id(plain)], self.types[id(pre)] = self.types[id(e)], pre.v.t
            return self.builtin(plain)
        if name in COLLFUNCS or (name == "size" and (self.types[id(e.args[0])].kind in COLLECTIONS or self.entry_map(e.args[0]) is not None
                                                     and self.entry_map(e.args[0]).args[1].startswith("set["))):
            return self.coll_builtin(e)
        if name in BESSEL or name in SYSTEM:
            return self.system_function(e)
        if name == "cmplx":
            vals = self.adapt_literal_args(e.args, [self.value(a) for a in e.args], line)

            def one(vs):
                if len(vs) == 1 and vs[0].t.kind == "complex":
                    return vs[0]
                re = self.cast(vs[0].atom, vs[0].t.kind, "real")
                im = self.cast(vs[1].atom, vs[1].t.kind, "real") if len(vs) == 2 else "0.0"
                return V(Type("complex"), self.tmp("rt_cx", f"rt_cx_mk({re}, {im})"))
            return one(vals) if all(v.t.rank == 0 for v in vals) else self.each_element(name, e, vals, line, one)
        if name == "present" and id(e.args[0]) in self.nested_gets:
            return V(Type("logical"), self.tmp("bool", f"({self.got_entry(e.args[0])} != NULL)"))
        if name == "present":                                     # is there a value (a plain value always is)
            v = self.value(e.args[0])
            return V(Type("logical"), self.tmp("bool", f"{v.atom}.has" if v.t.optional else "false" if v.t.kind == "null" else "true"))
        if name == "need":                                        # the value, or Boreas's message when there is none
            v = self.value(e.args[0])
            return self.unwrap(v, NEED_NULL) if v.t.optional else v
        if name == "size" and isinstance(e.args[0], FieldAccess) and id(e.args[0]) in self.size_known:       # the size written in the struct
            a = e.args[0]
            shape = self.field_shape(a)
            if len(e.args) == 1 or e.args[1].value in range(1, len(shape) + 1):
                return V(Type("int"), self.tmp("int64_t", f"INT64_C({prod(shape) if len(e.args) == 1 else shape[e.args[1].value - 1]})"))
            self.emit(f'rt_fail({line}, "size(): dimension must be 1..{len(shape)}");')
            return V(Type("int"), self.tmp("int64_t", "0"))
        if name == "allocated" and isinstance(e.args[0], FieldAccess):
            return V(Type("logical"), self.tmp("bool", f"({self.field_lvalue(e.args[0])}.data != NULL)"))
        if name == "allocated":
            return V(Type("logical"), self.tmp("bool", f"({self.vars[e.args[0].name][1]}.data != NULL)"))
        if name == "atan" and len(e.args) == 2:
            name = "atan2"
        if name in CONSTANTS:
            return self.constant(e)
        if name == "open":
            vals = [self.value(a) for a in e.args]
            ok = self.tmp("bool", "true")
            return V(Type("file"), self.tmp("rt_file", f"rt_open({vals[0].atom}, {vals[1].atom}, true, {line}, &{ok})"))
        if name == "try_open":                                   # a file, or null when it cannot be opened (a bad mode still stops)
            vals = [self.value(a) for a in e.args]
            ot = Type("file", 0, True)
            res = self.tmp(cscalar(ot), "{0}")
            self.emit(f"{res}.v = rt_open({vals[0].atom}, {vals[1].atom}, false, {line}, &{res}.has);")
            return V(ot, res)
        if name == "read_bytes":
            vals = [self.value(a) for a in e.args]
            res = self.tmp_array("int", 1)
            self.emit(f"rt_read_bytes({vals[0].atom}, {self.cast(vals[1].atom, vals[1].t.kind, 'int')}, {self.cast(vals[2].atom, vals[2].t.kind, 'int')}, &{res}, {line});")
            return V(Type("int", 1), res)
        if name == "read_line":
            ot = Type("string", 0, True)
            res = self.tmp(cscalar(ot), "{0}")
            self.temps.append((f"rec_{skind(ot)}", res))
            if e.args:
                f = self.value(e.args[0])
                self.emit(f"{res}.has = rt_read_line_file({f.atom}, &{res}.v, {line});")
            else:
                self.emit(f"{res}.has = rt_read_line(stdin, &{res}.v, false, {line});")
            return V(ot, res)
        if name in ("random", "clock"):
            return V(Type("real"), self.tmp("double", f"rt_{name}()"))
        if name == "achar":
            v = self.value(e.args[0])
            return V(Type("string"), self.tmp_str(f"rt_achar({self.cast(v.atom, v.t.kind, 'int')}, {line})"))
        if name == "join":
            vals = [self.value(a) for a in e.args]
            return V(Type("string"), self.tmp_str(f"rt_join({vals[0].atom}, {vals[1].atom}, {line})"))
        if name == "field":
            vals = [self.value(a) for a in e.args]
            ot = Type("string", 0, True)
            res = self.tmp(cscalar(ot), "{0}")
            self.temps.append((f"rec_{skind(ot)}", res))
            s0 = vals[0]
            k = self.cast(vals[1].atom, vals[1].t.kind, "int")
            extra = vals[2].atom if len(vals) == 3 else 'RT_LIT("")'
            if s0.t.optional:
                self.emit(f"{res}.has = {s0.atom}.has && rt_field(&{res}.v, {s0.atom}.v, {k}, {extra}, {line});")
            else:
                self.emit(f"{res}.has = rt_field(&{res}.v, {s0.atom}, {k}, {extra}, {line});")
            return V(ot, res)
        if name in TEXTARR:
            vals = [self.value(a) for a in e.args]
            res = self.tmp_array("string", 1)
            second = vals[1].atom if len(vals) == 2 else "RT_LIT(\"\")"
            self.emit(f"rt_{name}(&{res}, {vals[0].atom}, {second}, {line});")
            return V(Type("string", 1), res)
        if name in STRFUNCS:
            return self.string_function(e)
        if name in FORMATFUNCS:
            return self.format_function(e)
        if name in SPECIALS:
            return V(Type("real"), self.tmp("double", "NAN" if name == "nan" else "INFINITY"))
        vals = [self.value(a, exact=name in ("mod", "min", "max") or name in ELEMENTAL2 or name in BITFUNCS) for a in e.args]
        if name in ("min", "max") and any(v.t.optional for v in vals):     # all worked out, then: present, or the message
            kinds = [self.types[id(a)].kind for a in e.args]
            shown = [f'({v.atom}.has ? "{k}" : "null")' if v.t.optional else f'"{k}"' for v, k in zip(vals, kinds)]
            need = " && ".join(f"{v.atom}.has" for v in vals if v.t.optional)
            self.emit(f'if (!({need})) rt_fail({line}, "{name}() cannot be used with {", ".join(["%s"] * len(vals))}", {", ".join(shown)});')
            vals = [self.converted(a, V(Type(v.t.kind), f"{v.atom}.v"), exact=True) if v.t.optional else v for a, v in zip(e.args, vals)]
        vals = self.adapt_literal_args(e.args, vals, line)
        if name == "norm2":
            a, k, f = vals[0], self.loop_var(), self.tmp("rt_fsum", "{0}")
            x = f"(double){self.elem(a, k)}"
            self.emit(f"rt_fsum_init(&{f});")
            self.emit(f"for (int64_t {k} = 0; {k} < {a.atom}.n; {k}++) {{ double sq{k} = {x} * {x}; rt_fsum_add(&{f}, sq{k}, {line}); }}")
            if a.t.kind == "real32":        # the squares and their sum in double precision, as Boreas does, then rounded
                return V(Type("real32"), self.tmp("float", f"rt_r32(sqrt(rt_fsum_result(&{f}, {line})), {line})"))
            return V(Type("real"), self.tmp("double", f"sqrt(rt_fsum_result(&{f}, {line}))"))
        if name in FLOATTESTS:
            v = vals[0]
            test = (lambda x: f"((void)({x}), false)") if v.t.kind in WHOLE else (lambda x: f"{name}({x})")
            if v.t.rank == 0:
                return V(Type("logical"), self.tmp("bool", test(v.atom)))
            res, k = self.array_like(v, "logical"), self.loop_var()          # element by element
            self.emit(f"for (int64_t {k} = 0; {k} < {res}.n; {k}++) {res}.data[{k}] = {test(self.elem(v, k))};")
            return V(Type("logical", v.t.rank), res)
        if name in BITFUNCS or name in ELEMENTAL2 or name == "mod" and len(vals) == 2:
            one = (lambda vs: self.bit_function(name, vs, line)) if name in BITFUNCS else \
                  (lambda vs: self.elemental2(name, e, vs, line)) if name in ELEMENTAL2 else (lambda vs: self.mod(e, vs, line))
            if all(v.t.rank == 0 for v in vals):
                return one(vals)
            return self.each_element(name, e, vals, line, one)
        if name in ELEMENTAL1 or name == "int" and vals[0].t.rank > 0:
            v = vals[0]
            if v.t.rank == 0:
                kind, expr = self.elemental(name, v.atom, v.t.kind, 1 if v.t.kind in WHOLE else 0, line)
                return V(Type(kind), self.tmp(CSCALAR[kind], expr))
            kind_out = self.types[id(e)].kind
            res = self.array_like(v, kind_out)
            k = self.loop_var()
            x = self.elem(v, k)
            _, expr = self.elemental(name, x, v.t.kind, 1 if v.t.kind in WHOLE else 0, line)
            self.emit(f"char sh{k}[96]; rt_set_shown(sh{k}, {v.atom}.shape, {v.atom}.rank);   /* messages name the whole array */")
            self.emit(f"for (int64_t {k} = 0; {k} < {res}.n; {k}++) {res}.data[{k}] = {expr};")
            self.emit("rt_shown_override = NULL;")
            return V(Type(kind_out, v.t.rank), res)
        if name in ARRAY_FUNCTIONS:
            return self.array_function(e, vals, line)
        if name == "size":
            a = vals[0]
            if len(vals) == 1:
                return V(Type("int"), self.tmp("int64_t", f"{a.atom}.n"))
            d = e.args[1].value
            if not 1 <= d <= a.t.rank:
                self.emit(f'rt_fail({line}, "size(): dimension must be 1..{a.t.rank}");')
                return V(Type("int"), self.tmp("int64_t", "0"))
            return V(Type("int"), self.tmp("int64_t", f"{a.atom}.shape[{d - 1}]"))
        if name in ("maxval", "minval", "sum", "product"):
            return self.reduction(name, e, vals, line)
        if name in ("matmul", "dot_product"):
            return self.products(name, vals[0], vals[1], line)
        kinds = [v.t.kind for v in vals]
        atoms = [v.atom for v in vals]
        if name in ("min", "max") and len(atoms) >= 2:
            kind = self.types[id(e)].kind
            op = '>' if name == 'max' else '<'
            if kind == "string":                      # the first of the greatest (or least) in the order of their characters
                def best(at):
                    out = self.tmp("rt_str", at(vals[0], vals[0].t.rank))
                    for v in vals[1:]:
                        self.emit(f"if (rt_str_cmp({at(v, v.t.rank)}, {out}) {op} 0) {out} = {at(v, v.t.rank)};")
                    return out
                return self.pick_text(vals, [v for v in vals if v.t.rank > 0], line, best)
            arrays = [v for v in vals if v.t.rank > 0]
            if not arrays:
                return V(Type(kind), self.pick_number(op, atoms, kinds, kind, line))
            if len(arrays) > 1:                       # every array's shape is checked before any element is looked at
                self.n += 1
                n = self.n
                self.emit(f"const int64_t *ps{n}[] = {{{', '.join(f'{v.atom}.shape' for v in arrays)}}};")
                self.emit(f"const int pr{n}[] = {{{', '.join(f'{v.atom}.rank' for v in arrays)}}};")
                self.emit(f"rt_common_shape({len(arrays)}, ps{n}, pr{n}, {line});")
            res = self.array_like(arrays[0], kind)
            k = self.loop_var()
            self.emit(f"for (int64_t {k} = 0; {k} < {res}.n; {k}++) {{")
            self.depth += 1
            at = [self.elem(v, k) if v.t.rank > 0 else v.atom for v in vals]
            self.emit(f"{res}.data[{k}] = {self.pick_number(op, at, kinds, kind, line)};")
            self.depth -= 1
            self.emit("}")
            return V(Type(kind, arrays[0].t.rank), res)
        if name == "int" and len(atoms) == 1:
            if kinds[0] in WHOLE:
                return V(Type("int"), self.cast(atoms[0], kinds[0], "int"))
            return V(Type("int"), self.tmp("int64_t", f"rt_trunc_int({self.cast(atoms[0], kinds[0], 'real')}, {line})"))
        raise NotCompiled(f"the function '{name}' with {len(atoms)} arguments", line)

    def mod(self, e, vals, line):
        """mod(a, b) of two single values: the remainder with the sign of a."""
        kinds = [v.t.kind for v in vals]
        atoms = [v.atom for v in vals]
        was = [1 if k in WHOLE else 0 for k in kinds]
        if kinds == ["int", "int"]:
            return V(Type("int"), self.tmp("int64_t", f"rt_mod({atoms[0]}, {atoms[1]}, {line})"))
        if kinds == ["int32", "int32"]:
            return V(Type("int32"), self.tmp("int32_t", f"rt_mod32({atoms[0]}, {atoms[1]}, {line})"))
        if all(k in WHOLE for k in kinds):             # (the kind of the result is the checker's: the wider, int8 and int16 their own)
            a, b = (self.cast(atoms[i], kinds[i], "int") for i in (0, 1))
            out = self.types[id(e)].kind
            if out in SMALL:
                return V(Type(out), self.tmp(CSCALAR[out], f"(({CSCALAR[out]})rt_mod({a}, {b}, {line}))"))
            if out == "int32":
                return V(Type("int32"), self.tmp("int32_t", f"((int32_t)rt_mod({a}, {b}, {line}))"))
            return V(Type("int"), self.tmp("int64_t", f"rt_mod({a}, {b}, {line})"))
        a, b = (self.cast(atoms[i], kinds[i], "real") for i in (0, 1))
        m = f"rt_fmod({a}, {b}, {was[0]}, {was[1]}, {line})"
        if self.types[id(e)].kind == "real32":             # the remainder of two singles is a single (exactly)
            return V(Type("real32"), self.tmp("float", f"rt_r32({m}, {line})"))
        return V(Type("real"), self.tmp("double", m))

    def each_element(self, name, e, vals, line, one):
        """`one` (a function of single values) for each element of the arrays among `vals`, a single value beside them
        used for every element. The shapes are checked before any element is looked at; a message about the call
        (division by zero, a result too large) names an array by its shape, as Boreas does."""
        arrays = [v for v in vals if v.t.rank > 0]
        if len(arrays) > 1:
            self.n += 1
            n = self.n
            self.emit(f"const int64_t *ps{n}[] = {{{', '.join(f'{v.atom}.shape' for v in arrays)}}};")
            self.emit(f"const int pr{n}[] = {{{', '.join(f'{v.atom}.rank' for v in arrays)}}};")
            self.emit(f"rt_common_shape({len(arrays)}, ps{n}, pr{n}, {line});")
        t = self.types[id(e)]
        res = self.array_like(arrays[0], t.kind)
        k = self.loop_var()
        named = name in ("mod", "modulo", "hypot")
        if named:
            parts = []
            for i, v in enumerate(vals):
                p = f"sa{k}_{i}"
                if v.t.rank > 0:
                    self.emit(f"char {p}[96]; rt_array_shown({p}, {v.atom}.shape, {v.atom}.rank);")
                elif v.t.kind in WHOLE:
                    self.emit(f'char {p}[48]; snprintf({p}, 48, "%lld", (long long)({v.atom}));')
                else:
                    self.emit(f"char {p}[48]; rt_shown((double)({v.atom}), 0, {p});")
                parts.append(p)
            self.emit(f'char sa{k}[256]; snprintf(sa{k}, 256, "{name}({", ".join(["%s"] * len(vals))})", {", ".join(parts)}); rt_args_shown = sa{k};')
        self.emit(f"for (int64_t {k} = 0; {k} < {res}.n; {k}++) {{")
        self.depth += 1
        r = one([V(Type(v.t.kind), self.elem(v, k)) if v.t.rank > 0 else v for v in vals])
        self.emit(f"{res}.data[{k}] = {self.cast(r.atom, r.t.kind, t.kind)};")
        self.depth -= 1
        self.emit("}")
        if named:
            self.emit("rt_args_shown = NULL;")
        return V(Type(t.kind, arrays[0].t.rank), res)

    def pick_number(self, op, atoms, kinds, kind, line):
        """The greatest (`op` is >) or least of the single numbers `atoms`, the first of equal ones, as a value of `kind`."""
        if kind == "real32" and any(k != "real32" for k in kinds):     # compared as Boreas does: in double
            xs = [self.cast(a, k, "real") for a, k in zip(atoms, kinds)]
            best = self.tmp("double", xs[0])
            for x in xs[1:]:
                self.emit(f"if ({x} {op} {best}) {best} = {x};")
            return self.tmp("float", f"rt_r32({best}, {line})")
        xs = [self.cast(a, k, kind) for a, k in zip(atoms, kinds)]
        best = self.tmp(CSCALAR[kind], xs[0])
        for x in xs[1:]:
            self.emit(f"if ({x} {op} {best}) {best} = {x};")
        return best

    def reduction(self, name, e, vals, line):
        """sum, product, maxval, minval, count, any and all of a whole array, or with a dimension (written out as a whole
        number) one answer for each line along it, the lines in the order Boreas takes them."""
        a = vals[0]
        out = "int" if name == "count" else "logical" if name in ("any", "all") else a.t.kind
        if len(e.args) == 1:
            return V(Type(out), self.reduce_line(name, a, f"{a.atom}.n", "1", "0", line))
        return self.along(a, e.args[1].value, out, name, line, lambda count, step, base: self.reduce_line(name, a, count, step, base, line))

    def along(self, a, dim, out, name, line, one):
        """`one(count, step, base)` (a C expression) for each line of `a` along `dim`: the elements `base + j * step` for j
        below `count`. A vector gives one value; a bigger array gives an array without that dimension, the first of the
        other dimensions varying fastest."""
        r = a.t.rank
        if not 1 <= dim <= r:
            self.emit(f'rt_fail({line}, "{name}(): dimension must be 1..{r}");')
            return V(Type(out), self.tmp(CSCALAR[out], "0")) if r == 1 else V(Type(out, r - 1), self.tmp_array(out, r - 1))
        count = f"{a.atom}.shape[{dim - 1}]"
        step = "1" if dim == 1 else "(" + " * ".join(f"{a.atom}.shape[{d}]" for d in range(dim - 1)) + ")"
        if r == 1:
            return V(Type(out), one(count, "1", "0"))
        others = [d for d in range(r) if d != dim - 1]
        shape = [f"{a.atom}.shape[{d}]" for d in others] + ["1"] * (3 - len(others))
        res = self.tmp_array(out, r - 1)
        self.emit(f"rt_alloc_{out}(&{res}, {r - 1}, {shape[0]}, {shape[1]}, {shape[2]}, {line});")
        o = self.loop_var()
        rest, base = self.tmp("int64_t", "0"), self.tmp("int64_t", "0")
        self.emit(f"for (int64_t {o} = 0; {o} < {res}.n; {o}++) {{")
        self.depth += 1
        self.emit(f"{rest} = {o}; {base} = 0;")
        stride = "1"
        for d in range(r):
            if d != dim - 1:
                self.emit(f"{base} += ({rest} % {a.atom}.shape[{d}]) * ({stride}); {rest} /= {a.atom}.shape[{d}];")
            stride = f"{stride} * {a.atom}.shape[{d}]"
        self.emit(f"{res}.data[{o}] = {one(count, step, base)};")
        self.depth -= 1
        self.emit("}")
        return V(Type(out, r - 1), res)

    def reduce_line(self, name, a, count, step, base, line):
        """One reduction of the elements `base + k * step` of `a`, k below `count`, as a C expression."""
        kind = a.t.kind
        k = self.loop_var()
        x = self.elem(a, f"({base} + {k} * {step})")
        if name == "count":
            acc = self.tmp("int64_t", "0")
            self.emit(f"for (int64_t {k} = 0; {k} < {count}; {k}++) if ({x}) {acc}++;")
            return acc
        if name in ("any", "all"):
            acc = self.tmp("bool", "false" if name == "any" else "true")
            test = x if name == "any" else f"!{x}"
            self.emit(f"for (int64_t {k} = 0; {k} < {count}; {k}++) if ({test}) {{ {acc} = {'true' if name == 'any' else 'false'}; break; }}")
            return acc
        ct = CSCALAR[kind]
        if name in ("maxval", "minval"):
            self.emit(f'if ({count} == 0) rt_fail({line}, "{name}(): the array is empty");')
            best = self.tmp(ct, self.elem(a, base))
            self.emit(f"for (int64_t {k} = 1; {k} < {count}; {k}++) if ({x} {'>' if name == 'maxval' else '<'} {best}) {best} = {x};")
            return best
        if kind == "complex":                              # added or multiplied one at a time from the left, from 0 or 1 as Python does
            acc = self.tmp("rt_cx", "rt_cx_mk(1.0, 0.0)" if name == "product" else "rt_cx_mk(0.0, 0.0)")
            self.emit(f"for (int64_t {k} = 0; {k} < {count}; {k}++) {acc} = {'rt_cx_mul' if name == 'product' else 'rt_cx_add'}({acc}, {x});")
            return acc
        if kind in ("real", "real32"):                      # plain multiplication or addition, one at a time from the left
            op = '*' if name == 'product' else '+'
            if kind == "real32":                             # every step rounded to single, as in Fortran
                acc = self.tmp("float", "1.0f" if name == "product" else "0.0f")
                self.emit(f"for (int64_t {k} = 0; {k} < {count}; {k}++) {acc} = rt_r32((double){acc} {op} (double){x}, {line});")
                return acc
            acc = self.tmp("double", "1.0" if name == "product" else "0.0")
            self.emit(f"for (int64_t {k} = 0; {k} < {count}; {k}++) {acc} = {acc} {op} {x};")
            return acc
        wide = self.tmp("rt_i128", "1" if name == "product" else "0")   # exact, then checked once, like Boreas
        big = "false"
        if name == "product":                              # (a sum cannot pass 128 bits)
            big = self.tmp("bool", "false")
        step = f"rt_product_step(&{wide}, &{big}, {x})" if name == "product" else f"{wide} = {wide} + (rt_i128){x}"
        self.emit(f"for (int64_t {k} = 0; {k} < {count}; {k}++) {step};")
        self.check_range(wide, big, kind, name, line)
        return self.tmp(ct, f"({ct}){wide}")

    def check_range(self, wide, big, kind, name, line, mixed=False):
        """Stops when the whole number `wide` does not fit in `kind`; `mixed`: an int worked out from an int and a narrower kind,
        which Boreas words another way."""
        bits = INT_BITS[kind]
        self.emit(f'rt_check_range({wide}, {big}, INT{bits}_MIN, INT{bits}_MAX, "{name}", {1 if kind == "int" and not mixed else bits}, {line});')

    def sum_of_products(self, name, ka, kb, count, x, y, k, line):
        """The sum of x * y for `k` below `count`, added one at a time from the left as Boreas does, as a C expression of
        the wider kind of `ka` and `kb`. Whole numbers are worked out exactly and checked once; two real32 values round every
        step; a real32 next to a whole number is worked out in double and rounded at the end."""
        kind = self.widest(ka, kb)
        loop = f"for (int64_t {k} = 0; {k} < {count}; {k}++)"
        if kind == "complex":
            acc = self.tmp("rt_cx", "rt_cx_mk(0.0, 0.0)")
            first = f"rt_cx_conj({x})" if name == "dot_product" and ka == "complex" else self.cast(x, ka, kind)      # the first is conjugated, as in Fortran
            self.emit(f"{loop} {acc} = rt_cx_add({acc}, rt_cx_mul({first}, {self.cast(y, kb, kind)}));")
            return acc
        if ka == kb == "real32":
            acc = self.tmp("float", "0.0f")
            self.emit(f"{loop} {acc} = rt_r32((double){acc} + (double)rt_r32((double){x} * (double){y}, {line}), {line});")
            return acc
        if kind in ("real", "real32"):
            acc = self.tmp("double", "0.0")
            self.emit(f"{loop} {acc} = {acc} + (double){x} * (double){y};")
            return acc if kind == "real" else self.tmp("float", f"rt_r32({acc}, {line})")
        acc, carry = self.tmp("rt_i128", "0"), self.tmp("int64_t", "0")
        self.emit(f"{loop} rt_dot_step(&{acc}, &{carry}, {x}, {y});")
        self.check_range(acc, f"{carry} != 0 || {acc} == RT_I128_MIN", kind, name, line, mixed=ka != kb)
        return f"({CSCALAR[kind]}){acc}"

    def products(self, name, a, b, line):
        """dot_product and matmul of two arrays of numbers."""
        ka, kb = a.t.kind, b.t.kind
        kind = self.widest(ka, kb)
        if name == "dot_product":
            self.emit(f"rt_dot_shapes({a.atom}.shape, {b.atom}.shape, {line});")
            k = self.loop_var()
            total = self.sum_of_products(name, ka, kb, f"{a.atom}.n", self.elem(a, k), self.elem(b, k), k, line)
            return V(Type(kind), self.tmp(CSCALAR[kind], total))
        n, kk, m = (self.tmp("int64_t", x) for x in (
            f"({a.atom}.rank == 2 ? {a.atom}.shape[0] : 1)",
            f"({a.atom}.rank == 2 ? {a.atom}.shape[1] : {a.atom}.shape[0])",
            f"({b.atom}.rank == 2 ? {b.atom}.shape[1] : 1)"))
        self.emit(f"rt_matmul_check({kk}, ({b.atom}.rank == 2 ? {b.atom}.shape[0] : {b.atom}.shape[0]), {line});")
        rank = 2 if a.t.rank == 2 and b.t.rank == 2 else 1
        res = self.tmp_array(kind, rank)
        shape = (f"{n}, {m}, 1" if rank == 2 else (f"{n}, 1, 1" if a.t.rank == 2 else f"{m}, 1, 1"))
        self.emit(f"rt_alloc_{kind}(&{res}, {rank}, {shape}, {line});")
        i, j, t = self.loop_var(), self.loop_var(), self.loop_var()
        self.emit(f"for (int64_t {j} = 0; {j} < {m}; {j}++) for (int64_t {i} = 0; {i} < {n}; {i}++) {{")
        self.depth += 1
        total = self.sum_of_products(name, ka, kb, kk, self.elem(a, f"{i} + {t} * {n}"), self.elem(b, f"{t} + {j} * {kk}"), t, line)
        self.emit(f"{res}.data[{i} + {j} * {n}] = {total};")
        self.depth -= 1
        self.emit("}")
        return V(Type(kind, rank), res)

    # -- statements ---------------------------------------------------------------------------------------------------
    def block(self, body):
        for s in body:
            if isinstance(s, list):
                self.block(s)
            else:
                self.statement(s)

    def statement(self, s):
        self.line = getattr(s, "line", 0) or self.line
        kind = type(s)
        if kind is Comment:
            return
        self.emit("{")
        self.depth += 1
        saved, self.temps = self.temps, []
        getattr(self, "st_" + kind.__name__.lower())(s)
        for k, name in self.temps:
            self.emit(f"rt_free_{k}(&{name});")
        self.temps = saved
        self.depth -= 1
        self.emit("}")

    def copy_into(self, dst, dst_kind, src, line, what):
        """Store the array value `src` in the array variable `dst`, element by element (shapes already agree)."""
        k = self.loop_var()
        x = self.narrow(self.elem(src, k), src.t.kind, dst_kind, line, what)
        if dst_kind == "string":                                   # each element owns its text
            self.emit(f"for (int64_t {k} = 0; {k} < {dst}.n; {k}++) rt_str_set(&{dst}.data[{k}], {x}, {line});")
        else:
            self.emit(f"for (int64_t {k} = 0; {k} < {dst}.n; {k}++) {dst}.data[{k}] = {x};")

    def store_structs(self, dst, t, value, line, field=None):
        """Store `value` in the array of structs or interface values `dst()` (of type `t`; called once the value is worked
        out): one struct fills it, an array of the same shape is copied element by element, and a literal of interface
        values is worked out item by item. `field` is (field, struct) for a struct's constructor, which words the errors
        as Boreas does there."""
        shape = (lambda n, got: f'rt_fail({line}, "array shape mismatch: (%lld) vs (%lld)", (long long){n}, (long long){got});') \
            if field is None else (lambda n, got: f'rt_fail({line}, "field \'{field[0]}\' of {field[1]} is an array of shape (%lld), '
                                                   f'got shape (%lld)", (long long){n}, (long long){got});')
        if id(value) in self.iface_literals and isinstance(value, ArrayLit) and t.rank == 1 and not self.is_dynamic(value):          # ss = [circle(1.0), square(2.0)]: every item worked out, then stored with its tag
            it = Type("interface", 0, False, t.name)
            items = [self.tmp(f"r_{t.name}", f"rt_copy_rec_{t.name}({self.convert(self.value(x), it)})") for x in value.items]
            n, name = len(items), dst()                 # (owned copies first: an item may be an element of this array)
            self.emit(f"if ({name}.n != {n}) {shape(name + '.n', n)}")
            for i, c in enumerate(items):
                self.emit(f"rt_free_rec_{t.name}(&{name}.data[{i}]); {name}.data[{i}] = {c};")
            return
        v = self.struct_array(value, t)
        name = dst()
        if v.t.rank == 0:                                               # one struct in every element
            self.fill_structs(name, self.convert(v, t.element()), t.name)
            return
        if field is None:
            self.emit(f"rt_same_shape({name}.shape, {name}.rank, {v.atom}.shape, {v.atom}.rank, 1, {line});")
        else:
            self.emit(f'rt_check_field_shape({name}.shape, {name}.rank, {v.atom}.shape, {v.atom}.rank, "{field[0]}", "{field[1]}", {line});')
        if t.kind == "interface" and field is None:       # (an element never given a value: Boreas's error)
            self.all_held(v.atom, t.name)
        elif t.kind == "interface":
            k = self.loop_var()
            self.emit(f'for (int64_t {k} = 0; {k} < {v.atom}.n; {k}++) if ({v.atom}.data[{k}].tag == 0) '
                      f'rt_fail({line}, "field \'{field[0]}\' of {field[1]}: cannot assign ? to {t.name}");')
        self.copy_structs(name, v.atom, t.name)

    def grow_array(self, name, shown, t, value, line):
        """`value` stored in the allocatable field `name` (a C lvalue) of type `t`: it becomes a copy of an array, whatever its
        size was; one value goes into every element it has."""
        if isrec(t):
            self.grow_structs(name, shown, t, value, line)
            return
        v = self.value(value)
        if v.t.rank == 0:
            self.emit(f'rt_need_alloc({name}.data, "{shown}", {line});')
            self.store_whole(name, t, v, line)
            return
        if v.t.rank != t.rank:
            self.emit(f'rt_fail({line}, "\'{shown}\' has {t.rank} dimension(s) but the value has {v.t.rank}");')
            return
        new = self.tmp_array(t.kind, t.rank)                   # (all of it first: the value may be this array)
        self.emit(f"rt_like_{t.kind}(&{new}, {v.atom}.shape, {v.atom}.rank, {line});")
        self.copy_into(new, t.kind, v, line, f"line {line % FILE_LINES}")
        self.emit(f"rt_free_{t.kind}(&{name});")
        self.emit(f"{name} = {new};")
        self.emit(f"{new}.data = NULL;                                  /* now owned by {name} */")

    def grow_structs(self, name, shown, t, value, line):
        """`ps = value` for an allocatable array of structs or interface values: it becomes a copy of the array `value`, of the
        same shape; one struct goes into every element it has."""
        v = self.struct_array(value, t)
        if v.t.rank == 0:
            self.emit(f'rt_need_alloc({name}.data, "{shown}", {line});')
            self.fill_structs(name, self.convert(v, t.element()), t.name)
            return
        if v.t.rank != t.rank:
            self.emit(f'rt_fail({line}, "\'{shown}\' has {t.rank} dimension(s) but the value has {v.t.rank}");')
            return
        if t.kind == "interface":                              # (an element never given a value: Boreas's error)
            self.all_held(v.atom, t.name)
        new = self.tmp_array(akind(t), t.rank)                 # (all of it first: the value may be this array)
        self.emit(f"rt_alloc_{akind(t)}(&{new}, {t.rank}, {self.extents(v)}, {line});")
        self.copy_structs(new, v.atom, t.name)
        self.emit(f"rt_free_{akind(t)}(&{name});")
        self.emit(f"{name} = {new};")
        self.emit(f"{new}.data = NULL; {new}.n = 0;                       /* now owned by {name} */")

    def fill_structs(self, dst, src, name):
        if self.deep[name]:                    # a copy first: the value may be one of the elements about to be replaced
            self.n += 1
            held = f"t{self.n}"
            self.emit(f"r_{name} {held} = {{0}};")
            self.temps.append((f"rec_{name}", held))
            self.store(held, src, name)
            src = held
        k = self.loop_var()
        self.emit(f"for (int64_t {k} = 0; {k} < {dst}.n; {k}++) {{")
        self.depth += 1
        self.store(f"{dst}.data[{k}]", src, name)
        self.depth -= 1
        self.emit("}")

    def copy_structs(self, dst, src, name):
        """Store every element of the array of structs `src` in `dst` (shapes already agree), each one a copy."""
        k = self.loop_var()
        self.emit(f"for (int64_t {k} = 0; {k} < {dst}.n; {k}++) {{")
        self.depth += 1
        self.store(f"{dst}.data[{k}]", f"{src}.data[{k}]", name)
        self.depth -= 1
        self.emit("}")

    # -- maps and sets, as C --------------------------------------------------------------------------------------------
    def key_cell(self, v, ct, who=""):
        """The key `v` as the runtime's cell; `who` names the map or set when the key is too large for its key kind."""
        return f"{CELLS[ct.args[0]][1]}({self.narrow(v.atom, v.t.kind, ct.args[0], self.line, who)})"

    def key_of(self, node, ct):
        """The key `node` worked out, as the runtime's cell."""
        return self.key_cell(self.value(node), ct, self.key_names.get(id(node), ""))

    def val_cell(self, v, ct, what="", at=None):
        """The value `v` (stored in the map `ct`) as the runtime's cell; `what` names it when it is too large for the map's kind."""
        want = ct.args[1]
        return f"{CELLS[want][1]}({self.narrow(v.atom, v.t.kind, want, at or self.line, what)})"

    def coll_value(self, e, target, what="", late=None, at=None):
        """The C name of the map or set `e` stands for: a variable, or a literal built (as `target`) into a temporary (`what`: how
        Boreas names the place it is stored in). Whether its keys fit is checked at the end, or by the literal it is
        a value of (`late`, a list the checks are added to), as nothing is converted before everything is worked out. `at`: the line a key or value that does not fit is reported on."""
        if not isinstance(e, CollLit):
            return self.value(e).atom
        kk, vk = KEYKINDS[target.args[0]], VALKINDS[target.args[1]] if target.kind == "map" else -1
        name = self.tmp("rt_map", "{0}")
        self.temps.append(("map", name))
        self.emit(f"{name}.kk = {kk}; {name}.vk = {vk};")
        line = e.line or self.line
        keys = []                                   # as Boreas has it: every key, then the absent ones, then the
        for k in e.keys:                            # repeated ones, then the values in order
            v = self.raw(k) if self.types[id(k)].optional else self.value(k)
            keys.append(V(v.t, self.tmp(cscalar(v.t), v.atom)) if not self.simple(k) or v.t.optional else v)
        noun = "member" if e.kind == "set" else "key"
        for v in keys:
            if v.t.optional:
                self.emit(f'if (!{v.atom}.has) rt_fail({line}, "a {noun} must be a single integer or string, not a null");')
        keys = [V(Type(v.t.kind, 0), f"{v.atom}.v") if v.t.optional else v for v in keys]
        cells = [f"{CELLS[target.args[0]][1]}({v.atom})" for v in keys]
        wide = target.args[0] in WHOLE and [WHOLE.index(v.t.kind) > WHOLE.index(target.args[0]) for v in keys]     # keys that may not fit
        checks = [] if late is None else late
        def fits(i):
            if wide and wide[i]:
                checks.append(f"(void){self.narrow(keys[i].atom, keys[i].t.kind, target.args[0], at or self.line, said(what, f': the {target.kind} literal'))};")
        seen = name
        if target.kind == "map" and len(cells) > 1:      # the keys alone first (as a set), to find one written twice
            seen = self.tmp("rt_map", "{0}")
            self.temps.append(("map", seen))
            self.emit(f"{seen}.kk = {kk}; {seen}.vk = -1;")
        for i, kc in enumerate(cells):
            if i:
                self.emit(f'if (rt_map_get(&{seen}, {kc})) rt_fail({line}, "%s appears twice in this literal", rt_key_show({kk}, {kc}));')
            if seen != name or target.kind == "set":
                self.emit(f"rt_map_put(&{seen}, {kc}, rt_ki(0), {line});")
        if target.kind == "map":
            stored = said(what, ": a value of the map literal")
            if target.args[1] in NESTED or target.args[1] == "string":
                for i, (kc, x) in enumerate(zip(cells, e.values)):
                    fits(i)
                    self.emit(f"rt_map_put(&{name}, {kc}, {self.store_cell(x, target, stored, checks, at)}, {line});")
            else:                                    # every value is worked out before the first is converted (which can stop)
                vals = []
                for x in e.values:
                    v = self.value(x)
                    vals.append(v if self.simple(x) else V(v.t, self.tmp(CSCALAR[v.t.kind], v.atom)))
                for i, (kc, v) in enumerate(zip(cells, vals)):
                    fits(i)
                    for text in checks:
                        self.emit(text)
                    checks.clear()
                    self.emit(f"rt_map_put(&{name}, {kc}, {self.val_cell(v, target, stored, at)}, {line});")
        else:
            for i in range(len(keys)):
                fits(i)
        if late is None:
            for text in checks:
                self.emit(text)
        return name

    def coll_ref(self, e):
        """(Type, C lvalue, name in messages) of the map or set `e` stands for: a variable, `r.m` (a field), or a set that lives
        in a map (`g["a"]`: looked up now)."""
        if self.entry_map(e) is not None:
            v = self.map_read(e)
            return v.t, v.atom, self.map_id(e)
        if self.is_coll_result(e):                                          # what a function gives back (a temporary)
            v = self.value(e)
            return v.t, v.atom, getattr(e, "name", "the literal")
        return self.map_of(e)

    def map_of(self, e):
        """(Type, C lvalue, name in messages) of the map `e` is, or (subscripted: `age["ann"]`, `r.m["ann"]`) the map it is read from."""
        if isinstance(e, Apply):
            return self.vars[e.name][0], self.vars[e.name][1], e.name
        if isinstance(e, Var):
            return self.vars[e.name][0], self.vars[e.name][1], e.name
        if e.args is not None:                                            # r.m[key] (or r.m[key][i])
            return self.entry_map(e, True) if e.chain else self.map_sub_type(e), f"{self.field_lvalue(e.base)}.m_{e.field}", f"{self.dotted(e.base)}.{e.field}"
        return self.types[id(e)], self.field_lvalue(e), self.dotted(e)

    def map_read(self, e):
        """`age["ann"]`: the value, or Boreas's error for a key that is not there."""
        vt, m, mname = self.map_of(e)
        key = self.key_of(e.args[0], vt)
        ent = self.tmp("rt_entry *", f'rt_map_at(&{m}, {key}, "{mname}", {self.line})')
        self.last_entry = ent
        want = vt.args[1]
        if want in NESTED:                                  # a set or array that lives in the map: the place itself
            nt = self.nested_type(want)
            return V(nt, f"(*(rt_map *){ent}->val.p)" if nt.kind == "set" else f"(*(rt_{nt.kind}_arr *){ent}->val.p)")
        if want == "string":
            return V(Type("string"), self.tmp_str(f"rt_str_copy({ent}->val.s, {self.line})"))
        return V(Type(want), self.tmp(CSCALAR[want], f"{ent}->val.{CELLS[want][0]}"))

    def entry_view(self, e):
        """`m["a"][2:3]`: the array stored under the key, as a variable of its own that the section code can work on (the key is
        looked up first). Boreas's messages name the map, as `e.name` does."""
        arr = self.map_read(e)
        self.n += 1
        name = f"$entry{self.n}"
        self.vars[name] = (arr.t, arr.atom)
        node = Apply(name, e.chain, e.line, 0, True)
        node.msg_name = self.map_id(e)
        return node

    def map_element(self, e):
        """`m["a"][i]` of an array in a map: the element (the key is looked up first, then the subscript checked)."""
        arr = self.map_read(e)
        entry = self.last_entry
        rank, idx = arr.t.rank, []
        for d, x in enumerate(e.chain):                   # each subscript checked as soon as it is worked out
            i = self.tmp("int64_t", self.scalar(x, "int"))
            self.emit(f"rt_check_index({i}, {arr.atom}.shape[{d}], {d + 1}, {rank}, {self.line});")
            idx.append(i)
        self.element_entry, self.element_at = entry, idx    # (set last: a subscript may itself read an element of a map)
        if rank == 1:
            return arr, idx[0]
        off = f"({idx[-1]} - 1)"
        for d in range(rank - 2, -1, -1):
            off = f"(({idx[d]} - 1) + {arr.atom}.shape[{d}] * {off})"
        return arr, self.tmp("int64_t", f"{off} + 1")

    def store_cell(self, node, ct, what="", late=None, at=None):
        """The value `node`, to be stored in the map `ct`, as the runtime's cell (a set or array: a pointer to the source, which the
        map copies)."""
        want = ct.args[1]
        if want in NESTED:
            nt = self.nested_type(want)
            if nt.kind == "set":
                return f"rt_vp(&{self.coll_value(node, nt, what, late, at)})"
            v = self.value(node)
            have = v.src or v.t.kind
            if have != nt.kind:                 # an array of another kind of number: converted first
                res, k = self.array_like(v, nt.kind), self.loop_var()
                each = f"for (int64_t {k} = 0; {k} < {res}.n; {k}++)"
                item = f"{v.atom}.data[{k}]"
                narrower = have in WHOLE and nt.kind in WHOLE and WHOLE.index(nt.kind) < WHOLE.index(have)
                if narrower or (have, nt.kind) == ("real", "real32"):      # (numbers written out: checked once everything is worked out)
                    self.emit(f"{each} {res}.data[{k}] = ({CSCALAR[nt.kind]}){item};")
                    check = f"{each} (void){self.narrow(item, have, nt.kind, at or self.line, what)};"
                    if late is None:
                        self.emit(check)
                    else:
                        late.append(check)
                else:
                    self.emit(f"{each} {res}.data[{k}] = {self.cast(item, have, nt.kind)};")
                return f"rt_vp(&{res})"
            return f"rt_vp(&{v.atom})"
        return self.val_cell(self.value(node), ct, what)

    def coll_builtin(self, e):
        """has, get, size, keys and values of a map or set variable."""
        name, line = e.name, self.line
        t, m, _ = self.coll_ref(e.args[0])
        if name == "size":
            return V(Type("int"), self.tmp("int64_t", f"{m}.size"))
        if name == "has":
            key = self.key_of(e.args[1], t)
            return V(Type("logical"), self.tmp("bool", f"(rt_map_get(&{m}, {key}) != NULL)"))
        if name == "get":
            want = t.args[1]
            ot = Type(want, 0, True)
            key = self.key_of(e.args[1], t)
            ent = self.tmp("rt_entry *", f"rt_map_get(&{m}, {key})")
            res = self.tmp(cscalar(ot), "{0}")
            field = CELLS[want][0]
            if want == "string":
                self.emit(f"if ({ent}) {{ {res}.has = true; {res}.v = rt_str_copy({ent}->val.s, {line}); }}")
                self.temps.append((f"rec_{skind(ot)}", res))
            else:
                self.emit(f"if ({ent}) {{ {res}.has = true; {res}.v = {ent}->val.{field}; }}")
            return V(ot, res)
        kind = t.args[0] if name == "keys" else t.args[1]                   # keys or values, as an array in the order added
        res = self.tmp_array(kind, 1)
        self.emit(f"rt_alloc_{kind}(&{res}, 1, {m}.size, 1, 1, {line});")
        at, k = self.tmp("int64_t", "0"), self.loop_var()
        part = f"{'key' if name == 'keys' else 'val'}.{CELLS[kind][0]}"
        if kind == "string":                                                 # each text copied into the array
            self.emit(f"for (int64_t {k} = 0; {k} < {m}.n; {k}++) if ({m}.e[{k}].live) rt_str_set(&{res}.data[{at}++], {m}.e[{k}].{part}, {line});")
        else:
            self.emit(f"for (int64_t {k} = 0; {k} < {m}.n; {k}++) if ({m}.e[{k}].live) {res}.data[{at}++] = {m}.e[{k}].{part};")
        return V(Type(kind, 1), res)

    def st_doeach(self, s):
        """`do key, value in m`, `do x in set`, `do x in array`: the loop walks a snapshot, so the body may change the collection."""
        line, src = self.line, s.source
        t = self.types[id(src)]
        sn = self.snaps[id(s)]
        v = V(t, self.coll_value(src, t)) if isinstance(src, CollLit) else self.value(src)
        if t.kind in COLLECTIONS:
            self.emit(f"rt_snap_take(&{sn}, &{v.atom}, {line});")
            parts = [("k", t.args[0])] + ([("v", t.args[1])] if t.kind == "map" else [])
        else:
            kind = t.kind
            self.emit(f"rt_alloc_{akind(t)}(&{sn}, 1, {v.atom}.n, 1, 1, {line});" if isrec(t) else
                      f"rt_like_{kind}(&{sn}, {v.atom}.shape, {v.atom}.rank, {line});")
            k = self.loop_var()
            if isrec(t):
                self.copy_structs(sn, v.atom, t.name)
            elif kind == "string":                                      # each text is copied: the body may change the array
                self.emit(f"for (int64_t {k} = 0; {k} < {sn}.n; {k}++) rt_str_set(&{sn}.data[{k}], {v.atom}.data[{k}], {line});")
            else:
                self.emit(f"for (int64_t {k} = 0; {k} < {sn}.n; {k}++) {sn}.data[{k}] = {self.elem(v, k)};")
            parts = [(None, kind)]
        label, ident = self.new_loop(s)
        self.emit(f"for (int64_t i{ident} = 0; i{ident} < {sn}.n; i{ident}++) {{")
        self.depth += 1
        for name, (which, kind) in zip(s.vars, parts):
            access = self.vars[name][1]
            if which is None:
                item = V(Type(kind, 0, False, t.name), f"{sn}.data[i{ident}]")
                if kind == "interface":                             # (an element never given a value)
                    self.emit(f"if ({item.atom}.tag == 0) rt_fail({line}, \"loop variable '{name}' takes the member of the array, "
                              f"but cannot assign ? to {t.name}\");")
                self.loop_store(name, item, f"loop variable '{name}' takes the member of the array, but")
                continue
            cell = f"{sn}.{which}[i{ident}]"
            if which == "v" and kind in NESTED:
                nt = self.nested_type(kind)
                if nt.kind == "set":
                    self.emit(f"rt_map_set(&{access}, (const rt_map *){cell}.p, {line});")
                else:
                    if name in self.allocs:
                        self.emit(f'rt_need_alloc({access}.data, "{name}", {line});')
                    self.emit(f'rt_loop_{nt.kind}_value(&{access}, (const rt_{nt.kind}_arr *){cell}.p, "{name}", {line});')
            else:
                part = "member of the set" if t.kind == "set" else f"{'key' if which == 'k' else 'value'} of the map"
                self.loop_store(name, V(Type(kind), f"{cell}.{'s' if kind == 'string' else CELLS[kind][0]}"),
                                f"loop variable '{name}' takes the {part}, but")
        self.block(s.body)
        self.emit(f"cycle{ident}: ;")
        self.depth -= 1
        self.emit("}")
        self.emit(f"exit{ident}: ;")
        self.loops.pop()

    def loop_store(self, name, v, what):
        """Give the loop variable `name` the element `v`, converted as an assignment would."""
        vt, access = self.vars[name]
        self.store(access, self.coerce(v, vt, what), skind(vt))

    def st_decl(self, s):
        """The C variable is there for the whole function; its declaration gives it a new value each time it runs (in a loop, or in
        another block that declares the name again: the checker has seen to it that no other block's value is in use)."""
        t = self.vars[s.name][0]
        name = c_name(s.name)
        line = self.line
        if t.kind in COLLECTIONS:
            self.emit(f"rt_map_reset(&{name}, {KEYKINDS[t.args[0]]}, {VALKINDS[t.args[1]] if t.kind == 'map' else -1});")
            if s.init is not None:
                src = self.coll_value(s.init, t, f"'{s.name}'")
                self.emit(f"rt_map_set(&{name}, &{src}, {line});")
            return
        if t.rank == 0:
            if t.optional:                                              # absent unless given a value
                atom = self.typed(s.init, t, f"line {line % FILE_LINES}") if s.init is not None else f"(({cscalar(t)}){{0}})"
                self.store(name, atom, skind(t))
            elif s.init is not None and t.kind == "string":
                self.emit(f"rt_str_set(&{name}, {self.typed(s.init, t, f'line {line % FILE_LINES}')}, {line});")
            elif s.init is not None:
                self.store(name, self.typed(s.init, t, f'line {line % FILE_LINES}'), skind(t))
            elif isrec(t) and self.deep[t.name]:
                self.emit(f"rt_free_rec_{t.name}(&{name}); {name} = d_{t.name}();")
            elif isrec(t):
                self.emit(f"{name} = d_{t.name}();")
            elif t.kind == "string":
                self.emit(f'rt_str_set(&{name}, RT_LIT(""), {line});')
            else:
                self.emit(f"{name} = {self.zero(t.kind)};")
            return
        if s.allocatable:                                              # not allocated (again, if this runs in a loop)
            self.emit(f"rt_free_{akind(t)}(&{name});")
            return
        dims = [self.scalar(d, "int") for d in s.dims]
        dims = [self.tmp("int64_t", d) for d in dims]
        padded = dims + ["1"] * (3 - len(dims))
        self.emit(f"rt_alloc_{akind(t)}(&{name}, {t.rank}, {', '.join(padded)}, {line});")
        if isrec(t):
            if s.init is not None:
                v = self.struct_array(s.init, t)
                if v.t.rank == 0:
                    self.fill_structs(name, self.convert(v, t.element()), t.name)
                else:
                    self.emit(f'rt_init_shape_error({v.atom}.shape, {v.atom}.rank, {name}.shape, {name}.rank, "{s.name}", {line});')
                    self.copy_structs(name, v.atom, t.name)
            return
        if s.init is not None:
            v = self.value(s.init)
            if v.t.rank == 0:                                           # one value in every element
                atom = self.narrow(v.atom, v.t.kind, t.kind, line, f"line {line % FILE_LINES}")
                k = self.loop_var()
                if t.kind == "string":
                    self.emit(f"for (int64_t {k} = 0; {k} < {name}.n; {k}++) rt_str_set(&{name}.data[{k}], {atom}, {line});")
                else:
                    self.emit(f"for (int64_t {k} = 0; {k} < {name}.n; {k}++) {name}.data[{k}] = {atom};")
            else:
                self.emit(f'rt_init_shape_error({v.atom}.shape, {v.atom}.rank, {name}.shape, {name}.rank, "{s.name}", {line});')
                self.lit_null_check(s.init, line)
                self.copy_into(name, t.kind, v, line, f"line {line % FILE_LINES}")

    def st_where(self, s):
        self.where_block(s, None)

    def where_block(self, s, outer):
        """The mask is worked out once, before anything is assigned (so a variable is copied: the block may change it); each part
        (`then`, then `elsewhere`) chooses its elements from it (and from the `where` around it)."""
        line = s.line
        self.line = line
        mv = self.value(s.cond)
        mask, rank = self.own_array(mv) if isinstance(s.cond, (Var, FieldAccess)) else mv.atom, mv.t.rank
        if outer is not None:
            self.emit(f"if (!rt_shape_same({mask}.shape, {mask}.rank, {outer}.shape, {outer}.rank)) {{ char a_[80], b_[80]; "
                      f"rt_shape_list(a_, {mask}.shape, {mask}.rank); rt_shape_list(b_, {outer}.shape, {outer}.rank); "
                      f"rt_fail({line}, \"this 'where' has a mask of shape %s, but the 'where' around it has shape %s\", a_, b_); }}")
        for body, want in ((s.body, True), (s.orelse, False)):
            chosen = self.tmp_array("logical", rank)
            self.emit(f"rt_like_logical(&{chosen}, {mask}.shape, {mask}.rank, {line});")
            k = self.loop_var()
            inside = f"{outer}.data[{k}] && " if outer is not None else ""
            self.emit(f"for (int64_t {k} = 0; {k} < {chosen}.n; {k}++) {chosen}.data[{k}] = {inside}({mask}.data[{k}] == {'true' if want else 'false'});")
            for st in body:
                if isinstance(st, Comment):
                    continue
                if isinstance(st, Where):
                    self.where_block(st, chosen)
                    continue
                self.line = st.line
                self.emit("{")
                self.depth += 1
                saved, self.temps = self.temps, []
                self.where_assign(st, mask, chosen)
                for kind_, name in self.temps:
                    self.emit(f"rt_free_{kind_}(&{name});")
                self.temps = saved
                self.depth -= 1
                self.emit("}")

    def where_assign(self, st, mask, chosen):
        """One assignment in a `where`: the target and the value are both worked out whole, their shapes checked against the mask's,
        and the new array (the value where chosen, what is there elsewhere) stored as the target."""
        line = st.line
        assign, pre = self.where_assigns[id(st)]
        tv = self.value(st.target)
        vv = self.value(st.value)
        tk = tv.t.kind
        self.emit(f"if (!rt_shape_same({tv.atom}.shape, {tv.atom}.rank, {mask}.shape, {mask}.rank)) {{ char a_[80]; "
                  f"rt_shape_list(a_, {mask}.shape, {mask}.rank); "
                  f"rt_fail({line}, \"inside 'where' every target must be an array with the mask's shape %s\", a_); }}")
        if vv.t.rank > 0:
            self.emit(f"if (!rt_shape_same({vv.atom}.shape, {vv.atom}.rank, {mask}.shape, {mask}.rank)) {{ char a_[80], b_[80]; "
                      f"rt_shape_list(a_, {vv.atom}.shape, {vv.atom}.rank); rt_shape_list(b_, {mask}.shape, {mask}.rank); "
                      f"rt_fail({line}, \"the value has shape %s, but the mask has shape %s\", a_, b_); }}")
        new = self.array_like(tv, tk)
        k = self.loop_var()
        if tk == "string":                                             # each element a copy of the text it gets
            picked = self.elem(vv, k) if vv.t.rank > 0 else vv.atom
            self.emit(f"for (int64_t {k} = 0; {k} < {new}.n; {k}++) rt_str_set(&{new}.data[{k}], {chosen}.data[{k}] ? {picked} : "
                      f"{self.elem(tv, k)}, {line});")
            pre.v = V(Type(tk, tv.t.rank), new)
            self.st_assign(assign)
            return
        picked = self.cast(self.elem(vv, k), vv.t.kind, tk) if vv.t.rank > 0 else self.cast(vv.atom, vv.t.kind, tk)
        self.emit(f"for (int64_t {k} = 0; {k} < {new}.n; {k}++) {new}.data[{k}] = {chosen}.data[{k}] ? {picked} : {self.elem(tv, k)};")
        pre.v = V(Type(tk, tv.t.rank), new)
        self.st_assign(assign)

    def st_assign(self, s):
        line = self.line
        target = s.target
        if isinstance(target, (Apply, FieldAccess)) and id(target) in self.chain_errors:      # Boreas stops at the target
            self.chain_fail(target)
            return
        if isinstance(target, Apply) and target.bracket and not target.chain and target.name in self.vars \
                and self.vars[target.name][0].kind == "string" and self.vars[target.name][0].rank == 0:   # s[i] = "x"
            base = self.text_base(target.name)
            a = target.args[0]
            if isinstance(a, Slice) and a.step is not None:
                self.emit(f'rt_fail({line}, "a substring has no step; write {target.name}[lo:hi]");')
                return
            if isinstance(a, Slice):
                lo, hi = self.text_ends(target.name, a, base)
                self.emit(f'rt_str_place({base}, {lo}, {hi}, "{target.name}", {line});')
            else:
                lo = hi = self.tmp("int64_t", self.scalar(a, "int"))
                self.emit(f'if ({lo} < 1 || {lo} > {base}.n) rt_fail({line}, "index %lld out of bounds 1..%lld", '
                          f'(long long){lo}, (long long){base}.n);')
            v = self.scalar(s.value, "string")
            self.emit(f'rt_str_put(&{base}, {lo}, {hi}, {v}, "{target.name}", {line});')
            return
        if isinstance(target, FieldAccess) and self.map_sub_type(target) is not None:      # r.m[key] = value
            t, m, mname = self.map_of(target)
            key = self.key_of(target.args[0], t)          # (the key first, as Boreas works it out)
            val = self.store_cell(s.value, t, f"a value of '{mname}'")
            self.emit(f"rt_map_put(&{m}, {key}, {val}, {line});")
            return
        if isinstance(target, FieldAccess) and self.types[id(target)].kind in COLLECTIONS:   # r.m = other
            t, m, mname = self.coll_ref(target)
            self.emit(f"rt_map_set(&{m}, &{self.coll_value(s.value, t, repr(mname))}, {line});")
            return
        if isinstance(target, FieldAccess) and self.field_section(target):            # x.v[2:3] = [8.0, 9.0]
            node = self.field_section_view(target)
            plan = self.assign_section(SimpleNamespace(target=node, value=s.value), self.vars[node.name][0])
            if (part := node.out_part) is not None:
                self.section_loops(node, plan, lambda pos, k: self.emit(f"rt_out_set(set_{part[0]}, {part[1]}, {part[2]}, {pos}, {part[3]});"))
            return
        if isinstance(target, FieldAccess) and target.chain and self.entry_map(target, True) is not None \
                and any(isinstance(x, Slice) for x in target.chain):                       # r.m["a"][1:2] = [8, 9]
            node = self.entry_view(target)
            self.assign_section(SimpleNamespace(target=node, value=s.value), self.vars[node.name][0])
            return
        if isinstance(target, FieldAccess) and self.types[id(target)].rank >= 1 and not target.chain and self.growing(target):
            self.grow_array(self.field_lvalue(target), self.dotted(target) or target.field, self.types[id(target)], s.value, line)
            return
        if isinstance(target, FieldAccess) and self.types[id(target)].rank >= 1 and isrec(self.types[id(target)]):
            self.store_structs(lambda: self.field_view(target, read=False), self.types[id(target)], s.value, line)     # q.pts = [...]
            self.out_mark(target)
            return
        if isinstance(target, FieldAccess) and self.types[id(target)].rank >= 1:      # a whole array field
            ft = self.types[id(target)]
            view = self.field_view(target, read=False)
            v = self.value(s.value)
            self.store_whole(view, ft, v, line)
            self.out_mark(target)
            return
        if isinstance(target, FieldAccess) and target.chain and self.entry_map(target, True) is not None:     # r.m["a"][i] = x
            arr, i = self.map_element(target)
            kind = arr.t.kind
            self.store(f"{arr.atom}.data[{i} - 1]", self.typed(s.value, Type(kind), f"line {line % FILE_LINES}"), kind)
            return
        if isinstance(target, FieldAccess):
            ft = self.types[id(target)]
            lv = self.field_lvalue(target)
            off = self.last_offset
            self.store(lv, self.typed(s.value, ft, f'line {line % FILE_LINES}'), skind(ft))
            self.last_offset = off
            self.out_mark(target)                                                   # now assigned
            return
        t = self.vars[target.name][0]
        if t.kind in COLLECTIONS and isinstance(target, Apply) and target.chain and any(isinstance(x, Slice) for x in target.chain):
            node = self.entry_view(target)                                          # m["a"][2:3] = [8, 9]
            self.assign_section(SimpleNamespace(target=node, value=s.value), self.vars[node.name][0])
            return
        if t.kind in COLLECTIONS and isinstance(target, Apply) and target.chain:      # m["a"][i] = x
            arr, i = self.map_element(target)
            kind = arr.t.kind
            self.store(f"{arr.atom}.data[{i} - 1]", self.typed(s.value, Type(kind), f"line {line % FILE_LINES}"), kind)
            return
        if t.kind in COLLECTIONS:
            m = self.vars[target.name][1]
            if isinstance(target, Apply):                                   # age["ann"] = 31
                key = self.key_of(target.args[0], t)          # (the key first, as Boreas works it out)
                val = self.store_cell(s.value, t, f"a value of '{target.name}'")
                self.emit(f"rt_map_put(&{m}, {key}, {val}, {line});")
            else:                                                           # b = a, or b = {...}
                self.emit(f"rt_map_set(&{m}, &{self.coll_value(s.value, t, repr(target.name))}, {line});")
            return
        if isinstance(target, Apply) and any(isinstance(a, Slice) for a in target.args):
            self.assign_section(s, t)
            return
        if isinstance(target, Apply):                                   # an element: its subscripts first
            lv = self.lvalue(target)
            self.store(lv, self.typed(s.value, t.element(), f'line {line % FILE_LINES}'), skind(t))
            return
        name = self.vars[target.name][1]
        if id(s.value) in self.opt_lits:                        # a = [k, 1]: the shape, then any absent item, then the store
            v = self.value(s.value)
            if target.name not in self.allocs:
                self.emit(f"rt_same_shape({name}.shape, {name}.rank, {v.atom}.shape, {v.atom}.rank, 1, {line});")
            self.lit_null_check(s.value, line)
            pre = Pre()
            pre.v = v
            self.types[id(pre)] = v.t
            self.conv.pop(id(pre), None)
            s = SimpleNamespace(target=target, value=pre, update=s.update, line=s.line)
        if t.kind == "string" and t.rank == 0 and not t.optional:
            self.emit(f"rt_str_set(&{name}, {self.typed(s.value, t, f'line {line % FILE_LINES}')}, {line});")
            if target.name in self.outs:
                self.emit(f"*set_{target.name} = true;")
            return
        if t.rank == 0:
            self.store(name, self.typed(s.value, t, f'line {line % FILE_LINES}'), skind(t))
            if target.name in self.outs:
                self.emit(f"*set_{target.name} = true;")
            if target.name in self.out_recs:
                self.emit(f"*set_{target.name} = UINT64_C({(1 << len(self.out_leaves(self.out_recs[target.name]))) - 1});")
            return
        if isrec(t) and target.name in self.allocs:
            self.grow_structs(name, target.name, t, s.value, line)
            return
        if isrec(t):
            self.store_structs(lambda: name, t, s.value, line)
            return
        v = self.value(s.value)
        if t.kind == "string" and v.t.rank == 0:                        # one text in every element of the array
            k = self.loop_var()
            v = V(v.t, self.tmp_str(f"rt_str_copy({v.atom}, {line})"))          # (it may be an element of this array, replaced as we go)
            if target.name in self.allocs:
                self.emit(f'rt_need_alloc({name}.data, "{target.name}", {line});')
            self.emit(f"for (int64_t {k} = 0; {k} < {name}.n; {k}++) rt_str_set(&{name}.data[{k}], {v.atom}, {line});")
            return
        if v.t.rank not in (0, t.rank) and target.name in self.allocs:
            self.emit(f'rt_fail({line}, "\'{target.name}\' has {t.rank} dimension(s) but the value has {v.t.rank}");')
            return
        if t.kind == "string":                                          # an array of texts: every element a copy
            k = self.loop_var()
            if target.name in self.allocs:                              # becomes the value's shape (allocated or resized)
                new = self.tmp_array("string", t.rank)
                self.emit(f"rt_like_string(&{new}, {v.atom}.shape, {v.atom}.rank, {line});")
                self.emit(f"for (int64_t {k} = 0; {k} < {new}.n; {k}++) rt_str_set(&{new}.data[{k}], {v.atom}.data[{k}], {line});")
                self.emit(f"rt_free_string(&{name});")
                self.emit(f"{name} = {new};")
                self.emit(f"{new}.data = NULL;                                  /* now owned by {name} */")
            else:
                self.emit(f"rt_same_shape({name}.shape, {name}.rank, {v.atom}.shape, {v.atom}.rank, 1, {line});")
                self.emit(f"for (int64_t {k} = 0; {k} < {name}.n; {k}++) rt_str_set(&{name}.data[{k}], {v.atom}.data[{k}], {line});")
            return
        if target.name in self.allocs:
            if v.t.rank == 0:
                self.emit(f'rt_need_alloc({name}.data, "{target.name}", {line});')
        if v.t.rank == 0:
            atom = self.narrow(v.atom, v.t.kind, t.kind, line, f"line {line % FILE_LINES}")
            k = self.loop_var()
            self.emit(f"for (int64_t {k} = 0; {k} < {name}.n; {k}++) {name}.data[{k}] = {atom};")
            return
        if target.name in self.allocs:                                  # becomes the value's shape (allocated or resized)
            new = self.tmp_array(t.kind, t.rank)
            self.emit(f"rt_like_{t.kind}(&{new}, {v.atom}.shape, {v.atom}.rank, {line});")
            self.copy_into(new, t.kind, v, line, f"line {line % FILE_LINES}")
            self.emit(f"rt_free_{t.kind}(&{name});")
            self.emit(f"{name} = {new};")
            self.emit(f"{new}.data = NULL;                                  /* now owned by {name} */")
            return
        self.emit(f"rt_same_shape({name}.shape, {name}.rank, {v.atom}.shape, {v.atom}.rank, 1, {line});")
        self.copy_into(name, t.kind, v, line, f"line {line % FILE_LINES}")

    def assign_section(self, s, t):
        """`a[2:4, j] = value`: the section is worked out first, then the value, then the shapes must agree (a single
        value fills the section)."""
        line, target = self.line, s.target
        plan = self.section_plan(target)
        slices = [p for p in plan if p[0] == "s"]
        v = self.struct_array(s.value, t) if isrec(t) else self.value(s.value)
        arr = self.vars[target.name][1]
        what = f"line {line % FILE_LINES}"
        if isrec(t):                                                    # a copy of all of it first: it may be a part of this array
            held = self.tmp_array(akind(t), max(v.t.rank, 1))
            count = "1, 1, 1" if v.t.rank == 0 else self.extents(v)
            self.emit(f"rt_alloc_{akind(t)}(&{held}, {max(v.t.rank, 1)}, {count}, {line});")
            if v.t.rank == 0:
                self.store(f"{held}.data[0]", self.convert(v, t.element()), t.name)
            else:
                if t.kind == "interface":
                    self.all_held(v.atom, t.name)
                self.copy_structs(held, v.atom, t.name)
                self.n += 1
                shape = f"sh{self.n}"
                self.emit(f"int64_t {shape}[3] = {{{', '.join([p[3] for p in slices] + ['1'] * (3 - len(slices)))}}};")
                self.emit(f"rt_same_shape({shape}, {len(slices)}, {held}.shape, {held}.rank, 1, {line});")
            self.section_loops(target, plan, lambda pos, k: self.store(f"{arr}.data[{pos}]", f"{held}.data[{k if v.t.rank else 0}]", t.name))
            return plan
        in_place = isinstance(s.value, FieldAccess) or isinstance(s.value, Apply) and s.value.name in self.vars \
            and self.vars[s.value.name][0].kind in COLLECTIONS                # (b.v, m["a"]: read where they are)
        if v.t.rank > 0 and (v.atom == arr or in_place):                # maybe the array itself: Boreas has all of it before it stores any
            old = v
            v = V(old.t, self.tmp_array(old.t.kind, old.t.rank))
            self.emit(f"rt_like_{old.t.kind}(&{v.atom}, {old.atom}.shape, {old.atom}.rank, {line});")
            self.copy_into(v.atom, old.t.kind, old, line, what)
        if t.kind == "string":                                          # every text stored is a copy
            if v.t.rank == 0:
                one = self.tmp_str(f"rt_str_copy({v.atom}, {line})")           # (it may be an element of this array, replaced as we go)
                self.section_loops(target, plan, lambda pos, k: self.emit(f"rt_str_set(&{arr}.data[{pos}], {one}, {line});"))
                return plan
            self.n += 1
            shape = f"sh{self.n}"
            counts = ", ".join([p[3] for p in slices] + ["1"] * (3 - len(slices)))
            self.emit(f"int64_t {shape}[3] = {{{counts}}};")
            self.emit(f"rt_same_shape({shape}, {len(slices)}, {v.atom}.shape, {v.atom}.rank, 1, {line});")
            self.section_loops(target, plan, lambda pos, k: self.emit(f"rt_str_set(&{arr}.data[{pos}], {v.atom}.data[{k}], {line});"))
            return plan
        if v.t.rank == 0:
            atom = self.narrow(v.atom, v.t.kind, t.kind, line, what)
            self.section_loops(target, plan, lambda pos, k: self.emit(f"{arr}.data[{pos}] = {atom};"))
            return plan
        self.n += 1
        shape = f"sh{self.n}"
        counts = ", ".join([p[3] for p in slices] + ["1"] * (3 - len(slices)))
        self.emit(f"int64_t {shape}[3] = {{{counts}}};")
        self.emit(f"rt_same_shape({shape}, {len(slices)}, {v.atom}.shape, {v.atom}.rank, 1, {line});")
        x = lambda k: self.narrow(self.elem(v, k), v.t.kind, t.kind, line, what)
        self.section_loops(target, plan, lambda pos, k: self.emit(f"{arr}.data[{pos}] = {x(k)};"))
        return plan

    def allocated_place(self, s):
        """What `allocate` or `deallocate` works on: its type, its C lvalue and its name in a message."""
        if s.place is None:
            return (*self.vars[s.name], s.name)
        return self.types[id(s.place)], self.field_lvalue(s.place), self.dotted(s.place)

    def st_allocate(self, s):
        line, (t, name, shown) = self.line, self.allocated_place(s)
        self.emit(f"if ({name}.data) rt_fail({line}, \"cannot allocate '{shown}': it is already allocated (deallocate it first)\");")
        if len(s.dims) != t.rank:
            self.emit(f'rt_fail({line}, "\'{shown}\' has {t.rank} dimension(s) but {len(s.dims)} extent(s) were given to allocate");')
            return
        dims = []
        for d in s.dims:
            v = self.value(d)
            dims.append(self.tmp("int64_t", v.atom) if v.t.kind in WHOLE and v.t.rank == 0 else None)
        for d in dims:
            if d is None:
                self.emit(f'rt_fail({line}, "array extents must be non-negative integers");')
                return
        for d in dims:
            self.emit(f"rt_check_extent({d}, {line});")
        padded = dims + ["1"] * (3 - len(dims))
        self.emit(f"rt_alloc_{akind(t)}(&{name}, {t.rank}, {', '.join(padded)}, {line});")

    def st_deallocate(self, s):
        t, name, shown = self.allocated_place(s)
        self.emit(f"if (!{name}.data) rt_fail({self.line}, \"cannot deallocate '{shown}': it is not allocated\");")
        self.emit(f"rt_free_{akind(t)}(&{name});")

    def st_if(self, s):
        lines = s.lines if s.lines and len(s.lines) == len(s.branches) else [s.line] * len(s.branches)
        self.if_chain(s.branches, s.orelse, lines)

    def with_copy(self, node, name, body):
        """Write `body` with `name` standing for the copy `node` made (a select type case or an `is` test)."""
        saved = self.vars.get(name)
        cname, t = self.tvars[id(node)]
        self.vars[name] = (t, cname)
        try:
            self.block(body)
        finally:
            if saved is None:
                del self.vars[name]
            else:
                self.vars[name] = saved

    def if_chain(self, branches, orelse, lines=None):
        (cond, body), rest = branches[0], branches[1:]
        if lines:                              # an error in an `else if` condition names its own line
            self.line = lines[0]
        c = self.cond(cond)
        self.emit(f"if ({c}) {{")
        self.depth += 1
        if isinstance(cond, IsType) and cond.var:
            self.with_copy(cond, cond.var, body)
        else:
            self.block(body)
        self.depth -= 1
        if rest or orelse:
            self.emit("} else {")
            self.depth += 1
            if rest:
                self.emit("{")
                self.depth += 1
                self.line = getattr(rest[0][0], "line", 0) or self.line
                self.if_chain(rest, orelse, lines[1:] if lines else None)
                self.depth -= 1
                self.emit("}")
            else:
                self.block(orelse)
            self.depth -= 1
        self.emit("}")

    def case_index(self, subject, groups, node=None):
        """Work out which group of case values the subject matches: a C int, the group's index, or -1 for none (a `default` group
        is the answer when nothing else matches). The subject's temporaries are freed here, before any body runs."""
        sel = self.tmp("int", "-1")
        self.emit("{")
        self.depth += 1
        saved, self.temps = self.temps, []
        v = self.value(subject)
        sv = self.tmp("int64_t" if v.t.kind in WHOLE else CSCALAR[v.t.kind], f"(int64_t){v.atom}" if v.t.kind in WHOLE else v.atom)
        if node is not None and id(node) in self.case_errors:
            self.emit(f"rt_fail({self.line}, {c_string(self.case_errors[id(node)])});")
        default = None
        first = True
        for n, values in enumerate(groups):
            if values is None:
                default = n
                continue
            tests = []
            for item in values:
                tests.append(self.case_test(sv, v.t.kind, item))
            self.emit(f"{'' if first else 'else '}if ({' || '.join(tests)}) {sel} = {n};")
            first = False
        if default is not None:
            self.emit(f"{'' if first else 'else '}{sel} = {default};")
        for k, t in self.temps:
            self.emit(f"rt_free_{k}(&{t});")
        self.temps = saved
        self.depth -= 1
        self.emit("}")
        return sel

    def case_test(self, sv, kind, item):
        def lit(x):
            v = self.case_values.get(id(x), literal_value(x))
            if kind == "string":
                return f"RT_LIT({c_string(v)})"
            return "true" if v is True else "false" if v is False else f"INT64_C({v})"
        if kind == "string":
            cmp = lambda x, op: f"(rt_str_cmp({sv}, {lit(x)}) {op} 0)"
        elif kind == "logical":
            return f"({sv} == {lit(item)})"
        else:
            cmp = lambda x, op: f"({sv} {op} {lit(x)})"
        if not isinstance(item, Slice):
            return cmp(item, "==")
        parts = []
        if item.lo is not None:
            parts.append(cmp(item.lo, ">="))
        if item.hi is not None:
            parts.append(cmp(item.hi, "<="))
        return "(" + " && ".join(parts) + ")" if parts else "true"

    def st_select(self, s):
        sel = self.case_index(s.subject, [c.values for c in s.cases], s)
        self.n += 1
        label = f"brk{self.n}"
        self.selects.append(label)
        for i, c in enumerate(s.cases):
            guard = f"{sel} >= 0 && {sel} <= {i}" if s.flow else f"{sel} == {i}"     # fallthrough: the chosen body and each after it
            self.emit(f"if ({guard}) {{")
            self.depth += 1
            self.block(c.body)
            self.depth -= 1
            self.emit("}")
        self.selects.pop()
        self.emit(f"{label}: ;")

    def select_expr(self, e):
        t = self.types[id(e)]
        sel = self.case_index(e.subject, [a.values for a in e.arms], e)
        if t.rank:
            res = self.tmp_array(akind(t), t.rank)
        else:
            res = self.tmp("rt_map" if t.kind in COLLECTIONS else cscalar(t), "{0}")
            if t.kind in COLLECTIONS or t.kind == "string" and not t.optional or self.deep.get(skind(t)):
                self.temps.append(("map" if t.kind in COLLECTIONS else "str" if t.kind == "string" and not t.optional else f"rec_{skind(t)}", res))
        for i, arm in enumerate(e.arms):               # only the chosen arm is worked out
            self.emit(f"if ({sel} == {i}) {{")
            self.depth += 1
            saved, self.temps = self.temps, []
            if t.kind in COLLECTIONS:
                self.emit(f"rt_map_set(&{res}, &{self.coll_value(arm.value, t, 'an arm of the select expression')}, {self.line});")
            elif t.rank:
                v = self.struct_array(arm.value, t) if isrec(t) else self.value(arm.value)
                self.keep_array(res, v if v.t.kind == t.kind else V(Type(t.kind, t.rank), v.atom, v.src or v.t.kind))
            else:
                self.store(res, self.coerce(self.value(arm.value), t), skind(t))
            for k, name in self.temps:
                self.emit(f"rt_free_{k}(&{name});")
            self.temps = saved
            self.depth -= 1
            self.emit("}")
        return V(t, res)

    def tags_of(self, iname, name):
        """The tags (1, 2, ...) of the structs in interface `iname` that `name` (a struct or an interface) matches."""
        members = self.members[iname]
        if name in self.structs:
            return [members.index(name) + 1] if name in members else []
        return [i + 1 for i, r in enumerate(members) if not conformance(self.structs[r], self.ifaces[name])]

    def bind(self, var, t, sv, iname, tags):
        """Make the copy `var` (of type `t`) from the interface value `sv` (of interface `iname`), which holds one of `tags`."""
        if t.kind == "interface" and t.name == iname:
            self.store(var, sv, iname)
            return
        for tag in tags:
            r = self.members[iname][tag - 1]
            self.emit(f"if ({sv}.tag == {tag}) {{")
            self.depth += 1
            self.store(var, self.convert(V(Type("struct", 0, False, r), f"{sv}.u.m_{r}"), t), t.name)
            self.depth -= 1
            self.emit("}")

    def type_test(self, e):
        """`x is circle as c`: whether `x` holds that struct (or one that fits that interface); if so, `c` is made."""
        sub = self.value(e.subject)
        if sub.t.kind not in ("interface", "struct"):
            self.emit(f'rt_fail({getattr(e, "line", None) or self.line}, "\'is\' needs a struct or interface value, got {self.not_a_struct(sub.t)}");')
            return self.tmp("bool", "false")
        if sub.t.kind == "struct":
            rn = sub.t.name
            holds = rn == e.type or e.type in self.ifaces and not conformance(self.structs[rn], self.ifaces[e.type])
            res = self.tmp("bool", "true" if holds else "false")
            if e.var and holds:
                name, t = self.tvars[id(e)]
                self.store(name, self.convert(sub, t), t.name)
            return res
        sv = self.tmp(f"r_{sub.t.name}", sub.atom)
        tags = self.tags_of(sub.t.name, e.type)
        holds = " || ".join(f"{sv}.tag == {t}" for t in tags) or "false"
        res = self.tmp("bool", f"({holds})")
        if e.var and tags:
            name, t = self.tvars[id(e)]
            self.emit(f"if ({res}) {{")
            self.depth += 1
            self.bind(name, t, sv, sub.t.name, tags)
            self.depth -= 1
            self.emit("}")
        return res

    def st_selecttype(self, s):
        saved, self.temps = self.temps, []
        sub = self.value(s.subject)
        made, self.temps = self.temps, saved              # a computed subject's temporaries: freed once the case's copy is made,
        release = lambda: [self.emit(f"rt_free_{k}(&{t});") for k, t in made]   # before a jump out of the case can skip them
        if sub.t.kind not in ("interface", "struct"):
            self.emit(f'rt_fail({self.line}, "select type needs a struct or interface value, got {self.not_a_struct(sub.t)}");')
            return
        if sub.t.kind == "struct":                   # the case is known: the struct's own, else the first interface it fits
            rn = sub.t.name
            c = next((c for c in s.cases if c.values == rn), None) or next(
                (c for c in s.cases if c.values in self.ifaces and not conformance(self.structs[rn], self.ifaces[c.values])), None) \
                or next(c for c in s.cases if c.values is None)
            self.n += 1
            label = f"brk{self.n}"
            self.selects.append(label)
            self.emit("{")
            self.depth += 1
            name, t = self.tvars[id(c)]
            self.store(name, self.convert(sub, t), t.name)
            release()
            self.with_copy(c, s.var, c.body)
            self.depth -= 1
            self.emit("}")
            self.selects.pop()
            self.emit(f"{label}: ;")
            return
        iname = sub.t.name
        sv = self.tmp(f"r_{iname}", sub.atom)
        chosen = {}                                  # tag -> the case that runs: a struct's own case, then the first interface it fits
        default = next(c for c in s.cases if c.values is None)
        for tag, r in enumerate(self.members[iname], 1):
            case = None
            for c in s.cases:
                if c.values == r:
                    case = c
            if case is None:
                for c in s.cases:
                    if c.values in self.ifaces and not conformance(self.structs[r], self.ifaces[c.values]):
                        case = c
                        break
            chosen[tag] = case or default
        self.n += 1
        label = f"brk{self.n}"
        self.selects.append(label)
        first = True
        for c in s.cases:
            tags = [t for t, k in chosen.items() if k is c]
            if not tags and c is not default:
                continue
            if c is default:
                self.emit("{" if first else "} else {")
            else:
                cond = " || ".join(f"{sv}.tag == {t}" for t in tags)
                self.emit(f"{'' if first else '} else '}if ({cond}) {{")
            first = False
            self.depth += 1
            name, t = self.tvars[id(c)]
            self.bind(name, t, sv, iname, tags if c is not default else list(range(1, len(self.members[iname]) + 1)))
            release()
            self.with_copy(c, s.var, c.body)
            self.depth -= 1
        self.emit("}")
        self.selects.pop()
        self.emit(f"{label}: ;")

    def st_break(self, s):
        if not self.selects:
            raise NotCompiled("a break outside a select", getattr(s, "line", None))
        self.emit(f"goto {self.selects[-1]};")

    def new_loop(self, s):
        self.n += 1
        entry = (s.label, self.n)
        self.loops.append(entry)
        return entry

    def st_do(self, s):
        t = self.vars[s.var][0]
        var, line = self.vars[s.var][1], self.line
        if t.kind not in WHOLE or t.rank != 0:
            raise NotCompiled("a do loop whose variable is not a whole number", line)
        for part in (s.lo, s.hi, s.step):
            if part is not None and self.types[id(part)].kind not in WHOLE:
                raise NotCompiled("a do loop with bounds that are not whole numbers", line)
        parts = [self.value(p) if p is not None else None for p in (s.lo, s.hi, s.step)]
        absent = [f"!{v.atom}.has" for v in parts if v is not None and v.t.optional]
        if absent:                                       # all three worked out, then checked, as Boreas does
            self.emit(f"if ({' || '.join(absent)}) rt_fail({line}, {c_string(NULL_LOOP)});")
        atoms = []
        for v in parts:
            if v is None:
                atoms.append("INT64_C(1)")
            elif v.t.optional:
                atoms.append(f"(int64_t){v.atom}.v")
            else:
                atoms.append(self.narrow(v.atom, v.t.kind, "int", line, "") if v.t.kind != "int" else v.atom)
        lo, hi, step = atoms
        label, ident = self.new_loop(s)
        self.emit(f"int64_t lo{ident} = {lo}, hi{ident} = {hi}, st{ident} = {step};")
        self.emit(f"rt_check_step(st{ident}, {line});")
        self.emit(f"int64_t i{ident} = lo{ident};")
        self.emit(f"while (st{ident} > 0 ? i{ident} <= hi{ident} : i{ident} >= hi{ident}) {{")
        self.depth += 1
        self.emit(f"{var} = {self.narrow(f'i{ident}', 'int', t.kind, line, f'line {line % FILE_LINES}')};")
        self.block(s.body)
        self.emit(f"cycle{ident}: ;")
        self.emit(f"i{ident} = i{ident} + st{ident};")
        self.depth -= 1
        self.emit("}")
        self.emit(f"{var} = {self.narrow(f'i{ident}', 'int', t.kind, line, f'line {line % FILE_LINES}')};")    # one step past the range
        self.emit(f"exit{ident}: ;")
        self.loops.pop()

    def st_dowhile(self, s):
        label, ident = self.new_loop(s)
        self.emit("for (;;) {")
        self.depth += 1
        self.emit("{")
        self.depth += 1
        c = self.cond(s.cond)
        self.emit(f"if (!{c}) goto exit{ident};")
        self.depth -= 1
        self.emit("}")
        self.block(s.body)
        self.emit(f"cycle{ident}: ;")
        self.depth -= 1
        self.emit("}")
        self.emit(f"exit{ident}: ;")
        self.loops.pop()

    def loop_for(self, label, what, line):
        if not self.loops:
            raise NotCompiled(f"'{what}' outside a loop", line)
        if label is None:
            return self.loops[-1][1]
        for name, ident in reversed(self.loops):
            if name == label:
                return ident
        raise NotCompiled(f"'{what} {label}'", line)

    def st_exit(self, s):
        self.emit(f"goto exit{self.loop_for(s.label, 'exit', s.line)};")

    def st_cycle(self, s):
        self.emit(f"goto cycle{self.loop_for(s.label, 'cycle', s.line)};")

    def st_return(self, s):
        if self.func is not None and id(self.func) in self.started:         # a module variable's starting value: handed over, not copied
            name = self.vars[self.func.name][1]
            self.emit(f"ret = {name}; memset(&{name}, 0, sizeof {name});")
            self.emit("goto fn_end;")
            return
        if self.func is not None and self.func.ret is not None:
            rt = self.param_type(self.func.ret)
            if rt.kind in COLLECTIONS:
                src = self.coll_value(s.value, rt, f"function {self.func.name}", at="call_line")
                self.emit(f"rt_map_set(&ret, &{src}, {self.line});")
            else:
                self.give_back("ret", rt, self.result_value(s.value, rt))
        for k, name in self.temps:                 # this statement's temporaries, which the jump would skip
            self.emit(f"rt_free_{k}(&{name});")
        self.emit("goto fn_end;")

    def result_value(self, e, rt):
        return self.struct_array(e, rt) if rt.kind == "interface" and rt.rank != 0 else self.value(e)

    def give_back(self, dst, rt, v):
        """Store the value `v` as a result of type `rt` in `dst`, converted as Boreas does (a result that does not fit
        is the caller's error): an array is a copy as the header's type, its shape from the value."""
        saved, self.line = self.line, "call_line"
        if rt.rank != 0 and isrec(rt):                             # an array of structs: each element a copy
            if rt.kind == "interface":
                self.all_held(v.atom, rt.name, f"function {self.func.name}: ")
            self.emit(f"rt_alloc_ra_{rt.name}(&{dst}, {rt.rank}, {self.extents(v)}, {self.line});")
            self.copy_structs(dst, v.atom, rt.name)
        elif rt.rank != 0:
            self.emit(f"rt_like_{rt.kind}(&{dst}, {v.atom}.shape, {v.atom}.rank, {self.line});")
            self.copy_into(dst, rt.kind, v, self.line, f"function {self.func.name}")
        else:
            self.store(dst, self.coerce(v, rt, f"function {self.func.name}"), skind(rt))
        self.line = saved

    def st_returnmany(self, s):
        types = self.multi_types(self.func)
        said_by = f"function {self.func.name}"
        vals = [self.coll_value(v, t, said_by, at="call_line") if t.kind in COLLECTIONS else self.result_value(v, t)
                for v, t in zip(s.values, types)]                 # all of them first, then each converted to its type
        for i, (v, t) in enumerate(zip(vals, types)):
            if t.kind in COLLECTIONS:
                self.emit(f"rt_map_set(&ret.m{i}, &{v}, {self.line});")
                continue
            self.give_back(f"ret.m{i}", t, v)
        for k, name in self.temps:
            self.emit(f"rt_free_{k}(&{name});")
        self.emit("goto fn_end;")

    def st_multiassign(self, s):
        call = s.value
        f = self.unpacked_callee(call)
        nodes = [call.base] + list(call.args) if f is not None else call.args
        f = f or self.fn(call.name)
        if not self.arity_ok(f, len(nodes)):
            raise NotCompiled(f"a call of '{f.name}' with missing arguments", s.line)
        args = self.call_args(f, nodes)
        self.emit(f'rt_call_in({s.line}, {self.callee_label(f)});')
        res = self.tmp(self.res_name(f), f"{self.callee_text(f)}({', '.join(args)})")
        self.emit("rt_call_out();")
        types = self.multi_types(f)
        for i, t in enumerate(types):                             # (freed with the statement's other temporaries)
            if t.rank != 0:
                self.temps.append((akind(t), f"{res}.m{i}"))
            elif t.kind == "string" and not t.optional:
                self.temps.append(("str", f"{res}.m{i}"))
            elif t.kind in COLLECTIONS:
                self.temps.append(("map", f"{res}.m{i}"))
            elif (isrec(t) or t.optional) and self.deep.get(skind(t)):
                self.temps.append((f"rec_{skind(t)}", f"{res}.m{i}"))
        for a, pre, i in self.multi[id(s)]:
            pre.v = V(types[i], f"{res}.m{i}")
            self.st_assign(a)

    def st_stop(self, s):
        if s.code is None:
            self.emit("rt_stop(0);")
        else:
            self.emit(f"rt_stop((int){self.scalar(s.code, 'int')});")

    def st_print(self, s, start=None):
        parts = []
        for a in s.args:
            if self.opt_lits.get(id(a)) == "print" and self.strung(a):          # [v, k]: as a list, with the absent items marked
                kind = self.types[id(a)].kind
                kind = "logical" if kind == "null" else kind             # (nothing but nulls: any kind will do)
                parts.append(("strung", kind, self.strung_items(a, kind)))
                continue
            if self.opt_lits.get(id(a)) == "print":            # [k, 1]: every item worked out (held), then written one by one
                kind = self.types[id(a)].kind
                items = []
                for x in lit_items(a):
                    xt = self.types[id(x)]
                    if xt.kind == "null":
                        items.append((xt, None))
                        continue
                    v = self.raw(x) if xt.optional or kind == "struct" else V(Type(kind), self.scalar(x, kind))
                    if kind == "struct":                       # (a copy: a later item may change what it came from)
                        held = self.tmp(cscalar(v.t), "{0}")
                        if self.deep.get(skind(v.t)):
                            self.temps.append((f"rec_{skind(v.t)}", held))
                        self.store(held, v.atom, skind(v.t))
                        items.append((xt, held))
                        continue
                    items.append((xt, self.tmp(cscalar(v.t), v.atom) if xt.optional or kind != "string" else v.atom))
                parts.append(("optlit", kind, (items, len(a.rows[0]) if isinstance(a, MatrixLit) else 0)))
                continue
            if id(a) in self.nested_gets:                      # get(m, k) of a map of sets or arrays: a copy, or null
                nt = self.nested_type(self.coll_type(a.args[0]).args[1])
                ent = self.got_entry(a)
                res = self.tmp("rt_map", "{0}") if nt.kind == "set" else self.tmp_array(nt.kind, nt.rank)
                if nt.kind == "set":
                    self.temps.append(("map", res))
                self.emit(f"if ({ent}) " + (f"rt_map_copy(&{res}, (const rt_map *){ent}->val.p, {self.line});" if nt.kind == "set" else
                                            f"rt_nested_into_{nt.kind}(&{res}, (const rt_{nt.kind}_arr *){ent}->val.p, {self.line});"))
                parts.append(("got", self.tmp("bool", f"({ent} != NULL)"), V(nt, res)))
                continue
            v = V(self.types[id(a)], self.coll_value(a, self.types[id(a)])) if isinstance(a, CollLit) else self.value(a)
            if v.t.optional:
                parts.append(("rec:" + skind(v.t), 0, v.atom))                    # w_opt__int ... print the value, or null
            elif v.t.kind == "null":
                parts.append(("null", 0, "0"))
            else:
                parts.append(("rec:" + v.t.name if isrec(v.t) else v.t.kind, v.t.rank, v.atom if v.t.rank == 0 else v))
        for kind, rank, atom in parts:                 # a struct with an interface value that has none cannot be printed: before any output
            if kind.startswith("rec:") and self.has_iface[kind[4:]]:
                if rank == 0:
                    self.emit(f"chk_{kind[4:]}({atom}, {self.line});")
                else:
                    k = self.loop_var()
                    self.emit(f"for (int64_t {k} = 0; {k} < {atom.atom}.n; {k}++) chk_{kind[4:]}({atom.atom}.data[{k}], {self.line});")
        if start is not None:
            self.emit(start)
        if s.to is not None:                            # the file is checked once the values are worked out
            self.emit(f"rt_out = rt_file_for_write({self.value(s.to).atom}, {self.line});")
        for i, (kind, rank, atom) in enumerate(parts):
            if i:
                self.emit("rt_write_sep();")
            if kind == "null":
                self.emit('rt_write_str("null");')
            elif kind == "got":
                show = f"rt_write_collection({atom.atom})" if atom.t.kind == "set" else f"rt_write_{atom.t.kind}_arr(&{atom.atom})"
                self.emit(f'if ({rank}) {show}; else rt_write_str("null");')
            elif kind == "strung":
                (vec, has), k = atom, self.loop_var()
                self.emit("fputc('[', rt_out);")
                self.emit(f'for (int64_t {k} = 0; {k} < {vec}.n; {k}++) {{ if ({k}) fputs(", ", rt_out); '
                          f'if ({has}.p[{k}]) {WRITERS[rank]}({vec}.p[{k}]); else rt_write_str("null"); }}')
                self.emit("fputc(']', rt_out);")
            elif kind == "optlit":                     # a matrix literal is written by rows: [[1, 2], [3, 4]]
                items, cols = atom
                if rank == "struct":
                    items = [(xt, None) if xt.kind == "null" else (Type("null"), f"w_{skind(xt)}({held});") for xt, held in items]
                self.emit("fputc('[', rt_out);")
                for n, (xt, held) in enumerate(items):
                    if cols and n % cols == 0:
                        self.emit(f'fputs("{", " if n else ""}[", rt_out);')
                    elif n:
                        self.emit('fputs(", ", rt_out);')
                    if xt.kind == "null":
                        self.emit(held or 'rt_write_str("null");')
                    elif xt.optional:
                        val = f"{held}.v" if rank == "string" else self.cast(f"{held}.v", xt.kind, rank)
                        self.emit(f'if ({held}.has) {WRITERS[rank]}({val}); else rt_write_str("null");')
                    else:
                        self.emit(f"{WRITERS[rank]}({held});")
                    if cols and n % cols == cols - 1:
                        self.emit("fputc(']', rt_out);")
                self.emit("fputc(']', rt_out);")
            elif rank == 0:
                self.emit(f"{'w_' + kind[4:] if kind.startswith('rec:') else WRITERS[kind]}({atom});")
            elif kind.startswith("rec:"):
                self.emit(f"rt_write_ra_{kind[4:]}_arr(&{atom.atom});")
            elif atom.src is None or atom.src == kind:
                self.emit(f"rt_write_{kind}_arr(&{atom.atom});")
            else:                                                     # stored as another kind: convert while writing
                tmp = self.tmp_array(kind, rank)
                self.emit(f"rt_like_{kind}(&{tmp}, {atom.atom}.shape, {atom.atom}.rank, {self.line});")
                k = self.loop_var()
                self.emit(f"for (int64_t {k} = 0; {k} < {tmp}.n; {k}++) {tmp}.data[{k}] = {self.elem(atom, k)};")
                self.emit(f"rt_write_{kind}_arr(&{tmp});")
        if s.newline:
            self.emit("rt_write_nl();")
        elif s.to is None and start is None:                    # `write`: a prompt, or the dots of something that takes long
            self.emit("if (rt_live) fflush(stdout);")
        if s.to is not None:
            self.emit("rt_out = stdout;")

    def st_close(self, s):
        self.emit(f"rt_file_close({self.value(s.file).atom}, {self.line});")

    def st_call(self, s):
        if id(s) in self.seed_calls:
            v = self.value(s.args[0])
            self.emit(f"rt_seed({self.cast(v.atom, v.t.kind, 'int')});")
            return
        if self.is_coll_call(s):
            t, m, mname = self.coll_ref(s.args[0])
            key = self.key_of(s.args[1], t)
            if s.name == "add":
                self.emit(f"rt_map_put(&{m}, {key}, rt_ki(0), {s.line});")
            else:
                self.emit(f'rt_map_remove(&{m}, {key}, "{mname}", {s.line});')
            return
        f, nodes = self.call_target(s)
        if f.ret is not None:
            raise NotCompiled(f"'{s.name}' is a function; use it in an expression", s.line)
        if not self.arity_ok(f, len(nodes)):
            raise NotCompiled(f"a call of '{s.name}' with missing arguments", s.line)
        args = self.call_args(f, nodes)
        after = self.after_call
        self.emit(f'rt_call_in({s.line}, {self.callee_label(f)});')
        self.emit(f"{self.callee_text(f)}({', '.join(args)});")
        self.emit("rt_call_out();")
        for text in after:
            self.emit(text)

    # -- whole functions -------------------------------------------------------------------------------------------
    def declare_vars(self, params, body):
        self.vars = {}
        self.bad_globals = set()
        for name, slot in (self.scope.consts.items() if self.scope is not None else ()):      # module constants and variables
            g = self.global_for(name, slot)
            if g is None:
                self.bad_globals.add(name)
            else:
                self.vars[name] = (g[1], g[0])
        self.outs = set()                                   # out parameters that are single values (they start unassigned)
        self.last_offset = None                             # where the last element of an out struct's array field lies
        self.out_recs = {}                                  # out parameters that are structs: name -> the struct (a flag for each field)
        self.allocs = self.allocs_of(body, None)
        for typ, name, intent in params:
            t = self.param_type(typ)
            access = c_name(name) if (intent == "in" or t.rank > 0) else f"(*{c_name(name)})"
            if t.kind in COLLECTIONS:                       # a map or set always arrives by address
                access = f"(*{c_name(name)})"
            self.vars[name] = (t, access)
            if intent == "out" and t.kind == "struct" and t.rank == 0:
                self.out_recs[name] = t.name
            elif intent == "out" and t.rank == 0 and t.kind not in COLLECTIONS:
                self.outs.add(name)
        seen = set()
        for d in statements_in(body):
            if isinstance(d, Decl) and d.name not in seen:
                seen.add(d.name)
                self.vars[d.name] = (self.decl_type(d), c_name(d.name))
        # what the checks worked out for a procedure (check_body), for the one being written now: some questions are asked again
        self.locals_of_body = {name for _, name, _ in params} | seen
        self.module_colls = {n: t for n, (t, _) in self.vars.items() if n not in self.locals_of_body and t.kind in COLLECTIONS}
        self.vtypes = {n: t for n, (t, _) in self.vars.items() if n in self.locals_of_body or n in self.module_colls}

    def c_params(self, f):
        out = []
        for typ, name, intent in f.params:
            t = self.param_type(typ)
            if t.kind == "proc":
                out.append(f"{t.name} {c_name(name)}")
            elif t.kind in COLLECTIONS:
                out.append(f"rt_map *{c_name(name)}")
            elif t.rank > 0:
                out.append(f"rt_{akind(t)}_arr {c_name(name)}")
            elif intent == "inout":
                out.append(f"{cscalar(t)} *{c_name(name)}")
            elif intent == "out" and t.kind == "struct":
                out.append(f"{cscalar(t)} *{c_name(name)}, uint64_t *set_{name}")
            elif intent == "out":
                out.append(f"{cscalar(t)} *{c_name(name)}, bool *set_{name}")
            else:
                out.append(f"{cscalar(t)} {c_name(name)}")
        return ", ".join(out) or "void"

    def type_copies(self, body):
        """Each select type case and `is` test that names its copy gets a variable of its own, declared at the start of the
        function (so that a jump out of the case cannot skip freeing it)."""
        for n in walk(body):
            if isinstance(n, SelectType):
                subject = self.types[id(n.subject)]
                if subject.kind not in ("interface", "struct"):         # (the program stops there: no case runs)
                    continue
                for c in n.cases:
                    if c.values is None:
                        t = Type(subject.kind, 0, False, subject.name)
                    else:
                        t = Type("interface" if c.values in self.ifaces else "struct", 0, False, c.values)
                    self.new_copy(c, t)
            elif isinstance(n, IsType) and n.var:
                self.new_copy(n, Type("interface" if n.type in self.ifaces else "struct", 0, False, n.type))

    def new_copy(self, node, t):
        self.n += 1
        name = f"sv{self.n}"
        self.tvars[id(node)] = (name, t)
        self.emit(f"r_{t.name} {name} = {{0}};")
        if self.deep[t.name]:
            self.arrays.append((f"rec_{t.name}", name))

    def local_declarations(self, params, body):
        self.type_copies(body)
        self.snaps = {}                                     # each `do ... in` loop's snapshot of what it walks, freed at the end
        for n in walk(body):
            if isinstance(n, DoEach):
                self.n += 1
                name = f"sn{self.n}"
                st = self.types[id(n.source)]
                if st.kind in COLLECTIONS:
                    self.emit(f"rt_snap {name} = {{0}};")
                    self.arrays.append(("snap", name))
                else:
                    self.emit(f"rt_{akind(st)}_arr {name} = {{0}};")
                    self.arrays.append((akind(st), name))
                self.snaps[id(n)] = name
        declared = {name for _, name, _ in params}
        seen = set()
        for d in statements_in(body):
            if isinstance(d, Decl) and d.name not in seen and d.name not in declared:
                seen.add(d.name)
                t = self.vars[d.name][0]
                if t.kind in COLLECTIONS:
                    self.emit(f"rt_map {c_name(d.name)} = {{0}};")
                    self.arrays.append(("map", c_name(d.name)))
                elif t.optional:
                    self.emit(f"{cscalar(t)} {c_name(d.name)} = {{0}};")
                    if self.deep[skind(t)]:
                        self.arrays.append((f"rec_{skind(t)}", c_name(d.name)))
                elif t.kind == "string" and t.rank == 0:
                    self.emit(f"rt_str {c_name(d.name)} = {{0}};")
                    self.arrays.append(("str", c_name(d.name)))
                elif isrec(t) and t.rank == 0 and self.deep[t.name]:
                    self.emit(f"r_{t.name} {c_name(d.name)} = {{0}};")
                    self.arrays.append((f"rec_{t.name}", c_name(d.name)))
                elif t.rank == 0:
                    self.emit(f"{cscalar(t)} {c_name(d.name)};")
                else:
                    self.emit(f"rt_{akind(t)}_arr {c_name(d.name)} = {{0}};")
                    self.arrays.append((akind(t), c_name(d.name)))

    def function(self, f):
        self.func = f
        self.set_scope(f)
        self.declare_vars(f.params, f.body)
        many = self.multi_types(f) if isinstance(f.ret, ResultList) else None
        rt = self.result_type(f) if f.ret and many is None else None
        ctype = self.ret_ctype(f)
        head = f"static {ctype} {self.cnames[id(f)]}({self.c_params(f)})"
        self.lines, self.depth, self.line, self.arrays = [], 1, 0, []
        if many:
            self.emit(f"{ctype} ret = {{0}};")
            for i, t in enumerate(many):
                if isrec(t) and t.rank == 0 and not t.optional:
                    self.emit(f"ret.m{i} = d_{t.name}();")
                elif t.kind in COLLECTIONS:
                    self.emit(f"ret.m{i}.kk = {KEYKINDS[t.args[0]]}; ret.m{i}.vk = {VALKINDS[t.args[1]] if t.kind == 'map' else -1};")
            self.emit("int call_line = rt_call_line;")
        elif rt:
            start = "{0}" if rt.optional or rt.kind in COLLECTIONS or rt.rank != 0 else f"d_{rt.name}()" if isrec(rt) else "{0}" if rt.kind == "string" else self.zero(rt.kind)
            self.emit(f"{ctype} ret = {start};")
            if rt.kind in COLLECTIONS:
                self.emit(f"ret.kk = {KEYKINDS[rt.args[0]]}; ret.vk = {VALKINDS[rt.args[1]] if rt.kind == 'map' else -1};")
            self.emit("int call_line = rt_call_line;")
        self.local_declarations(f.params, f.body)
        for typ, name, intent in f.params:                  # an `out` map or set starts empty
            pt = self.param_type(typ)
            if pt.kind in COLLECTIONS and intent == "out":
                self.emit(f"rt_map_reset({c_name(name)}, {KEYKINDS[pt.args[0]]}, {VALKINDS[pt.args[1]] if pt.kind == 'map' else -1});")
        self.block(f.body)
        if many:
            self.emit(f'rt_fail(call_line, "function {f.name} must return {len(many)} values: return a, b");')
        elif f.ret is not None:
            rname = str(f.ret) if isinstance(f.ret, (MapType, SetType)) or rt.rank != 0 else f.ret if isrec(rt) or f.ret.endswith("?") else self.param_type(f.ret).kind
            self.emit(f'rt_fail(call_line, "function {f.name} must return a {rname}");')
        self.emit("fn_end: ;")
        for k, name in self.arrays:
            self.emit(f"rt_free_{k}(&{name});")
        self.emit("return ret;" if rt or many else "return;")
        return head + ";", "\n".join([head + " {"] + self.lines + ["}"])

    def field_ctype(self, fd):
        t = self.ftype(fd)
        if self.fcoll(fd) is not None:
            return "rt_map"
        if fd.allocatable:                                    # an array the struct owns
            return f"rt_{akind(self.field_type(fd))}_arr"
        return f"r_{t}" if t in self.structs or t in self.ifaces or t.startswith(OPT) else CSCALAR[t]

    def drop_default(self, ft, place):
        """C that frees what rt_alloc gave the element `place` of an array of the struct `ft`, before a copy replaces it."""
        return f"rt_free_rec_{ft}(&{place}); " if self.deep.get(ft) else ""

    def growing(self, e):
        """Is the field `e` (`a.f`, `a.f[i]`) an allocatable array?"""
        bt = self.types.get(id(e.base))
        return bt is not None and bt.kind == "struct" and any(fd.name == e.field and fd.allocatable for fd in self.structs[bt.name].fields)

    def field_shape(self, e):
        """The extents of the array field that `e` (`a.f`, `a.f[i]`) names, or None when it is a single value."""
        for fd in self.structs[self.types[id(e.base)].name].fields:
            if fd.name == e.field:
                return self.shape_of(fd)
        return None

    def struct_block(self, name):
        """The C type of a struct, how it is copied, freed, made with its defaults and printed (`point(x=1.0, y=2.0)`)."""
        r = self.structs[name]
        out = []
        decls = [f"{self.field_ctype(fd)} m_{fd.name}{f'[{max(self.count_of(fd), 1)}]' if fd.dims and not fd.allocatable else ''};"
                 for fd in r.fields]
        out.append("typedef struct { " + " ".join(decls) + f" }} r_{name};")
        if self.deep[name]:                                   # free, copy, and store (copy, then free the old)
            free, copy = [], []
            for fd in r.fields:
                ft = self.ftype(fd)
                own = fd.allocatable or ft == "string" or self.deep.get(ft) or self.fcoll(fd) is not None
                if not own:
                    continue
                m = f"m_{fd.name}"
                if fd.allocatable:                                  # its own array: a copy of the struct has a copy of it
                    ak = akind(self.field_type(fd))
                    one = f"rt_str_new(rt_cs(a.{m}.data[i]), a.{m}.data[i].n, 0)" if ft == "string" else \
                        f"rt_copy_rec_{ft}(a.{m}.data[i])" if self.deep.get(ft) else f"a.{m}.data[i]"
                    free.append(f"rt_free_{ak}(&r->{m});")
                    copy.append(f"memset(&r.{m}, 0, sizeof r.{m}); if (a.{m}.data) {{ rt_alloc_{ak}(&r.{m}, a.{m}.rank, a.{m}.shape[0], "
                                f"a.{m}.shape[1], a.{m}.shape[2], 0); for (int64_t i = 0; i < a.{m}.n; i++) {{ {self.drop_default(ft, f'r.{m}.data[i]')}"
                                f"r.{m}.data[i] = {one}; }} }}")
                elif self.fcoll(fd) is not None:
                    free.append(f"rt_map_free(&r->{m});")
                    copy.append(f"memset(&r.{m}, 0, sizeof r.{m}); rt_map_copy(&r.{m}, &a.{m}, 0);")
                elif ft == "string" and fd.dims:                    # a fixed array of texts: each one its own
                    n = self.count_of(fd)
                    free.append(f"for (int i = 0; i < {n}; i++) rt_free_str(&r->{m}[i]);")
                    copy.append(f"for (int i = 0; i < {n}; i++) r.{m}[i] = rt_str_new(rt_cs(a.{m}[i]), a.{m}[i].n, 0);")
                elif ft == "string":
                    free.append(f"rt_free_str(&r->{m});")
                    copy.append(f"r.{m} = rt_str_new(rt_cs(a.{m}), a.{m}.n, 0);")
                elif fd.dims:
                    n = self.count_of(fd)
                    free.append(f"for (int i = 0; i < {n}; i++) rt_free_rec_{ft}(&r->{m}[i]);")
                    copy.append(f"for (int i = 0; i < {n}; i++) r.{m}[i] = rt_copy_rec_{ft}(a.{m}[i]);")
                else:
                    free.append(f"rt_free_rec_{ft}(&r->{m});")
                    copy.append(f"r.{m} = rt_copy_rec_{ft}(a.{m});")
            out.append(f"static void rt_free_rec_{name}(r_{name} *r) {{ {' '.join(free)} }}")
            out.append(f"static r_{name} rt_copy_rec_{name}(r_{name} a) {{ r_{name} r = a; {' '.join(copy)} return r; }}")
            out.append(f"static void rt_set_rec_{name}(r_{name} *dst, r_{name} src) {{ r_{name} c = rt_copy_rec_{name}(src); "
                       f"rt_free_rec_{name}(dst); *dst = c; }}")
        out.extend(self.array_code(name))
        body = []
        for fd in r.fields:
            m = f"r.m_{fd.name}"
            fc = self.fcoll(fd)
            if fd.allocatable:
                body.append(f"memset(&{m}, 0, sizeof {m});")
                continue
            if fc is not None:
                kk, vk = KEYKINDS[fc.args[0]], VALKINDS[fc.args[1]] if fc.kind == "map" else -1
                body.append(f"memset(&{m}, 0, sizeof {m}); {m}.kk = {kk}; {m}.vk = {vk};")
                continue
            if id(fd) in self.filled:                            # a struct, interface value or text default, or an array of them
                body.extend(self.fill_field("r", fd, self.filled[id(fd)][2]))
                continue
            if self.ftype(fd) in self.structs or self.ftype(fd) in self.ifaces or self.fopt(fd) and fd.init is None:
                value = f"d_{self.ftype(fd)}()"
            elif fd.init is not None:
                value = self.field_default(fd, self.structs, r)
            elif fd.type == "string":
                value = 'rt_str_new("", 0, 0)'
            else:
                value = self.zero(fd.type)
            if fd.dims and isinstance(value, list):
                ct = CSCALAR[fd.type]
                body.append(f"{{ {'const' if fd.type == 'complex' else 'static const'} {ct} init[] = {{{', '.join(value)}}}; for (int i = 0; i < {self.count_of(fd)}; i++) {m}[i] = init[i]; }}")
            elif fd.dims:
                body.append(f"for (int i = 0; i < {self.count_of(fd)}; i++) {m}[i] = {value};")
            else:
                body.append(f"{m} = {value};")
        out.append(f"static r_{name} d_{name}(void) {{ r_{name} r; " + " ".join(body) + " return r; }")
        parts = []
        for i, fd in enumerate(r.fields):
            ft = self.ftype(fd)
            writer = "rt_write_collection" if self.fcoll(fd) is not None else \
                f"w_{ft}" if ft in self.structs or ft in self.ifaces or self.fopt(fd) else WRITERS[ft]
            label = f'rt_write_str({c_string((", " if i else "") + fd.name + "=")});'
            if fd.allocatable:
                ak = akind(self.field_type(fd))
                parts.append(f'{label} if (r.m_{fd.name}.data) rt_write_{ak}_arr(&r.m_{fd.name}); else rt_write_str("not allocated");')
            elif fd.dims and len(fd.dims) > 1:                   # a matrix, by rows
                kind = f"ra_{fd.type}" if fd.type in self.structs or fd.type in self.ifaces else fd.type
                parts.append(f"{label} {{ rt_{kind}_arr v = {self.view_of(f'r.m_{fd.name}', self.shape_of(fd))}; rt_write_{kind}_arr(&v); }}")
            elif fd.dims:
                parts.append(f'{label} rt_write_str("["); for (int i = 0; i < {fd.dims[0].value}; i++) {{ if (i) rt_write_str(", "); '
                             f'{writer}(r.m_{fd.name}[i]); }} rt_write_str("]");')
            else:
                parts.append(f"{label} {writer}(r.m_{fd.name});")
        out.append(f"static void w_{name}(r_{name} r) {{ rt_write_str({c_string(name + '(')}); " + " ".join(parts) + ' rt_write_str(")"); }')
        out.append(f"RT_DEFINE_WRITE(ra_{name}, r_{name}, w_{name})")
        if self.has_iface[name]:
            out.extend(self.unassigned_code(name))
        return out

    def unassigned_code(self, name):
        """For a type that can hold an interface value: `un_<name>` gives the dotted path of the first one that has no value
        yet (as Boreas finds it when asked to print), and `chk_<name>` stops with its message about printing."""
        out = []
        reach = lambda t: t in self.ifaces or self.has_iface.get(t)
        if any(self.fopt(fd) and reach(self.fbase(fd)) for fd in self.structs.get(name, type("", (), {"fields": []})).fields):
            self.refuse(f"an optional field of a struct that can hold an interface value (in '{name}')")
        if name in self.ifaces:
            cases = " ".join(f"case {i + 1}: return un_{r}(&v->u.m_{r}, prefix, out);" for i, r in enumerate(self.members[name]) if self.has_iface[r])
            out.append(f"static const char *un_{name}(const r_{name} *v, const char *prefix, char *out) {{ switch (v->tag) {{ {cases} default: return NULL; }} }}")
            cases = " ".join(f"case {i + 1}: chk_{r}(v->u.m_{r}, line); break;" for i, r in enumerate(self.members[name]) if self.has_iface[r])
            out.append(f"static void chk_{name}(r_{name} v, int line) {{ switch (v.tag) {{ {cases} default: break; }} }}")
            return out
        body = []
        for fd in self.structs[name].fields:
            if not reach(fd.type):
                continue
            n = f"r->m_{fd.name}.n" if fd.allocatable else self.count_of(fd)
            loop = f"for (int64_t i = 0; i < {n}; i++) " if fd.dims else ""
            item = f"r->m_{fd.name}.data[i]" if fd.allocatable else f"r->m_{fd.name}[i]" if fd.dims else f"r->m_{fd.name}"
            one = ""
            if fd.type in self.ifaces:
                one += f'if ({item}.tag == 0) {{ snprintf(out, 256, "%s%s", prefix, "{fd.name}"); return out; }} '
            one += (f'{{ char p[256]; snprintf(p, 256, "%s%s.", prefix, "{fd.name}"); '
                    f'const char *x = un_{fd.type}(&{item}, p, out); if (x) return x; }}')
            body.append(f"{loop}{{ {one} }}")
        out.append(f"static const char *un_{name}(const r_{name} *r, const char *prefix, char *out) {{ {' '.join(body)} return NULL; }}")
        out.append(f'static void chk_{name}(r_{name} r, int line) {{ char out[256]; if (un_{name}(&r, "", out)) '
                   f'rt_fail(line, "cannot print a {name}: its field \'%s\' has no value yet", out); }}')
        return out

    def type_code(self):
        """All the C types: each struct and interface after the types it is made of."""
        out = []
        for n in self.type_order:
            if n.startswith(OPT):
                out.extend(self.optional_block(n[len(OPT):]))
            else:
                out.extend(self.iface_block(n) if n in self.ifaces else self.struct_block(n))
        done = set()
        ifuncs = [f for idef in self.ifaces.values() for f in idef.functions.values()]
        for f in [*all_functions(self), *ifuncs]:              # what a function with several results gives back
            if isinstance(f.ret, ResultList):
                members = " ".join(f"{ctype(t)} m{i};" for i, t in enumerate(self.multi_types(f)))
                if self.res_name(f) not in done:
                    done.add(self.res_name(f))
                    out.append(f"typedef struct {{ {members} }} {self.res_name(f)};")
        for ptype, k in self.procs.items():                    # what a procedure parameter holds: the function and its name
            pf = ProcFn("", ptype)
            if isinstance(pf.ret, ResultList) and self.res_name(pf) not in done:
                done.add(self.res_name(pf))
                out.append("typedef struct { " + " ".join(f"{ctype(t)} m{i};" for i, t in enumerate(self.multi_types(pf))) + f" }} {self.res_name(pf)};")
            out.append(f"typedef struct {{ {self.ret_ctype(pf)} (*fn)({self.c_params(pf)}); const char *name; const char *const *params; }} pt{k};")
        return out

    def optional_block(self, base):
        """The struct of an optional value of type `base` (`has` says whether there is one), how it is copied and freed when the
        value owns text, and how it prints (`null` when absent)."""
        name = OPT + base
        ct = f"r_{base}" if base in self.structs else CSCALAR[base]
        out = [f"typedef struct {{ bool has; {ct} v; }} r_{name};"]
        if self.deep[name]:
            if base == "string":
                free, copy = "rt_free_str(&r->v);", "c.v = rt_str_new(rt_cs(a.v), a.v.n, 0);"
            else:
                free, copy = f"rt_free_rec_{base}(&r->v);", f"c.v = rt_copy_rec_{base}(a.v);"
            out.append(f"static void rt_free_rec_{name}(r_{name} *r) {{ if (r->has) {{ {free} }} r->has = false; }}")
            out.append(f"static r_{name} rt_copy_rec_{name}(r_{name} a) {{ r_{name} c = a; if (a.has) {{ {copy} }} return c; }}")
            out.append(f"static void rt_set_rec_{name}(r_{name} *dst, r_{name} src) {{ r_{name} c = rt_copy_rec_{name}(src); "
                       f"rt_free_rec_{name}(dst); *dst = c; }}")
        writer = f"w_{base}" if base in self.structs else WRITERS[base]
        out.append(f"static r_{name} d_{name}(void) {{ r_{name} r; memset(&r, 0, sizeof r); return r; }}")
        out.append(f'static void w_{name}(r_{name} o) {{ if (o.has) {writer}(o.v); else rt_write_str("null"); }}')
        return out

    def iface_block(self, name):
        """The struct of an interface (a tag, 0 for nothing assigned yet, and a union of the structs that fit it), how it is
        copied, freed and printed, and its arrays."""
        types = []
        members = self.members[name]
        union = " ".join(f"r_{r} m_{r};" for r in members)
        types.append(f"typedef struct {{ int tag; union {{ {union or 'char none;'} }} u; }} r_{name};")
        deep = [(i + 1, r) for i, r in enumerate(members) if self.deep[r]]
        free = " ".join(f"case {i}: rt_free_rec_{r}(&r->u.m_{r}); break;" for i, r in deep)
        copy = " ".join(f"case {i}: c.u.m_{r} = rt_copy_rec_{r}(a.u.m_{r}); break;" for i, r in deep)
        types.append(f"static void rt_free_rec_{name}(r_{name} *r) {{ switch (r->tag) {{ {free} default: break; }} r->tag = 0; }}")
        types.append(f"static r_{name} rt_copy_rec_{name}(r_{name} a) {{ r_{name} c = a; switch (a.tag) {{ {copy} default: break; }} return c; }}")
        types.append(f"static void rt_set_rec_{name}(r_{name} *dst, r_{name} src) {{ r_{name} c = rt_copy_rec_{name}(src); "
                     f"rt_free_rec_{name}(dst); *dst = c; }}")
        types.append(f"static r_{name} d_{name}(void) {{ r_{name} r; memset(&r, 0, sizeof r); return r; }}")
        shown = " ".join(f"case {i + 1}: w_{r}(v.u.m_{r}); break;" for i, r in enumerate(members))
        types.append(f'static void w_{name}(r_{name} v) {{ switch (v.tag) {{ {shown} default: rt_write_str("None"); }} }}')
        types.extend(self.array_code(name))
        types.append(f"RT_DEFINE_WRITE(ra_{name}, r_{name}, w_{name})")
        types.extend(self.unassigned_code(name))
        return types

    def interface_code(self):
        """For each function an interface lists, the function that looks at the tag and calls the function of the struct held.
        Returns (the prototypes, the dispatching functions)."""
        protos, bodies = [], []
        for name, idef in self.ifaces.items():
            members = self.members[name]
            for fname, f in idef.functions.items():
                rt = f.ret is not None
                head = f"static {self.ret_ctype(f)} {self.cnames[id(f)]}({self.c_params(f)})"
                protos.append(head + ";")
                self_p = f.params[0]
                inout = self_p[2] != "in"
                rest = []
                for typ, pname, intent in f.params[1:]:
                    rest.append(c_name(pname) + (f", set_{pname}" if intent == "out" else ""))
                cases = []
                for i, r in enumerate(members):
                    me = f"&{c_name(self_p[1])}->u.m_{r}" if inout else f"{c_name(self_p[1])}.u.m_{r}"
                    call = f"f_{r}__{fname}({', '.join([me] + rest)})"
                    cases.append(f"case {i + 1}: {'return ' if rt else ''}{call};{'' if rt else ' return;'}")
                tag = f"{c_name(self_p[1])}->tag" if inout else f"{c_name(self_p[1])}.tag"
                bodies.append(head + " {\n    switch (" + tag + ") {\n        " + "\n        ".join(cases) + "\n    }\n    abort();\n}")
        return protos, bodies

    def array_code(self, name):
        """The array of a struct or interface `name`: elements start as `d_<name>()`, and are freed one by one if they own anything."""
        out = []
        free = f"for (int64_t i = 0; i < a->n; i++) rt_free_rec_{name}(&a->data[i]); " if self.deep[name] else ""
        out.append(f"typedef struct {{ r_{name} *data; int64_t shape[3]; int rank; int64_t n; }} rt_ra_{name}_arr;")
        out.append(f"static inline void rt_free_ra_{name}(rt_ra_{name}_arr *a) {{ {free}free(a->data); a->data = NULL; a->n = 0; }}")
        out.append(f"static r_{name} d_{name}(void);")
        out.append(f"static void rt_alloc_ra_{name}(rt_ra_{name}_arr *a, int rank, int64_t d0, int64_t d1, int64_t d2, int line) {{")
        out.append('    if (d0 < 0 || d1 < 0 || d2 < 0) rt_fail(line, "array dimensions must be non-negative integers");')
        out.append(f"    rt_free_ra_{name}(a);")
        out.append("    a->rank = rank; a->shape[0] = d0; a->shape[1] = d1; a->shape[2] = d2; a->n = d0 * d1 * d2;")
        out.append(f"    a->data = (r_{name} *)calloc(a->n ? (size_t)a->n : 1, sizeof(r_{name}));")
        out.append('    if (!a->data) rt_fail(line, "out of memory");')
        out.append(f"    for (int64_t i = 0; i < a->n; i++) a->data[i] = d_{name}();")
        out.append("}")
        out.append(f"static inline void rt_push_ra_{name}(rt_ra_{name}_arr *a, r_{name} x, int line) {{")       # (room for 1, 2, 4, 8 ... elements)
        out.append(f"    if (a->n && !(a->n & (a->n - 1))) {{ r_{name} *q = (r_{name} *)realloc(a->data, (size_t)a->n * 2 * sizeof *q); "
                   'if (!q) rt_fail(line, "out of memory"); a->data = q; }')
        out.append("    a->data[a->n++] = x; a->shape[0] = a->n;")
        out.append("}")
        return out

    def program(self):
        self.check()
        self.checked = True
        protos, defs = [], []
        for f in all_functions(self):
            proto, text = self.function(f)
            protos.append(proto)
            defs.append(text)
        self.func = None
        prog = self.unit.program
        self.set_scope(None)
        self.lines, self.depth, self.line, self.arrays = [], 1, 0, []
        self.declare_vars([], prog.body)
        self.local_declarations([], prog.body)
        self.block(prog.body)
        self.emit("fn_end: ;")
        self.emit("fflush(stdout);")
        self.emit("return 0;")
        inits = [f"    {self.global_init(g)}" for g in self.globals.values() if g is not None]
        for s in self.linked.starters:                          # (the function's result is the variable's own from here on)
            inits.append(f"    {self.global_for(s.decl.name, s.slot)[0]} = {self.cnames[id(s.func)]}();")
        main = ["static int __attribute__((noinline)) rt_program(void) {           /* (part of main, it would be on main's own stack) */"] + inits + self.lines + ["}", "",
                "int main(int argc, char **argv) {", "    rt_argc = argc; rt_argv = argv; rt_out = stdout; rt_begin();", "    return rt_run(rt_program);", "}"]
        runtime = open(os.path.join(HERE, "cruntime.h")).read()
        flags = []
        if self.release:
            flags.append("#define BOREAS_RELEASE 1")
        if self.unit.ieee:
            flags.append("#define BOREAS_IEEE 1")
        if self.unit.files:
            flags.append(f"#define BOREAS_FILE_LINES {FILE_LINES}")
            flags.append(f"#define BOREAS_FILES {', '.join(c_string(name) for name in self.unit.files)}")
        if sys.version_info < (3, 12):                      # math.hypot's algorithm is the older one there
            flags.append("#define BOREAS_PY_HYPOT_OLD 1")
        iprotos, ibodies = self.interface_code()
        return "\n".join(["/* generated by `boreas emit-c`: do not edit */"] + flags + [runtime] + self.type_code() + self.globals_code() + protos
                         + iprotos + ibodies + [""] + defs + [""] + main) + "\n"


def compile_unit(unit, linked, release=False):
    try:
        return Compiler(unit, linked, release).program()
    except NotCompiled:
        raise
    except Exception as err:             # a program the compiler cannot make sense of is refused like any other (BOREAS_DEBUG shows why)
        if os.environ.get("BOREAS_DEBUG"):
            raise
        raise NotCompiled(f"an internal error of the compiler ({type(err).__name__}: {err})") from None


def find_compiler():
    for name in (os.environ.get("CC"), "cc", "clang", "gcc"):
        if name and shutil.which(name):
            return name
    return None


_CLANG = {}


def is_clang(cc):
    """Whether the C compiler `cc` is clang (Apple's cc is)."""
    if cc not in _CLANG:
        try:
            r = subprocess.run([cc, "--version"], capture_output=True, text=True, stdin=subprocess.DEVNULL)
            _CLANG[cc] = "clang" in r.stdout
        except OSError:
            _CLANG[cc] = False
    return _CLANG[cc]


def lit_items(e):
    """The items of an array or matrix literal, in reading order."""
    return list(e.items) if isinstance(e, ArrayLit) else [x for row in e.rows for x in row]


def opened(items):
    """The items of an array literal, with what a generator gives in its place."""
    return [y for x in items for y in (opened(x.body) if isinstance(x, Gen) else [x])]


def absent_ok(t):
    """An item of an array literal that may have no value: an optional one, or `null` written there."""
    return t is not None and (t.optional or t.kind == "null")


def c_flags(cc=None):
    """The flags the C of a program is compiled with (the results depend on them)."""
    # -fno-builtin-sinf ...: the single-precision library functions must run at run time. A compiler
    # that knows sinf may work a constant argument out itself, correctly rounded, where the C library is a bit off now and then.
    # Warnings are off, but what GCC refuses even with -w is an error on clang too, or a mistake in the generated C would pass
    # on a Mac and fail elsewhere: a pointer or function pointer of the wrong type, an int made from a pointer, a call to an
    # undeclared function, implicit int, and a return with or without a value that does not fit the function. Clang's -w
    # would let the first through, and -Wno-everything all of them, so each is named.
    cc = cc or find_compiler()
    quiet = ["-w"]
    if cc and is_clang(cc):
        quiet = ["-Wno-everything", *(f"-Werror={name}" for name in (
            "incompatible-pointer-types", "incompatible-function-pointer-types", "int-conversion",
            "implicit-function-declaration", "implicit-int", "return-mismatch"))]
    return ["-O2", "-std=gnu11", "-ffp-contract=off", "-fwrapv", *quiet,
            *(f"-fno-builtin-{name}" for name in (*SINGLE_LIBM.values(), "powf"))]


def build(src_c, output, release=False, keep=False):
    """Compile the C text to the executable `output`; returns None, or the compiler's complaint."""
    cc = find_compiler()
    if cc is None:
        return "no C compiler found (set CC, or install cc, clang or gcc)"
    flags = c_flags(cc)
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "prog.c")
        with open(path, "w") as f:
            f.write(src_c)
        if keep:
            shutil.copy(path, output + ".c")
        r = subprocess.run([cc, *flags, "-o", output, path, "-lm", "-pthread"], capture_output=True, text=True)
    return None if r.returncode == 0 else r.stderr.strip() or "the C compiler failed"
