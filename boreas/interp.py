import math
import os
from dataclasses import replace
import cmath
import operator
import random
import inspect
import re
import sys
import threading
from itertools import product
from .lexer import LangError
from .effects import mark_problem
from .hints import name_hint
from .printer import expr as expr_text
from .parser import *
from .tree import walk
from .kinds import *
from . import kinds
from .kinds import _F32


class MultiValue(tuple):
    """What a function with several results gives back. Only an unpacking statement may receive one."""


class Evaluated:
    """An expression whose value is already known: one result of an unpacking, assigned like any value."""
    __slots__ = ("value",)

    def __init__(self, value):
        self.value = value


class _Stop(Exception):
    def __init__(self, code): self.code = code
class _Return(Exception):
    def __init__(self, value): self.value = value
class _Exit(Exception):
    def __init__(self, label=None):
        self.label = label          # None: the innermost loop
class _Cycle(Exception):
    def __init__(self, label=None):
        self.label = label


def _mine(e, loop):
    """Does this exit/cycle target `loop`? Otherwise the loop lets it pass outwards."""
    return e.label is None or e.label == loop.label
class _Break(Exception): pass


COMPARE = {"==": operator.eq, "/=": operator.ne, "<": operator.lt, "<=": operator.le,
           ">": operator.gt, ">=": operator.ge}


FAST_INT = {"+": operator.add, "-": operator.sub, "*": operator.mul, "/": int_div,
            "==": operator.eq, "/=": operator.ne, "<": operator.lt, "<=": operator.le,
            ">": operator.gt, ">=": operator.ge}
FAST_FLOAT = {"+": operator.add, "-": operator.sub, "*": operator.mul, "/": operator.truediv,
              "==": operator.eq, "/=": operator.ne, "<": operator.lt, "<=": operator.le,
              ">": operator.gt, ">=": operator.ge}


SINGLE_LITERALS = {}                    # literal value -> the real32 it becomes next to a real32 (a few per program)


def single_literal(x):
    r = SINGLE_LITERALS[x] = Real32(round32(x))
    return r


def _is_real32(v):
    return type(v) is Real32 or (type(v) is Array and bool(v.data) and type(v.data[0]) is Real32)


def _is_int32(v):
    return type(v) is Int32 or (type(v) is Array and bool(v.data) and type(v.data[0]) is Int32)


NARROW_CLASSES = (Int8, Int16, Int32)          # narrowest first


def _narrow_int(v):
    """The class of an int8, int16 or int32 value (or array of them), or None: a whole-number literal next to it takes
    that width, if it fits."""
    t = type(v.data[0]) if type(v) is Array and v.data else type(v)
    return t if t in NARROW_CLASSES else None


def _fits(cls, n):
    lo, hi = INT_RANGE[TYPE_NAMES[cls]]
    return lo <= n <= hi


def _is_literal(e):
    return type(e) is Num or (type(e) is Unary and type(e.operand) is Num)


class _Null:
    """The absent value of an optional (`T?`) variable."""
    def __repr__(self): return "null"
    def copy(self): return self


NULL = _Null()


def base_type(t):
    """`integer` for `integer?`; a map or set type (not a string) is left as it is."""
    return t[:-1] if isinstance(t, str) and t.endswith("?") else t


class FileHandle:
    """An open (or never opened, or closed) text file. Reading goes through a LineInput."""
    def __init__(self, name=None, mode=None, fh=None):
        self.name, self.mode, self.fh = name, mode, fh
        self.lines = LineInput(fh) if mode == "read" else None

    @property
    def is_open(self):
        return self.fh is not None

    def copy(self):
        return self                                   # a file value is a handle: copies share the file

    def close(self):
        if self.fh is not None:
            self.fh.close()
            self.fh = None

    def __str__(self):
        return f"file({self.name})" if self.name else "file(unopened)"


UNOPENED = FileHandle()
OPEN_MODES = {"read": "r", "write": "w", "append": "a"}


class IfaceType(str):
    """The type of a variable, parameter or result declared with an interface: its name (so it still compares
    equal to the written type), carrying the interface so that a value can be checked against it."""
    def __new__(cls, name, idef):
        obj = str.__new__(cls, name)
        obj.idef = idef
        return obj


def signature_text(f, name):
    """`function(real) -> real` for a function a record or interface has (self left out)."""
    modes = ("" if f.params[0][2] == "in" else f"{f.params[0][2]} self; ")
    rest = ", ".join(("" if i == "in" else i + " ") + str(t) for t, _, i in f.params[1:])
    return f"{'subroutine' if f.is_sub else 'function'} {name}({modes}{rest})" + (f" -> {f.ret}" if f.ret else "")


def conformance(rdef, idef):
    """What keeps `rdef` (a record) from being used as `idef` (an interface): a list of problems, empty if it fits.
    The signatures must match without `self`; a record may have more functions than the interface lists.
    The answer is kept on the record, together with the interface, so a freed interface's id is never reused."""
    cache = rdef.__dict__.setdefault("_fits", {})
    hit = cache.get(id(idef))
    if hit is None or hit[0] is not idef:
        problems = []
        for name, want in idef.functions.items():
            have = rdef.functions.get(name)
            if have is None:
                problems.append(f"it has no function '{name}'")
            elif (have.is_sub != want.is_sub or have.ret != want.ret or len(have.params) != len(want.params)
                  or have.params[0][2] != want.params[0][2]
                  or any(h[0] != w[0] or h[2] != w[2] for h, w in zip(have.params[1:], want.params[1:]))):
                problems.append(f"its '{name}' is {signature_text(have, name)}, but {idef.name} needs "
                                f"{signature_text(want, name)}")
        hit = cache[id(idef)] = (idef, problems)
    return hit[1]


NOT_A_METHOD = object()          # method_value: the receiver has no function of that name


def type_of(v):
    name = TYPE_NAMES.get(type(v))
    if name is not None: return name
    if isinstance(v, FileHandle): return "file"
    if isinstance(v, Array): return "array"
    if isinstance(v, MapValue): return "map"
    if isinstance(v, SetValue): return "set"
    if isinstance(v, Record): return v.rdef.name
    if v is NULL: return "null"
    return "?"


def coerce(typ, value, what):
    """Assignment rules. Integers go into any integer width if the value fits, integers and
    smaller reals widen to a real, and a real64 rounds into a real32; everything else must match.
    Only an optional type (`integer?`) can hold null."""
    if isinstance(typ, IfaceType):
        if not isinstance(value, Record):
            raise LangError(f"{what}: cannot assign {type_of(value)} to {typ}")
        problems = conformance(value.rdef, typ.idef)
        if problems:
            raise LangError(f"{what}: {value.rdef.name} cannot be used as {typ}: {problems[0]}")
        return value.copy()
    if isinstance(typ, (MapType, SetType)):
        return collection_check(typ, value, what)
    got = type_of(value)
    if got == typ:
        return value.copy() if isinstance(value, Record) else value
    if typ in INT_RANGE:
        if got in INT_RANGE:
            return make_int(typ, value, what)
    elif typ == "real":
        if got in INT_RANGE or got == "real32":
            return float(value)
    elif typ == "real32":
        if got in INT_RANGE or got == "real":
            return Real32(round32(float(value)))
    elif typ == "complex":
        if got in INT_RANGE or got in ("real", "real32"):
            return complex(value)
    if typ[-1] == "?":                           # an optional type also takes null
        return NULL if value is NULL else coerce(typ[:-1], value, what)
    if value is NULL:
        raise LangError(f"{what}: cannot assign null to {typ} (declare it '{typ}?' to allow null)")
    raise LangError(f"{what}: cannot assign {got} to {typ}")


def describe_array_type(typ):
    """'integer[,]' -> 'a 2-dimensional integer array'."""
    return f"a {typ.count(',') + 1}-dimensional {typ[:typ.index('[')]} array"


def fmt_shape(shape):
    return "(" + ", ".join(str(n) for n in shape) + ")"


# --- Records -----------------------------------------------------------
class Record:
    """A value of a record type. `fields` maps a field name to a variable slot
    [type, value, is_array, intent] (a field's intent is always None; whether it may be
    written is decided by the variable the record lives in)."""

    def __init__(self, rdef, fields):
        self.rdef, self.fields = rdef, fields

    def copy(self):
        return Record(self.rdef, {n: [t, v.copy() if isinstance(v, (Record, Array, MapValue, SetValue)) else v, ia, None]
                                  for n, (t, v, ia, _) in self.fields.items()})

    def first_unassigned(self, prefix="", interfaces=True):
        """The dotted path of the first scalar field that holds no value yet, else None. With `interfaces` false a
        field of an interface type may stay unassigned (it can be left empty in an `out` record)."""
        for n, (t, v, _, _) in self.fields.items():
            if not interfaces and isinstance(t, IfaceType):
                continue
            for sub in (v.data if isinstance(v, Array) else [v]):
                if isinstance(sub, Record):
                    found = sub.first_unassigned(f"{prefix}{n}.", interfaces)
                    if found:
                        return found
                elif sub is None:
                    return prefix + n
        return None


class Ref(tuple):
    """(slot, subs, name) plus where it lives: the variable `root` it is inside of, the
    subscripts `rsubs` of that variable if it is an array, and the field names `fpath`."""
    def __new__(cls, slot, subs, name, root=None, rsubs=None, fpath=()):
        r = super().__new__(cls, (slot, subs, name))
        r.root = slot if root is None else root
        r.rsubs = subs if root is None else rsubs
        r.fpath = fpath
        return r


def aliased(a, b):
    """Could two references touch the same storage?"""
    if a.root is not b.root or not overlaps(a.rsubs, b.rsubs):
        return False
    n = min(len(a.fpath), len(b.fpath))
    if a.fpath[:n] != b.fpath[:n]:
        return False                                # different fields of the same record
    for x, y in ((a, b), (b, a)):                   # r.m["a"] next to r.m["b"][1]: entries of one map with different keys
        if len(y.fpath) > n and isinstance(x[1], MapKey) and isinstance(y.fpath[n], tuple) and y.fpath[n] != ("key", x[1].key):
            return False
    return len(a.fpath) != len(b.fpath) or overlaps(a[1], b[1])


# --- Arrays ------------------------------------------------------------
class MapValue:
    """A map's contents. A dict keeps the order the keys were added in, so a program prints the same thing
    every run. It is copied when assigned (value semantics, like an array)."""
    __slots__ = ("keytype", "valtype", "data", "loose")

    def __init__(self, keytype, valtype, data=None, loose=False):
        self.keytype, self.valtype, self.data = keytype, valtype, {} if data is None else data
        self.loose = loose                       # a literal that has not met its declared type yet

    def copy(self):
        if isinstance(self.valtype, (SetType, ArrayOf)):          # the values are collections or arrays: copy them too
            return MapValue(self.keytype, self.valtype, {k: x.copy() for k, x in self.data.items()})
        return MapValue(self.keytype, self.valtype, dict(self.data))


class SetValue:
    """A set's members, in the order they were added (a dict with no values)."""
    __slots__ = ("elemtype", "data", "loose")

    def __init__(self, elemtype, data=None, loose=False):
        self.elemtype, self.data = elemtype, {} if data is None else data
        self.loose = loose

    def copy(self):
        return SetValue(self.elemtype, dict(self.data))


def adapt_literal(typ, v, what):
    """A map or set literal taken as the collection type `typ`: its keys and values are checked and converted
    the way an assignment would. `{}` fits either kind, being empty."""
    if isinstance(typ, MapType):
        if isinstance(v, SetValue) and v.data:
            raise LangError(f"{what}: expected a {typ}, got a set literal; a map is written {{key: value}}")
        out = MapValue(typ.key, typ.value)
        for k, x in v.data.items():
            k = check_key(typ.key, k, f"{what}: the map literal")
            out.data[k] = store_value(typ.value, x, f"{what}: a value of the map literal")
        return out
    if isinstance(v, MapValue) and v.data:
        raise LangError(f"{what}: expected a {typ}, got a map literal; a set is written {{a, b}}")
    out = SetValue(typ.elem)
    for k in v.data:
        k = check_key(typ.elem, k, f"{what}: the set literal", "members")
        out.data[k] = None
    return out


def collection_type(v):
    return MapType(v.keytype, v.valtype) if isinstance(v, MapValue) else SetType(v.elemtype)


def collection_equal(a, b):
    """`a == b` for maps and sets: the same kind, the same declared types, and the same contents. The order
    the entries were added in does not matter. A set or array value inside a map is compared the same way."""
    if isinstance(a, (MapValue, SetValue)) and isinstance(b, (MapValue, SetValue)) and a.loose != b.loose:                             # a literal is read as the type of the other side
        if a.loose:
            a = adapt_literal(collection_type(b), a, "comparison")
        else:
            b = adapt_literal(collection_type(a), b, "comparison")
    if isinstance(a, MapValue) and isinstance(b, MapValue):
        if (a.keytype, a.valtype) != (b.keytype, b.valtype):
            raise LangError(f"cannot compare {article_for(type_of(a))} with {article_for(type_of(b))}: their types differ")
        if a.data.keys() != b.data.keys():
            return False
        return all(value_equal(x, b.data[k]) for k, x in a.data.items())
    if isinstance(a, SetValue) and isinstance(b, SetValue):
        if a.elemtype != b.elemtype:
            raise LangError(f"cannot compare {article_for(type_of(a))} with {article_for(type_of(b))}: their types differ")
        return a.data.keys() == b.data.keys()
    raise LangError(f"cannot compare {article_for(type_of(a))} with {article_for(type_of(b))}")


def value_equal(x, y):
    if isinstance(x, (MapValue, SetValue)):
        return collection_equal(x, y)
    if isinstance(x, Array):
        # element by element: Python's list `==` would let a NaN equal itself when it is the same object (a copy of the
        # map), and Boreas keeps the IEEE rule everywhere: a NaN is never equal to anything, itself included
        return x.shape == y.shape and all(p == q for p, q in zip(x.data, y.data))
    return x == y


class MapKey:
    """The subscript of one map entry: `age["ann"]`. It remembers its line for a missing-key error."""
    __slots__ = ("key", "line")

    def __init__(self, key, line=None):
        self.key, self.line = key, line


def collection_check(typ, v, what):
    """`v` itself, if it is a collection of the type `typ`; else an error. A literal is checked and converted."""
    if isinstance(v, (MapValue, SetValue)) and v.loose:
        return adapt_literal(typ, v, what)
    same = (isinstance(typ, MapType) and isinstance(v, MapValue) and (v.keytype, v.valtype) == (typ.key, typ.value)) \
        or (isinstance(typ, SetType) and isinstance(v, SetValue) and v.elemtype == typ.elem)
    if not same:
        got = f"a map[{v.keytype}, {v.valtype}]" if isinstance(v, MapValue) else \
            f"a set[{v.elemtype}]" if isinstance(v, SetValue) else f"a {type_of(v)}"
        raise LangError(f"{what}: expected a {typ}, got {got}")
    return v


def store_value(typ, v, what):
    """What a map keeps when `v` is stored as a value of type `typ`: a single value as `coerce` makes it, or a
    private copy of a set or an array (the map owns its values, so changing the original later leaves it alone)."""
    if isinstance(typ, SetType):
        return collection_check(typ, v, what).copy()
    if isinstance(typ, ArrayOf):
        if not isinstance(v, Array):
            raise LangError(f"{what}: expected {article_for(typ)}, got {article_for(type_of(v))}")
        if v.rank != typ.rank:
            raise LangError(f"{what}: expected {article_for(typ)}, got {describe_array_type(f'{type_of(v.data[0]) if v.data else typ.elem}[{chr(44) * (v.rank - 1)}]')}")
        return Array(v.shape, [coerce(typ.elem, x, what) for x in v.data])
    return coerce(typ, v, what)


def article_for(typ):
    text = str(typ)
    if isinstance(typ, ArrayOf):
        return describe_array_type(text)
    return ("an " if text[0] in "aeiou" else "a ") + text


def check_key(kind, key, who, noun="keys"):
    """A key or member of the right type (integer or string); a bool is not an integer. A whole number becomes one of the
    declared width, if it fits."""
    ok = isinstance(key, str) if kind == "string" else isinstance(key, int) and not isinstance(key, bool)
    if not ok:
        raise LangError(f"{who} has {kind} {noun}, got {type_of(key)}")
    return key if kind == "string" or type(key) is INT_CLASS[kind] else make_int(kind, key, who)


class Array:
    """An N-dimensional array stored flat in column-major order, like Fortran:
    the first subscript varies fastest. Subscripts are 1-based."""

    def __init__(self, shape, data):
        self.shape = tuple(int(n) for n in shape)           # plain ints, even when the extents came from int32 values
        self.data = data

    @property
    def rank(self):
        return len(self.shape)

    def copy(self):
        return Array(self.shape, [x.copy() if isinstance(x, Record) else x for x in self.data])

    def strides(self):
        out, s = [], 1
        for n in self.shape:
            out.append(s)
            s *= n
        return out

    def section(self, subs):
        """`subs` has one entry per dimension: an int, an inclusive (lo, hi), or (lo, hi, step).
        Returns (flat positions in column-major order, shape of the result);
        integer subscripts drop their dimension."""
        lists = [[s] if isinstance(s, int) else list(indices(s)) for s in subs]
        strides = self.strides()
        positions = [
            sum((c - 1) * st for c, st in zip(reversed(combo), strides))
            for combo in product(*reversed(lists))     # first dimension varies fastest
        ]
        shape = [len(l) for s, l in zip(subs, lists) if not isinstance(s, int)]
        return positions, shape


def _need_array(name, a, rank=None):
    if not isinstance(a, Array):
        raise LangError(f"{name}() needs an array, got {type_of(a)}")
    if rank is not None and a.rank not in rank:
        raise LangError(f"{name}() needs a rank-{' or '.join(map(str, rank))} array, got rank {a.rank}")
    return a


def _need_collection(name, c, only=None):
    wanted = {"map": MapValue, "set": SetValue}.get(only, (MapValue, SetValue))
    if not isinstance(c, wanted):
        raise LangError(f"{name}() needs {'a ' + only if only else 'a map or a set'}, got {type_of(c)}")
    return c


def _key_kind(c):
    return c.keytype if isinstance(c, MapValue) else c.elemtype


def _has(c, k):
    """Is `k` a key of the map, or a member of the set?"""
    _need_collection("has", c)
    return check_key(_key_kind(c), k, "a map" if isinstance(c, MapValue) else "a set",
                     "keys" if isinstance(c, MapValue) else "members") in c.data


def _get(m, k):
    """The value for key `k`, or null when there is none: `get(age, "bob") ?? 0`."""
    _need_collection("get", m, "map")
    k = check_key(m.keytype, k, "the map")
    return m.data[k] if k in m.data else NULL


def _keys(c):
    """The keys of a map, or the members of a set, as an array in the order they were added."""
    _need_collection("keys", c)
    return Array((len(c.data),), list(c.data))


def _values(m):
    """The values of a map as an array, in the same order as keys(m)."""
    _need_collection("values", m, "map")
    if isinstance(m.valtype, (SetType, ArrayOf)):
        raise LangError(f"values() gives an array of single values, but this map's values are "
                        f"{'sets' if isinstance(m.valtype, SetType) else 'arrays'}; "
                        f"loop with do k in keys(m), or read one entry at a time")
    return Array((len(m.data),), list(m.data.values()))


def _size(a, dim=None):
    if isinstance(a, (MapValue, SetValue)):
        if dim is not None:
            raise LangError("size(): a map or a set has no dimensions to pick")
        return len(a.data)
    _need_array("size", a)
    if dim is None:
        return len(a.data)
    if isinstance(dim, bool) or not isinstance(dim, int) or not 1 <= dim <= a.rank:
        raise LangError(f"size(): dimension must be 1..{a.rank}")
    return a.shape[dim - 1]


def _shape(a):
    _need_array("shape", a)
    return Array((a.rank,), list(a.shape))


def _reshape(src, shp):
    _need_array("reshape", src)
    _need_array("reshape", shp, rank=(1,))
    if not all(isinstance(n, int) and n >= 0 for n in shp.data):
        raise LangError("reshape(): shape must be non-negative integers")
    if math.prod(shp.data) != len(src.data):
        raise LangError(f"reshape(): {len(src.data)} elements cannot fill shape {fmt_shape(shp.data)}")
    return Array(shp.data, list(src.data))


def located(err, line):
    """The error `err`, saying that it happened on `line` when it does not say where yet."""
    if not line or str(err).startswith("line "):
        return err
    found = LangError(f"line {line}: {err}")
    found.col = err.col
    return found


def _plain_sum(values):
    """The sum, added one at a time from the left starting at 0, as Fortran adds. (Python's own sum() of floats changed in
    3.12 to a compensated sum, so it would print different last digits on different Pythons.)"""
    total = 0
    for x in values:
        total = total + x
        if type(x) is Real32:                  # single precision: every addition is rounded to single, as in Fortran
            total = Real32(round32(total))
    return total


def _plain_product(values):
    """The product, multiplied one at a time from the left starting at 1 (every step rounded for real32 values)."""
    total = 1
    for x in values:
        total = total * x
        if type(x) is Real32:
            total = Real32(round32(total))
    return total


def _times(x, y):
    """x * y for dot_product and matmul: two real32 values give a rounded real32 product, as Fortran has it."""
    r = x * y
    if type(x) is Real32 and type(y) is Real32:
        return Real32(round32(r))
    return r


