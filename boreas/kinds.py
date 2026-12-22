"""Fixed-width numbers.

Plain Python `int` is Boreas's `int` (64 bits, checked) and plain `float` is `real` (a double). The
other widths are subclasses, so a value carries its kind and arithmetic can pick the right one:
int8, int16, int32, real32."""
import ctypes
import ctypes.util
import math
import struct
from .lexer import LangError


class Int8(int): __slots__ = ()
class Int16(int): __slots__ = ()
class Int32(int): __slots__ = ()
class Real32(float): __slots__ = ()


INT_RANGE = {"int8": (-2 ** 7, 2 ** 7 - 1), "int16": (-2 ** 15, 2 ** 15 - 1),
             "int32": (-2 ** 31, 2 ** 31 - 1), "int": (-2 ** 63, 2 ** 63 - 1)}
INT_CLASS = {"int8": Int8, "int16": Int16, "int32": Int32, "int": int}
INT_ORDER = ["int8", "int16", "int32", "int"]              # narrowest first
INT_BITS = {"int8": 8, "int16": 16, "int32": 32, "int": 64}
LO32, HI32 = INT_RANGE["int32"]
LO64, HI64 = INT_RANGE["int"]

TYPE_NAMES = {bool: "logical", int: "int", Int8: "int8", Int16: "int16", Int32: "int32",
              float: "real", Real32: "real32", str: "string", complex: "complex"}
NUMERIC = {"int", "int8", "int16", "int32", "real", "real32", "complex"}
TAGGED = (Int8, Int16, Int32, Real32)

# `int64` and `real64` are other spellings of the plain types.
SPELLINGS = {"int64": "int", "real64": "real"}
KIND_TYPES = ["int8", "int16", "int32", "int64", "real32", "real64"]

REAL32_MAX = 3.4028234663852886e38
REAL32_TINY = 1.1754943508222875e-38
REAL32_EPSILON = 2.0 ** -23

_F32 = struct.Struct("f")

INF = float("inf")
IEEE = False        # set by the interpreter: True for a program that says `use ieee`


def set_ieee(on):
    global IEEE
    IEEE = bool(on)


def ieee_text(x, width=None):
    """NaN / Infinity / -Infinity written as gfortran writes them (shorter forms in a narrow field),
    or None when x is an ordinary number."""
    if x != x:
        return "NaN" if width is None or width == 0 or width >= 3 else "*" * width
    if x == INF:
        return "Infinity" if width is None or width == 0 or width >= 8 else "Inf" if width >= 3 else "*" * width
    if x == -INF:
        return "-Infinity" if width is None or width == 0 or width >= 9 else "-Inf" if width >= 4 else "*" * width
    return None


# --- single-precision library functions ---------------------------------
# Fortran computes sin(x) for a real(4) with the C library's sinf, not with a double-precision sin
# rounded to single, and the two differ in the last bit now and then (a few percent of the time for
# atan). Boreas calls the same sinf, expf, ... the platform's gfortran does, so a real32 program gives
# the same bits; where the library cannot be loaded it falls back to double precision rounded to single.
SINGLE_UNARY = {"sin": "sinf", "cos": "cosf", "tan": "tanf", "asin": "asinf", "acos": "acosf", "atan": "atanf",
                "sinh": "sinhf", "cosh": "coshf", "tanh": "tanhf", "asinh": "asinhf", "acosh": "acoshf",
                "atanh": "atanhf", "exp": "expf", "log": "logf", "log10": "log10f", "erf": "erff", "erfc": "erfcf",
                "gamma": "tgammaf", "log_gamma": "lgammaf"}
SINGLE_BINARY = {"atan2": "atan2f", "hypot": "hypotf", "pow": "powf"}
_single_cache = {}
_libm = []


def single_function(name):
    """The C library's single-precision version of a math function (by Boreas name, or "pow"), or None."""
    if name in _single_cache:
        return _single_cache[name]
    fn = None
    c_name = SINGLE_UNARY.get(name) or SINGLE_BINARY.get(name)
    if c_name is not None:
        try:
            if not _libm:
                _libm.append(ctypes.CDLL(ctypes.util.find_library("m")))
            fn = getattr(_libm[0], c_name)
            fn.restype = ctypes.c_float
            fn.argtypes = [ctypes.c_float] * (2 if name in SINGLE_BINARY else 1)
        except (OSError, AttributeError, TypeError):
            fn = None
    _single_cache[name] = fn
    return fn


