"""The values Boreas programs work with (numbers of each width, text, arrays, structs, maps) and the built-in functions, as Python
computes them. Programs are compiled (cgen.py); this is what the compiler and the checker use to work out constants, the defaults
of struct fields and starting values, and to know which names are built in."""
import cmath
import inspect
import math
import operator
import re
import sys
from itertools import product
from .lexer import LangError
from .parser import *
from .kinds import *
from . import kinds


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
    """A file that was never opened: what a `file` variable holds until the program runs."""
    def copy(self):
        return self

    def __str__(self):
        return "file(unopened)"


UNOPENED = FileHandle()


class IfaceType(str):
    """The type of a variable, parameter or result declared with an interface: its name (so it still compares
    equal to the written type), carrying the interface so that a value can be checked against it."""
    def __new__(cls, name, idef):
        obj = str.__new__(cls, name)
        obj.idef = idef
        return obj


def signature_text(f, name):
    """`function(real) -> real` for a function a struct or interface has (self left out)."""
    modes = ("" if f.params[0][2] == "in" else f"{f.params[0][2]} self; ")
    rest = ", ".join(("" if i == "in" else i + " ") + str(t) for t, _, i in f.params[1:])
    return f"{'subroutine' if f.is_sub else 'function'} {name}({modes}{rest})" + (f" -> {f.ret}" if f.ret else "")


def conformance(rdef, idef):
    """What keeps `rdef` (a struct) from being used as `idef` (an interface): a list of problems, empty if it fits.
    The signatures must match without `self`; a struct may have more functions than the interface lists.
    The answer is kept on the struct, together with the interface, so a freed interface's id is never reused."""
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


def type_of(v):
    name = TYPE_NAMES.get(type(v))
    if name is not None: return name
    if isinstance(v, FileHandle): return "file"
    if isinstance(v, Array): return "array"
    if isinstance(v, MapValue): return "map"
    if isinstance(v, SetValue): return "set"
    if isinstance(v, Struct): return v.rdef.name
    if v is NULL: return "null"
    return "?"


def coerce(typ, value, what):
    """Assignment rules. Integers go into any integer width if the value fits, integers and
    smaller reals widen to a real, and a real64 rounds into a real32; everything else must match.
    Only an optional type (`integer?`) can hold null."""
    if isinstance(typ, IfaceType):
        if not isinstance(value, Struct):
            raise LangError(f"{what}: cannot assign {type_of(value)} to {typ}")
        problems = conformance(value.rdef, typ.idef)
        if problems:
            raise LangError(f"{what}: {value.rdef.name} cannot be used as {typ}: {problems[0]}")
        return value.copy()
    if isinstance(typ, (MapType, SetType)):
        return collection_check(typ, value, what)
    got = type_of(value)
    if got == typ:
        return value.copy() if isinstance(value, Struct) else value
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


# --- Structs -----------------------------------------------------------
class Struct:
    """A value of a struct type. `fields` maps a field name to a variable slot
    [type, value, is_array, intent] (a field's intent is always None; whether it may be
    written is decided by the variable the struct lives in)."""

    def __init__(self, rdef, fields):
        self.rdef, self.fields = rdef, fields

    def copy(self):
        return Struct(self.rdef, {n: [t, v.copy() if isinstance(v, (Struct, Array, MapValue, SetValue)) else v, ia, None]
                                  for n, (t, v, ia, _) in self.fields.items()})

    def first_unassigned(self, prefix="", interfaces=True):
        """The dotted path of the first scalar field that holds no value yet, else None. With `interfaces` false a
        field of an interface type may stay unassigned (it can be left empty in an `out` struct)."""
        for n, (t, v, is_array, _) in self.fields.items():
            if not interfaces and isinstance(t, IfaceType):
                continue
            for sub in (v.data if isinstance(v, Array) else [] if is_array else [v]):       # (an array not allocated is no mistake)
                if isinstance(sub, Struct):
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
        return Array(self.shape, [x.copy() if isinstance(x, Struct) else x for x in self.data])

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


def _sorted_places(name, a, descending):
    """The places (from 0) of the elements of the vector `a` in order. Equal elements keep the order they had, also with the
    largest first, and a NaN goes last either way."""
    _need_array(name, a, rank=(1,))
    wrong = next((x for x in a.data if isinstance(x, (bool, complex)) or not isinstance(x, (int, float, str))), None)
    if wrong is not None:
        raise LangError(f"{name}() needs numbers or strings that can be ordered, got {type_of(wrong)}s")
    if not isinstance(descending, bool):
        raise LangError(f"{name}(): descending must be true or false, got {type_of(descending)}")
    places = [i for i, x in enumerate(a.data) if x == x]
    return sorted(places, key=lambda i: a.data[i], reverse=descending) + [i for i, x in enumerate(a.data) if x != x]


def _sort(a, descending=False):
    return Array(a.shape, [a.data[i] for i in _sorted_places("sort", a, descending)]) if isinstance(a, Array) else _need_array("sort", a)


def _sort_index(a, descending=False):
    places = _sorted_places("sort_index", a, descending)
    return Array((len(places),), [i + 1 for i in places])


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
    if type_of(a) != type_of(b) and not (isinstance(a, Struct) and isinstance(b, Struct)):   # (two interface values: the checker compared them)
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
# memory runs out, which would differ between the compiler and the program). cruntime.h has the same number.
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
        if isinstance(x, (Array, Struct)) or x is NULL or isinstance(x, complex):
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
    "text": None,                                     # (see call_builtin)
    "random": None, "clock": None, "argument": None, "argument_count": None, "read_line": None,      # only known when the program runs
    "nan": lambda: float("nan"), "infinity": lambda: kinds.INF,
    "open": None, "try_open": None, "exists": None, "read_bytes": None,
    "size": _size, "shape": _shape, "reshape": _reshape, "matmul": _matmul,
    "flatten": _flatten, "transpose": _transpose, "cshift": _cshift, "sort": _sort, "sort_index": _sort_index, "dot_product": _dot_product, "allocated": _allocated, "present": _present, "need": _need,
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


SUBROUTINE_BUILTINS = {"add", "remove", "seed"}      # `call add(@set, x)`, `call remove(@map_or_set, key)`, `call seed(42)`
NAMED_ARGUMENTS = {"sort": "descending", "sort_index": "descending"}      # the built-ins with an argument that is written with its name
YIELDING = {"sort", "sort_index", "clock", "read_bytes"}           # a struct may have the name of one of these (they came later): the program's own wins


PURE_BUILTINS = (set(BUILTINS) | set(ELEMENTAL)) - {"allocated", "present", "random", "clock", "read_line", "argument", "open", "try_open", "exists",
                                                    "argument_count", "read_bytes"}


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