def _matmul(a, b):
    _need_array("matmul", a, rank=(1, 2))
    _need_array("matmul", b, rank=(1, 2))
    ar = a.shape if a.rank == 2 else (1, a.shape[0])      # a vector on the left is a row
    br = b.shape if b.rank == 2 else (b.shape[0], 1)      # on the right, a column
    if ar[1] != br[0]:
        raise LangError(f"matmul(): inner dimensions differ ({ar[1]} vs {br[0]})")
    n, k, m = ar[0], ar[1], br[1]
    out = [0] * (n * m)
    for j in range(m):
        for i in range(n):
            out[i + j * n] = _plain_sum(_times(a.data[i + t * n], b.data[t + j * k]) for t in range(k))
    shape = (n, m) if a.rank == 2 and b.rank == 2 else (n,) if a.rank == 2 else (m,)
    return Array(shape, out)


def _transpose(a):
    _need_array("transpose", a, rank=(2,))
    r, c = a.shape
    out = [None] * (r * c)
    for j in range(c):
        for i in range(r):
            out[j + i * c] = a.data[i + j * r]
    return Array((c, r), out)


def _cshift(a, shift, dim=1):
    """Circular shift, Fortran's way: result[i] = a[i + shift], wrapping around the ends. A positive shift
    moves the elements toward the start."""
    _need_array("cshift", a, rank=(1, 2))
    if not isinstance(shift, int) or isinstance(shift, bool):
        raise LangError(f"cshift(): the shift must be an integer, got {type_of(shift)}")
    if not isinstance(dim, int) or isinstance(dim, bool) or not 1 <= dim <= a.rank:
        raise LangError(f"cshift(): dimension must be 1..{a.rank}")
    n = a.shape[dim - 1]
    if n == 0:
        return a.copy()
    stride = a.strides()[dim - 1]
    out = []
    for p in range(len(a.data)):
        c = (p // stride) % n
        out.append(a.data[p + (((c + shift) % n) - c) * stride])
    return Array(a.shape, out)


def _dot_product(a, b):
    _need_array("dot_product", a, rank=(1,))
    _need_array("dot_product", b, rank=(1,))
    if a.shape != b.shape:
        raise LangError(f"dot_product(): shapes differ ({fmt_shape(a.shape)} vs {fmt_shape(b.shape)})")
    return _plain_sum(_times(x.conjugate() if isinstance(x, complex) else x, y) for x, y in zip(a.data, b.data))


def _flatten(a):
    """The elements of an array as a vector, in storage order (down the columns), as Fortran prints them."""
    _need_array("flatten", a)
    return Array((len(a.data),), list(a.data))


def _need_logical_array(name, a):
    _need_array(name, a)
    if not all(isinstance(x, bool) for x in a.data):
        raise LangError(f"{name}() needs an array of logicals, got {type_of(a.data[0])}s")
    return a


def _count_true(mask, dim=None):
    """How many elements of a logical array are true."""
    mask = _need_logical_array("count", mask)
    return sum(mask.data) if dim is None else _along("count", mask, _need_dim("count", mask, dim), sum)


def _merge(a, b, mask):
    """`a` where `mask` is true, else `b` (an array or a single value for each; the arrays share a shape)."""
    if not isinstance(mask, bool):
        raise LangError(f"merge(): the mask must be logical, got {type_of(mask)}")
    if type_of(a) != type_of(b) and not (isinstance(a, Record) and isinstance(b, Record)):   # (two interface values: the checker compared them)
        raise LangError(f"merge(): both values must have the same type, got {type_of(a)} and {type_of(b)}")
    return a if mask else b


def _along(name, a, dim, in_line):
    """Where `in_line(values)` (a position from 1, or 0 for none) puts its answer in `a`. A plain array gives
    one integer. A matrix gives its subscripts as an array (no `dim`), or one position per line along `dim`."""
    if dim is None or (isinstance(dim, int) and not isinstance(dim, bool) and dim == 0):       # 0: the whole array, so `back` can be given without a dim
        k = in_line(a.data)
        if a.rank == 1:
            return k
        out = [0] * a.rank
        k -= 1
        for d, n in enumerate(a.shape):
            if k >= 0:
                out[d] = k % n + 1
                k //= n
        return Array((a.rank,), out)
    if isinstance(dim, bool) or not isinstance(dim, int) or not 1 <= dim <= a.rank:
        raise LangError(f"{name}(): dimension must be 1..{a.rank}")
    strides = a.strides()
    step, n = strides[dim - 1], a.shape[dim - 1]
    others = [d for d in range(a.rank) if d != dim - 1]
    found = []
    for combo in product(*[range(a.shape[d]) for d in reversed(others)]):     # the first other dimension varies fastest
        base = sum(i * strides[d] for i, d in zip(reversed(combo), others))
        found.append(in_line([a.data[base + j * step] for j in range(n)]))
    return found[0] if a.rank == 1 else Array(a.shape[:dim - 1] + a.shape[dim:], found)


def _back(name, back):
    if not isinstance(back, bool):
        raise LangError(f"{name}(): back must be true or false, got {type_of(back)}")
    return back


def _locate(name, pick):
    def locate(a, dim=None, back=False):
        _need_array(name, a)
        back = _back(name, back)
        if not a.data:
            raise LangError(f"{name}(): the array is empty")
        if any(isinstance(x, (bool, complex)) for x in a.data):
            raise LangError(f"{name}() needs numbers or strings that can be ordered, got {type_of(a.data[0])}s")

        def in_line(values):
            if not values:
                raise LangError(f"{name}(): the array is empty")
            best = 0
            for i, x in enumerate(values):
                if pick(x, values[best]) or (back and x == values[best]):     # back: the last of equal ones
                    best = i
            return best + 1
        return _along(name, a, dim, in_line)
    return locate


def _norm2(a):
    """The Euclidean length of a real array: the square root of the sum of its squares."""
    _need_array("norm2", a)
    if not all(isinstance(x, float) for x in a.data):
        raise LangError(f"norm2() needs an array of reals, got {type_of(a.data[0])}s" if a.data else "norm2() needs an array of reals")
    return math.sqrt(math.fsum(x * x for x in a.data))


def _spread(source, dim, ncopies):
    """`source` repeated `ncopies` times along a new dimension `dim`: a scalar gives a vector, a vector a matrix."""
    shape = source.shape if isinstance(source, Array) else ()
    data = source.data if isinstance(source, Array) else [source]
    if isinstance(dim, bool) or not isinstance(dim, int) or not 1 <= dim <= len(shape) + 1:
        raise LangError(f"spread(): dimension must be 1..{len(shape) + 1}")
    if isinstance(ncopies, bool) or not isinstance(ncopies, int) or ncopies < 0:
        raise LangError("spread(): the number of copies must be a non-negative integer")
    new = shape[:dim - 1] + (ncopies,) + shape[dim - 1:]
    out = []
    for combo in product(*reversed([range(n) for n in new])):       # the first dimension varies fastest
        idx = list(reversed(combo))
        del idx[dim - 1]
        pos = sum(i * st for i, st in zip(idx, Array(shape, data).strides()))
        out.append(data[pos])
    return Array(new, out)


def _findloc(a, value, dim=None, back=False):
    """The position (from 1) of the first element equal to `value`, 0 when there is none. A matrix gives its
    subscripts as an array, or (with `dim`) one position per line along that dimension."""
    _need_array("findloc", a)
    if isinstance(value, Array):
        raise LangError("findloc(): the value to look for must be a single value")
    last = _back("findloc", back)

    def in_line(values):
        places = list(enumerate(values, 1))
        return next((i for i, x in (reversed(places) if last else places) if x == value), 0)
    return _along("findloc", a, dim, in_line)


def _bound(name, low):
    def bound(a, dim=None):
        _need_array(name, a)
        if dim is None:
            return Array((a.rank,), [1] * a.rank if low else list(a.shape))
        if isinstance(dim, bool) or not isinstance(dim, int) or not 1 <= dim <= a.rank:
            raise LangError(f"{name}(): dimension must be 1..{a.rank}")
        return 1 if low else a.shape[dim - 1]
    return bound


def _pack(a, mask):
    """The elements of `a` where `mask` is true, in column-major order, as a one-dimensional array."""
    _need_array("pack", a)
    if isinstance(mask, bool):
        return Array((len(a.data) if mask else 0,), list(a.data) if mask else [])
    _need_logical_array("pack", mask)
    if mask.shape != a.shape:
        raise LangError(f"pack(): the mask's shape {fmt_shape(mask.shape)} differs from the array's {fmt_shape(a.shape)}")
    keep = [x for x, m in zip(a.data, mask.data) if m]
    return Array((len(keep),), keep)


def _allocated(x):
    raise LangError("allocated() needs the name of an allocatable array")   # apply() handles real calls


def _present(x):
    raise LangError("present() needs a single value")   # apply() handles real calls


NEED_NULL = "need(): there is no value (null)"
TEXT = ("string", "string?")                 # the types of a variable whose characters s[i] and s[lo:hi] name


def text_null(name):
    """What `name[i]` or `name[lo:hi]` says when the optional text `name` has no value."""
    return f"'{name}' has no value (null): test it first (if present({name}) then)"


def need_problem(what):
    """The message for need() of something that is never absent as a whole: `what` is "array", "map" or "set"."""
    return f"need() takes a single value, not {'an' if what == 'array' else 'a'} {what}"


def _need(x):
    if x is NULL:
        raise LangError(NEED_NULL)
    if isinstance(x, (Array, MapValue, SetValue)):
        raise LangError(need_problem("array" if isinstance(x, Array) else type_of(x)))
    return x


def _need_dim(name, a, dim):
    if isinstance(dim, bool) or not isinstance(dim, int) or not 1 <= dim <= a.rank:
        raise LangError(f"{name}(): dimension must be 1..{a.rank}")
    return dim


def _reduce(name, f, numbers=False, nonempty=False):
    """A function of a whole array, or (with `dim`) of each line of a matrix along that dimension.
    `numbers`: the elements must be numbers (not logicals or text); `nonempty`: nothing has no answer."""
    def one(data):
        if nonempty and not data:
            raise ValueError("the array is empty")
        if numbers and any(isinstance(x, (bool, str)) for x in data):
            raise TypeError(f"needs numbers, got {type_of(next(x for x in data if isinstance(x, (bool, str))))}s")
        return f(data)

    def reduce(a, dim=None):
        a = _need_array(name, a)
        if dim is None:
            return one(a.data)
        return _along(name, a, _need_dim(name, a, dim), one)
    return reduce


def _extreme(name, pick):
    """max(a, b, ...) and min(a, b, ...): two or more numbers, or two or more strings."""
    def extreme(*xs):
        if len(xs) < 2:
            raise TypeError(f"needs at least two values (use {name}val for an array)")
        kinds_seen = {"text" if isinstance(x, str) else "logical" if isinstance(x, bool) else
                      "complex" if isinstance(x, complex) else "number" for x in xs}
        if kinds_seen - {"number", "text"} or len(kinds_seen) > 1:
            raise TypeError("needs all numbers or all strings, got " + ", ".join(sorted(type_of(x) for x in xs)))
        winner = pick(xs)
        if "text" in kinds_seen:
            return winner
        kind = type_of(xs[0])
        for x in xs[1:]:
            kind = result_kind(kind, type_of(x))
        return tag(kind, winner, f"{name}()")             # the answer has the widest kind of the arguments
    return extreme


def _whole(name, fn):
    """floor, ceiling, nint: a real to a whole number of the matching width: an `int` for a `real`, an `int32` for a
    `real32` (and a whole number stays as it is)."""
    def whole(x):
        if isinstance(x, complex):
            raise TypeError("needs a real number, got complex")
        if isinstance(x, int):
            return x
        if x - x != 0:
            raise ValueError("a NaN or an infinite value has no whole number")
        n = int(fn(x))
        if type(x) is Real32:
            return make_int("int32", n, f"{name}()")
        if not -2 ** 63 <= n < 2 ** 63:
            raise ValueError(f"{n} does not fit in 64 bits")
        return n
    return whole


def _round_half_away(x):
    """Fortran's nearest whole number: halves round away from zero (Python's round() rounds to even)."""
    return math.copysign(math.floor(abs(x) + 0.5), x)


def _sign(a, b):
    """|a| with the sign of b (a real b of -0.0 counts as negative, like Fortran)."""
    if isinstance(a, int) and isinstance(b, int):
        return -abs(a) if b < 0 else abs(a)
    return math.copysign(abs(a), b)


def _dim(a, b):
    """The positive difference: a - b when that is above zero, else zero (a real zero for reals)."""
    d = a - b
    if isinstance(d, int):
        return max(d, 0)
    return 0.0 if 0 > d else d


def _mod(a, b):
    """The remainder with the sign of a. Whole numbers are worked out exactly (math.fmod goes through a real, which
    is wrong above 2**53)."""
    if isinstance(a, int) and isinstance(b, int):
        if b == 0:
            raise ZeroDivisionError("modulo by zero")
        r = abs(a) % abs(b)
        return -r if a < 0 else r
    return math.fmod(a, b)


def _modulo(a, b):
    """The remainder with the sign of b (mod() takes the sign of a)."""
    if isinstance(a, int) and isinstance(b, int):
        return a % b
    if b == 0:
        raise ZeroDivisionError("modulo by zero")
    return a - math.floor(a / b) * b


def _atan(y, x=None):
    if x is None:
        return cmath.atan(y) if isinstance(y, complex) else math.atan(y)
    return math.atan2(y, x)


def _kind_of(x, name):
    if isinstance(x, Array):
        if not x.data:
            raise LangError(f"{name}() of an empty array")
        x = x.data[0]
    return type_of(x)


def _huge(x):
    """The largest value of x's type: a 32-bit integer (like Fortran's default) or a double."""
    kind = _kind_of(x, "huge")
    if kind in INT_RANGE: return INT_CLASS[kind](INT_RANGE[kind][1])
    if kind == "real": return sys.float_info.max
    if kind == "real32": return Real32(REAL32_MAX)
    raise LangError(f"huge() needs an integer or a real, got {kind}")


def _epsilon(x):
    kind = _kind_of(x, "epsilon")
    if kind == "real32": return Real32(REAL32_EPSILON)
    if kind != "real":
        raise LangError("epsilon() needs a real")
    return sys.float_info.epsilon


def _tiny(x):
    kind = _kind_of(x, "tiny")
    if kind == "real32": return Real32(REAL32_TINY)
    if kind != "real":
        raise LangError("tiny() needs a real")
    return sys.float_info.min


def _complex_aware(real_fn, complex_fn):
    """A math function that also accepts a complex argument (the real one rejects negative square roots,
    out-of-range arcsines and so on instead of leaving the real line)."""
    def apply(x):
        try:
            return real_fn(x)
        except TypeError:
            if isinstance(x, complex):
                return complex_fn(x)
            raise
    return apply



def _int_kind(name, x):
    kind = type_of(x)
    if kind not in INT_BITS:
        raise TypeError(f"needs whole numbers, got {kind}")
    return kind


def _bit_kind(name, *xs):
    kinds_ = [_int_kind(name, x) for x in xs]
    kind = kinds_[0]
    for k in kinds_[1:]:
        kind = result_kind(kind, k)
    return kind


def _bits_op(name, how, kind_of=0):
    """A bit function of whole numbers, taking the width of the first (or widest) operand: `how(bits, *xs)`
    works on the two's-complement pattern as a non-negative number and returns one too."""
    want = how.__code__.co_argcount - 2

    def op(*xs):
        if len(xs) != want:
            raise TypeError(f"takes {want} argument{'s' if want != 1 else ''}, got {len(xs)}")
        kind = _bit_kind(name, *xs[:2]) if kind_of == "all" else _bit_kind(name, xs[0])
        for x in xs[1:]:
            if kind_of != "all":
                _int_kind(name, x)
        width = INT_BITS[kind]
        mask = (1 << width) - 1
        return kinds.wrap(kind, how(width, mask, *[x & mask if i == 0 or kind_of == "all" else x for i, x in enumerate(xs)]))
    return op


def _bit_count_op(name, how):
    """popcnt, leadz, trailz: a count of bits, as a plain integer."""
    def op(x):
        width = INT_BITS[_int_kind(name, x)]
        return how(width, x & ((1 << width) - 1))
    return op


def _shift(name, direction):
    def how(width, mask, u, n):
        if isinstance(n, bool) or not isinstance(n, int) or not 0 <= n <= width:
            raise ValueError(f"the shift must be a whole number from 0 to {width}")
        if direction == "left":
            return (u << n) & mask
        if direction == "right":
            return u >> n
        sign = u >> (width - 1)                              # shifta: the sign bit fills in
        return (u >> n) | (((1 << n) - 1) << (width - n) if sign and n else 0)
    return _bits_op(name, how)


def _ishft(width, mask, u, n):
    if isinstance(n, bool) or not isinstance(n, int) or abs(n) > width:
        raise ValueError(f"the shift must be a whole number from -{width} to {width}")
    return (u << n) & mask if n >= 0 else u >> -n


def _position(name, width, pos):
    if isinstance(pos, bool) or not isinstance(pos, int) or not 0 <= pos < width:
        raise ValueError(f"the bit position must be a whole number from 0 to {width - 1}")
    return pos


def _btest(i, pos):
    width = INT_BITS[_int_kind("btest", i)]
    return bool((i >> _position("btest", width, pos)) & 1)


def _ibits(width, mask, u, pos, length):
    _position("ibits", width, pos)
    if isinstance(length, bool) or not isinstance(length, int) or not 0 <= length <= width - pos:
        raise ValueError(f"the length must be a whole number from 0 to {width - pos}")
    return (u >> pos) & ((1 << length) - 1)


def _bit_size(x):
    return INT_BITS[_int_kind("bit_size", x)]


def _bessel(c_name, takes_order):
    """bessel_j0(x), bessel_jn(n, x), ...: the C library's Bessel functions, which are what gfortran calls."""
    def bessel(*xs):
        if len(xs) != (2 if takes_order else 1):
            raise TypeError(f"takes {'a whole-number order and a real number' if takes_order else 'one real number'}, got {len(xs)} arguments")
        if takes_order and (isinstance(xs[0], bool) or not isinstance(xs[0], int)):
            raise TypeError("takes a whole-number order and a real number")
        x = xs[-1]
        if isinstance(x, bool) or not isinstance(x, (int, float)):
            raise TypeError(f"needs a real number, got {type_of(x)}")
        fn = kinds.libm_function(c_name)
        if fn is None:
            raise ValueError("needs the system math library, which could not be loaded")
        r = fn(*(xs if takes_order else (float(x),)))
        if r != r:
            raise ValueError("math domain error")
        if abs(r) == kinds.INF:
            if c_name[0] == "y" and x == 0:
                raise ValueError("math domain error")
            raise OverflowError("math range error")
        return r
    return bessel


def _real(x):
    return x.real if isinstance(x, complex) else float(x)


def _to_int(kind):
    """int8(x), int16(x), int(x), int64(x): truncate a real, check that the value fits."""
    def convert(x):
        if isinstance(x, complex) or isinstance(x, (str, bool)):
            raise TypeError(f"needs a number, got {type_of(x)}")
        return make_int(kind, math.trunc(x), f"{kind}()")
    return convert


def _to_real32(x):
    if isinstance(x, (complex, str, bool)):
        raise TypeError(f"needs a number, got {type_of(x)}")
    return Real32(round32(float(x)))


def _cmplx(a, b=None):
    if isinstance(a, complex):
        if b is not None:
            raise TypeError("cmplx(z) takes a single complex argument")
        return a
    return complex(a, 0.0 if b is None else b)


def _need_complex(name, f):
    def apply(z):
        if not isinstance(z, complex):
            raise TypeError(f"needs a complex number, got {type_of(z)}")
        return f(z)
    return apply


def _need_string(name, x):
    if not isinstance(x, str):
        raise TypeError(f"needs a string, got {type_of(x)}")
    return x


def _len(s):
    return len(_need_string("len", s))


def _achar(i):
    if type_of(i) not in INT_RANGE or not 0 <= i <= 0x10FFFF:
        raise TypeError(f"needs a character code from 0 to 1114111, got {describe(i)}")
    return chr(int(i))


def _iachar(c):
    if not isinstance(c, str) or len(c) != 1:
        raise TypeError(f"needs a one-character string, got {describe(c)}")
    return ord(c)


_random = random.Random()


_ARITY = {}


def arity_problem(name, given):
    """`sqrt() takes 1 argument, got 2`, or None when `given` arguments suit the built-in `name`."""
    if name not in _ARITY:
        fn = ELEMENTAL.get(name) or BUILTINS.get(name)
        bounds = None
        if fn is not None:
            try:
                ps = list(inspect.signature(fn).parameters.values())
            except (ValueError, TypeError):
                ps = None
            if ps is not None:
                pos = [p for p in ps if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)]
                most = None if any(p.kind is p.VAR_POSITIONAL for p in ps) else len(pos)
                bounds = (sum(1 for p in pos if p.default is p.empty), most)
        _ARITY[name] = bounds
    bounds = _ARITY[name]
    if bounds is None:
        return None
    lo, hi = bounds
    if given >= lo and (hi is None or given <= hi):
        return None
    plural = lambda n: f"{n} argument" + ("" if n == 1 else "s")
    want = plural(lo) if lo == hi else f"at least {plural(lo)}" if hi is None else f"{lo} to {plural(hi)}"
    return f"{name}() takes {want}, got {given}"


PYTHON_WORDING = re.compile(r"positional|unsupported operand|not supported between|not iterable|must be real number|"
                            r"bad operand|<locals>|object|argument must|cannot be interpreted|takes exactly|"
                            r"takes at least|expected at least|invalid literal|has no attribute|unhashable|doesn't define")