_double_cache = {}


def libm_function(c_name):
    """A double-precision C library function of one double (`j0`) or of an int and a double (`jn`), or None."""
    if c_name not in _double_cache:
        fn = None
        try:
            if not _libm:
                _libm.append(ctypes.CDLL(ctypes.util.find_library("m")))
            fn = getattr(_libm[0], c_name)
            fn.restype = ctypes.c_double
            fn.argtypes = [ctypes.c_int, ctypes.c_double] if c_name in ("jn", "yn") else [ctypes.c_double]
        except (OSError, AttributeError, TypeError):
            fn = None
        _double_cache[c_name] = fn
    return _double_cache[c_name]


def single_check(name, r, xs):
    """A library result that is NaN or infinite where the arguments were finite is a domain or range
    error, which stops the program unless the file says `use ieee`."""
    if IEEE or (r == r and abs(r) != INF) or any(x != x or abs(x) == INF for x in xs):
        return r
    if r != r:
        raise ValueError("math domain error")
    if name in ("log", "log10", "atanh", "gamma", "log_gamma"):
        raise ValueError("math domain error")
    raise OverflowError("math range error")


def single_pow(a, b):
    """a ** b for single-precision operands, the way gfortran does it: a whole-number exponent multiplies
    (repeated squaring, each product rounded to single), any other exponent calls powf."""
    if isinstance(b, int) and not isinstance(b, bool):
        n = abs(b)
        if n == 0:
            return 1.0
        x, y = float(a), (float(a) if n % 2 else 1.0)
        while n >> 1:
            n >>= 1
            x = round32(x * x)
            if n % 2:
                y = round32(y * x)
        if b < 0:
            if y == 0:
                raise ZeroDivisionError("zero to a negative power")
            return round32(1.0 / y)
        return y
    fn = single_function("pow")
    if fn is None:
        return round32(float(a) ** float(b))
    return single_check("pow", fn(a, b), (a, b))


def ieee_div(a, b):
    """a / b for numbers when b is zero, as IEEE arithmetic has it: Infinity with the sign of the
    answer, and NaN for 0/0."""
    if a != a or a == 0:
        return float("nan")
    return math.copysign(INF, a) * math.copysign(1.0, b)


def _round32(x):
    try:
        return _F32.unpack(_F32.pack(x))[0]
    except OverflowError:
        return float("inf") if x > 0 else float("-inf")


def round32(x):
    """The nearest single-precision value to x."""
    r = _round32(x)
    if r in (float("inf"), float("-inf")) and x - x == 0 and not IEEE:      # x was finite
        raise LangError(f"{x!r} is too large for real32")
    return r


def shortest32(x):
    """The shortest decimal text that reads back as the same single-precision value."""
    special = ieee_text(x)
    if special is not None:
        return special
    for digits in range(1, 10):
        text = f"{x:.{digits}g}"
        if _round32(float(text)) == x:
            break
    return repr(float(text))        # written as a real is: 100.0, 1e-05, 1e+20 (not 1e+02)


def make_int(kind, value, what="value"):
    lo, hi = INT_RANGE[kind]
    if not lo <= value <= hi:
        raise LangError(f"{what}: {value} does not fit in {kind} ({INT_BITS[kind]} bits)")
    return INT_CLASS[kind](value)


def lit_int(v):
    """An integer literal is a plain `int`; one that does not fit in 64 bits is left for the caller to refuse."""
    return v


def int_div(a, b):
    """Integer division truncating toward zero, exact for any size."""
    if b == 0:
        raise LangError("integer division by zero")
    q = abs(a) // abs(b)
    return -q if (a < 0) != (b < 0) else q


TOO_BIG = 2 ** 127           # a whole-number result this large (or larger) is not written out in a message