def translate_error(name, args, err):
    """The message for a built-in that raised `err`: Python's own wording becomes Boreas's."""
    text = str(err)
    shown = ", ".join(describe(a) for a in args)
    if name in ("mod", "modulo") and not isinstance(err, TypeError) or isinstance(err, ZeroDivisionError) or "modulo by zero" in text or "division by zero" in text:
        return f"{name}({shown}): division by zero"
    if "math domain error" in text:
        return f"{name}({shown}) has no real answer (a file that says `use ieee` gets NaN instead)"
    if "math range error" in text or "too large to convert" in text:
        return f"{name}({shown}) is too large for a real (a file that says `use ieee` gets Infinity instead)"
    if isinstance(err, (TypeError, ValueError)) and PYTHON_WORDING.search(text):
        return f"{name}() cannot be used with " + (", ".join(type_of(a) for a in args) or "no arguments")
    return f"{name}(): {text}"


def describe(v):
    """A value for an error message: text in quotes, an array by its shape, anything else as it prints."""
    if isinstance(v, str):
        return '"' + v + '"'
    if isinstance(v, Array):
        return f"an array of shape {fmt_shape(v.shape)}"
    if isinstance(v, bool):
        return "true" if v else "false"
    return str(v)


# The most digits or characters one of the text built-ins may be asked for (Fortran has no set limit: it stops when
# memory runs out, which would differ between the interpreter and a compiled program). cruntime.h has the same number.
MAX_COUNT = 1_000_000


def _count(name, what, n, most=MAX_COUNT):
    if type_of(n) not in INT_RANGE or n < 0:
        raise TypeError(f"{what} must be a whole number of 0 or more, got {describe(n)}")
    if most is not None and n > most:
        raise ValueError(f"{what} cannot be more than {most}")
    return int(n)


def _fixed(x, decimals, width=None):
    """x with exactly `decimals` digits after the point; with a width, right-aligned like Fortran's Fw.d
    (stars if it does not fit; a leading 0 is dropped before giving up)."""
    if type_of(x) not in NUMERIC or isinstance(x, complex):
        raise TypeError(f"needs a real or integer number, got {type_of(x)}")
    decimals = _count('fixed', 'the number of decimals', decimals)
    special = ieee_text(float(x), None if width is None else _count("fixed", "the width", width))
    if special is not None:
        return special.rjust(width) if width else special
    text = f"{float(x):.{decimals}f}"
    if decimals == 0:
        text += "."                                        # Fortran's F4.0 shows the point: "2."
    if width is None or width == 0:
        return text
    width = _count("fixed", "the width", width)
    if len(text) > width:
        text = text.replace("0.", ".", 1) if text.lstrip("-").startswith("0.") else text
    return text.rjust(width) if len(text) <= width else "*" * width


def _number_arg(name, x):
    if type_of(x) not in NUMERIC or isinstance(x, complex):
        raise TypeError(f"needs a real or integer number, got {type_of(x)}")
    return float(x)


def _style_arg(name, style):
    """None for the plain Boreas style, True for "fortran" (what the Fortran E and G descriptors print)."""
    if style is None:
        return False
    if style != "fortran":
        raise TypeError(f'{name}: the style must be "fortran" (or left off), got {describe(style)}')
    return True


def _exponent_text(e, fortran):
    """E+05; Fortran drops the E when the exponent has three digits (0.1000+201)."""
    return f"E{e:+03d}" if abs(e) <= 99 or not fortran else f"{e:+04d}"


def _minus(x):
    return "-" if math.copysign(1.0, x) < 0 else ""


def _significant(x, digits):
    """x rounded to `digits` significant digits: (digit string, e) with |x| = d.ddd * 10**e."""
    mantissa, e = f"{abs(x):.{digits - 1}e}".split("e")
    return mantissa.replace(".", ""), int(e)


def _scientific_text(x, digits, fortran):
    if fortran:                                           # 0.1235E+05
        if x == 0:
            return _minus(x) + "0." + "0" * digits + _exponent_text(0, True)
        d, e = _significant(x, digits)
        return _minus(x) + "0." + d + _exponent_text(e + 1, True)
    mantissa, e = f"{abs(x):.{digits}e}".split("e")      # 1.2346E+04
    return _minus(x) + mantissa + _exponent_text(int(e), False)


def _fit(text, width, fortran):
    """Right-align in `width` characters (Fortran drops the leading 0 of 0.1235E+05 before giving up)."""
    if not width or len(text) <= width:
        return text.rjust(width or 0)
    if fortran:
        text = text.replace("0.", ".", 1)
    return text.rjust(width) if len(text) <= width else "*" * width


def _scientific(x, digits, width=None, style=None):
    """x as 1.2346E+04: `digits` after the point, the width as for `fixed`. The style "fortran" gives what
    Fortran's Ew.d prints: 0.1235E+05."""
    fortran = _style_arg("scientific", style)
    x = _number_arg("scientific", x)
    digits = _count("scientific", "the number of digits", digits)
    width = None if width is None else _count("scientific", "the width", width)
    if fortran and digits < 1:
        raise TypeError('the "fortran" style needs at least 1 digit')
    special = ieee_text(x, width)
    if special is not None:
        return special.rjust(width) if width else special
    return _fit(_scientific_text(x, digits, fortran), width, fortran)


def _general(x, digits, width=None, style=None):
    """x with `digits` significant digits, in the shorter of the plain and the scientific form: 123.0 is
    "123", 0.5 is "0.5", 12345.678 is "1.235E+04". The style "fortran" gives what Fortran's Gw.d prints:
    a fixed layout with trailing blanks where the exponent would go (`123.0    `), or E form."""
    fortran = _style_arg("general", style)
    x = _number_arg("general", x)
    digits = _count("general", "the number of digits", digits)
    width = None if width is None else _count("general", "the width", width)
    if digits < 1:
        raise TypeError("needs at least 1 significant digit")
    special = ieee_text(x, width)
    if special is not None:
        return special.rjust(width) if width else special
    if fortran:
        k = 0 if x == 0 else _significant(x, digits)[1] + 1          # the value is 0.ddd * 10**k
        if x == 0 or 0 <= k <= digits:
            decimals = digits - 1 if x == 0 else digits - k
            body = _fixed(x, decimals, max(width - 4, 0) if width else None)
            if "*" in body:
                return "*" * width
            return (body + "    ").rjust(width or 0)
        return _fit(_scientific_text(x, digits, True), width, True)
    if x == 0:
        text = _minus(x) + "0"
    else:
        e = _significant(x, digits)[1]
        if e < -4 or e >= digits:
            mantissa = f"{abs(x):.{digits - 1}e}".split("e")[0]
            text = _minus(x) + (mantissa.rstrip("0").rstrip(".") if "." in mantissa else mantissa) + _exponent_text(e, False)
        else:
            plain = f"{abs(x):.{digits - 1 - e}f}"
            text = _minus(x) + (plain.rstrip("0").rstrip(".") if "." in plain else plain)
    return _fit(text, width, False)


def _tf(flag):
    """"T" or "F", the letters Fortran's L descriptor prints."""
    if not isinstance(flag, bool):
        raise TypeError(f"needs a logical, got {type_of(flag)}")
    return "T" if flag else "F"


def _pad(side):
    def pad(x, width, fill=" "):
        """Align x in `width` characters (left or right). Text that is too long is cut to its first
        characters, a number that does not fit is shown as stars (as Fortran does)."""
        width = _count(side, "the width", width)
        if not isinstance(fill, str) or len(fill) != 1:
            raise TypeError("the padding must be a one-character string")
        if isinstance(x, (Array, Record)) or x is NULL or isinstance(x, complex):
            raise TypeError(f"needs text or a number, got {type_of(x) if x is not NULL else 'null'}")
        text = x if isinstance(x, str) else ("true" if x is True else "false" if x is False else
                                           shortest32(x) if type(x) is Real32 else
                                           ieee_text(x) if type(x) is float and ieee_text(x) else str(x))
        if width == 0:                                               # width 0: just the text (Fortran's I0)
            return text
        if len(text) > width:
            return text[:width] if isinstance(x, str) else "*" * width
        if side == "right" and fill == "0" and text[:1] in "-+" and not isinstance(x, str):
            return text[0] + text[1:].rjust(width - 1, "0")           # the sign stays in front: -0042
        return text.rjust(width, fill) if side == "right" else text.ljust(width, fill)
    return pad


def _repeat(text, n):
    if not isinstance(text, str):
        raise TypeError(f"needs a string, got {type_of(text)}")
    n = _count("repeat", "the count", n, most=None)       # (any number of empty texts is fine)
    if len(text) * n > MAX_COUNT:
        raise ValueError(f"the result cannot be longer than {MAX_COUNT} characters")
    return text * n


def _need_number(name, x):
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        raise TypeError(f"needs a real number, got {type_of(x)}")
    return x


def _trim(s):
    return _need_string("trim", s).rstrip(" ")


def _index(s, sub, back=False):
    """Where `sub` first occurs in `s` (last, with `back`), counting from 1; 0 when it does not occur."""
    _need_string("index", s), _need_string("index", sub)
    return (s.rfind(sub) if _back("index", back) else s.find(sub)) + 1


def _scan(s, chars, back=False):
    """The position of the first character of `s` that is one of `chars` (the last, with `back`); 0 for none."""
    _need_string("scan", s), _need_string("scan", chars)
    places = [i for i, c in enumerate(s, 1) if c in chars]
    return (places[-1] if _back("scan", back) else places[0]) if places else 0


def _verify(s, chars, back=False):
    """The position of the first character of `s` that is NOT one of `chars` (the last, with `back`); 0 for none."""
    _need_string("verify", s), _need_string("verify", chars)
    places = [i for i, c in enumerate(s, 1) if c not in chars]
    return (places[-1] if _back("verify", back) else places[0]) if places else 0


def _adjustl(s):
    """The text moved left, leading blanks going to the end (the length stays the same)."""
    text = _need_string("adjustl", s)
    return text.lstrip(" ") + " " * (len(text) - len(text.lstrip(" ")))


def _adjustr(s):
    text = _need_string("adjustr", s)
    return " " * (len(text) - len(text.rstrip(" "))) + text.rstrip(" ")


def _replace(s, old, new):
    """`s` with every `old` replaced by `new` (`old` must not be empty)."""
    _need_string("replace", s), _need_string("replace", old), _need_string("replace", new)
    if old == "":
        raise ValueError("the text to replace must not be empty")
    return s.replace(old, new)


def _join(parts, sep):
    """The strings of a one-dimensional array with `sep` between them."""
    _need_array("join", parts, rank=(1,))
    if not all(isinstance(x, str) for x in parts.data):
        raise TypeError("needs an array of strings")
    return _need_string("join", sep).join(parts.data)


def _split(s, sep):
    """The pieces of `s` between each exact `sep`; an empty piece stays."""
    _need_string("split", s)
    if not isinstance(sep, str) or sep == "":
        raise TypeError("needs a separator string that is not empty")
    pieces = s.split(sep)
    return Array([len(pieces)], pieces)


def _pieces(name, s, extra):
    _need_string(name, s)
    if not isinstance(extra, str):
        raise TypeError(f"needs the extra separators as a string, got {type_of(extra)}")
    return [x for x in re.split("[\\s" + re.escape(extra) + "]+", s) if x]


def _fields(s, extra=""):
    """The pieces of `s` between runs of blanks and of the characters in `extra`; never an empty piece."""
    pieces = _pieces("fields", s, extra)
    return Array([len(pieces)], pieces)


def _field(s, k, extra=""):
    """The k-th piece `fields` would give (counting from 1), or null when there is none or `s` is null."""
    if s is NULL:
        return NULL
    if type_of(k) not in INT_RANGE or k < 1:
        raise TypeError("needs a piece number that is a positive integer")
    pieces = _pieces("field", s, extra)
    return pieces[k - 1] if k <= len(pieces) else NULL


def _to_number(typ):
    """`to_integer` / `to_real`: the number the text spells (blanks around it are ignored), or null."""
    def convert(s):
        if s is NULL:
            return NULL
        text = _need_string("to_" + typ, s).strip()
        value = read_value(typ, text) if text else None
        return NULL if value is None else value
    return convert


BUILTINS = {
    "has": _has, "get": _get, "keys": _keys, "values": _values,
    "split": _split, "fields": _fields, "field": _field, "to_integer": _to_number("int"), "to_real": _to_number("real"), "to_logical": _to_number("logical"),
    "trim": _trim, "len_trim": lambda s: len(_trim(s)), "index": _index, "scan": _scan, "verify": _verify,
    "adjustl": _adjustl, "adjustr": _adjustr, "upper": lambda s: _need_string("upper", s).upper(),
    "lower": lambda s: _need_string("lower", s).lower(), "replace": _replace, "join": _join,
    "contains": lambda s, sub: _need_string("contains", sub) in _need_string("contains", s),
    "starts_with": lambda s, sub: _need_string("starts_with", s).startswith(_need_string("starts_with", sub)),
    "ends_with": lambda s, sub: _need_string("ends_with", s).endswith(_need_string("ends_with", sub)),
    "fixed": _fixed, "tf": _tf, "scientific": _scientific, "general": _general, "right": _pad("right"), "left": _pad("left"), "repeat": _repeat,
    "len": _len, "achar": _achar, "iachar": _iachar,
    "random": lambda: _random.random(),
    "argument": None, "argument_count": None, "read_line": None, "text": None,   # need the interpreter: see call_builtin
    "nan": lambda: float("nan"), "infinity": lambda: kinds.INF,
    "open": None, "try_open": None, "exists": lambda name: os.path.exists(_need_string("exists", name)),
    "size": _size, "shape": _shape, "reshape": _reshape, "matmul": _matmul,
    "flatten": _flatten, "transpose": _transpose, "cshift": _cshift, "dot_product": _dot_product, "allocated": _allocated, "present": _present, "need": _need,
    "sum": _reduce("sum", _plain_sum, numbers=True), "maxval": _reduce("maxval", max, numbers=True, nonempty=True),
    "minval": _reduce("minval", min, numbers=True, nonempty=True),
    "any": _reduce("any", any), "all": _reduce("all", all),
    "count": _count_true, "pack": _pack, "norm2": _norm2, "spread": _spread, "findloc": _findloc,
    "lbound": _bound("lbound", True), "ubound": _bound("ubound", False),
    "maxloc": _locate("maxloc", lambda x, best: x > best), "minloc": _locate("minloc", lambda x, best: x < best),
    "product": _reduce("product", _plain_product, numbers=True),
    "huge": _huge, "epsilon": _epsilon, "tiny": _tiny,
}
# Elementwise functions: applied to every element when given an array.
ELEMENTAL = {
    "abs": abs, "real": _real, "int": _to_int("int"), "atan": _atan,
    "int8": _to_int("int8"), "int16": _to_int("int16"), "int32": _to_int("int32"), "int64": _to_int("int"),
    "real32": _to_real32, "real64": _real, "atan2": math.atan2,
    "hypot": math.hypot, "gamma": math.gamma, "log_gamma": math.lgamma, "erf": math.erf, "erfc": math.erfc,
    "floor": _whole("floor", math.floor), "ceiling": _whole("ceiling", math.ceil),
    "nint": _whole("nint", _round_half_away),
    "max": _extreme("max", max), "min": _extreme("min", min),
    "iand": _bits_op("iand", lambda w, m, a, b: a & b, "all"), "ior": _bits_op("ior", lambda w, m, a, b: a | b, "all"),
    "ieor": _bits_op("ieor", lambda w, m, a, b: a ^ b, "all"), "bitnot": _bits_op("bitnot", lambda w, m, a: ~a & m),
    "ishft": _bits_op("ishft", _ishft), "shiftl": _shift("shiftl", "left"), "shiftr": _shift("shiftr", "right"),
    "shifta": _shift("shifta", "arithmetic"), "btest": _btest,
    "ibset": _bits_op("ibset", lambda w, m, u, p: u | (1 << _position("ibset", w, p))),
    "ibclr": _bits_op("ibclr", lambda w, m, u, p: u & ~(1 << _position("ibclr", w, p)) & m),
    "ibits": _bits_op("ibits", _ibits), "popcnt": _bit_count_op("popcnt", lambda w, u: bin(u).count("1")),
    "leadz": _bit_count_op("leadz", lambda w, u: w - u.bit_length()),
    "trailz": _bit_count_op("trailz", lambda w, u: w if u == 0 else (u & -u).bit_length() - 1), "bit_size": _bit_size,
    "bessel_j0": _bessel("j0", False), "bessel_j1": _bessel("j1", False), "bessel_y0": _bessel("y0", False),
    "bessel_y1": _bessel("y1", False), "bessel_jn": _bessel("jn", True), "bessel_yn": _bessel("yn", True),
    "aint": lambda x: float(math.trunc(x)), "anint": _round_half_away,
    "sign": _sign, "modulo": _modulo, "dim": _dim,
    "mod": _mod,
    "merge": _merge, "cmplx": _cmplx, "aimag": _need_complex("aimag", lambda z: z.imag),
    "conjg": _need_complex("conjg", lambda z: z.conjugate()),
}
# These also take a complex argument and then give a complex result.
ELEMENTAL.update({"isnan": lambda x: _need_number("isnan", x) != x,
                  "isinf": lambda x: abs(_need_number("isinf", x)) == kinds.INF})
ELEMENTAL.update({name: _complex_aware(getattr(math, name), getattr(cmath, name)) for name in (
    "sqrt", "sin", "cos", "tan", "asin", "acos", "sinh", "cosh", "tanh", "asinh", "acosh", "atanh",
    "exp", "log", "log10")})


# Functions whose result has the width of their arguments.
PREDEFINED = {"pi": ["real", math.pi, False, "const"]}     # constants every program has (a declaration of the same name wins)
MAX_DEPTH = 10000                   # calls open at once; more is nearly always a recursion that never stops
STACK_BYTES = 512 * 1024 * 1024     # the stack of the thread a program runs in
KEEPS_KIND = {"sqrt", "abs", "sin", "cos", "tan", "asin", "acos", "atan", "atan2", "sinh", "cosh", "tanh",
              "asinh", "acosh", "atanh", "exp", "log", "log10", "gamma", "log_gamma", "erf", "erfc", "hypot",
              "sign", "modulo", "dim", "mod", "aint", "anint", "sum", "product", "maxval", "minval",
              "dot_product", "matmul", "max", "min", "norm2", "bessel_j0", "bessel_j1", "bessel_y0", "bessel_y1",
              "bessel_jn", "bessel_yn"}


# A variable slot is [type, value, is_array, intent]. `value` is None until
# assigned (scalars) or allocated (allocatable arrays); `intent` is None for
# ordinary locals, "const" for constants, else "in" / "out" / "inout".
# An allocatable array's slot has a fifth entry, its rank.
TYPE, VALUE, IS_ARRAY, INTENT, RANK = range(5)
DEFAULTS = {"int": 0, "real": 0.0, "logical": False, "string": "", "complex": 0j, "file": UNOPENED,
            "int8": Int8(0), "int16": Int16(0), "int32": Int32(0), "real32": Real32(0.0)}

# A reference to something assignable is (slot, subs, name). `subs` is None for
# the whole variable, else one entry per dimension: an int or an inclusive (lo, hi).


def indices(s):
    """The subscripts one entry of a section picks: an int, (lo, hi) or (lo, hi, step); both ends are included."""
    if isinstance(s, int):
        return range(s, s + 1)
    if len(s) == 2:
        return range(s[0], s[1] + 1)
    return range(s[0], s[1] + (1 if s[2] > 0 else -1), s[2])


def overlaps(a, b):
    """Could two subscript lists of the same array touch a common element?"""
    if a is None or b is None:
        return True
    if isinstance(a, MapKey) or isinstance(b, MapKey):      # two entries of a map: the same key is the same storage
        return not (isinstance(a, MapKey) and isinstance(b, MapKey)) or a.key == b.key
    return all(_share(x, y) for x, y in zip(a, b))


def _share(x, y):
    if not (isinstance(x, tuple) and len(x) == 3 or isinstance(y, tuple) and len(y) == 3):
        x, y = (x, x) if isinstance(x, int) else x, (y, y) if isinstance(y, int) else y
        return max(x[0], y[0]) <= min(x[1], y[1])
    return not set(indices(x)).isdisjoint(indices(y))


IEEE_MATH = {"sqrt", "log", "log10", "asin", "acos", "acosh", "atanh", "exp", "sinh", "cosh", "mod", "modulo",
             "gamma", "log_gamma", "tan", "hypot", "erf", "erfc", "bessel_j0", "bessel_j1", "bessel_y0",
             "bessel_y1", "bessel_jn", "bessel_yn"}


def single_precision(name, f):
    """`f`, but a call whose arguments are all real32 goes to the C library's single-precision function
    (sinf, expf, ...), as it does in a Fortran program."""
    lib = kinds.single_function(name)
    if lib is None:
        return f

    def g(*xs):
        if all(type(x) is Real32 for x in xs):
            if name == "atan" and len(xs) == 2:                 # atan(y, x) is atan2
                return kinds.single_check("atan2", kinds.single_function("atan2")(*xs), xs)
            return kinds.single_check(name, lib(*xs), xs)
        return f(*xs)
    return g


def ieee_math(name, args, err):
    """What IEEE arithmetic gives where Python's math library raises: NaN for a domain error, Infinity for
    overflow, and -Infinity for log(0) (a file that says `use ieee`)."""
    if not args or not all(isinstance(a, (int, float)) and not isinstance(a, bool) for a in args):
        raise err
    if name in ("mod", "modulo") and all(isinstance(a, int) for a in args):
        raise err                          # whole-number arithmetic: a zero divisor stops the program, as `/` does
    x = float(args[0])
    if isinstance(err, OverflowError):
        return -kinds.INF if name in ("sinh", "gamma") and x < 0 else kinds.INF
    if name in ("log", "log10") and x == 0:
        return -kinds.INF
    if name in ("bessel_y0", "bessel_y1", "bessel_yn") and float(args[-1]) == 0:
        return -kinds.INF
    if name == "atanh" and abs(x) == 1:
        return math.copysign(kinds.INF, x)
    return float("nan")


SUBROUTINE_BUILTINS = {"add", "remove"}              # `call add(set, x)`, `call remove(map_or_set, key)`


PURE_BUILTINS = (set(BUILTINS) | set(ELEMENTAL)) - {"allocated", "present", "random", "read_line", "argument", "open", "try_open", "exists",
                                                    "argument_count"}


def iter_apply(e):
    """Every Apply node inside an expression (None gives nothing)."""
    if isinstance(e, Apply):
        yield e
        for a in e.args:
            yield from iter_apply(a.value if isinstance(a, NamedArg) else a)
    elif isinstance(e, Unary):
        yield from iter_apply(e.operand)
    elif isinstance(e, Binary):
        yield from iter_apply(e.left)
        yield from iter_apply(e.right)
    elif isinstance(e, ArrayLit):
        for x in e.items:
            yield from iter_apply(x)
    elif isinstance(e, MatrixLit):
        for row in e.rows:
            for x in row:
                yield from iter_apply(x)
    elif isinstance(e, CollLit):
        for x in (*e.keys, *e.values):
            yield from iter_apply(x)
    elif isinstance(e, Gen):
        for x in (*e.body, e.lo, e.hi, e.step):
            if x is not None:
                yield from iter_apply(x)


class Scope:
    """What a procedure (or the program) can see besides its own variables:
    procedures and constants, both its own and the ones it imported."""
    def __init__(self, funcs, consts, records=None, interfaces=None):
        self.funcs, self.consts = funcs, consts
        self.records = {} if records is None else records
        self.interfaces = {} if interfaces is None else interfaces


RUN_TIME_BUILTINS = {"random", "read_line", "argument", "argument_count", "open", "try_open", "exists"}


class Starter:
    """A module variable or constant whose value is worked out when the program starts. `func` is the function that gives the value
    (what the checker and the compiler look at); `scope` is what the declaration can see: the module, up to there."""
    def __init__(self, d, scope, env):
        self.decl = d
        self.scope = Scope(scope.funcs, dict(env), scope.records, scope.interfaces)
        rank = len(d.dims or ())
        ret = d.type + f"[{',' * (rank - 1)}]" if rank else d.type
        self.func = Function(d.name, [], ret, [d, Return(Var(d.name, d.line))], end_line=d.line)
        interface = isinstance(d.type, str) and d.type in scope.interfaces
        blank = Array((1,) * rank, [None]) if rank else None
        self.slot = [IfaceType(d.type, scope.interfaces[d.type]) if interface else d.type, blank, bool(rank), "const" if d.const else None]


class LineInput:
    """The program's standard input, one line at a time. `source` is None (the real stdin), a string, or an
    iterable of lines."""
    def __init__(self, source=None):
        if source is None:
            self.lines = iter(sys.stdin)
        elif isinstance(source, str):
            self.lines = iter(source.splitlines())
        else:
            self.lines = iter(source)

    def next_line(self):
        line = next(self.lines, None)
        return None if line is None else line.rstrip("\r\n")


INT_RE = re.compile(r"[+-]?\d+")
REAL_RE = re.compile(r"[+-]?(\d+\.?\d*|\.\d+)([eEdD][+-]?\d+)?")
TRUE_WORDS, FALSE_WORDS = {"t", ".t.", "true", ".true."}, {"f", ".f.", "false", ".false."}


def read_value(typ, token):
    """The value `to_integer` / `to_real` / `to_logical` make of one piece of text, or None if it is not a `typ`."""
    quoted = token[0] in "'\""
    if typ == "string":
        return token[1:-1] if quoted else token
    if quoted:
        return None
    if typ in INT_RANGE:
        if not INT_RE.fullmatch(token):
            return None
        try:
            return make_int(typ, int(token), "read")
        except LangError:
            return None
    if typ in ("real", "real32"):
        if not REAL_RE.fullmatch(token):
            return None
        x = float(token.lower().replace("d", "e"))
        try:
            return x if typ == "real" else Real32(round32(x))
        except LangError:
            return None
    if typ == "logical":
        word = token.lower()
        return True if word in TRUE_WORDS else False if word in FALSE_WORDS else None
    return None