def int_pow(a, b):
    if b >= 0:
        if b > 1 and abs(a) > 1:                # (2 ** 9000000000 would take all the memory there is)
            r = a ** b if b < 127 or b == 127 and a == -2 else None
            if r is None or abs(r) >= TOO_BIG:
                kind = result_kind(TYPE_NAMES[type(a)], TYPE_NAMES[type(b)])
                raise LangError(f"{a} ** {b}: the result is too large for an {kind} ({INT_BITS[kind]} bits)")
            return r
        return a ** b
    if a == 0:
        raise LangError("zero cannot be raised to a negative integer power")
    if a == 1:
        return 1
    if a == -1:
        return 1 if b % 2 == 0 else -1
    return 0                                    # 1 / a**|b| truncates to zero


def finite(*xs):
    return all(x - x == 0 for x in xs)


def too_large(op, a, b, r):
    """A real result that is infinite where both operands were finite is an overflow, which stops the program
    unless the file says `use ieee`."""
    return not IEEE and type(r) is float and r - r != 0 and finite(a, b)


def raw_arith(op, a, b):
    """The arithmetic result as an untagged Python number."""
    try:
        if op == "+": return a + b
        if op == "-": return a - b
        if op == "*": return a * b
        if op == "/":
            if isinstance(a, int) and isinstance(b, int):
                return int_div(a, b)
            return a / b
        if op == "**":
            if isinstance(a, int) and isinstance(b, int):
                return int_pow(a, b)
            r = a ** b
            if type(r) is complex and not isinstance(a, complex) and not isinstance(b, complex):
                if IEEE:                                        # (-8.0) ** (1.0 / 3.0)
                    return float("nan")
                raise LangError(f"({a}) ** {b} is not a real number (a negative number to a fractional power); "
                                f"for a complex root write cmplx(a, 0.0) ** b")
            return r
    except ZeroDivisionError:
        if IEEE and op == "/":
            return ieee_div(a, b)
        if IEEE and op == "**":                                 # 0.0 ** -1
            return INF
        raise LangError("division by zero")
    except OverflowError:
        if IEEE:
            odd = isinstance(b, int) and b % 2 == 1
            return -INF if odd and a < 0 else INF
        raise LangError(f"{a} {op} {b} is too large")
    raise LangError(f"unknown operator {op}")


def result_kind(ka, kb):
    """The kind of `a op b`: the wider of the two, with a real beating an integer."""
    if ka == kb:
        return ka
    if "complex" in (ka, kb):
        return "complex"
    if ka in ("real", "real32") or kb in ("real", "real32"):
        return "real" if "real" in (ka, kb) else "real32"
    return ka if INT_ORDER.index(ka) > INT_ORDER.index(kb) else kb


def tag(kind, r, what="result"):
    """Give an untagged Python number `r` the kind `kind`, checking it fits."""
    if kind == "real":
        return float(r)
    if kind == "real32":
        return Real32(round32(float(r)))
    if kind == "complex":
        return complex(r)
    return make_int(kind, r, what)


def wrap(kind, r):
    """Two's-complement wrap-around of an integer result to `kind`."""
    bits = INT_BITS[kind]
    half = 1 << (bits - 1)
    return INT_CLASS[kind](((r + half) % (1 << bits)) - half)


def widest_tag(args):
    """For a function applied to `args`: the kind its result should keep, or None. Tagged integer
    arguments give the widest integer kind; real32 arguments give real32 unless a real64 is mixed in."""
    ints, real32, real64, plain = None, False, False, False
    for a in args:
        v = a
        if hasattr(a, "data"):
            if not a.data:
                continue
            v = a.data[0]
        t = type(v)
        if t is Real32:
            real32 = True
        elif t is float:
            real64 = True
        elif t in (Int8, Int16, Int32):
            k = TYPE_NAMES[t]
            if ints is None or INT_ORDER.index(k) > INT_ORDER.index(ints):
                ints = k
        elif t is int:
            plain = True                      # a 64-bit `int` next to a narrower one: the result is the wider
    if plain and ints is not None:
        ints = "int"
    return ints, (real32 and not real64)