class Interp:
    def __init__(self, unit, out=print, args=(), stdin=None):
        self.unit, self.out = unit, out
        kinds.set_ieee(getattr(unit, "ieee", False))
        self.input = LineInput(stdin)
        self.depth = 0                    # how many calls are open
        self.pending = ""                 # text written with `write` that is waiting for its newline
        self.unpack_node = None           # the call an unpacking statement is evaluating: the only one that may return several results
        self.open_files = []              # every file the program opened; closed when it ends
        self.args = list(args)            # the program's command-line arguments, for argument(n)
        self.scopes = {}                  # id(procedure) -> Scope
        self.exports = {}                 # module name -> {name: Function | const slot}
        self.loading = []
        self.owner = {}                   # id(RecordDef) -> the Scope its field types are looked up in
        self.scope = None
        self.starters = []                # the module variables and constants whose value is worked out when the program starts, in order
        self.late = {}                    # id(slot) -> its Starter
        self.link()

    def link(self):
        """Give every procedure its scope: top-level procedures share one namespace,
        a module's procedures see only that module plus what it imports."""
        unit = self.unit
        base = Scope(dict(unit.functions), {}, dict(unit.records), dict(unit.interfaces))    # what top-level records can see
        for r in unit.records.values():
            self.owner[id(r)] = base
            if r.name in unit.functions or r.name in BUILTINS or r.name in ELEMENTAL:
                raise LangError(f"line {r.line}: the record '{r.name}' has the same name as a procedure")
        self.check_interfaces(unit.interfaces, unit.records, unit.functions)
        self.check_records(unit.records, base)
        self.check_implements(unit.records, base)
        self.check_defaults(unit.records, base)
        for f in unit.functions.values():
            self.scopes[id(f)] = self.import_into(Scope(dict(unit.functions), {}, dict(unit.records), dict(unit.interfaces)), f.uses)
        for r in unit.records.values():
            for f in r.functions.values():
                self.scopes[id(f)] = self.import_into(Scope(dict(unit.functions), {}, dict(unit.records), dict(unit.interfaces)), f.uses)
        prog = unit.program
        self.program_scope = (self.import_into(Scope(dict(unit.functions), {}, dict(unit.records), dict(unit.interfaces)), prog.uses)
                              if prog else None)
        for name in unit.modules:
            self.load_module(name, 0)
        from .effects import check_effects
        check_effects(self)

    def check_records(self, records, scope):
        """Record definitions need known field types, literal array sizes, unique field
        names, and cannot contain themselves."""
        for r in records.values():
            if r.name in DEFAULTS or r.name in ("array", "?"):
                raise LangError(f"line {r.line}: '{r.name}' cannot be the name of a record")
            seen = set()
            for f in r.fields:
                if f.name in seen:
                    raise LangError(f"line {f.line}: record '{r.name}' has two fields called '{f.name}'")
                seen.add(f.name)
                if isinstance(f.type, (MapType, SetType)):
                    continue                                       # a collection field: nothing else to check
                iface = base_type(f.type) in scope.interfaces
                if iface and f.type != base_type(f.type):
                    raise LangError(f"line {f.line}: field '{f.name}' of record '{r.name}': an interface type "
                                    f"('{f.type}') cannot be optional")
                if not iface and base_type(f.type) not in DEFAULTS and base_type(f.type) not in scope.records:
                    raise LangError(f"line {f.line}: field '{f.name}' of record '{r.name}' has unknown type '{f.type}'")
                for d in f.dims or []:
                    if not (isinstance(d, Num) and isinstance(d.value, int) and d.value >= 0):
                        raise LangError(f"line {f.line}: an array field of a record needs a literal size")
                for n in iter_apply(f.init):
                    if n.name in scope.records:
                        continue
                    if n.name in scope.funcs or n.name not in PURE_BUILTINS:
                        raise LangError(f"line {f.line}: the default of field '{f.name}' calls '{n.name}', "
                                        f"which is neither a record nor a built-in function "
                                        f"(defaults are constants)")

        def contains(name, path):
            if name in path:
                raise LangError(f"line {records[name].line}: record '{name}' contains itself: "
                                + " -> ".join(path[path.index(name):] + (name,)))
            for f in scope.records[name].fields:
                if base_type(f.type) in scope.records:
                    contains(base_type(f.type), path + (name,))

        for name in records:
            contains(name, ())

    def check_interfaces(self, interfaces, records, funcs):
        """An interface needs a name of its own."""
        for d in interfaces.values():
            if d.name in BUILTINS or d.name in ELEMENTAL:
                raise LangError(f"line {d.line}: '{d.name}' is the name of a built-in function, so it cannot name an interface")
            if d.name in records or d.name in funcs or d.name in DEFAULTS:
                raise LangError(f"line {d.line}: the interface '{d.name}' has the same name as a record, a procedure or a type")

    def check_implements(self, records, scope):
        """`record circle is shape` must be true: the record has every function the interface lists."""
        for r in records.values():
            for name, line in r.implements:
                idef = scope.interfaces.get(name)
                if idef is None:
                    raise LangError(f"line {line}: record '{r.name}' says it is '{name}', but there is no interface of that name")
                problems = conformance(r, idef)
                if problems:
                    raise LangError(f"line {line}: record '{r.name}' says it is {name}, but {problems[0]}")

    def check_defaults(self, records, scope):
        """Build one of each record now, so a bad default fails when the program loads."""
        saved, self.scope = self.scope, scope
        try:
            for r in records.values():
                for fd in r.fields:
                    if fd.init is not None and self.waits(fd.init, scope.consts, set()):
                        raise LangError(f"line {fd.line}: the default of field '{fd.name}' is only worked out when the program runs "
                                        f"(defaults are constants): set the field where the record is made")
                self.new_record(r)
        finally:
            self.scope = saved

    def import_into(self, scope, uses):
        taken = set(scope.funcs) | set(scope.consts) | set(scope.records) | set(scope.interfaces)
        for u in uses:
            exports = self.load_module(u.module, u.line)
            mod = self.unit.modules[u.module]
            known = set(mod.functions) | {d.name for d in mod.decls} | set(mod.records) | set(mod.interfaces)
            for name in u.names:
                if name not in known:
                    raise LangError(f"line {u.line}: module '{u.module}' has no '{name}'")
                if name not in exports:
                    raise LangError(f"line {u.line}: '{name}' is private to module '{u.module}' "
                                    f"(mark it 'public' there to import it)")
                if name in taken:
                    raise LangError(f"line {u.line}: '{name}' is already defined here; "
                                    f"it cannot also be imported from '{u.module}'")
                taken.add(name)
                item = exports[name]
                if isinstance(item, Function):
                    scope.funcs[name] = item
                elif isinstance(item, RecordDef):
                    scope.records[name] = item
                elif isinstance(item, InterfaceDef):
                    scope.interfaces[name] = item
                else:
                    scope.consts[name] = item
        return scope

    def load_module(self, name, line):
        if name in self.exports:
            return self.exports[name]
        mod = self.unit.modules.get(name)
        if mod is None:
            raise LangError(f"line {line}: no module named '{name}'")
        if name in self.loading:
            raise LangError(f"line {mod.line}: modules use each other in a cycle: "
                            + " -> ".join(self.loading[self.loading.index(name):] + [name]))
        self.loading.append(name)
        scope = Scope(dict(mod.functions), {}, dict(mod.records), dict(mod.interfaces))
        for r in mod.records.values():
            self.owner[id(r)] = scope
        self.import_into(scope, mod.uses)
        self.check_interfaces(mod.interfaces, mod.records, mod.functions)
        self.check_records(mod.records, scope)
        self.check_implements(mod.records, scope)
        for f in mod.functions.values():
            self.scopes[id(f)] = scope
        for r in mod.records.values():
            for f in r.functions.values():
                self.scopes[id(f)] = scope
        saved, self.scope = self.scope, scope          # initializers may call the module's functions
        env = dict(scope.consts)
        for d in mod.decls:
            try:
                if d.name not in env and self.must_wait(d, env):
                    self.starters.append(Starter(d, scope, env))
                    env[d.name] = self.starters[-1].slot
                    self.late[id(env[d.name])] = self.starters[-1]
                    self.scopes[id(self.starters[-1].func)] = self.starters[-1].scope
                else:
                    self.declare(d, env)
            except LangError as e:
                if str(e).startswith("line "):
                    raise
                raise LangError(f"line {d.line}: {e}") from None
            if not d.const:
                env[d.name][INTENT] = "module"            # shared and changeable, but only with `@`
            scope.consts[d.name] = env[d.name]
        self.scope = saved
        self.check_defaults(mod.records, scope)         # defaults may use the constants above
        self.loading.pop()
        self.exports[name] = {
            **{f.name: f for f in mod.functions.values() if f.public},
            **{r.name: r for r in mod.records.values() if r.public},
            **{d.name: d for d in mod.interfaces.values() if d.public},
            **{d.name: env[d.name] for d in mod.decls if d.public}}
        return self.exports[name]

    def must_wait(self, d, env):
        """Is the value of the module variable `d` worked out when the program starts, not before? It is when it calls a function
        of the program, or a built-in one whose answer depends on where and when the program runs, or uses a value that waits."""
        return any(self.waits(x, env, set()) for x in ([d.init] + list(d.dims or [])) if x is not None) or \
            d.init is None and isinstance(d.type, str) and self.record_waits(base_type(d.type), set())

    def waits(self, e, env, seen):
        scope = self.scope
        for n in walk(e):
            if isinstance(n, FieldAccess) and n.call:
                return True
            if isinstance(n, (Var, Apply)) and n.name in env:
                if id(env[n.name]) in self.late:
                    return True
            elif isinstance(n, (Var, Apply)) and n.name in scope.funcs:
                return True
            elif isinstance(n, Apply) and not n.bracket and (n.name in RUN_TIME_BUILTINS or self.record_waits(n.name, seen)):
                return True
        return False

    def known_value(self, name, decls, all_decls, scope, local, busy=()):
        """The value of the single constant `name` in a tuple when it is known before the program runs, else None. `decls` are its
        declarations in the procedure (none: a module's), `local` the names the procedure has itself."""
        if name not in local:
            slot = scope.consts.get(name)
            return (slot[1],) if slot is not None and slot[3] == "const" and not slot[2] and id(slot) not in self.late else None
        if name in busy or not decls or any(not d.const or d.dims is not None or d.init is None for d in decls):
            return None
        values = []
        saved, self.scope = self.scope, scope
        try:
            for d in decls:
                env = {n: slot for n, slot in scope.consts.items() if n not in local}
                for n in walk(d.init):
                    if isinstance(n, (Var, Apply)) and n.name in env and env[n.name][3] != "const":
                        return None                                  # (a module variable: it may have changed by then)
                    if isinstance(n, (Var, Apply)) and n.name in local and n.name not in env:
                        known = self.known_value(n.name, [x for x in all_decls if x.name == n.name], all_decls, scope, local, (*busy, name))
                        if known is None:
                            return None
                        env[n.name] = [next(x.type for x in all_decls if x.name == n.name), known[0], False, "const"]
                if self.waits(d.init, env, set()):
                    return None
                self.declare(d, env)
                values.append(env[name][1])
        except LangError:
            return None
        finally:
            self.scope = saved
        return (values[0],) if all(type(v) is type(values[0]) and v == values[0] for v in values) else None

    def record_waits(self, name, seen):
        """Does a new record `name` have a default that is worked out when the program runs?"""
        rdef = self.scope.records.get(name)
        if rdef is None or id(rdef) in seen:
            return False
        seen.add(id(rdef))
        owner = self.owner.get(id(rdef))
        saved, self.scope = self.scope, owner or self.scope
        try:
            return any(fd.init is not None and self.waits(fd.init, self.scope.consts, seen)
                       or fd.init is None and isinstance(fd.type, str) and self.record_waits(base_type(fd.type), seen) for fd in rdef.fields)
        finally:
            self.scope = saved

    def start(self):
        """Work out the values that waited for the program to start, in the order of their modules."""
        for s in self.starters:
            self.scope, env = s.scope, dict(s.scope.consts)
            try:
                self.declare(s.decl, env)
            except LangError as e:
                raise e if str(e).startswith("line ") else LangError(f"line {s.decl.line}: {e}") from None
            s.slot[1] = env[s.decl.name][1]

    def run(self):
        """Run the program; returns its exit code (0, or the value given to `stop`). Deep recursion needs more
        stack than the main thread has, so the program runs in a thread with a large one."""
        outcome = []

        def target():
            try:
                outcome.append((True, self.run_program()))
            except BaseException as err:                   # handed back to the caller's thread
                outcome.append((False, err))
        saved = sys.getrecursionlimit(), threading.stack_size()
        try:
            sys.setrecursionlimit(MAX_DEPTH * 30)
            threading.stack_size(STACK_BYTES)
            worker = threading.Thread(target=target, daemon=True)
            worker.start()
        except (ValueError, RuntimeError):                 # no room for a big stack: run here, with less depth
            sys.setrecursionlimit(saved[0])
            return self.run_program()
        finally:
            threading.stack_size(saved[1])
        try:
            worker.join()
        finally:
            sys.setrecursionlimit(saved[0])
        ok, value = outcome[0]
        if ok:
            return value
        raise value

    def run_program(self):
        from .typecheck import stop_before_running
        checker = stop_before_running(self.unit, self)         # a sure mistake stops the program before its first statement
        if checker is not None:
            self._types = checker.types
        try:
            self.start()
            self.scope = self.program_scope
            self.exec_block(self.unit.program.body, dict(self.scope.consts))
        except _Stop as stop:
            self.finish_line()
            return stop.code
        finally:
            for f in self.open_files:
                f.close()
        self.finish_line()
        return 0

    def emit(self, text, newline):
        if self.out is print:                 # the real terminal: show prompts at once
            sys.stdout.write(text + ("\n" if newline else ""))
            if not newline:
                sys.stdout.flush()
        elif newline:
            self.out(self.pending + text)
            self.pending = ""
        else:
            self.pending += text

    def finish_line(self):
        if self.pending:
            self.out(self.pending)
            self.pending = ""

    def exec_block(self, stmts, env):
        for s in stmts:
            try:
                self.exec(s, env)
            except LangError as err:
                raise located(err, getattr(s, "line", None)) from None

    def exec(self, s, env):
        k = type(s)
        if k is list:                       # multi-declaration
            self.exec_block(s, env)
        elif k is Decl:
            self.declare(s, env)
        elif k is Assign:
            if self.assign_allocatable(s, env):
                return
            ref = self.resolve(s.target, env, s.line)
            if (ref.root[INTENT] in ("out", "inout", "module")) != s.update:
                raise LangError(f"line {s.line}: '@' must be used exactly when assigning to an "
                                f"out or inout parameter or a module variable ('{ref[2]}')")
            self.write(ref, self.stored(s.value, env) if type(s.target) is Var else self.eval(s.value, env), s.line)
        elif k is If:
            for i, (cond, body) in enumerate(s.branches):
                try:
                    if isinstance(cond, IsType):
                        inner = self.type_test(cond, env)
                    else:
                        inner = env if self.truth(self.eval(cond, env)) else None
                except LangError as err:                   # an `else if` names its own line, not the line of the `if`
                    raise located(err, s.lines[i] if s.lines and len(s.lines) == len(s.branches) else s.line) from None
                if inner is not None:
                    self.exec_block(body, inner)
                    return
            self.exec_block(s.orelse, env)
        elif k is Where:
            self.exec_where(s, env)
        elif k is SelectType:
            self.select_type(s, env)
        elif k is Select:
            n = self.select_index(s.subject, [c.values for c in s.cases], env, s.line)
            try:
                while n is not None and n < len(s.cases):
                    self.exec_block(s.cases[n].body, env)
                    if not s.flow:
                        break
                    n += 1                  # `select case fallthrough`: run the next case's body too
            except _Break:
                pass
        elif k is Do:
            ref = self.resolve(Var(s.var), env, s.line)
            lo, hi = self.eval(s.lo, env), self.eval(s.hi, env)
            step = self.eval(s.step, env) if s.step else 1
            if lo is NULL or hi is NULL or step is NULL:
                raise LangError(f"line {s.line}: a do loop bound cannot be null; check with present() or use ??")
            if step == 0:
                raise LangError(f"line {s.line}: do step cannot be zero")
            i, exited = lo, False
            while (i <= hi) if step > 0 else (i >= hi):
                self.write(ref, i, s.line)
                try:
                    self.exec_block(s.body, env)
                except _Cycle as e:
                    if not _mine(e, s):
                        raise
                except _Exit as e:
                    if not _mine(e, s):
                        raise
                    exited = True
                    break
                i += step
            if not exited:                  # like Fortran: the variable ends one step past the range
                self.write(ref, i, s.line)
        elif k is DoEach:
            self.exec_each(s, env)
        elif k is DoWhile:
            while self.truth(self.eval(s.cond, env)):
                try:
                    self.exec_block(s.body, env)
                except _Cycle as e:
                    if not _mine(e, s):
                        raise
                except _Exit as e:
                    if not _mine(e, s):
                        raise
                    break
        elif k is Print:
            text = " ".join(self.show(self.stored(a, env)) for a in s.args)
            if s.to is None:
                self.emit(text, s.newline)
            else:
                f = self.file_value(s.to, env, s.line, "write")
                f.fh.write(text + ("\n" if s.newline else ""))
        elif k is Close:
            f = self.file_value(s.file, env, s.line)
            f.close()
        elif k is Stop:
            code = 0 if s.code is None else self.eval(s.code, env)
            if type_of(code) not in INT_RANGE:
                raise LangError(f"line {s.line}: 'stop' takes an integer exit code, got {type_of(code)}")
            raise _Stop(int(code))
        elif k is Call:
            self.call_subroutine(s, env)
        elif k is Allocate:
            self.allocate(s, env)
        elif k is Deallocate:
            slot = self.allocatable_for(s, env)
            if slot[VALUE] is None:
                raise LangError(f"line {s.line}: cannot deallocate '{s.name}': it is not allocated")
            slot[VALUE] = None
        elif k is Return:
            raise _Return(self.eval(s.value, env) if s.value else None)
        elif k is ReturnMany:
            raise _Return(MultiValue(self.eval(v, env) for v in s.values))
        elif k is MultiAssign:
            self.unpack(s, env)
        elif k is Exit:
            raise _Exit(s.label)
        elif k is Cycle:
            raise _Cycle(s.label)
        elif k is Break:
            raise _Break()
        elif k is ExprStmt:
            self.eval(s.expr, env)

    def declare(self, s, env):
        where = f"line {s.line}"
        if s.name in env:
            raise LangError(f"{where}: '{s.name}' already declared")
        if isinstance(s.type, (MapType, SetType)):
            val = self.new_collection(s.type)
            if s.init is not None:
                val = self.collection_copy(s.type, self.eval(s.init, env), f"{where}: '{s.name}'")
            env[s.name] = [s.type, val, False, "const" if s.const else None]
            return
        sub = None
        base = base_type(s.type)
        iface = base in self.scope.interfaces and base not in DEFAULTS
        if iface:
            if s.type != base:
                raise LangError(f"{where}: an interface type ('{s.type}') cannot be optional")
            if s.allocatable:
                raise LangError(f"{where}: allocatable arrays of an interface type are not supported")
            s = replace(s, type=self.typed(base))              # its values are checked against the interface
        elif base not in DEFAULTS:
            sub = self.scope.records.get(base)
            if sub is None:
                raise LangError(f"{where}: unknown type '{base}'")
            if s.allocatable:
                raise LangError(f"{where}: allocatable arrays of records are not supported")
        if s.allocatable:
            env[s.name] = [s.type, None, True, None, len(s.dims)]
            return
        if s.dims is None:
            if s.init is not None:
                val = coerce(s.type, self.stored(s.init, env), where)
            elif s.type.endswith("?"):
                val = NULL                               # an optional variable starts absent
            else:
                val = None if iface else self.new_record(sub) if sub is not None else DEFAULTS[s.type]
            env[s.name] = [s.type, val, False, "const" if s.const else None]
            return
        shape = [self.eval(d, env) for d in s.dims]
        if not all(isinstance(n, int) and not isinstance(n, bool) and n >= 0 for n in shape):
            raise LangError(f"{where}: array dimensions must be non-negative integers")
        n = math.prod(shape)
        data = [None] * n if iface else [self.new_record(sub) for _ in range(n)] if sub else [DEFAULTS[s.type]] * n
        if s.init is not None:
            init = self.stored(s.init, env)
            if isinstance(init, Array):
                if init.shape != tuple(shape):
                    raise LangError(f"{where}: initializer has shape {fmt_shape(init.shape)}, "
                                    f"'{s.name}' has shape {fmt_shape(shape)}")
                data = [coerce(s.type, x, where) for x in init.data]
            else:
                data = [coerce(s.type, init, where) for _ in range(n)]      # one copy per element
        env[s.name] = [s.type, Array(shape, data), True, "const" if s.const else None]

    @staticmethod
    def new_collection(typ):
        return MapValue(typ.key, typ.value) if isinstance(typ, MapType) else SetValue(typ.elem)

    @staticmethod
    def collection_copy(typ, v, what):
        """A copy of `v` for a variable of collection type `typ`; it must be a collection of that same type."""
        return collection_check(typ, v, what).copy()

    def typed(self, typ, scope=None):
        """`typ` as a slot type: the name of an interface becomes an IfaceType that can check values."""
        scope = scope or self.scope
        if isinstance(typ, str) and not isinstance(typ, IfaceType):
            idef = scope.interfaces.get(typ)
            if idef is not None:
                return IfaceType(typ, idef)
        return typ

    def new_record(self, rdef, blank=False):
        """A record whose fields hold their type's default value (0, 0.0, false, ""). A `blank`
        record has no values at all: that is what an `out` parameter starts as."""
        owner = self.owner[id(rdef)]
        fields = {}
        for f in rdef.fields:
            if isinstance(f.type, (MapType, SetType)):
                fields[f.name] = [f.type, self.new_collection(f.type), False, None]
                continue
            sub = owner.records.get(base_type(f.type))
            if f.type in owner.interfaces:                    # no default value: it starts unassigned
                kind = self.typed(f.type, owner)
                if f.dims is None:
                    fields[f.name] = [kind, None, False, None]
                else:
                    shape = [d.value for d in f.dims]
                    fields[f.name] = [kind, Array(shape, [None] * math.prod(shape)), True, None]
                continue
            if f.dims is None:
                if f.type.endswith("?"):
                    value = None if blank else NULL      # an optional field starts absent
                else:
                    value = self.new_record(sub, blank) if sub else (None if blank else DEFAULTS[f.type])
                fields[f.name] = [f.type, value, False, None]
            else:
                shape = [d.value for d in f.dims]
                n = math.prod(shape)
                data = ([self.new_record(sub, blank) for _ in range(n)] if sub
                        else [None if blank else DEFAULTS[base_type(f.type)]] * n)
                fields[f.name] = [f.type, Array(shape, data), True, None]
        rec = Record(rdef, fields)
        for f in rdef.fields:
            if f.init is not None:                  # a declared default applies even to a blank record
                self.apply_default(rec, f, owner)
        return rec

    def apply_default(self, rec, f, owner):
        """Give a field its declared default, evaluated in the scope the record was defined in."""
        where = f"line {f.line}: the default of field '{f.name}' in record '{rec.rdef.name}'"
        saved, self.scope = self.scope, owner
        try:
            value = self.eval(f.init, dict(owner.consts))
        except LangError as err:
            raise LangError(f"{where}: {err}")
        finally:
            self.scope = saved
        slot = rec.fields[f.name]
        if slot[IS_ARRAY]:
            arr = slot[VALUE]
            if isinstance(value, Array):
                if value.shape != arr.shape:
                    raise LangError(f"{where} has shape {fmt_shape(value.shape)}, the field has "
                                    f"shape {fmt_shape(arr.shape)}")
                values = value.data
            else:
                values = [value] * len(arr.data)
            slot[VALUE] = Array(arr.shape, [coerce(slot[TYPE], x, where) for x in values])
        else:
            slot[VALUE] = coerce(slot[TYPE], value, where)

    def construct(self, rdef, e, env):
        """`point(1.0, 2.0)` gives every field in order (trailing fields with a default may be left
        out); `point(x = 1.0)` gives only the named ones; positional arguments may come first.
        Fields not given keep their defaults."""
        line = f"line {e.line}"
        pos = [a for a in e.args if not isinstance(a, NamedArg)]
        named = [a for a in e.args if isinstance(a, NamedArg)]
        if len(pos) > len(rdef.fields):
            raise LangError(f"{line}: {rdef.name} has {len(rdef.fields)} field(s), got {len(pos)} value(s)")
        if not named and any(f.init is None and not isinstance(f.type, (MapType, SetType)) for f in rdef.fields[len(pos):]):
            raise LangError(f"{line}: {rdef.name}() needs all {len(rdef.fields)} field(s) "
                            f"({', '.join(f.name for f in rdef.fields)}), or name the ones you give "
                            f"(only trailing fields with a default may be left out)")
        rec = self.new_record(rdef)
        given = set()
        for f, a in zip(rdef.fields, pos):
            self.set_field(rec, f.name, self.eval(a, env), line)
            given.add(f.name)
        for a in named:
            if a.name not in rec.fields:
                raise LangError(f"{line}: {rdef.name} has no field '{a.name}'")
            if a.name in given:
                raise LangError(f"{line}: field '{a.name}' is given twice")
            given.add(a.name)
            self.set_field(rec, a.name, self.eval(a.value, env), line)
        return rec

    def set_field(self, rec, name, value, where):
        slot = rec.fields[name]
        label = f"{where}: field '{name}' of {rec.rdef.name}"
        if isinstance(slot[TYPE], (MapType, SetType)):
            slot[VALUE] = self.collection_copy(slot[TYPE], value, label)
            return
        if not slot[IS_ARRAY]:
            slot[VALUE] = coerce(slot[TYPE], value, label)
            return
        arr = slot[VALUE]
        if not isinstance(value, Array) or value.shape != arr.shape:
            got = f"shape {fmt_shape(value.shape)}" if isinstance(value, Array) else type_of(value)
            raise LangError(f"{label} is an array of shape {fmt_shape(arr.shape)}, got {got}")
        slot[VALUE] = Array(arr.shape, [coerce(slot[TYPE], x, label) for x in value.data])

    def allocatable(self, name, env, line):
        """The slot of a local allocatable array, for allocate / deallocate / allocated."""
        slot = self.lookup(name, env, line)
        if len(slot) <= RANK:
            raise LangError(f"line {line}: '{name}' is not an allocatable array")
        return slot

    def allocatable_for(self, s, env):
        """The slot `allocate` / `deallocate` changes; a module variable's needs `@`."""
        slot = self.allocatable(s.name, env, s.line)
        if (slot[INTENT] == "module") != s.update:
            raise LangError(f"line {s.line}: '@' must be used exactly when allocating or freeing "
                            f"a module variable ('{s.name}')")
        return slot

    def allocate(self, s, env):
        slot = self.allocatable_for(s, env)
        if slot[VALUE] is not None:
            raise LangError(f"line {s.line}: cannot allocate '{s.name}': it is already allocated "
                            f"(deallocate it first)")
        if len(s.dims) != slot[RANK]:
            raise LangError(f"line {s.line}: '{s.name}' has {slot[RANK]} dimension(s) but "
                            f"{len(s.dims)} extent(s) were given to allocate")
        shape = [self.eval(d, env) for d in s.dims]
        if not all(isinstance(n, int) and not isinstance(n, bool) and n >= 0 for n in shape):
            raise LangError(f"line {s.line}: array extents must be non-negative integers")
        slot[VALUE] = Array(shape, [DEFAULTS[slot[TYPE]]] * math.prod(shape))

    def assign_allocatable(self, s, env):
        """`a = <array>` on a whole allocatable array allocates it, or resizes it, to the value's shape.
        Returns False when the statement is something else (the usual assignment handles it)."""
        if not isinstance(s.target, Var):
            return False
        slot = self.lookup(s.target.name, env, s.line)
        if len(slot) <= RANK or not slot[IS_ARRAY]:
            return False
        v = self.stored(s.value, env)
        if not isinstance(v, Array):
            if slot[VALUE] is None:
                raise self.not_allocated(s.target.name, s.line)
            self.write(self.resolve(s.target, env, s.line), v, s.line)
            if (slot[INTENT] == "module") != s.update:
                raise LangError(f"line {s.line}: '@' must be used exactly when assigning to an "
                                f"out or inout parameter or a module variable ('{s.target.name}')")
            return True
        name = s.target.name
        if (slot[INTENT] == "module") != s.update:
            raise LangError(f"line {s.line}: '@' must be used exactly when assigning to an "
                            f"out or inout parameter or a module variable ('{name}')")
        if len(v.shape) != slot[RANK]:
            raise LangError(f"line {s.line}: '{name}' has {slot[RANK]} dimension(s) but the value has "
                            f"{len(v.shape)}")
        slot[VALUE] = Array(list(v.shape), [coerce(slot[TYPE], x, f"line {s.line}") for x in v.data])
        return True

    def not_allocated(self, name, line=None):
        where = f"line {line}: " if line else ""
        return LangError(f"{where}'{name}' is not allocated; use 'allocate {name}(...)' first")

    def show(self, v):
        if isinstance(v, bool): return "true" if v else "false"
        if isinstance(v, complex): return f"({v.real}, {v.imag})"
        if type(v) is Real32: return shortest32(v)
        if type(v) is float and (v != v or v in (kinds.INF, -kinds.INF)): return ieee_text(v)
        if isinstance(v, Record):
            missing = v.first_unassigned()
            if missing:
                raise LangError(f"cannot print a {v.rdef.name}: its field '{missing}' has no value yet")
            return v.rdef.name + "(" + ", ".join(f"{n}={self.show(s[VALUE])}" for n, s in v.fields.items()) + ")"
        if isinstance(v, MapValue):
            return "{" + ", ".join(f"{self.show(k)}: {self.show(x)}" for k, x in v.data.items()) + "}"
        if isinstance(v, SetValue):
            return "{" + ", ".join(self.show(k) for k in v.data) + "}"
        if isinstance(v, Array):
            def rec(prefix):                       # first dimension is outermost
                d = len(prefix)
                if d == v.rank:
                    return self.show(v.data[v.section(prefix)[0][0]])
                return "[" + ", ".join(rec(prefix + (i,)) for i in range(1, v.shape[d] + 1)) + "]"
            return rec(())
        return str(v)

    def truth(self, v):
        if not isinstance(v, bool):
            raise LangError(f"condition must be logical, got {type_of(v)}")
        return v

    def lookup(self, name, env, line=None):
        if name not in env and name in PREDEFINED:         # a name the language provides, until a program declares its own
            return PREDEFINED[name]
        if name not in env:
            more = name_hint(name, [*env, *self.scope.funcs, *BUILTINS])
            raise LangError(f"line {line}: '{name}' is not declared{more}" if line else f"'{name}' is not declared{more}")
        return env[name]

    def collection_literal(self, e, env):
        """`{...}`: the items as they are written; the declared type is applied where it is stored."""
        keys = [self.eval(k, env) for k in e.keys]
        for k in keys:
            if isinstance(k, (Array, Record, MapValue, SetValue)) or k is NULL:
                raise LangError(f"line {e.line}: a {'key' if e.kind == 'map' else 'member'} must be a single "
                                f"integer or string, not {article_for(type_of(k))}")
        if len(set(keys)) != len(keys):
            dup = next(k for i, k in enumerate(keys) if k in keys[:i])
            raise LangError(f"line {e.line}: {show_value(dup)} appears twice in this literal")
        t = self.static_type(e)                               # known for one that stands alone: println({"a": 1, "b": 2.5})
        t = t if t is not None and t.kind in ("map", "set") and t.args else None
        if e.kind == "set":
            return SetValue(t.args[0] if t is not None else None, dict.fromkeys(keys), True)
        values = [self.eval(x, env) for x in e.values]
        if t is not None:
            for x in values:
                if x is NULL:
                    raise LangError(f"line {e.line}: cannot assign null to {t.args[1]} (declare it '{t.args[1]}?' to allow null)")
            kind = t.args[1].partition("[")[0]
            if kind in NUMERIC:
                values = [Array(x.shape, [self.as_kind(kind, y, True) for y in x.data]) if isinstance(x, Array) else
                          self.as_kind(kind, x, True) for x in values]
        return MapValue(t.args[0] if t is not None else None, None, dict(zip(keys, values)), True)

    def array_literal(self, e, env, null_ok=False):
        """`[a, b, c]`. An array never holds null, so an item with no value (an optional one, or `null`) stops here, except
        when the literal is printed or stored (`null_ok`): the store then names the type it cannot hold null."""
        flags = []
        items = self.unify_literal(self.literal_values(e.items, env, flags), flags, e)
        if not null_ok:
            for i, v in enumerate(items, 1):
                if v is NULL:
                    raise LangError(f"an array cannot hold null: item {i} of the array literal has no value "
                                    f"(check with present() or use ??)")
        return Array((len(items),), items)

    def stored(self, e, env):
        """The value of `e` where it is printed, or stored in an array variable: an array literal written there may hold null
        until then (the store names the type that cannot hold it; printing shows null)."""
        if type(e) is ArrayLit:
            return self.array_literal(e, env, True)
        return self.matrix_literal(e, env, True) if type(e) is MatrixLit else self.eval(e, env)

    def literal_values(self, items, env, flags=None):
        """The values of an array literal's items: a one-dimensional array or a generator is spliced in. `flags`,
        when given, gets one entry per value: is it a literal written in the source (not spliced in)?"""
        out = []
        for x in items:
            if isinstance(x, Gen):
                got = self.generate(x, env, flags)
                out.extend(got)
                continue
            v = self.eval(x, env)
            if isinstance(v, Array):
                if v.rank != 1:
                    raise LangError("array literals hold scalars and one-dimensional arrays; "
                                    "use reshape() to build a matrix")
                out.extend(v.data)
                if flags is not None:
                    flags.extend([False] * len(v.data))
            else:
                out.append(v)
                if flags is not None:
                    flags.append(_is_literal(x))
        return out

    def real_if_real(self, e, result):
        """The sum or product of nothing (or a matrix product with no inner dimension) is whole-number zero or one here,
        because an empty array does not know its elements' type; when the program says the answer is a real or an int8, it is."""
        empty = (type(result) is int) or (isinstance(result, Array) and result.data and all(type(x) is int for x in result.data))
        if not empty:
            return result
        t = self.static_type(e)
        if t is None or t.kind not in ("real", "real32", "complex", "int8", "int16", "int32"):
            return result
        make = float if t.kind == "real" else complex if t.kind == "complex" else Real32 if t.kind == "real32" else INT_CLASS[t.kind]
        if any(x not in (0, 1) for x in (result.data if isinstance(result, Array) else [result])):
            return result
        if isinstance(result, Array):
            return Array(result.shape, [make(x) for x in result.data])
        return make(result)

    def static_type(self, node):
        """The type the checker worked out for `node`, or None (the checker is run the first time this is asked)."""
        if getattr(self, "_types", None) is None:
            try:
                from .typecheck import infer
                self._types = infer(self.unit, self).types
            except Exception:
                self._types = {}
        t = self._types.get(id(node))
        return t if t is not None and t.known else None

    def fallback(self, e, value):
        """The right side of `x ?? y` once x is null: a number takes the kind of x's type (`real32? ?? 0.5` is a real32)."""
        t = self.static_type(e.left)
        if t is not None and t.rank == 0 and t.kind in NUMERIC and type_of(value) in NUMERIC and type_of(value) != t.kind:
            return coerce(t.kind, value, "the fallback of ??")
        if t is not None and t.rank > 0 and t.kind in NUMERIC and type(value) is Array and any(type_of(x) != t.kind for x in value.data):
            return Array(value.shape, [coerce(t.kind, x, "the fallback of ??") for x in value.data])     # (get(m, k) ?? [1, 2])
        return value

    def unify_literal(self, values, flags, e=None):
        """The values of an array or matrix literal as one kind: the kind the checker gave it, from what is written (a
        number literal takes the kind of the other items, and with only literals the widest: [1, 2.5] is [1.0, 2.5]), so
        it does not depend on which values are there when it runs (an empty generator, say). When the checker gave none:
        a literal next to an int32 or a real32 takes that kind, and numbers of different kinds are all the widest."""
        t = self.static_type(e) if e is not None and values else None
        if t is not None and t.kind in NUMERIC and not t.optional:
            return [self.as_kind(t.kind, v, lit) for v, lit in zip(values, flags)]
        if not values or any(type_of(v) not in NUMERIC for v in values):
            return values
        narrow = [type(v) for v in values if type(v) in NARROW_CLASSES]
        if narrow:
            cls = max(narrow, key=NARROW_CLASSES.index)
            values = [cls(v) if type(v) is int and lit and _fits(cls, v) else v for v, lit in zip(values, flags)]
        if any(type(v) is Real32 for v in values):
            values = [SINGLE_LITERALS.get(v) or single_literal(v) if type(v) is float and lit else v
                      for v, lit in zip(values, flags)]
        kinds_seen = {type_of(v) for v in values}
        if len(kinds_seen) > 1:
            kind = None
            for k in kinds_seen:
                kind = k if kind is None else result_kind(kind, k)
            values = [tag(kind, v, "an array literal") if type_of(v) != kind else v for v in values]
        return values

    def matrix_literal(self, e, env, null_ok=False):
        """`[1, 2, 3; 4, 5, 6]`: the rows in reading order, stored by columns like every matrix. An item with no value stops
        it as in `array_literal`, naming its row and place in the row."""
        flat = []
        for n, row in enumerate(e.rows, 1):
            for m, x in enumerate(row, 1):
                v = self.eval(x, env)
                if isinstance(v, Array):
                    raise LangError(f"line {e.line}: a matrix literal holds single values, but row {n}, "
                                    f"item {m} is an array; use reshape() or build the rows separately")
                flat.append(v)
        flat = self.unify_literal(flat, [_is_literal(x) for row in e.rows for x in row], e)
        rows, cols = len(e.rows), len(e.rows[0])
        if not null_ok:
            for i, v in enumerate(flat):
                if v is NULL:
                    raise LangError(f"an array cannot hold null: row {i // cols + 1}, item {i % cols + 1} of the matrix literal "
                                    f"has no value (check with present() or use ??)")
        return Array((rows, cols), [flat[i * cols + j] for j in range(cols) for i in range(rows)])

    def generate(self, g, env, flags=None):
        """`(value do i = lo, hi, step)`: i exists only here, and hides any variable of the same name."""
        lo, hi = self.eval(g.lo, env), self.eval(g.hi, env)
        step = self.eval(g.step, env) if g.step is not None else 1
        for what, v in (("start", lo), ("end", hi), ("step", step)):
            if not isinstance(v, int) or isinstance(v, bool):
                raise LangError(f"line {g.line}: the {what} of a generator must be an integer, got {type_of(v)}")
        if step == 0:
            raise LangError(f"line {g.line}: generator step cannot be zero")
        inner = dict(env)
        out = []
        for i in range(lo, hi + 1 if step > 0 else hi - 1, step):
            inner[g.var] = ["int", i, False, None]
            out.extend(self.literal_values(g.body, inner, flags))
        return out

    # -- subscripts and references
    def subscripts(self, arr, args, env, line, name):
        if len(args) != arr.rank:
            raise LangError(f"line {line}: '{name}' has {arr.rank} dimension(s) but {len(args)} subscript(s) were given")
        subs = []
        for d, (a, n) in enumerate(zip(args, arr.shape), 1):
            where = f" in dimension {d}" if arr.rank > 1 else ""
            if isinstance(a, Slice):
                step = 1 if a.step is None else self.eval(a.step, env)
                self.require_int(step, line)
                if step == 0:
                    raise LangError(f"line {line}: the step of a section cannot be zero")
                if step < 0 and (a.lo is None or a.hi is None):
                    raise LangError(f"line {line}: a section with a negative step needs both ends: "
                                    f"write {name}[{n}:1:{step}] to run backwards")
                lo = self.eval(a.lo, env) if a.lo else 1
                hi = self.eval(a.hi, env) if a.hi else n
                self.require_int(lo, line); self.require_int(hi, line)
                if (lo <= hi if step > 0 else lo >= hi) and (not 1 <= lo <= n or not 1 <= hi <= n):
                    text = f"{lo}:{hi}" if a.step is None else f"{lo}:{hi}:{step}"
                    raise LangError(f"line {line}: slice {text} out of bounds 1..{n}{where}")
                subs.append((lo, hi) if step == 1 else (lo, hi, step))
            else:
                i = self.eval(a, env)
                self.require_int(i, line)
                if not 1 <= i <= n:
                    raise LangError(f"line {line}: index {i} out of bounds 1..{n}{where}")
                subs.append(i)
        return tuple(subs)

    def require_int(self, v, line):
        if not isinstance(v, int) or isinstance(v, bool):
            raise LangError(f"line {line}: array index must be integer")

    def resolve(self, t, env, line):
        """Turn a variable, array element, array section or record field into a reference."""
        if isinstance(t, FieldAccess):
            return self.resolve_field(t, env, line)
        if not isinstance(t, (Var, Apply)):
            raise LangError(f"line {line}: this must be a variable or array element")
        slot = self.lookup(t.name, env, line)
        if slot[IS_ARRAY] and slot[VALUE] is None:
            raise self.not_allocated(t.name, line)
        if isinstance(t, Var):
            return Ref(slot, None, t.name)
        if isinstance(slot[TYPE], (MapType, SetType)):
            return self.collection_ref(slot, t.name, t.bracket, t.args, env, line, chain=t.chain)
        if t.chain is not None:
            raise self.no_chain(t.name, line)
        if not t.bracket and (slot[IS_ARRAY] or slot[TYPE] in TEXT):
            raise LangError(f"line {line}: index with brackets: write {t.name}[...], not {t.name}(...)")
        if not slot[IS_ARRAY]:
            if slot[TYPE] in TEXT:
                return Ref(slot, self.substring_bounds(slot, t.args, env, line, t.name), t.name)
            raise LangError(f"line {line}: '{t.name}' is not an array")
        return Ref(slot, self.subscripts(slot[VALUE], t.args, env, line, t.name), t.name)

    def collection_ref(self, slot, name, bracket, args, env, line, parent=None, field=None, chain=None):
        """`age["ann"]` or `r.ages["ann"]`: a reference to one entry of a map. With `chain` (`m[key][i]`) it is a
        reference to part of an entry that is an array: an ordinary array reference onto the stored array, so
        reading, writing, passing as inout and the aliasing check all work as they do for any array."""
        if not isinstance(slot[TYPE], MapType):
            raise LangError(f"line {line}: '{name}' is a set, which has no entries to index; "
                            f"test a member with has({name}, x)")
        if not bracket or len(args) != 1 or isinstance(args[0], Slice):
            raise LangError(f"line {line}: '{name}' is a map: look up one key with {name}[key]")
        key = check_key(slot[TYPE].key, self.eval(args[0], env), f"line {line}: the map '{name}'")
        entry = MapKey(key, line)
        if chain is not None:
            return self.entry_part(slot, name, entry, chain, env, line, parent, field)
        if parent is None:
            return Ref(slot, entry, name)
        return Ref(slot, entry, name, parent.root, parent.rsubs, parent.fpath + (field,))

    @staticmethod
    def no_chain(name, line):
        return LangError(f"line {line}: '{name}' is not a map, so it takes one subscript list: "
                         f"write {name}[i, j] for a matrix")

    def entry_part(self, slot, name, entry, chain, env, line, parent, field):
        """`m[key][i]`: a reference into the array stored under `key`."""
        valtype = slot[TYPE].value
        if not isinstance(valtype, ArrayOf):
            what = ("a set, so test a member with has(m[key], x)" if isinstance(valtype, SetType)
                    else f"one {valtype}, not an array, so it takes no second subscript")
            raise LangError(f"line {line}: an entry of '{name}' is {what}")
        arr = self.read(Ref(slot, entry, name))                  # a missing key is the usual missing-key error
        if len(chain) != arr.rank:
            raise LangError(f"line {line}: this entry of '{name}' is {describe_array_type(str(valtype))}, "
                            f"so it takes {arr.rank} subscript{'s' if arr.rank != 1 else ''}, got {len(chain)}")
        part = [valtype.elem, arr, True, None]                   # a view of the stored array (changed in place)
        subs = self.subscripts(arr, chain, env, line, name)
        shown = f"{name}[{show_value(entry.key)}]"
        if parent is None:
            return Ref(part, subs, shown, slot, entry)
        return Ref(part, subs, shown, parent.root, parent.rsubs, parent.fpath + (field, ("key", entry.key)))

    def substring_bounds(self, slot, args, env, line, name):
        """The (lo, hi) of s[lo:hi], 1-based and inclusive, either end optional, as a one-entry subscript list."""
        text = slot[VALUE]
        if text is None:
            raise LangError(f"line {line}: '{name}' is used before it is assigned")
        if text is NULL:
            raise LangError(f"line {line}: {text_null(name)}")
        if len(args) == 1 and not isinstance(args[0], Slice):          # s[i]: one character
            i = self.eval(args[0], env)
            if type_of(i) not in INT_RANGE:
                raise LangError(f"line {line}: the index of '{name}' must be an integer")
            if not 1 <= i <= len(text):
                raise LangError(f"line {line}: index {i} out of bounds 1..{len(text)}")
            return [(int(i), int(i))]
        if len(args) != 1:
            raise LangError(f"line {line}: '{name}' is a string; take one character with {name}[i] or part of it with {name}[lo:hi]")
        if args[0].step is not None:
            raise LangError(f"line {line}: a substring has no step; write {name}[lo:hi]")
        lo = 1 if args[0].lo is None else self.eval(args[0].lo, env)
        hi = len(text) if args[0].hi is None else self.eval(args[0].hi, env)
        if type_of(lo) not in INT_RANGE or type_of(hi) not in INT_RANGE:
            raise LangError(f"line {line}: substring bounds of '{name}' must be integers")
        if lo < 1 or hi > len(text) or lo > hi + 1:
            raise LangError(f"line {line}: substring {name}[{lo}:{hi}] is outside the string "
                            f"(length {len(text)})")
        return [(int(lo), int(hi))]

    def is_reference(self, e, env):
        """Does this expression name storage (a variable, array element or field)?"""
        if isinstance(e, FieldAccess):
            return (e.args is None or e.bracket) and self.is_reference(e.base, env)       # (x.area() is a call, not storage)
        return isinstance(e, Var) or (isinstance(e, Apply) and e.name in env)

    def record_of(self, base, env, line, temp_ok=False):
        """The Record that `base` names, with the variable it lives in: (record, ref to it)."""
        if self.is_reference(base, env):
            ref = self.resolve(base, env, line)
            value = self.read(ref)
            if isinstance(value, Array):
                raise LangError(f"line {line}: '{ref[2]}' is an array; pick one element before using a field")
            if value is NULL:
                raise LangError(f"line {line}: '{ref[2]}' is null, so it has no fields (check with present())")
            if not isinstance(value, Record):
                raise LangError(f"line {line}: '{ref[2]}' is not a record")
            return value, ref
        if not temp_ok:
            raise LangError(f"line {line}: cannot assign to a field of a computed value")
        value = self.eval(base, env)
        if not isinstance(value, Record):
            raise LangError(f"line {line}: this value is not a record")
        return value, Ref([value.rdef.name, value, False, "const"], None, value.rdef.name)

    def resolve_field(self, t, env, line, temp_ok=False):
        it = self.iface_of(t.base, env)
        if it is not None:
            raise LangError(f"line {line}: '{t.field}' is not available through {it}: "
                            f"a value of an interface type has only the functions it lists")
        rec, ref = self.record_of(t.base, env, line, temp_ok)
        slot = rec.fields.get(t.field)
        if slot is None:
            what = "field or function" if t.args is not None and not t.bracket else "field"
            raise LangError(f"line {line}: {rec.rdef.name} '{ref[2]}' has no {what} '{t.field}'")
        name = f"{ref[2]}.{t.field}"
        fpath = ref.fpath + (t.field,)
        if t.args is None:
            return Ref(slot, None, name, ref.root, ref.rsubs, fpath)
        if isinstance(slot[TYPE], (MapType, SetType)):
            return self.collection_ref(slot, name, t.bracket, t.args, env, line, ref, t.field, t.chain)
        if t.chain is not None:
            raise self.no_chain(name, line)
        if not slot[IS_ARRAY]:
            raise LangError(f"line {line}: field '{name}' is not an array")
        if not t.bracket:
            raise LangError(f"line {line}: index with brackets: write {t.field}[...], not {t.field}(...)")
        return Ref(slot, self.subscripts(slot[VALUE], t.args, env, line, name), name, ref.root, ref.rsubs, fpath)

    def read(self, ref):
        slot, subs, name = ref
        if subs is None:
            return slot[VALUE]
        if isinstance(subs, MapKey):
            if subs.key not in slot[VALUE].data:
                raise LangError(f"line {subs.line}: the map '{name}' has no key {show_value(subs.key)} "
                                f"(test with has({name}, key), or use get({name}, key) ?? default)")
            return slot[VALUE].data[subs.key]
        if not slot[IS_ARRAY]:                  # a substring
            return slot[VALUE][subs[0][0] - 1:subs[0][1]]
        positions, shape = slot[VALUE].section(subs)
        data = slot[VALUE].data
        if not shape:                       # every subscript was a scalar
            return data[positions[0]]
        return Array(shape, [data[p] for p in positions])

    def write(self, ref, v, line):
        slot, subs, name = ref
        part = "part of " if ref.fpath else ""
        if ref.root[INTENT] == "in":
            raise LangError(f"line {line}: '{name}' is {part}an 'in' parameter and cannot be assigned")
        if ref.root[INTENT] == "const":
            raise LangError(f"line {line}: '{name}' is {part}a constant and cannot be assigned")
        where = f"line {line}"
        if isinstance(slot[TYPE], (MapType, SetType)):
            if subs is None:                    # a whole map or set: a copy, so the two stay separate
                slot[VALUE] = self.collection_copy(slot[TYPE], v, f"{where}: '{name}'")
            else:
                slot[VALUE].data[subs.key] = store_value(slot[TYPE].value, v, f"{where}: a value of '{name}'")
            return
        if not slot[IS_ARRAY]:
            if subs is not None:                # a substring keeps the string's length
                lo, hi = subs[0]
                if not isinstance(v, str) or len(v) != hi - lo + 1:
                    raise LangError(f"{where}: {name}[{lo}:{hi}] holds {hi - lo + 1} character{'s' if hi - lo else ''}; "
                                    f"got {show_value(v) if isinstance(v, str) else type_of(v)}")
                slot[VALUE] = slot[VALUE][:lo - 1] + v + slot[VALUE][hi:]
                return
            slot[VALUE] = coerce(slot[TYPE], v, where)
            return
        arr = slot[VALUE]
        if subs is None:
            positions, shape = range(len(arr.data)), list(arr.shape)
        else:
            positions, shape = arr.section(subs)
        if isinstance(v, Array):
            if list(v.shape) != shape:
                raise LangError(f"{where}: array shape mismatch: {fmt_shape(shape)} vs {fmt_shape(v.shape)}")
            values = v.data
        else:
            values = [v] * len(positions)
        values = [coerce(slot[TYPE], x, where) for x in values]   # validate before writing
        for p, x in zip(positions, values):
            arr.data[p] = x

    # -- expressions
    def settled(self, e, left, env):
        """`false and x`, `true or x`: `left`, without working out `x`. An array `x` still gives an array, so it is worked out;
        its type says which it is. Constants and field defaults are worked out before the types are known (they have no
        side effects): there, and where the type is unknown, `x` is tried and an error in it does not count."""
        t = (getattr(self, "_types", None) or {}).get(id(e.right))
        if t is not None and t.known and t.rank == 0:
            return left
        if t is not None and t.known:
            return self.binary(e.op, left, self.eval(e.right, env))
        try:
            right = self.eval(e.right, env)
        except LangError:
            return left
        return self.binary(e.op, left, right) if isinstance(right, Array) else left

    def eval(self, e, env):
        k = type(e)
        if k in (Num, Str, Bool): return e.value
        if k is Evaluated: return e.value
        if k is Var:
            slot = self.lookup(e.name, env)
            v = slot[VALUE]
            if isinstance(slot[TYPE], ProcType):
                raise LangError(f"'{e.name}' is a procedure parameter; call it, or pass it on as an argument")
            if v is None and slot[IS_ARRAY]:
                raise self.not_allocated(e.name)
            if v is None:
                raise LangError(f"'{e.name}' is used before it is assigned")
            return v
        if k is ArrayLit:
            return self.array_literal(e, env)
        if k is MatrixLit:
            return self.matrix_literal(e, env)
        if k is Marked:
            raise LangError(f"line {e.line}: '@' marks an argument of a call statement, as in call swap(@x, @y)")
        if k is CollLit:
            return self.collection_literal(e, env)
        if k is FieldAccess:
            return self.field_value(e, env)
        if k is NamedArg:
            raise LangError("named arguments are only for building records")
        if k is Unary:
            v = self.eval(e.operand, env)
            if v is NULL:
                raise LangError(f"'{e.op}' cannot be used with null; check with present() or use ??")
            if isinstance(v, Record):
                raise LangError(f"records cannot be used with '{e.op}'; use their fields")
            if isinstance(v, (MapValue, SetValue)):
                raise LangError(f"a {type_of(v)} cannot be used with '{e.op}'")
            f = (lambda x: not self.truth(x)) if e.op == "not" else self.negate if e.op == "-" else (lambda x: x)
            return Array(v.shape, [f(x) for x in v.data]) if isinstance(v, Array) else f(v)
        if k is Binary:
            if e.op == "??":                          # the right side is only evaluated when needed
                left = self.eval(e.left, env)
                if left is not NULL:
                    return left
                return self.fallback(e, self.eval(e.right, env))
            left = self.eval(e.left, env)
            if type(left) is bool and (e.op == "and" and not left or e.op == "or" and left):
                return self.settled(e, left, env)
            right = self.eval(e.right, env)
            if type(left) is not type(right):
                left, right = self.adapt_literals(e, left, right)
                if e.op in ("==", "/=") and (left is NULL and type(right) is Array and type(e.left) is not Null
                                             or right is NULL and type(left) is Array and type(e.right) is not Null):
                    items = right if left is NULL else left     # v == k, where k has no value: no element equals it
                    return Array(items.shape, [e.op == "/="] * len(items.data))
            return self.binary(e.op, left, right)
        if k is Null: return NULL
        if k is Apply: return self.apply(e, env)
        if k is SelectExpr: return self.select_expr(e, env)
        raise LangError(f"cannot evaluate {k.__name__}")

    def adapt_literals(self, e, left, right):
        """A real literal next to a real32 value is a real32 (as in Fortran, where `x * 2.0` is single
        precision when x is), instead of promoting the whole expression to a double. In the same way a whole-number
        literal next to an int32 is an int32, so `i + 1` and `seed *% 1103515245` stay 32 bits wide."""
        if type(right) is float and _is_literal(e.right) and _is_real32(left):
            right = SINGLE_LITERALS.get(right) or single_literal(right)
        elif type(left) is float and _is_literal(e.left) and _is_real32(right):
            left = SINGLE_LITERALS.get(left) or single_literal(left)
        elif type(right) is int and _is_literal(e.right) and _narrow_int(left) and _fits(_narrow_int(left), right):
            right = _narrow_int(left)(right)      # a whole-number literal next to an int32 is an int32 (int8, int16 too)
        elif type(left) is int and _is_literal(e.left) and _narrow_int(right) and _fits(_narrow_int(right), left):
            left = _narrow_int(right)(left)
        return left, right

    def negate(self, x):
        t = type(x)
        if t is float or t is complex:
            return -x
        if t is bool:
            raise LangError("'-' needs a number, got logical")
        if t is str:
            raise LangError("'-' needs a number, got string")
        return tag(TYPE_NAMES[t], -x, f"negating {x}")

    def method_of(self, rec, name):
        """The function `name` that the record value `rec` has, or None."""
        return rec.rdef.functions.get(name) if isinstance(rec, Record) else None

    def iface_of(self, base, env):
        """The interface an expression was declared with: a variable, an element, a parameter, or a call of a
        function that returns one. None for anything else (a plain record, a field)."""
        if isinstance(base, Var) or (isinstance(base, Apply) and base.bracket):
            slot = env.get(base.name)
            typ = slot[TYPE] if slot is not None else None
        elif isinstance(base, Apply) and base.name not in env:
            f = self.scope.funcs.get(base.name)
            typ = self.typed(f.ret, self.scopes[id(f)]) if f is not None and isinstance(f.ret, str) else None
        elif isinstance(base, FieldAccess) and (base.args is None or base.bracket) and self.plain_path(base.base, env):
            owner = self.eval(base.base, env)
            slot = owner.fields.get(base.field) if isinstance(owner, Record) else None
            typ = slot[TYPE] if slot is not None else None
        else:
            typ = None
        return typ if isinstance(typ, IfaceType) else None

    def plain_path(self, e, env):
        """Is `e` a variable, an element or a field path whose value can be looked at twice without side effects?"""
        if isinstance(e, Var):
            return e.name in env
        if isinstance(e, Apply):
            return e.bracket and e.name in env and all(self.plain_index(a, env) for a in e.args)
        if isinstance(e, FieldAccess):
            return (e.args is None or e.bracket and all(self.plain_index(a, env) for a in e.args)) \
                and self.plain_path(e.base, env)
        return False

    def plain_index(self, e, env):
        if isinstance(e, (Num, Str, Bool)):
            return True
        if isinstance(e, Var):
            return e.name in env
        if isinstance(e, Unary):
            return self.plain_index(e.operand, env)
        if isinstance(e, Binary):
            return self.plain_index(e.left, env) and self.plain_index(e.right, env)
        return False

    def check_in_interface(self, base, name, env, line):
        """A value whose type is an interface may only use the functions that interface lists."""
        it = self.iface_of(base, env)
        if it is not None and name not in it.idef.functions:
            raise LangError(f"line {line}: '{name}' is not part of {it} (it lists: {', '.join(it.idef.functions)})")

    def method_value(self, e, env):
        """`x.area(args)`: the function the record `x` has by that name, called with `x` as `self`."""
        rec = self.eval(e.base, env)
        f = self.method_of(rec, e.field)
        if f is None:
            return NOT_A_METHOD
        self.check_in_interface(e.base, e.field, env, e.line)
        if f.is_sub:
            raise LangError(f"line {e.line}: '{e.field}' is a subroutine; use 'call ...{e.field}(...)'")
        values = [rec]
        for n, a in enumerate(e.args, 1):
            typ = f.params[n][0] if n < len(f.params) else None
            values.append(self.procedure_argument(f, n, a, env, e.line) if isinstance(typ, ProcType) else self.eval(a, env))
        return self.call_function(f, values, e.line, e)

    shape_arg = None                                  # the argument of size(), shape() and the like being worked out

    def field_value(self, e, env):
        if e.args is not None and not e.bracket:
            v = self.method_value(e, env)
            if v is not NOT_A_METHOD:
                return v
        ref = self.resolve_field(e, env, e.line, temp_ok=True)
        v = self.read(ref)
        if v is None:
            raise LangError(f"line {e.line}: field '{ref[2]}' is used before it is assigned")
        if type(v) is Array and e is not self.shape_arg:
            self.whole_array(v, ref, e.line)
        return v

    def whole_array(self, v, ref, line):
        """Every element of the array field `ref` (or the part `v` of it) must have a value: those of an `out` record start with
        none. (An element of an interface type is looked at where it is used.)"""
        if ref[0][TYPE] in DEFAULTS and any(x is None for x in v.data):
            raise LangError(f"line {line}: field '{ref[2]}' is used before it is assigned")

    # -- select case
    def select_type(self, s, env):
        """`select type x as p`: run the case that names the record `x` holds, with `p` a copy of it as that
        record; the default case gets `p` as the type `x` was declared with."""
        v = self.eval(s.subject, env)
        if v is None:
            raise LangError(f"line {s.line}: the value in 'select type' is used before it is assigned")
        if not isinstance(v, Record):
            raise LangError(f"line {s.line}: select type needs a record or interface value, got {type_of(v)}")
        chosen = default = None
        by_interface = []
        for c in s.cases:
            if c.values is None:
                default = c
                continue
            idef = self.scope.interfaces.get(c.values)
            if idef is not None:
                by_interface.append((c, idef))
                continue
            rdef = self.scope.records.get(c.values)
            if rdef is None:
                raise LangError(f"line {c.line}: select type has no record or interface called '{c.values}' here")
            if v.rdef is rdef:
                chosen = c
        if chosen is None:                            # a record case wins; then the first interface the record fits
            for c, idef in by_interface:
                if not conformance(v.rdef, idef):
                    chosen = c
                    break
        declared = self.iface_of(s.subject, env) or v.rdef.name
        c = chosen or default
        inner = dict(env)
        kind = self.typed(chosen.values) if chosen and chosen.values in self.scope.interfaces else None
        inner[s.var] = [kind or (chosen.values if chosen else declared), v.copy(), False, None]
        try:
            self.exec_block(c.body, inner)
        except _Break:
            pass

    def holds(self, v, name, line):
        """Does the record value `v` fit the record or interface called `name`?"""
        idef = self.scope.interfaces.get(name)
        if idef is not None:
            return not conformance(v.rdef, idef)
        rdef = self.scope.records.get(name)
        if rdef is None:
            raise LangError(f"line {line}: there is no record or interface called '{name}' here")
        return v.rdef is rdef

    def type_test(self, t, env):
        """`x is circle as c`: the environment for the branch (with `c` a copy of the value as that type), or None
        when `x` holds something else."""
        v = self.eval(t.subject, env)
        if v is None:
            raise LangError(f"line {t.line}: the value tested with 'is' is used before it is assigned")
        if not isinstance(v, Record):
            raise LangError(f"line {t.line}: 'is' needs a record or interface value, got {type_of(v)}")
        if not self.holds(v, t.type, t.line):
            return None
        if t.var is None:
            return env
        inner = dict(env)
        inner[t.var] = [self.typed(t.type), v.copy(), False, None]
        return inner

    def case_value(self, e, env, line):
        """A case value is a literal, a signed number or a `const` name."""
        if isinstance(e, Var):
            slot = self.lookup(e.name, env, line)
            if slot[INTENT] != "const" or slot[IS_ARRAY]:
                raise LangError(f"line {line}: case value '{e.name}' is not a scalar const")
            return slot[VALUE]
        v = literal_value(e)
        if v is NOT_LITERAL:
            raise LangError(f"line {line}: a case value must be a literal or the name of a const")
        return v

    def select_index(self, subject, groups, env, line):
        """Which group of case values (a list, or None for default) matches the subject: its index,
        the default's index when nothing matches, or None. The values are evaluated now, checked
        against the subject's type, and must not overlap."""
        v = self.eval(subject, env)
        typ = type_of(v)
        if typ not in INT_RANGE and typ not in ("string", "logical"):
            raise LangError(f"line {line}: select case needs an integer, string or logical value, got {typ}")
        if typ in INT_RANGE:
            typ = "int"                               # any integer width matches the integer case values
        entries, default = [], None                   # entries: (lo, hi, is_point, group)
        for n, values in enumerate(groups):
            if values is None:
                default = n
                continue
            for item in values:
                point = not isinstance(item, Slice)
                lo = self.case_value(item if point else item.lo, env, line) if point or item.lo is not None else None
                hi = lo if point else self.case_value(item.hi, env, line) if item.hi is not None else None
                for x in (lo, hi):
                    if x is not None and typ != ("int" if type_of(x) in INT_RANGE else type_of(x)):
                        raise LangError(f"line {line}: case value {show_value(x)} is {type_of(x)}, "
                                        f"but the select value is {typ}")
                if not point and typ == "logical":
                    raise LangError(f"line {line}: a logical case value cannot be a range")
                if lo is not None and hi is not None and lo > hi:
                    raise LangError(f"line {line}: the range {show_range(lo, hi, False)} is empty")
                entries.append((lo, hi, point, n))
        check_overlap([e[:3] for e in entries], line)
        for lo, hi, _, n in entries:
            if (lo is None or lo <= v) and (hi is None or v <= hi):
                return n
        return default

    def as_kind(self, kind, v, literal):
        """The number `v` of an array literal or a select expression as the `kind` the checker gave it (a real literal made
        a real32 is the single nearest to what is written)."""
        if v is NULL or type_of(v) == kind or type_of(v) not in NUMERIC:
            return v
        if kind == "real32" and type(v) is float and literal:
            return SINGLE_LITERALS.get(v) or single_literal(v)
        return tag(kind, v, "an array literal")

    def select_expr(self, e, env):
        n = self.select_index(e.subject, [a.values for a in e.arms], env, e.line)
        v = self.eval(e.arms[n].value, env)
        t = self.static_type(e)
        if t is not None and t.kind in NUMERIC and isinstance(v, Array):
            return Array(v.shape, [self.as_kind(t.kind, x, True) for x in v.data])
        if t is not None:                                      # the kind of what is written
            return self.as_kind(t.kind, v, _is_literal(e.arms[n].value)) if t.kind in NUMERIC else v
        t, kinds = type_of(v), arm_types(e.arms)      # kinds: arms whose type is known without evaluating
        if kinds - {t}:
            if kinds <= {"int", "real"} and t in ("int", "real"):
                return float(v)                       # integer arms widen to real next to a real arm
            raise LangError(f"line {e.line}: the arms of a select expression have different types "
                            f"({' and '.join(sorted(kinds | {t}))})")
        return v

    def common_shape(self, values):
        shapes = {v.shape for v in values if isinstance(v, Array)}
        if len(shapes) > 1:
            a, b = sorted(shapes)[:2]
            raise LangError(f"array shape mismatch: {fmt_shape(a)} vs {fmt_shape(b)}")
        return shapes.pop()

    def binary(self, op, a, b):
        ta = type(a)
        if ta is type(b):                              # the common case: two plain integers or two doubles
            if ta is int:
                f = FAST_INT.get(op)
                if f is not None:
                    r = f(a, b)
                    if type(r) is int and not LO64 <= r <= HI64:
                        raise LangError(f"integer overflow: {a} {op} {b} does not fit in 64 bits "
                                        f"(use {op}% to wrap)")
                    return r
            elif ta is Int32:                          # two int32 values: check each result against 32 bits
                f = FAST_INT.get(op)
                if f is not None:
                    r = f(a, b)
                    if type(r) is not int:
                        return r                       # a comparison
                    if not LO32 <= r <= HI32:
                        raise LangError(f"{a} {op} {b}: {r} does not fit in int32 (32 bits)")
                    return Int32(r)
            elif ta is float:
                f = FAST_FLOAT.get(op)
                if f is not None:
                    try:
                        r = f(a, b)
                    except ZeroDivisionError:
                        if kinds.IEEE:
                            return ieee_div(a, b)
                        raise LangError("division by zero")
                    if type(r) is float and r - r != 0 and not kinds.IEEE and a - a == 0 and b - b == 0:
                        raise LangError(f"{a} {op} {b} is too large for a real (use 'use ieee' to get Infinity)")
                    return r
            elif ta is Real32:                         # two single-precision values: round each result
                f = FAST_FLOAT.get(op)
                if f is not None:
                    try:
                        r = f(a, b)
                    except ZeroDivisionError:
                        if kinds.IEEE:
                            return Real32(ieee_div(a, b))
                        raise LangError("division by zero")
                    if type(r) is not float:
                        return r                       # a comparison
                    try:
                        r32 = _F32.unpack(_F32.pack(r))[0]
                        if r32 - r32 == 0 or kinds.IEEE or r - r != 0:
                            return Real32(r32)
                    except OverflowError:
                        pass
                    # too large for a real32: the general path reports it
        if a is NULL or b is NULL:
            if op in ("==", "/="):
                return (a is b) == (op == "==")
            raise LangError(f"operator {op!r} cannot be used with null; check with present() or use ??")
        for x in (a, b):
            if isinstance(x, (MapValue, SetValue)):
                if op in ("==", "/="):
                    return collection_equal(a, b) == (op == "==")
                hint = "; maps and sets can be compared with == and /=, not ordered" \
                    if op in ("<", "<=", ">", ">=") else ""
                raise LangError(f"a {type_of(x)} cannot be used with '{op}'{hint}")
        # whole-array operations: scalars broadcast, arrays must have the same shape
        if isinstance(a, Array) or isinstance(b, Array):
            shape = self.common_shape([a, b])
            n = math.prod(shape)
            ad = a.data if isinstance(a, Array) else [a] * n
            bd = b.data if isinstance(b, Array) else [b] * n
            return Array(shape, [self.binary(op, x, y) for x, y in zip(ad, bd)])
        if isinstance(a, Record) or isinstance(b, Record):
            raise LangError(f"records cannot be used with '{op}'; use their fields")
        if op in ("and", "or"):
            self.truth(a); self.truth(b)
            return (a and b) if op == "and" else (a or b)
        if op in ("<", "<=", ">", ">=") and (isinstance(a, complex) or isinstance(b, complex)):
            raise LangError(f"complex numbers cannot be ordered with '{op}'; compare abs() or the parts")
        if op in ("==", "/=", "<", "<=", ">", ">="):
            if (isinstance(a, str), isinstance(a, bool)) != (isinstance(b, str), isinstance(b, bool)):
                raise LangError(f"cannot compare {type_of(a)} with {type_of(b)} using '{op}'")
            if isinstance(a, bool) and op not in ("==", "/="):
                raise LangError(f"logicals can be compared with == and /=, not '{op}'")
            try:
                return COMPARE[op](a, b)
            except TypeError:
                raise LangError(f"cannot compare {type_of(a)} with {type_of(b)} using '{op}'")
        if isinstance(a, str) and op == "+" and isinstance(b, str):
            return a + b
        ka, kb = type_of(a), type_of(b)
        for k in (ka, kb):
            if k not in NUMERIC:
                raise LangError(f"operator {op!r} needs numbers, got {k}")
        kind = result_kind(ka, kb)
        if op[-1] == "%" and len(op) == 2:                 # +% -% *% wrap around instead of failing
            if kind not in INT_RANGE:
                raise LangError(f"operator {op!r} works on integers, got {ka} and {kb}")
            return wrap(kind, raw_arith(op[0], a, b))
        if op == "**" and kind == "real32":                 # gfortran: multiply for a whole exponent, else powf
            try:
                return Real32(single_pow(Real32(float(a)), b if isinstance(b, int) else Real32(float(b))))
            except ZeroDivisionError:
                if kinds.IEEE:
                    return Real32(kinds.INF)
                raise LangError("division by zero")
            except (ValueError, OverflowError) as err:
                if kinds.IEEE:
                    return Real32(float("nan") if isinstance(err, ValueError) else kinds.INF)
                raise LangError(f"{a} ** {b} is {'not a real number' if isinstance(err, ValueError) else 'too large'}")
        r = raw_arith(op, a, b)
        if kinds.too_large(op, a, b, r):
            raise LangError(f"{a} {op} {b} is too large for a real (use 'use ieee' to get Infinity)")
        if kind in INT_RANGE and not isinstance(r, int):    # an integer power of an integer stays an integer
            raise LangError(f"operator {op!r} on {ka} and {kb} did not give an integer")
        return tag(kind, r, f"{a} {op} {b}")

    def apply(self, e, env):
        if e.name == "present" and e.name not in env and "present" not in self.scope.funcs:
            if len(e.args) != 1 or isinstance(e.args[0], (NamedArg, Slice)):
                raise LangError(f"line {e.line}: present() takes one value")
            return self.eval(e.args[0], env) is not NULL
        if e.name == "allocated" and e.name not in env and "allocated" not in self.scope.funcs:
            if len(e.args) != 1 or not isinstance(e.args[0], Var):
                raise LangError(f"line {e.line}: allocated() needs the name of an allocatable array")
            return self.allocatable(e.args[0].name, env, e.line)[VALUE] is not None
        if e.bracket:
            if e.name in env and (env[e.name][IS_ARRAY] or env[e.name][TYPE] in TEXT
                                  or isinstance(env[e.name][TYPE], (MapType, SetType))):
                v = self.read(self.resolve(e, env, e.line))
                if v is None and isinstance(env[e.name][TYPE], IfaceType):
                    raise LangError(f"line {e.line}: an element of '{e.name}' is used before it is assigned")
                return v
            if e.name in env:
                raise LangError(f"line {e.line}: '{e.name}' is not an array" +
                                (f"; call it with parentheses: {e.name}(...)" if isinstance(env[e.name][TYPE], ProcType) else ""))
            raise LangError(f"line {e.line}: '{e.name}' is not an array; call a function with parentheses: {e.name}(...)")
        if e.name in env and isinstance(env[e.name][TYPE], ProcType):    # a call through a procedure parameter
            fn = env[e.name][VALUE]
            if fn.is_sub:
                raise LangError(f"line {e.line}: '{e.name}' is a subroutine; use 'call {e.name}(...)'")
            return self.call_function(fn, self.eval_args(fn, e.args, env, e.line), e.line, e)
        if e.name in env:  # indexing or slicing
            if isinstance(env[e.name][TYPE], (MapType, SetType)):
                return self.read(self.resolve(e, env, e.line))
            if not env[e.name][IS_ARRAY] and env[e.name][TYPE] in TEXT:
                return self.read(self.resolve(e, env, e.line))
            if not env[e.name][IS_ARRAY]:
                raise LangError(f"line {e.line}: '{e.name}' is not an array")
            return self.read(self.resolve(e, env, e.line))
        rdef = self.scope.records.get(e.name)
        if rdef is not None:
            return self.construct(rdef, e, env)
        if any(isinstance(a, NamedArg) for a in e.args):
            raise LangError(f"line {e.line}: named arguments are only for building records")
        f = self.scope.funcs.get(e.name)
        if f is None and e.args and e.name in ("size", "shape", "lbound", "ubound"):
            self.shape_arg = e.args[0]                # only its shape is looked at, so its elements need no values yet
        args = self.eval_args(f, e.args, env, e.line)
        if f is not None:
            if f.is_sub:
                raise LangError(f"line {e.line}: '{e.name}' is a subroutine; use 'call {e.name}(...)'")
            return self.call_function(f, args, e.line, e)
        if e.name in BUILTINS or e.name in ELEMENTAL:
            narrow = [_narrow_int(a) for a in args if _narrow_int(a)]
            if narrow:                                # as in a binary operation: a literal next to an int32 is an int32
                cls = max(narrow, key=NARROW_CLASSES.index)
                args = [cls(a) if type(a) is int and _is_literal(n) and _fits(cls, a) else a
                        for a, n in zip(args, e.args)]
            if any(_is_real32(a) for a in args):      # ... and a real literal next to a real32 is a real32
                args = [SINGLE_LITERALS.get(a) or single_literal(a) if type(a) is float and _is_literal(n) else a
                        for a, n in zip(args, e.args)]
            at = {"maxloc": 1, "minloc": 1, "findloc": 2}.get(e.name, 9)
            if len(args) > at and args[at] == 0 and type(e.args[at]) is not Num and isinstance(args[0], Array) and args[0].rank > 2:
                raise LangError(f"line {e.line}: {e.name}(): dimension must be 1..{args[0].rank}")    # (0, the whole array, gives another shape: written out only)
            result = self.call_builtin(e.name, args, e.line)
            if e.name in ("sum", "product", "dot_product", "matmul"):
                result = self.real_if_real(e, result)
            return result
        raise LangError(f"line {e.line}: unknown function or array '{e.name}'"
                        + name_hint(e.name, [*env, *self.scope.funcs, *self.scope.records, *BUILTINS, *ELEMENTAL]))

    def file_value(self, e, env, line, want=None):
        """The open file an expression names; `want` is "read" or "write" when the use needs that mode."""
        f = self.eval(e, env)
        if not isinstance(f, FileHandle):
            raise LangError(f"line {line}: expected a file, got {type_of(f)}")
        if not f.is_open:
            raise LangError(f"line {line}: the file {'is closed' if f.name else 'was never opened'}"
                            + (f" ('{f.name}')" if f.name else ""))
        if want and f.mode != want and not (want == "write" and f.mode == "append"):
            raise LangError(f"line {line}: '{f.name}' was opened for {f.mode}, so it cannot be used for {want}ing")
        return f

    def open_file(self, args, line, must):
        if len(args) != 2 or not all(isinstance(a, str) for a in args):
            raise LangError(f"line {line}: open needs a file name and a mode, as in open(\"data.txt\", \"read\")")
        name, mode = args
        if mode not in OPEN_MODES:
            raise LangError(f"line {line}: open mode must be \"read\", \"write\" or \"append\", got \"{mode}\"")
        try:
            handle = FileHandle(name, mode, open(name, OPEN_MODES[mode]))
        except OSError as e:
            if must:
                raise LangError(f"line {line}: cannot open '{name}' for {mode}: {e.strerror}")
            return NULL
        self.open_files.append(handle)
        return handle

    def call_builtin(self, name, args, line):
        try:
            problem = arity_problem(name, len(args))
            if problem:
                raise LangError(f"line {line}: {problem}")
            if name == "argument":              # argument(0) is the program name, "" past the last one
                if len(args) != 1 or type_of(args[0]) not in INT_RANGE:
                    raise TypeError("needs one integer")
                return self.args[args[0]] if 0 <= args[0] < len(self.args) else ""
            if name == "argument_count":
                return len(self.args) - 1
            if name == "text":                   # any value as `print` shows it
                if len(args) != 1:
                    raise TypeError("needs one value")
                return args[0] if isinstance(args[0], str) else self.show(args[0])
            if name == "read_line":              # the next whole line of input (or of a file), or null at the end
                if args and not (isinstance(args[0], FileHandle) and args[0].is_open and args[0].mode == "read"):
                    raise TypeError("needs a file that is open for reading")
                text = (args[0].lines if args else self.input).next_line()
                return NULL if text is None else text
            if name in ("open", "try_open"):
                return self.open_file(args, line, name == "open")
            if name in ELEMENTAL:
                if name not in ("merge", "max", "min"):
                    for a in args:
                        bad = next((x for x in (a.data if isinstance(a, Array) else [a]) if isinstance(x, (bool, str))), None)
                        if bad is not None:
                            raise TypeError(f"needs numbers, got {type_of(bad)}")
                f = single_precision(name, ELEMENTAL[name])
                if kinds.IEEE and name in IEEE_MATH:
                    raw = f

                    def f(*xs):
                        try:
                            return raw(*xs)
                        except (ValueError, ZeroDivisionError, OverflowError) as err:
                            return ieee_math(name, xs, err)
                if not any(isinstance(a, Array) for a in args):
                    result = f(*args)
                else:
                    shape = self.common_shape(args)
                    n = math.prod(shape)
                    cols = [a.data if isinstance(a, Array) else [a] * n for a in args]
                    result = Array(shape, [f(*xs) for xs in zip(*cols)])
            else:
                result = BUILTINS[name](*args)
            return self.keep_kind(name, result, args) if name in KEEPS_KIND else result
        except LangError:
            raise
        except (ValueError, TypeError, ZeroDivisionError, OverflowError) as err:
            raise LangError(f"line {line}: {translate_error(name, args, err)}")

    def keep_kind(self, name, result, args):
        """A function of fixed-width numbers gives a result of the same width (`sqrt` of a real32 is a
        real32), and a plain integer result must still fit in 32 bits."""
        ints, single = widest_tag(args)

        def fix(x):
            t = type(x)
            if t is int:
                if abs(x) >= TOO_BIG and name in ("product", "dot_product", "matmul"):
                    raise LangError(f"{name}(): the result does not fit in {ints} ({INT_BITS[ints]} bits)" if ints is not None else
                                    f"{name}(): integer overflow (the result does not fit in 64 bits)")
                if ints is not None:
                    return make_int(ints, x, f"{name}()")
                if not LO64 <= x <= HI64:
                    raise LangError(f"{name}(): integer overflow ({x} does not fit in 64 bits)")
            elif t is float and single:
                return Real32(round32(x))
            return x

        if isinstance(result, Array):
            return Array(result.shape, [fix(x) for x in result.data])
        return fix(result)

    # -- procedures
    def bind(self, f, values, line):
        """Build the callee's environment. `None` marks an unassigned out scalar."""
        env = dict(self.scopes[id(f)].consts)
        for (typ, name, intent), v in zip(f.params, values):
            is_arr = isinstance(v, Array)
            if isinstance(typ, str) and typ.endswith("]"):          # real[] / real[,]: an array of that rank
                if v is not None and (not is_arr or v.rank != typ.count(",") + 1):
                    got = f"a {v.rank}-dimensional array" if is_arr else f"a {type_of(v)}"
                    raise LangError(f"line {line}: argument '{name}' of {f.name} must be "
                                    f"{describe_array_type(typ)}, not {got}")
                typ = typ[:typ.index("[")]
                if is_arr and intent == "in" and v.data and typ in NUMERIC and type_of(v.data[0]) != typ:
                    v = Array(v.shape, [coerce(typ, x, f"line {line}: argument '{name}'") for x in v.data])   # stored as in a variable of that kind
            elif is_arr and isinstance(typ, str):
                raise LangError(f"line {line}: '{name}' of {f.name} is an array: declare it as "
                                f"{typ}[{',' * (v.rank - 1)}] :: {name}")
            typ = self.typed(typ, self.scopes[id(f)])
            if isinstance(v, Record) and v.rdef.name == typ and v.rdef is not self.scopes[id(f)].records.get(typ):
                raise LangError(f"line {line}: argument '{name}' is a {typ}, but not the {typ} that "
                                f"{f.name} was written for (two records share that name)")
            if v is not None and (not is_arr or isinstance(typ, (MapType, SetType))) and not isinstance(typ, ProcType):
                v = coerce(typ, v, f"line {line}: argument '{name}'")
            env[name] = [typ, v, is_arr, intent]
        return env

    def run_body(self, f, env):
        saved, self.scope = self.scope, self.scopes[id(f)]
        self.depth += 1
        try:
            if self.depth > MAX_DEPTH:
                raise LangError(f"'{f.name}' is nested more than {MAX_DEPTH} calls deep: "
                                f"a recursive call that never stops?")
            self.exec_block(f.body, env)
        except _Return as r:
            return r.value
        except RecursionError:
            raise LangError(f"'{f.name}' is nested too deeply to run: a recursive call that never stops?")
        finally:
            self.depth -= 1
            self.scope = saved
        return None

    def pad_optional(self, f, args, line):
        """Check the argument count and fill in null for optional parameters left off the end."""
        most = len(f.params)
        least = most
        while least and is_optional(f.params[least - 1][0]):
            least -= 1
        if not least <= len(args) <= most:
            count = str(most) if least == most else f"{least} to {most}"
            raise LangError(f"line {line}: {f.name} expects {count} arguments, got {len(args)}")
        return list(args) + [NULL] * (most - len(args))

    def call_function(self, f, args, line, node=None):
        many = isinstance(f.ret, ResultList)
        if many and (node is None or node is not self.unpack_node):
            names = ", ".join("abcdefgh"[:len(f.ret.types)])
            raise LangError(f"line {line}: '{f.name}' returns {len(f.ret.types)} results; "
                            f"unpack them: ({names}) = {f.name}(...)")
        if len(args) != len(f.params):
            args = self.pad_optional(f, args, line)
        if f.ret is not None and any(isinstance(v, Array) and self.takes_scalar(typ)
                                     for (typ, _, _), v in zip(f.params, args)):
            return self.elementwise(f, args, line)
        value = self.run_body(f, self.bind(f, args, line))
        if f.ret is None:
            return None
        if many:
            if not isinstance(value, MultiValue):
                raise LangError(f"function {f.name} must return {len(f.ret.types)} values: return a, b")
            return MultiValue(self.result_value(f, typ, v) for typ, v in zip(f.ret.types, value))
        if value is None:
            raise LangError(f"function {f.name} must return a {f.ret}")
        return self.result_value(f, f.ret, value)

    @staticmethod
    def takes_scalar(typ):
        """True for a parameter declared as one number, string or logical (not an array, record or procedure)."""
        return isinstance(typ, str) and typ in TYPES and typ != "file"

    def elementwise(self, f, args, line):
        """`f(v, 5.0)` where `f` wants single values and `v` is an array: call `f` for each element.
        Arrays must share a shape; single values are reused for every element."""
        if isinstance(f.ret, ResultList) or isinstance(f.ret, (MapType, SetType)) or f.ret.endswith("]"):
            raise LangError(f"line {line}: {f.name} returns an array or several results, so it cannot "
                            f"be applied to each element of an array")
        arrays = [v for (typ, _, _), v in zip(f.params, args) if isinstance(v, Array) and self.takes_scalar(typ)]
        shape = arrays[0].shape
        for a in arrays[1:]:
            if a.shape != shape:
                raise LangError(f"line {line}: {f.name} is applied to each element, but the arrays have "
                                f"different shapes ({list(shape)} and {list(a.shape)})")
        out = []
        for k in range(len(arrays[0].data)):
            one = [v.data[k] if isinstance(v, Array) and self.takes_scalar(typ) else v
                   for (typ, _, _), v in zip(f.params, args)]
            out.append(self.result_value(f, f.ret, self.run_body(f, self.bind(f, one, line))))
        return Array(shape, out)

    def exec_each(self, s, env):
        """`do key, value in m` / `do x in s` / `do x in a`. The loop walks a snapshot, so the body may add to or
        remove from the collection (or change the array) without disturbing the loop."""
        c = self.eval(s.source, env)
        held = lambda x: x.copy() if isinstance(x, (Array, SetValue, Record)) else x      # (a change inside one is not seen either)
        if isinstance(c, MapValue):
            want, shape = 2, "do key, value in m"
            rows = [(k, held(x)) for k, x in c.data.items()]
        elif isinstance(c, SetValue):
            want, shape = 1, "do x in s"
            rows = [(k,) for k in c.data]
        elif isinstance(c, Array):
            want, shape = 1, "do x in a"
            rows = [(held(x),) for x in c.data]      # the elements in column-major order, as a snapshot
        else:
            raise LangError(f"line {s.line}: 'do ... in' loops over a map, a set or an array, got {type_of(c)}")
        what = {MapValue: "map", SetValue: "set", Array: "array"}[type(c)]
        if len(s.vars) != want:
            hint = " (to loop over the keys alone, use a set or keys(m))" if want == 2 else ""
            if what == "array":
                hint = " (for the position as well, use do i = 1, size(a))"
            raise LangError(f"line {s.line}: {article(what + ' loop')} takes {'two variables' if want == 2 else 'one variable'}"
                            f", like '{shape}'{hint}")
        refs = [self.resolve(Var(v), env, s.line) for v in s.vars]
        for row in rows:
            for name, ref, value in zip(s.vars, refs, row):
                try:
                    self.write(ref, value, s.line)
                except LangError as e:
                    reason = str(e).split(": ", 1)[-1]
                    part = ("key", "value")[s.vars.index(name)] if want == 2 else "member"
                    raise LangError(f"line {s.line}: loop variable '{name}' takes the {part} of the {what}, "
                                    f"but {reason}") from None
            try:
                self.exec_block(s.body, env)
            except _Cycle as e:
                if not _mine(e, s):
                    raise
            except _Exit as e:
                if not _mine(e, s):
                    raise
                break

    def exec_where(self, s, env, outer=None):
        """`where mask then ... elsewhere ... end where`: each assignment changes only the elements the mask
        selects (or, after `elsewhere`, the ones it does not). The mask is evaluated once, and each right-hand
        side is evaluated for every element, like any array expression. A `where` inside another one works on
        the elements both masks select (`outer` is the elements the enclosing block works on)."""
        mask = self.eval(s.cond, env)
        if not isinstance(mask, Array) or not all(isinstance(x, bool) for x in mask.data):
            raise LangError(f"line {s.line}: 'where' needs an array of logicals, such as a > 0")
        if outer is not None and outer.shape != mask.shape:
            raise LangError(f"line {s.line}: this 'where' has a mask of shape {list(mask.shape)}, "
                            f"but the 'where' around it has shape {list(outer.shape)}")
        mask = Array(mask.shape, list(mask.data))         # (a variable's own array: the block may change it)
        inside = outer.data if outer is not None else [True] * len(mask.data)
        for body, want in ((s.body, True), (s.orelse, False)):
            chosen = Array(mask.shape, [o and m == want for m, o in zip(mask.data, inside)])
            for st in body:
                if isinstance(st, Comment):
                    continue
                try:                                      # an error names the line of its own statement, not of the whole `where`
                    if isinstance(st, Where):
                        self.exec_where(st, env, chosen)
                    else:
                        self.where_assign(st, env, mask, chosen)
                except LangError as err:
                    raise located(err, st.line) from None

    def where_assign(self, st, env, mask, chosen):
        """One assignment inside a `where`: the elements `chosen` get the new value, the others keep what they have."""
        current = self.eval(st.target, env)
        value = self.eval(st.value, env)
        if not isinstance(current, Array) or current.shape != mask.shape:
            raise LangError(f"line {st.line}: inside 'where' every target must be an array with the "
                            f"mask's shape {list(mask.shape)}")
        if isinstance(value, Array):
            if value.shape != mask.shape:
                raise LangError(f"line {st.line}: the value has shape {list(value.shape)}, "
                                f"but the mask has shape {list(mask.shape)}")
            new = [v if m else c for m, v, c in zip(chosen.data, value.data, current.data)]
        else:
            new = [value if m else c for m, c in zip(chosen.data, current.data)]
        self.exec(Assign(st.target, Evaluated(Array(mask.shape, new)), st.line, st.update), env)

    def result_value(self, f, typ, value):
        """One result of `f`, converted to its declared type."""
        if isinstance(typ, str) and typ.endswith("]"):
            return self.array_result(f, value, typ)
        return coerce(self.typed(typ, self.scopes[id(f)]), value, f"function {f.name}")

    def unpack(self, s, env):
        """`(q, @r, _) = f(x)`: call, check the count, then assign each result like a single assignment."""
        saved, self.unpack_node = self.unpack_node, s.value
        try:
            values = self.eval(s.value, env)
        finally:
            self.unpack_node = saved
        who = s.value.field if isinstance(s.value, FieldAccess) else s.value.name
        if not isinstance(values, MultiValue):
            raise LangError(f"line {s.line}: '{who}' returns one result; an unpacking needs a function with "
                            f"several results (write 'x = {who}(...)')")
        if len(values) != len(s.targets):
            raise LangError(f"line {s.line}: '{who}' returns {len(values)} results, "
                            f"but {len(s.targets)} targets are listed")
        for (target, update), value in zip(s.targets, values):
            if target is not None:
                self.exec(Assign(target, Evaluated(value), s.line, update), env)

    def array_result(self, f, value, typ=None):
        """The array a function declared `-> integer[]` returns: the right rank, each element of the element type."""
        typ = typ or f.ret
        elem, rank = typ[:typ.index("[")], typ.count(",") + 1
        if not isinstance(value, Array):
            raise LangError(f"function {f.name} must return {describe_array_type(typ)}, not {type_of(value)}")
        if value.rank != rank:
            raise LangError(f"function {f.name} must return {describe_array_type(typ)}, "
                            f"not a {value.rank}-dimensional array")
        elem = self.typed(elem, self.scopes[id(f)])
        return Array(value.shape, [coerce(elem, x, f"function {f.name}") for x in value.data])

    def reference_of(self, a, env, line):
        """Best-effort (slot, subs) for an argument that names a variable."""
        if isinstance(a, FieldAccess) and self.is_reference(a, env):
            return self.resolve(a, env, line)
        if isinstance(a, Var) and a.name in env:
            return Ref(env[a.name], None, a.name)
        if isinstance(a, Apply) and a.name in env and isinstance(env[a.name][TYPE], MapType) and a.bracket:
            return self.resolve(a, env, line)                  # one entry of a map
        if isinstance(a, Apply) and a.name in env and env[a.name][IS_ARRAY]:
            slot = env[a.name]
            return Ref(slot, self.subscripts(slot[VALUE], a.args, env, line, a.name), a.name)
        return None

    def eval_args(self, f, args, env, line):
        """The values of a call's arguments; where `f` takes a procedure, the argument names one."""
        out = []
        for n, a in enumerate(args):
            typ = f.params[n][0] if f is not None and n < len(f.params) else None
            out.append(self.procedure_argument(f, n, a, env, line) if isinstance(typ, ProcType) else self.eval(a, env))
        return out

    def procedure_argument(self, f, n, a, env, line):
        """The procedure a call passes for parameter `n` of `f`: a bare name (a variable of that name wins, so
        it must itself be a procedure parameter), checked against the parameter's signature."""
        want, pname = f.params[n][0], f.params[n][1]
        where = f"line {line}: argument '{pname}' of {f.name}"
        if not isinstance(a, Var):
            raise LangError(f"{where} must be the name of a procedure")
        if a.name in env:
            slot = env[a.name]
            if not isinstance(slot[TYPE], ProcType):
                raise LangError(f"{where} must be a procedure, but '{a.name}' is a variable")
            got, fn = slot[TYPE], slot[VALUE]
        else:
            fn = self.scope.funcs.get(a.name)
            if fn is None:
                if a.name in BUILTINS or a.name in ELEMENTAL:
                    raise LangError(f"{where}: '{a.name}' is a built-in; write a small function that calls it "
                                    f"and pass that")
                raise LangError(f"{where}: '{a.name}' is not a procedure")
            got = signature_of(fn)
        if got != want:
            raise LangError(f"{where} is {want}, but '{a.name}' is {got}")
        return fn

    def collection_call(self, s, env):
        """`call add(seen, "x")` and `call remove(age, "ann")`: change a set or a map the caller names."""
        what = "a set" if s.name == "add" else "a map or a set"
        if len(s.args) != 2:
            raise LangError(f"line {s.line}: {s.name} expects 2 arguments: call {s.name}({what.split(' ')[-1]}, "
                            f"{'member' if s.name == 'add' else 'key'})")
        marks = s.marks or [False] * len(s.args)
        if not marks[0]:
            raise LangError(f"line {s.line}: {s.name} changes its first argument, so mark it: "
                            f"call {s.name}(@{expr_text(s.args[0])}, ...)")
        if marks[1]:
            raise LangError(f"line {s.line}: '@' marks what the call changes; the {'member' if s.name == 'add' else 'key'} "
                            f"is not changed: remove the '@'")
        first = s.args[0]
        entry = isinstance(first, Apply) and first.bracket and first.name in env and isinstance(env[first.name][TYPE], MapType)
        if not (entry or isinstance(first, FieldAccess) or (isinstance(first, Var) and first.name in env)):
            raise LangError(f"line {s.line}: {s.name} changes {what}, so its first argument must be a variable, "
                            f"a record's field or an entry of a map")
        ref = self.resolve(s.args[0], env, s.line)
        slot = ref[0]
        c = self.read(ref) if isinstance(ref[1], MapKey) else slot[VALUE]   # an entry: its set (a missing key is an error)
        if not isinstance(c, SetValue if s.name == "add" else (MapValue, SetValue)):
            raise LangError(f"line {s.line}: {s.name} needs {what}, but '{ref[2]}' is "
                            f"{'a ' + type_of(c) if c is not None else 'not one'}"
                            + ("; a map gets entries with m[key] = value" if s.name == "add" and isinstance(c, MapValue) else ""))
        if ref.root[INTENT] in ("in", "const"):
            raise LangError(f"line {s.line}: '{ref[2]}' is {'an ' + repr('in') + ' parameter' if ref.root[INTENT] == 'in' else 'a constant'} "
                            f"and cannot be changed")
        key = check_key(_key_kind(c), self.eval(s.args[1], env),
                        f"line {s.line}: the {'map' if isinstance(c, MapValue) else 'set'} '{ref[2]}'",
                        "keys" if isinstance(c, MapValue) else "members")
        if s.name == "add":
            c.data[key] = None
        elif key in c.data:
            del c.data[key]
        else:
            raise LangError(f"line {s.line}: cannot remove {show_value(key)}: '{ref[2]}' has no such "
                            f"{'key' if isinstance(c, MapValue) else 'member'} (test with has first)")

    def call_subroutine(self, s, env):
        args, receiver = s.args, None
        if s.receiver is not None:                   # call x.grow(2.0): x is passed first, as `self`
            receiver = self.eval(s.receiver, env)
            f = self.method_of(receiver, s.name)
            if f is None:
                what = f"a {type_of(receiver)}" if not isinstance(receiver, Record) else f"record {receiver.rdef.name}"
                raise LangError(f"line {s.line}: {what} has no function '{s.name}'")
            self.check_in_interface(s.receiver, s.name, env, s.line)
            args = [s.receiver] + list(s.args)
        else:
            f = self.scope.funcs.get(s.name)
            if s.name in env and isinstance(env[s.name][TYPE], ProcType):    # a call through a procedure parameter
                f = env[s.name][VALUE]
            if f is None and s.name in SUBROUTINE_BUILTINS and s.name not in env:
                return self.collection_call(s, env)
            if f is None:
                raise LangError(f"line {s.line}: unknown subroutine '{s.name}'")
        if not f.is_sub:
            raise LangError(f"line {s.line}: '{s.name}' is a function; use it in an expression")
        problem = mark_problem(f, s)
        if problem:
            raise LangError(f"line {s.line}: {problem}")
        self.pad_optional(f, args, s.line)

        outs, values = [], []   # outs: (param index, reference)
        for n, ((typ, name, intent), a) in enumerate(zip(f.params, args)):
            if intent == "in":
                if n == 0 and receiver is not None:
                    values.append(receiver)           # already evaluated: do not run the receiver twice
                else:
                    value = self.procedure_argument(f, n, a, env, s.line) if isinstance(typ, ProcType) else self.eval(a, env)
                    if type(value) in (Array, MapValue, SetValue) and any(isinstance(x, (Var, Apply)) and x.name in env and env[x.name][INTENT] == "module"
                                                    for x in walk(a)):
                        value = value.copy()          # the procedure may change the module's variable: its parameter keeps what it was given
                    values.append(value)
                continue
            ref = self.resolve(a, env, s.line)
            slot = ref[0]
            entry = isinstance(ref[1], MapKey)
            full = typ                                            # (an array parameter is `integer[]`; below, `integer`)
            typ = typ[:typ.index("[")] if isinstance(typ, str) and typ.endswith("]") else typ
            if ref.root[INTENT] in ("in", "const"):
                what = "an 'in' parameter" if ref.root[INTENT] == "in" else "a constant"
                part = "part of " if ref.fpath else ""
                raise LangError(f"line {s.line}: '{ref[2]}' is {part}{what} and cannot be passed as {intent}")
            through_interface = n == 0 and receiver is not None and isinstance(slot[TYPE], IfaceType)
            wanted = self.typed(typ, self.scopes[id(f)])
            # a variable of a record type may be passed where an interface is wanted, like Fortran's
            # class(shape), intent(inout): the routine can change the record but not what kind it is
            as_record = (isinstance(wanted, IfaceType) and not slot[IS_ARRAY] and slot[TYPE] != typ
                         and isinstance(slot[VALUE], Record) and slot[TYPE] == slot[VALUE].rdef.name)
            have = slot[TYPE].value if entry else slot[TYPE]       # an entry of a map has the map's value type
            if isinstance(have, ArrayOf):
                have, typ = str(have), full                       # an entry that is an array: compare `integer[]` with `integer[]`
            if have != typ and not through_interface and not as_record:   # (an interface value is checked when it is written back)
                raise LangError(f"line {s.line}: argument '{name}' is {typ} but "
                                f"{'an entry of ' if entry else ''}'{ref[2]}' is {have}")
            if as_record:
                problems = conformance(slot[VALUE].rdef, wanted.idef)
                if problems:
                    raise LangError(f"line {s.line}: '{ref[2]}' is a {slot[TYPE]}, which cannot be used as {wanted}: {problems[0]}")
            outs.append((n, ref))
            if entry and intent == "out" and not isinstance(slot[TYPE].value, ArrayOf):
                # an entry passed as out need not exist yet (an array entry is caller-owned storage, like any array)
                values.append(self.new_collection(typ) if isinstance(typ, SetType) else None)
                continue
            current = self.read(ref)                              # (a missing key is the usual missing-key error)
            if isinstance(typ, (MapType, SetType)):
                values.append(self.new_collection(typ) if intent == "out" else current.copy())   # out starts empty
            elif intent == "out" and typ not in DEFAULTS and not isinstance(current, Array):   # an out record starts with no values
                sub = self.scopes[id(f)].records.get(typ)
                values.append(self.new_record(sub, blank=True) if sub else
                              current.copy() if current is not None else None)
            elif isinstance(current, (Array, Record)):
                if type(current) is Array and intent == "inout" and ref.fpath:
                    self.whole_array(current, ref, s.line)
                values.append(current.copy())                     # copy in
            elif intent == "out":
                values.append(None)                               # out: starts unassigned
            elif current is None:
                raise LangError(f"'{ref[2]}' is used before it is assigned")
            else:
                values.append(current)

        # Aliasing: an out/inout variable may not overlap any other argument. Each argument's subscripts and keys run once:
        # an out/inout one keeps the place found above, and an `in` one is looked at again only when it starts at the same
        # variable as an out/inout one (otherwise the two cannot overlap).
        places = dict(outs)
        roots = {id(ref.root) for _, ref in outs}
        for m, a in enumerate(args):
            if m not in places:
                base = a
                while isinstance(base, FieldAccess):
                    base = base.base
                slot = env.get(base.name) if isinstance(base, (Var, Apply)) else None
                places[m] = None if slot is not None and id(slot) not in roots or not isinstance(base, (Var, Apply)) \
                    else self.reference_of(a, env, s.line)
        for n, ref in outs:
            name = ref[2]
            for m, a in enumerate(args):
                other = places[m]
                if m != n and other is not None and aliased(ref, other):
                    raise LangError(f"line {s.line}: '{name}' is passed as {f.params[n][2]} and also "
                                    f"as another argument to {s.name}; arguments must not alias")

        values += [NULL] * (len(f.params) - len(values))          # omitted optional arguments are null
        callee = self.bind(f, values, s.line)
        value = self.run_body(f, callee)
        if value is not None:
            raise LangError(f"line {s.line}: subroutine {s.name} cannot return a value")

        for n, ref in outs:                                       # copy out
            name = f.params[n][1]
            result = callee[name][VALUE]
            if result is None:
                raise LangError(f"line {s.line}: out parameter '{name}' was never assigned in {s.name}")
            if f.params[n][2] == "out" and isinstance(result, Record):
                missing = result.first_unassigned(interfaces=False)
                if missing:
                    raise LangError(f"line {s.line}: out parameter '{name}' was not fully assigned in "
                                    f"{s.name}: '{name}.{missing}' has no value")
            want = self.typed(f.params[n][0], self.scopes[id(f)])
            if (isinstance(want, IfaceType) and not isinstance(ref[0][TYPE], IfaceType)
                    and isinstance(result, Record) and result.rdef.name != ref[0][TYPE]):
                raise LangError(f"line {s.line}: '{ref[2]}' is a {ref[0][TYPE]}, but {s.name} put a {result.rdef.name} in "
                                f"'{name}': a {f.params[n][2]} parameter of an interface type can change the value, "
                                f"not what kind of record it is")
            self.write(ref, result, s.line)


if os.environ.get("BOREAS_TYPE_ORACLE"):                 # development only: check the type checker against this interpreter
    from .typecheck import install_oracle
    install_oracle(Interp, os.environ["BOREAS_TYPE_ORACLE"])


if os.environ.get("BOREAS_COMPILE_CORPUS"):               # development only: collect the programs the tests run
    from .cgen import install_corpus_dump
    install_corpus_dump(Interp, os.environ["BOREAS_COMPILE_CORPUS"])
