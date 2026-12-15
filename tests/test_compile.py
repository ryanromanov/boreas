"""The compiler (boreas build): every program must print what the interpreter prints, and fail the way it fails
(the same message on stderr, the same exit code). Skipped when there is no C compiler."""
import glob, os, subprocess, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from boreas.cgen import find_compiler

ROOT = os.path.join(os.path.dirname(__file__), "..")
HAVE_CC = find_compiler() is not None


def boreas(*args, **kw):
    return subprocess.run([sys.executable, "-m", "boreas", *args], cwd=ROOT, capture_output=True, text=True,
                          stdin=subprocess.DEVNULL, timeout=300, **kw)


def same_as_interpreter(test, source, release=False, name="p"):
    """Compile `source`, run both, and compare stdout, stderr and the exit code."""
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, name + ".bor")
        exe = os.path.join(tmp, name)
        with open(path, "w") as f:
            f.write(source)
        built = boreas("build", path, "-o", exe, *(["--release"] if release else []))
        test.assertEqual(built.returncode, 0, built.stderr)
        compiled = subprocess.run([exe], capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=300)
        interpreted = boreas(path)
        test.assertEqual(compiled.stdout, interpreted.stdout, "stdout")
        test.assertEqual(compiled.stderr, interpreted.stderr, "stderr")
        test.assertEqual(compiled.returncode, interpreted.returncode, "exit code")
        return interpreted


def rejected_alike(test, path, built):
    """Whether `built` (emit-c or build of `path`, which failed) stopped on a type error, as the interpreter does before
    running anything: then the two must say the same thing and give the same exit code."""
    if not built.stderr.startswith("error: line "):
        return False
    interpreted = boreas(path)
    test.assertEqual(interpreted.stdout, "", "the interpreter ran some of a program with a type error")
    test.assertEqual(built.stderr, interpreted.stderr)
    test.assertEqual(built.returncode, interpreted.returncode)
    return True


def prog(body, defs=""):
    return defs + "program t\n" + body + "\nend program\n"


@unittest.skipUnless(HAVE_CC, "needs a C compiler")
# one program per case: each stops with an error, or prints, at the very ends of the integer ranges
def lowest(kind, name="a"):
    text = {"int": "-9223372036854775807", "int32": "-2147483647"}[kind]
    return f"  {kind} :: {name}\n  {name} = {text}\n  {name} = {name} - 1\n"


EXTREME_CASES = {}
for _k in ("int", "int32"):
    for _j in ("int", "int32"):
        for _b in ("-3", "0", "3"):
            EXTREME_CASES[f"sign {_k} {_j} {_b}"] = lowest(_k) + f"  {_j} :: b\n  b = {_b}\n  println(sign(a, b))"
        EXTREME_CASES[f"dim {_k} {_j}"] = f"  {_k} :: a\n  {_j} :: b\n  a = 2147483647\n  b = -3\n  println(dim(a, b))\n" + lowest(_j, "c") + "  println(dim(1, c))"
    EXTREME_CASES[f"abs {_k}"] = lowest(_k) + "  println(abs(a))"
EXTREME_CASES["mod zero"] = "  int :: b = 0\n  println(mod(5, 3))\n  println(mod(5, b))"
EXTREME_CASES["mod large"] = lowest("int") + "  int :: b = 9007199254740993\n  println(mod(a, 9223372036854775807), mod(a, -1), mod(b, 10), mod(-b, 10), mod(b, b + 2), mod(9223372036854775807, b))"
for _call in ("fixed(1.5, 1000000)", "fixed(1.5, 2, 1000000)", "fixed(1.5, 2, 1000001)", "scientific(0.0, 1000000, 0, \"fortran\")",
              "scientific(1.5, 1000000)", "general(0.001, 1000000)", "general(0.0, 1000000, 0, \"fortran\")", "general(1.5, 3, 1000001)",
              "right(1, 1000000)", "right(1, 1000001)", "left(\"a\", 1000000)", "left(\"a\", 9223372036854775807)",
              "repeat(\"a\", 1000000)", "repeat(\"a\", 1000001)", "repeat(\"abc\", 333333)", "repeat(\"abc\", 333334)"):
    EXTREME_CASES[f"limit {_call}"] = f"  println(len({_call}))"
for _text, _k in (("ab", "9223372036854775807"), ("abcd", "4611686018427387905"), ("", "9223372036854775807"), ("", "0"), ("ab", "0"), ("ab", "3")):
    EXTREME_CASES[f"repeat {_text!r} {_k}"] = f'  int :: k\n  k = {_k}\n  println("[" + repeat("{_text}", k) + "]")'
for _x in ("0.0", "-0.0", "1.5", "0.001", "-1234.5678"):
    for _n in ("800", "1000001", "9223372036854775807"):
        for _fn, _tail in (("fixed", ""), ("fixed", ", 12"), ("scientific", ""), ("general", ""), ("scientific", ', 12, "fortran"'), ("general", ', 12, "fortran"')):
            EXTREME_CASES[f"{_fn} {_x} {_n} {_tail}"] = f"  println({_fn}({_x}, {_n}{_tail}))"


# `do key, value in m` over a map whose values are sets or arrays
LOOP_NEST_DEFS = """subroutine bump(inout int[] :: a)
  @a[1] = a[1] + 100
end subroutine
subroutine reset(inout map[string, int[]] :: m)
  @m["c"] = [555]
  @m["b"][1] = 444
end subroutine
subroutine walk(inout map[string, int[]] :: m)
  string :: k
  int[1] :: v
  do k, v in m
    println(k, v)
    @m[k] = v + 1
  end do
end subroutine
subroutine grow(inout set[int] :: s)
  call add(@s, 99)
end subroutine
subroutine wipe(inout map[string, set[int]] :: m)
  call add(@m["b"], 77)
  call remove(@m, "c")
end subroutine
function first(map[string, int[]] :: m) -> int
  string :: k
  int[1] :: v
  do k, v in m
    return v[1]
  end do
  return 0
end function
function build() -> map[string, set[int]]
  map[string, set[int]] :: g
  g["z"] = {26}
  return g
end function

"""


def _loop_over(kind, values, var, change):
    fill = "".join(f'  m["{k}"] = {v}\n' for k, v in zip("abc", values))
    return (f'  {kind} :: m\n  {kind} :: o\n  {var} :: v\n  {var} :: w\n  string :: k\n  string :: j\n{fill}  do k, v in m\n    println(k, v)\n'
            f'    if k == "a" then\n      {change}\n    end if\n  end do\n  println(m, k, v)')


LOOP_NEST_CASES = {}
for _c in ('n = 1', 'm["b"] = [7]', 'm["b"] = [7, 8]', 'call remove(@m, "b")', 'm = o', 'm = m', 'call bump(@m["b"])', 'call reset(@m)', 'call walk(@m)', 'm["z"] = [26]',
           'm[k] = v + 1', 'v[1] = 50\n      println(m[k], v)', 'println(m["b"][1], sum(m["b"]), first(m))', 'exit', 'cycle', 'stop 3',
           'do j, w in m\n        m[j] = w * 2\n      end do', 'call remove(@m, "a")\n      call remove(@m, "b")\n      m["b"] = [9]'):
    LOOP_NEST_CASES["arrays " + _c] = _loop_over("map[string, int[]]", ["[1]", "[2]", "[3]"], "int[1]", _c) if _c != "n = 1" else _loop_over("map[string, int[]]", ["[1]"], "int[1]", "println(size(m))")
for _c in ('m["b"] = {7}', 'm["b"] = m["a"]', 'call wipe(@m)', 'call grow(@m["b"])', 'call grow(@m[k])\n      println(m[k], v)', 'call remove(@m, "b")', 'm = o', 'm = build()', 'call add(@w, 5)\n      println(m[k], v, w)',
           'call add(@v, 50)\n      println(m[k], v)', 'println(has(m["b"], 2), size(m["b"]))', 'do j, w in m\n        println(j, w)\n      end do'):
    LOOP_NEST_CASES["sets " + _c] = _loop_over("map[string, set[int]]", ["{1}", "{2}", "{3}"], "set[int]", _c)
LOOP_NEST_CASES["empty"] = '  map[string, int[]] :: m\n  int[3] :: v = 4\n  string :: k = "none"\n  do k, v in m\n    println("never")\n  end do\n  println(k, v)'
LOOP_NEST_CASES["reals"] = '  map[int, real[]] :: m\n  real[2] :: v\n  int :: k\n  m[5] = [1.5, 2.5]\n  m[-1] = [3.0, 4.0]\n  do k, v in m\n    println(k, v)\n  end do'
LOOP_NEST_CASES["texts"] = '  map[int, set[string]] :: m\n  set[string] :: v\n  int :: k\n  m[1] = {"x", "y"}\n  m[2] = {}\n  do k, v in m\n    println(k, v)\n  end do'
LOOP_NEST_CASES["shape"] = '  map[string, int[]] :: m\n  int[2] :: v\n  string :: k\n  m["a"] = [1, 2]\n  m["b"] = [3]\n  do k, v in m\n    println(k, v)\n  end do'
LOOP_NEST_CASES["shape zero"] = '  map[int, real[]] :: m\n  real[0] :: v\n  int :: k\n  m[1] = [1.0]\n  do k, v in m\n    println(k, v)\n  end do'
LOOP_NEST_REFUSED = []
for _kind, _values, _var, _changes in (
        ("map[string, int[]]", ["[1]", "[2]"], "int[1]", ['m["b"][1] = 5', 'call one(@m["b"][1])']),
        ("map[string, set[int]]", ["{1}", "{2}"], "set[int]", ['call add(@m["b"], 7)', 'call remove(@m["b"], 2)'])):
    for _c in _changes:
        LOOP_NEST_REFUSED.append(_loop_over(_kind, _values, _var, _c))
LOOP_NEST_REFUSED_DEFS = """subroutine bump(inout int[] :: a)
end subroutine
subroutine one(inout int :: x)
end subroutine

"""

# the entry of a map of sets or arrays, used inside a procedure (the C writer once looked these up in another procedure's variables)
ENTRY_IN_PROC = {}
for _name in ("m", "g"):
    ENTRY_IN_PROC["set " + _name] = ('subroutine s(inout map[string, set[int]] :: m, int :: n)\n  int :: x\n  call add(@m["b"], 77)\n  call remove(@m["b"], 2)\n  call add(@m["b"], n)\n'
                                     '  println(m["b"], size(m["b"]), has(m["b"], 77), m)\n  do x in m["b"]\n    println(x)\n  end do\nend subroutine\n'
                                     f'program t\n  map[string, set[int]] :: {_name}\n  {_name}["b"] = {{2}}\n  call s(@{_name}, 5)\n  println({_name})\nend program\n')
    ENTRY_IN_PROC["record " + _name] = ('record r\n  map[string, set[int]] :: m\nend record\nsubroutine s(inout r :: b, int :: n)\n  call add(@b.m["b"], n)\n  println(b.m["b"], size(b.m["b"]))\nend subroutine\n'
                                        f'program t\n  r :: {_name}\n  {_name}.m["b"] = {{2}}\n  call s(@{_name}, 5)\n  println({_name})\nend program\n')


class ProgramTests(unittest.TestCase):
    def test_the_examples_in_tests_compiled(self):
        for path in sorted(glob.glob(os.path.join(ROOT, "tests", "compiled", "*.bor"))):
            with self.subTest(os.path.basename(path)):
                same_as_interpreter(self, open(path).read())

    def test_the_examples_in_examples(self):
        # the committed ones, named, so that other files in examples/ are left alone
        for name in ("arrays", "collections", "collections_limits", "hello", "matrix", "modules", "multiple_results",
                     "records", "scene", "shapes", "subroutines", "tour"):
            with self.subTest(name):
                same_as_interpreter(self, open(os.path.join(ROOT, "examples", name + ".bor")).read())

    def test_what_is_not_compiled_yet_in_tests_parity(self):
        # Each program in tests/parity is something the interpreter runs and the compiler still refuses: the list of what
        # is left before the compiler can do all the interpreter does. When one compiles, move it to tests/compiled.
        for path in sorted(glob.glob(os.path.join(ROOT, "tests", "parity", "*.bor"))):
            with self.subTest(os.path.basename(path)):
                self.assertEqual(boreas(path).returncode, 0, "the interpreter should run it")
                built = boreas("emit-c", path)
                self.assertIn("not supported by the compiler yet", built.stderr,
                              "it compiles now: move it to tests/compiled")

    def test_the_same_in_release_mode(self):
        for path in sorted(glob.glob(os.path.join(ROOT, "tests", "compiled", "*.bor"))):
            with self.subTest(os.path.basename(path)):
                same_as_interpreter(self, open(path).read(), release=True)


# real32 mistakes: each one stops the program, and under `use ieee` gives the IEEE answer instead (both compared)
REAL32_CASES = {
    "overflow in +": "  real32 :: x = 3.0e38\n  println(x + x)",
    "overflow in *": "  real32 :: x = 3.0e38\n  println(x * 10)",
    "overflow in a whole power": "  real32 :: x = 1.0e20\n  println(x ** 2)",
    "overflow in a long whole power": "  real32 :: x = 100.0\n  println(x ** 40)",
    "overflow in a real power": "  real32 :: x = 100.0\n  real32 :: y = 30.0\n  println(x ** y)",
    "a negative base to a fractional power": "  real32 :: x = -8.0\n  real32 :: y = 0.5\n  println(x ** y)",
    "zero to a negative power": "  real32 :: x = 0.0\n  println(x ** -2)",
    "a real stored in a real32": "  real :: r = 1.0e39\n  real32 :: x = r\n  println(x)",
    "a real assigned to a real32": "  real :: r = 1.0e39\n  real32 :: x\n  x = r\n  println(x)",
    "a literal too large for real32": "  real32 :: x = 1.0\n  println(x + 1.0e39)",
    "division by zero": "  real32 :: x = 1.0\n  real32 :: z = 0.0\n  println(x / z)",
    "sqrt of a negative": "  real32 :: x = -4.0\n  println(sqrt(x))",
    "sqrt of a negative element": "  real32[3] :: x = [1.0, -4.0, 9.0]\n  println(sqrt(x))",
    "log of zero": "  real32 :: x = 0.0\n  println(log(x))",
    "log of a negative array": "  real32[2] :: x = [2.0, -1.0]\n  println(log10(x))",
    "exp overflow": "  real32 :: x = 100.0\n  println(exp(x))",
    "real32 of a large real": "  real :: r = 1.0e39\n  println(real32(r))",
    "a sum too large": "  real32[2] :: x = 3.0e38\n  println(sum(x))",
    "a dot_product too large": "  real32[2] :: x = 1.0e20\n  println(dot_product(x, x))",
    "mod by zero": "  real32 :: x = 5.0\n  real32 :: z = 0.0\n  println(mod(x, z))",
}

OUT_DEFS = {
    "an out parameter read before it is assigned": "subroutine s(out int :: k)\n  println(k)\n  @k = 5\nend subroutine\n",
    "an out parameter never assigned": "subroutine s(out int :: k, int :: c)\n  if c > 0 then\n    @k = 5\n  end if\nend subroutine\n",
    "an out parameter used to start a value": "subroutine s(out int :: k)\n  int :: a = k\n  @k = 5\nend subroutine\n",
    "an unassigned out parameter passed as inout": "subroutine s(out int :: k)\n  call u(@k)\n  @k = 5\nend subroutine\nsubroutine u(inout int :: j)\n  @j = j + 1\nend subroutine\n",
    "an out parameter handed on to a callee that does not assign it": "subroutine s(out int :: k)\n  @k = 1\n  call u(@k)\nend subroutine\nsubroutine u(out int :: j)\n  println(1)\nend subroutine\n",
    "an out array given the wrong shape": "subroutine s(out int[] :: v)\n  @v = [7, 8, 9]\nend subroutine\n",
}

MATH_CASES = {
    'asin2': '  real :: x = 2.0\n  println(asin(x))',
    'acos2': '  int :: x = 2\n  println(acos(x))',
    'acosh0': '  real :: x = 0.5\n  println(acosh(x))',
    'atanh1': '  real :: x = 1.0\n  println(atanh(x))',
    'atanh2': '  real32 :: x = 2.0\n  println(atanh(x))',
    'sinhbig': '  real :: x = 1000.0\n  println(sinh(x))',
    'coshbig32': '  real32 :: x = 100.0\n  println(cosh(x))',
    'asinarr': '  real[3] :: v = [0.1, 5.0, 0.9]\n  println(asin(v))',
    'floorbig': '  real :: x = 1.0e30\n  println(floor(x))',
    'floorbig32': '  real32 :: x = 3.0e9\n  println(nint(x))',
    'aintinf': '  real :: x = 0.0\n  println(aint(1.0 / x))',
    'conv_big': '  real :: x = 1.0e10\n  println(int32(x))',
    'conv_big2': '  int :: n = 5000000000\n  println(int32(n))',
    'conv_big3': '  real :: x = 1.0e20\n  println(int64(x))',
    'signover': '  int :: a = -9223372036854775807 - 1\n  println(sign(a, 1))',
    'signover32': '  int32 :: a = -2147483647 - 1\n  println(sign(a, 1))',
    'modzero': '  int :: z = 0\n  println(modulo(5, z))',
    'modzero2': '  real :: z = 0.0\n  println(modulo(5.0, z))',
    'modzero3': '  real :: z = 0.0\n  println(modulo(5, z))',
    'dimover': '  int :: a = 9223372036854775807\n  int :: b = -5\n  println(dim(a, b))',
    'dimover32': '  int32 :: a = 2147483647\n  int32 :: b = -5\n  println(dim(a, b))',
    'conv_inf': '  real :: x = 0.0\n  println(int64(1.0 / x))',
    'conv_inf2': '  real :: x = 0.0\n  println(int32(-1.0 / x))',
}

RECORD_DEFS = 'record point\n  real :: x\n  real :: y = 2\nend record\nrecord small\n  int32 :: a\n  real32 :: r = 1\n  logical :: f\n  int :: n = -5\nend record\nrecord box\n  point :: lo\n  point :: hi\n  small :: s\nend record\nfunction mk(real :: a) -> point\n  return point(a, a * 2.0)\nend function\nfunction bump(point :: p) -> point\n  return point(p.x + 1.0, p.y)\nend function\nsubroutine grow(inout point :: p)\n  @p.x = p.x * 2.0\n  @p.y = p.y + 1\nend subroutine\nsubroutine set_small(inout small :: s, int :: v)\n  @s.a = v\nend subroutine\nfunction area(box :: b) -> real\n  return (b.hi.x - b.lo.x) * (b.hi.y - b.lo.y)\nend function\nfunction nothing(real :: a) -> point\n  if a > 0.0 then\n    return point(a, a)\n  end if\nend function\n'
RECORD_CASES = {'defaults': '  point :: p\n  small :: s\n  box :: b\n  println(p)\n  println(s)\n  println(b)', 'construct': '  point :: p = point(1, 2)\n  small :: s = small(7, 2, true)\n  println(p, s)\n  println(point(x = 3.0), small(f = true, a = 9))', 'int_into_real': '  point :: p\n  p.x = 3\n  p.y = p.x + 1\n  println(p)', 'real32_field': '  small :: s\n  s.r = 16777217\n  println(s.r)\n  s.r = 0.1\n  println(s.r, s.r * 2.0)', 'real32_over': '  small :: s\n  s.r = 1.0e39\n  println(s.r)', 'ctor_over': '  small :: s = small(5000000000, 1, true)\n  println(s)', 'ctor_over_named': '  small :: s = small(f = false, a = 5000000000)\n  println(s)', 'assign_over': '  small :: s\n  s.a = 2147483647\n  println(s.a)\n  s.a = 2147483648\n  println(s.a)', 'copy': '  point :: a = point(1.0, 2.0)\n  point :: b\n  b = a\n  a.x = 9.0\n  println(a, b)', 'nested': '  box :: b\n  b.lo.x = 1.0\n  b.hi = point(4.0, 6.0)\n  b.s.a = 3\n  println(b)\n  println(area(b))\n  b.lo = b.hi\n  b.hi.x = 0.0\n  println(b.lo, b.hi)', 'funcs': '  point :: p = mk(2.5)\n  println(p, bump(p), bump(bump(p)))', 'inout': '  point :: p = mk(1.0)\n  call grow(@p)\n  call grow(@p)\n  println(p)\n  box :: b\n  call grow(@b.lo)\n  println(b)', 'inout_small': '  small :: s\n  call set_small(@s, 5000000000)\n  println(s)', 'inout_small_ok': '  small :: s\n  call set_small(@s, 12)\n  println(s)', 'loop': '  point :: p\n  int :: i\n  do i = 1, 5\n    call grow(@p)\n  end do\n  println(p.x, p.y)', 'decl_in_loop': '  int :: i\n  do i = 1, 2\n    point :: p\n    println(p)\n  end do', 'no_return': '  println(nothing(1.0))\n  println(nothing(-1.0))', 'cond': '  point :: p = mk(3.0)\n  if p.x > 2.0 and p.y < 10.0 then\n    println("yes", p.x)\n  end if', 'neg_default': '  small :: s\n  println(s.n, -s.n)', 'logical': '  small :: s\n  println(s.f)\n  s.f = not s.f\n  println(s.f)', 'print_mix': '  point :: p\n  println(1, p, 2.5, p.x)', 'ieee_inf': '  point :: p\n  p.x = 1.0e308\n  p.x = p.x * 10.0\n  println(p)', 'div_zero': '  point :: p\n  println(p.y / p.x)'}
RECORD_DEFS_2 = 'record point\n  real :: x\n  real :: y = 2\nend record\nrecord other\n  int :: n\nend record\nsubroutine two(inout point :: p, inout real :: v)\n  @p.x = v\n  @v = 1.0\nend subroutine\nfunction fact(int :: n) -> int\n  if n <= 1 then\n    return 1\n  end if\n  return n * fact(n - 1)\nend function\nfunction flip(point :: p) -> point\n  return point(p.y, p.x)\nend function\n'
RECORD_CASES_2 = {'rec_to_real': '  point :: p\n  real :: x\n  x = p\n  println(x)', 'real_to_rec': '  point :: p\n  p = 3.0\n  println(p)', 'rec_to_other': '  point :: p\n  other :: o\n  o = p\n  println(o)', 'int_into_logical_field': '  point :: p\n  p.x = true\n  println(p)', 'real_into_int_field': '  other :: o\n  o.n = 2.5\n  println(o)', 'ctor_real_into_int': '  other :: o = other(2.5)\n  println(o)', 'ctor_too_many': '  point :: p = point(1.0, 2.0, 3.0)\n  println(p)', 'ctor_missing': '  other :: o = other()\n  println(o)', 'ctor_unknown_field': '  point :: p = point(z = 1.0)\n  println(p)', 'ctor_twice': '  point :: p = point(1.0, x = 2.0)\n  println(p)', 'no_such_field': '  point :: p\n  println(p.z)', 'alias': '  point :: p\n  call two(@p, @p.x)\n  println(p)', 'alias2': '  point :: p\n  call two(@p, p.x)\n  println(p)', 'recursion': '  println(fact(10), fact(20), fact(21))', 'flip': '  println(flip(flip(point(1.0, 5.0))))', 'op': '  point :: p\n  point :: q\n  println(p + q)', 'cmp': '  point :: p\n  point :: q\n  println(p == q)', 'neg': '  point :: p\n  println(-p)', 'abs_rec': '  point :: p\n  println(abs(p))', 'size_rec': '  point :: p\n  println(size(p))', 'field_of_call': '  println(flip(point(1.0, 2.0)).x)', 'index_rec': '  point :: p\n  println(p[1])', 'field_index': '  point :: p\n  println(p.x[1])', 'if_rec': '  point :: p\n  if p then\n    println(1)\n  end if', 'do_rec': '  point :: p\n  do p = 1, 3\n    println(1)\n  end do', 'redecl': '  point :: p\n  point :: p\n  println(p)', 'decl_diff_scope': '  point :: p = point(1.0, 2.0)\n  if p.x > 0.0 then\n    point :: q = flip(p)\n    println(q)\n  end if', 'assign_real32': '  point :: p\n  real32 :: r = 1.5\n  p.x = r\n  println(p)', 'int32_field_arith': '  point :: p\n  int32 :: k = 5\n  p.y = k\n  println(p)'}


RECORD_DEFS_3 = 'record acc\n  int32 :: n = 0\n  real32 :: r = 0.5\n\n  subroutine add(inout self, int :: by)\n    @self.n = self.n + by\n  end subroutine\n\n  function plus(self, int32 :: k) -> int32\n    return self.n + k\n  end function\n\n  function half(self) -> real32\n    return self.r / 2.0\n  end function\n\n  function copy_with(self, int :: m) -> acc\n    return acc(m, self.r)\n  end function\n\n  function down(self, int :: k) -> int\n    if k <= 0 then\n      return 0\n    end if\n    return k + self.down(k - 1)\n  end function\n\n  function never(self) -> int\n    if self.n > 100 then\n      return 1\n    end if\n  end function\nend record\n\nfunction add(int :: a, int :: b) -> int\n  return a + b\nend function\n\nfunction total(acc :: a) -> int\n  return add(a.n, 1) + a.plus(2)\nend function\n'
RECORD_CASES_3 = {'basic': '  acc :: a\n  call @a.add(5)\n  println(a.n, a.plus(3), a.half(), total(a))', 'overflow_method': '  acc :: a\n  call @a.add(2147483647)\n  call @a.add(1)\n  println(a)', 'plus_overflow': '  acc :: a\n  call @a.add(2147483647)\n  println(a.plus(1))', 'copy_with': '  acc :: a\n  acc :: b\n  b = a.copy_with(7)\n  println(a, b, b.copy_with(8).n)', 'chain': '  acc :: a\n  println(a.copy_with(3).copy_with(4).plus(1))', 'recursion': '  acc :: a\n  println(a.down(100))', 'deep': '  acc :: a\n  println(a.down(20000))', 'never': '  acc :: a\n  println(a.never())', 'never2': '  acc :: a\n  println(1)\n  println(a.never() + 1)', 'ieee_half': '  acc :: a\n  a.r = 3.0e38\n  println(a.half() * 4.0)', 'in_loop': '  acc :: a\n  int :: i\n  do i = 1, 10\n    call @a.add(i)\n  end do\n  println(a.n)', 'two_receivers': '  acc :: a\n  acc :: b\n  call @a.add(1)\n  call @b.add(a.plus(1))\n  println(a, b)', 'wrong_args': '  acc :: a\n  println(a.plus())', 'too_many': '  acc :: a\n  println(a.plus(1, 2))', 'no_method': '  acc :: a\n  println(a.nothing())', 'call_func': '  acc :: a\n  call a.plus(1)', 'unmarked': '  acc :: a\n  call a.add(1)', 'field_then_method': '  acc :: a\n  a.n = 5\n  println(a.half(), a.plus(a.n))'}


RECORD_DEFS_4 = 'record person\n  string :: name = "anon"\n  int :: age = 3\n  string :: tag\n\n  function greet(self) -> string\n    return "hi " + self.name + "/" + self.tag\n  end function\n\n  function older(self, int :: by) -> person\n    return person(self.name + "+", self.age + by, upper(self.tag))\n  end function\n\n  subroutine rename(inout self, string :: s)\n    @self.name = s + self.name\n  end subroutine\nend record\n\nrecord team\n  person :: lead\n  person :: other\n  string :: title = "team"\n  int32 :: size = 2\nend record\n\nfunction make(string :: n) -> person\n  person :: p\n  p.name = n\n  p.tag = n + n\n  return p\nend function\n\nfunction swap_names(team :: t) -> team\n  team :: r = t\n  r.lead.name = t.other.name\n  r.other.name = t.lead.name\n  return r\nend function\n\nsubroutine grow(inout team :: t)\n  @t.title = t.title + "!"\n  @t.lead.name = t.lead.name + "?"\nend subroutine\n\nsubroutine grow2(inout string :: s)\n  @s = s + "<"\nend subroutine\n\nfunction lastname(person :: p) -> string\n  return p.name\nend function\n'
RECORD_CASES_4 = {'defaults': '  person :: p\n  println(p)\n  println(p.name, len(p.name), len(p.tag), p.tag == "")', 'construct': '  person :: p = person("bob", 41, "t")\n  println(p)\n  println(person(tag = "z"))\n  println(person(age = 9, name = "q"))', 'copy_semantics': '  person :: p = person("bob", 41, "t")\n  person :: q = p\n  q.name = "changed"\n  println(p, q)\n  p = q\n  p.age = 1\n  println(p, q)', 'self_assign': '  person :: p = person("bob", 41, "t")\n  p = p\n  println(p)\n  p.name = p.name + p.name\n  println(p)', 'method': '  person :: p = person("bob", 41, "t")\n  println(p.greet())\n  println(p.older(2))\n  println(p.older(2).older(3).greet())\n  call @p.rename("mr ")\n  println(p)', 'fn_return': '  person :: p = make("ann")\n  println(p, make("x").name, lastname(make("yy")), len(make("zzz").tag))\n  p = make(p.name + "2")\n  println(p)', 'nested': '  team :: t = team(make("a"), make("b"))\n  println(t)\n  team :: u = swap_names(t)\n  println(u, t)\n  call grow(@t)\n  println(t)\n  u = t\n  u.lead.tag = "new"\n  println(t.lead.tag, u.lead.tag)', 'loop': '  person :: p = person("", 0, "")\n  int :: i\n  do i = 1, 200\n    p = person(text(i) + "-" + p.name, i, text(i))\n    if len(p.name) > 20 then\n      p = person("", 0, "")\n    end if\n  end do\n  println(p)', 'loop_temps': '  int :: i\n  int :: s = 0\n  do i = 1, 300\n    s = s + len(make(text(i)).tag) + len(make("a").older(i).name)\n  end do\n  println(s)', 'cond_temps': '  person :: p = make("abc")\n  if make("x").name == "y" then\n    println(1)\n  else if p.older(1).name == "abc+" then\n    println(2)\n  end if\n  int :: i = 0\n  do while make(text(i)).age < 3 and i < 4\n    i = i + 1\n  end do\n  println(i)', 'field_text_ops': '  person :: p = make("hello")\n  println(upper(p.name), p.name + "/" + p.tag, p.name == p.tag, index(p.tag, "lo"), right(p.name, 9), len_trim(p.name))', 'inout_field': '  person :: p = make("hello")\n  call grow2(@p.name)\n  println(p)', 'in_param': '  team :: t = team(make("a"), make("b"))\n  println(lastname(t.other), lastname(t.lead))', 'print_in_print': '  println(make("abc"), person("m", 1, "n"))', 'local_in_fn': '  println(swap_names(team(make("a"), make("b"))))', 'missing_tag_ok': '  team :: t\n  println(t)\n  t.title = ""\n  println(t, t.size)'}
RECORD_DEFS_5 = 'record sp\n  real :: x = 1.5\n  int32 :: k = 2\n\n  subroutine bump(inout self, int :: by)\n    @self.k = self.k + by\n  end subroutine\n\n  function sum2(self) -> real\n    return self.x + self.k\n  end function\nend record\n\nrecord dp\n  string :: name = "a"\n  sp :: inner\n  int :: n = 0\n\n  function label(self) -> string\n    return self.name + "#" + text(self.n)\n  end function\nend record\n\nfunction total(sp[] :: v) -> real\n  real :: s = 0.0\n  int :: i\n  do i = 1, size(v)\n    s = s + v[i].x\n  end do\n  return s\nend function\n\nfunction names(dp[] :: v) -> string\n  string :: s = ""\n  int :: i\n  do i = 1, size(v)\n    s = s + v[i].name + ","\n  end do\n  return s\nend function\n\nsubroutine fill(inout sp[] :: v)\n  int :: i\n  do i = 1, size(v)\n    @v[i].x = i * 2.0\n    @v[i].k = i\n  end do\nend subroutine\n\nsubroutine fill_d(inout dp[] :: v)\n  int :: i\n  do i = 1, size(v)\n    @v[i].name = v[i].name + text(i)\n    @v[i] = dp(v[i].name + "!", v[i].inner, i)\n  end do\nend subroutine\n\nsubroutine one(inout sp :: p)\n  @p.x = p.x * 10.0\nend subroutine\n\nsubroutine one_d(inout dp :: p)\n  @p.name = p.name + "?"\nend subroutine\n\nsubroutine setx(inout real :: x)\n  @x = 99.0\nend subroutine\n\nfunction first_name(dp[] :: v) -> string\n  return v[1].name\nend function\n'
RECORD_CASES_5 = {'defaults': '  sp[3] :: a\n  dp[2] :: b\n  println(a, b, size(a), size(b))', 'elements': '  sp[3] :: a\n  a[2].x = 4.0\n  a[1] = sp(9.0, 7)\n  println(a, a[1].x, a[3].k, a[2])', 'elements_d': '  dp[3] :: a\n  a[2].name = "mid"\n  a[1] = dp("first", sp(1.0, 1), 5)\n  a[3].inner.x = 8.0\n  println(a, a[1].inner.k, a[2].label(), a[1].label())', 'copy': '  sp[3] :: a\n  sp[3] :: b\n  a[1].x = 5.0\n  b = a\n  a[2].x = 6.0\n  println(a, b)', 'copy_d': '  dp[2] :: a\n  dp[2] :: b\n  a[1].name = "one"\n  b = a\n  a[1].name = "changed"\n  b[2].name = "b2"\n  println(a, b)', 'self_copy': '  dp[2] :: a\n  a[1].name = "keep"\n  a = a\n  a[2] = a[1]\n  a[1].name = "x"\n  println(a)', 'elem_to_scalar': '  dp[2] :: a\n  a[1].name = "keep"\n  dp :: q = a[1]\n  q.name = "q"\n  println(a[1].name, q.name)\n  a[2] = q\n  q.name = "z"\n  println(a)', 'literal_init': '  sp[2] :: a = [sp(1.0, 1), sp(2.0, 2)]\n  println(a)', 'literal_init_d': '  dp[2] :: a = [dp("p", sp(), 1), dp("q", sp(3.0, 3), 2)]\n  println(a, names(a))', 'literal_assign': '  dp[2] :: a\n  a = [dp("p", sp(), 1), dp("q", sp(3.0, 3), 2)]\n  println(a)', 'literal_wrong_size': '  sp[3] :: a = [sp(1.0, 1), sp(2.0, 2)]\n  println(a)', 'assign_wrong_size': '  sp[3] :: a\n  sp[2] :: b\n  b = a\n  println(b)', 'broadcast': '  sp[3] :: a\n  a = sp(7.0, 7)\n  println(a)', 'broadcast_init': '  sp[2] :: a = sp(7.0, 7)\n  println(a)', 'oob': '  sp[3] :: a\n  println(a[4])', 'oob0': '  sp[3] :: a\n  a[0].x = 1.0', 'oob_write': '  sp[3] :: a\n  a[4] = sp()', 'oob_field_order': '  sp[3] :: a\n  int :: i = 5\n  a[i].x = a[1].x / 0.0', 'zero_len': '  sp[0] :: a\n  println(a, size(a))', 'neg_len': '  int :: n = -1\n  sp[n] :: a\n  println(1)', 'dims_expr': '  int :: n = 2\n  sp[n + 1] :: a\n  println(size(a))', 'params': '  sp[4] :: a\n  call fill(@a)\n  println(a, total(a))', 'params_d': '  dp[2] :: a\n  call fill_d(@a)\n  println(a, names(a), first_name(a))', 'inout_element': '  sp[2] :: a\n  call one(@a[2])\n  call @a[1].bump(3)\n  println(a, a[1].sum2(), a[2].sum2())', 'inout_element_d': '  dp[2] :: a\n  call one_d(@a[1])\n  call one_d(@a[1])\n  println(a)', 'inout_field': '  sp[2] :: a\n  call setx(@a[2].x)\n  println(a)', 'loop': '  sp[5] :: a\n  int :: i\n  do i = 1, 5\n    a[i] = sp(i * 1.0, i)\n    a[i].k = a[i].k + a[1].k\n  end do\n  println(a)', 'loop_temps': '  dp[3] :: a\n  int :: i\n  int :: s = 0\n  do i = 1, 400\n    a = [dp(text(i), sp(), i), dp("b", sp(1.0, 1), 2), a[1]]\n    a[2].name = a[2].name + a[1].name\n    s = s + len(a[2].name) + len(a[3].label())\n  end do\n  println(s, a)', 'nested_read': '  dp[2] :: a\n  a[2].inner.k = 6\n  println(a[2].inner.k + 1, a[2].inner.x * 2.0)', 'element_method': '  sp[2] :: a\n  a[1].x = 3.0\n  println(a[1].sum2() + a[2].sum2())', 'index_expr': '  sp[3] :: a\n  int :: i = 1\n  a[i + 1].x = 2.0\n  a[a[2].k].x = 7.0\n  println(a)', 'print_each': '  dp[2] :: a\n  println(a[1])\n  println(a[2].name, a[1].inner)', 'empty_literal': '  sp[1] :: a = [sp()]\n  println(a)', 'section': '  sp[3] :: a\n  println(a[1:2])', 'allocatable': '  allocatable sp[] :: a\n  allocate a[2]\n  println(size(a))', 'two_dim': '  sp[2, 2] :: a\n  println(a)', 'cmp': '  sp[2] :: a\n  sp[2] :: b\n  println(a == b)'}
IFACE_DEFS = 'interface figure\n  function name(self) -> string\n  function area(self) -> real\n  subroutine grow(inout self, real :: k)\n  function scaled(self, real :: k, string :: tag) -> string\nend interface\n\nrecord circle is figure\n  string :: label = "circle"\n  real :: r = 1.0\n  function name(self) -> string\n    return self.label\n  end function\n  function area(self) -> real\n    return 3.0 * self.r ** 2\n  end function\n  subroutine grow(inout self, real :: k)\n    @self.r = self.r * k\n    @self.label = self.label + "+"\n  end subroutine\n  function scaled(self, real :: k, string :: tag) -> string\n    return tag + text(self.r * k)\n  end function\nend record\n\nrecord rect\n  real :: w = 2.0\n  real :: h = 1.0\n  function name(self) -> string\n    return "rect"\n  end function\n  function area(self) -> real\n    return self.w * self.h\n  end function\n  subroutine grow(inout self, real :: k)\n    @self.w = self.w * k\n  end subroutine\n  function scaled(self, real :: k, string :: tag) -> string\n    return tag + text(self.w * k)\n  end function\nend record\n\nrecord other\n  int :: n = 1\n  function name(self) -> string\n    return "other"\n  end function\nend record\n\ninterface sized\n  function area(self) -> real\nend interface\n\nfunction make(int :: n) -> figure\n  if n > 0 then\n    return circle("c" + text(n), n * 1.0)\n  end if\n  return rect()\nend function\n\nfunction pick(figure :: a, figure :: b, logical :: first) -> figure\n  if first then\n    return a\n  end if\n  return b\nend function\n\nfunction total(figure[] :: v) -> real\n  real :: s = 0.0\n  int :: i\n  do i = 1, size(v)\n    s = s + v[i].area()\n  end do\n  return s\nend function\n\nsubroutine show(figure :: f)\n  println(f.name(), f.area())\nend subroutine\n\nsubroutine widen(inout figure :: f)\n  call @f.grow(2.0)\nend subroutine\n\nsubroutine fill(inout figure[] :: v)\n  @v[1] = circle()\n  @v[2] = rect(3.0, 4.0)\nend subroutine\n\nfunction by_size(sized :: s) -> real\n  return s.area()\nend function\n\nfunction none_ret(int :: n) -> figure\n  if n > 5 then\n    return rect()\n  end if\nend function\n'
IFACE_CASES = {'assign_print': '  figure :: f\n  circle :: c = circle("x", 5.0)\n  f = c\n  c.r = 1.0\n  println(f, f.area(), c)', 'init': '  figure :: f = rect(3.0, 4.0)\n  println(f, f.name(), f.area())', 'reassign_kinds': '  figure :: f = rect()\n  println(f)\n  f = circle("q", 2.0)\n  println(f)\n  f = rect(9.0, 9.0)\n  println(f)', 'method_sub': '  figure :: f = circle()\n  call @f.grow(2.0)\n  call @f.grow(2.0)\n  println(f)\n  f = rect()\n  call @f.grow(5.0)\n  println(f)', 'method_args': '  figure :: f = circle("c", 2.0)\n  println(f.scaled(3.0, "s="))\n  f = rect()\n  println(f.scaled(2.0, "w="))', 'copy_semantics': '  figure :: f = circle("c", 2.0)\n  figure :: g = f\n  call @f.grow(10.0)\n  println(f, g)\n  g = f\n  call @g.grow(2.0)\n  println(f, g)', 'results': '  figure :: f = make(2)\n  println(f, make(0), make(3).area(), make(1).name())\n  f = make(0)\n  println(f)', 'pick': '  figure :: a = circle()\n  figure :: b = rect()\n  println(pick(a, b, true), pick(a, b, false), pick(circle("z", 1.0), b, true).name())', 'param_record': '  circle :: c = circle("p", 3.0)\n  rect :: r = rect()\n  call show(c)\n  call show(r)\n  call show(circle())', 'array': '  figure[3] :: a\n  a[1] = circle()\n  a[2] = rect(1.0, 5.0)\n  a[3] = a[1]\n  call @a[3].grow(4.0)\n  println(a[1].area(), a[2].area(), a[3].area())\n  println(a)', 'array_unassigned_print': '  figure[2] :: a\n  println(a)\n  a[2] = rect()\n  println(a, size(a))', 'array_param': '  figure[2] :: a\n  call fill(@a)\n  println(total(a), a)', 'array_in_total': '  figure[2] :: a = rect()\n  println(total(a))', 'array_broadcast': '  figure[2] :: a\n  a = circle("b", 2.0)\n  call @a[1].grow(2.0)\n  println(a)', 'inout_param': '  figure :: f = circle()\n  call widen(@f)\n  println(f)', 'inout_param_elem': '  figure[2] :: a = rect()\n  call widen(@a[2])\n  println(a)', 'unassigned_print': '  figure :: g\n  println(g)', 'unassigned_assign': '  figure :: g\n  figure :: f\n  f = g', 'unassigned_pass': '  figure :: g\n  call show(g)', 'unassigned_call': '  figure :: g\n  println(g.area())', 'unassigned_sub': '  figure :: g\n  call @g.grow(2.0)', 'unassigned_init': '  figure :: g\n  figure :: h = g', 'unassigned_elem_read': '  figure[2] :: z\n  figure :: f = z[1]', 'unassigned_elem_call': '  figure[2] :: z\n  println(z[2].area())', 'unassigned_elem_sub': '  figure[2] :: z\n  call @z[1].grow(1.0)', 'unassigned_elem_pass': '  figure[2] :: z\n  call show(z[1])', 'unassigned_inout': '  figure :: g\n  call widen(@g)', 'index_oob': '  figure[2] :: z\n  z[3] = rect()', 'narrower_iface': '  println(by_size(circle("n", 2.0)), by_size(rect()))', 'loop_temps': '  figure :: f = rect()\n  int :: i\n  real :: s = 0.0\n  do i = 1, 300\n    f = make(i)\n    s = s + f.area() + len(f.scaled(1.0, "x"))\n    call @f.grow(1.5)\n  end do\n  println(s, f)', 'ret_never': '  println(none_ret(1))', 'deep_in_array_loop': '  figure[3] :: a\n  int :: i\n  do i = 1, 200\n    a[1] = make(i)\n    a[2] = a[1]\n    call @a[2].grow(2.0)\n    a[3] = make(0)\n  end do\n  println(a)'}
SELECT_DEFS = 'interface figure\n  function area(self) -> real\n  function name(self) -> string\nend interface\ninterface sized\n  function area(self) -> real\nend interface\ninterface tagged\n  function name(self) -> string\nend interface\n\nrecord circle is figure\n  string :: label = "circle"\n  real :: r = 1.0\n  function area(self) -> real\n    return 3.0 * self.r ** 2\n  end function\n  function name(self) -> string\n    return self.label\n  end function\nend record\n\nrecord rect is figure\n  real :: w = 2.0\n  real :: h = 1.0\n  function area(self) -> real\n    return self.w * self.h\n  end function\n  function name(self) -> string\n    return "rect"\n  end function\nend record\n\nrecord tri is figure\n  string :: note = "t"\n  real :: b = 1.0\n  function area(self) -> real\n    return self.b\n  end function\n  function name(self) -> string\n    return "tri" + self.note\n  end function\nend record\n\nfunction describe(figure :: f) -> string\n  select type f as p\n    case circle\n      return "circle " + p.label + text(p.r)\n    case rect\n      return "rect " + text(p.w)\n    case default\n      return "other " + p.name()\n  end select\n  return "unreachable"\nend function\n\nfunction widest(figure[] :: v) -> real\n  real :: best = 0.0\n  int :: i\n  do i = 1, size(v)\n    if v[i] is rect as r then\n      if r.w > best then\n        best = r.w\n      end if\n    end if\n  end do\n  return best\nend function\n\nfunction scan(figure[] :: v) -> int\n  int :: i\n  do i = 1, size(v)\n    select type v[i] as p\n      case tri\n        return i\n      case default\n        println("skip", i)\n    end select\n  end do\n  return 0\nend function\n'
SELECT_CASES = {'basic': '  figure[3] :: a\n  a[1] = circle("cc", 2.0)\n  a[2] = rect(5.0, 2.0)\n  a[3] = tri("x", 4.0)\n  int :: i\n  do i = 1, 3\n    select type a[i] as p\n      case circle\n        println("circle", p.r, p.label, p.area())\n      case rect\n        println("rect", p.w)\n      case default\n        println("default", p.name(), p.area())\n    end select\n  end do', 'interface_case': '  figure[3] :: a\n  a[1] = circle("cc", 2.0)\n  a[2] = rect(5.0, 2.0)\n  a[3] = tri("x", 4.0)\n  int :: i\n  do i = 1, 3\n    select type a[i] as p\n      case circle\n        println("circle")\n      case sized\n        println("sized", p.area())\n      case default\n        println("default")\n    end select\n  end do', 'record_beats_interface': '  figure[3] :: a\n  a[1] = circle("cc", 2.0)\n  a[2] = rect(5.0, 2.0)\n  a[3] = tri("x", 4.0)\n  select type a[1] as p\n    case sized\n      println("sized", p.area())\n    case circle\n      println("circle", p.r)\n    case default\n      println("default")\n  end select', 'interface_first_fit': '  figure[3] :: a\n  a[1] = circle("cc", 2.0)\n  a[2] = rect(5.0, 2.0)\n  a[3] = tri("x", 4.0)\n  select type a[2] as p\n    case tagged\n      println("tagged", p.name())\n    case sized\n      println("sized", p.area())\n    case default\n      println("default")\n  end select', 'empty_default': '  figure[3] :: a\n  a[1] = circle("cc", 2.0)\n  a[2] = rect(5.0, 2.0)\n  a[3] = tri("x", 4.0)\n  select type a[3] as p\n    case circle\n      println("circle")\n    case default\n  end select\n  println("after")', 'copy_modify': '  figure[3] :: a\n  a[1] = circle("cc", 2.0)\n  a[2] = rect(5.0, 2.0)\n  a[3] = tri("x", 4.0)\n  select type a[1] as p\n    case circle\n      p.r = 10.0\n      p.label = p.label + "!"\n      println(p.r, a[1].area())\n      a[1] = p\n    case default\n  end select\n  println(a[1].area(), a[1])', 'write_back_loop': '  figure[3] :: a\n  a[1] = circle("cc", 2.0)\n  a[2] = rect(5.0, 2.0)\n  a[3] = tri("x", 4.0)\n  int :: i\n  do i = 1, 3\n    select type a[i] as p\n      case rect\n        p.w = p.w * 2.0\n        a[i] = p\n      case default\n    end select\n  end do\n  println(a)', 'break_stmt': '  figure[3] :: a\n  a[1] = circle("cc", 2.0)\n  a[2] = rect(5.0, 2.0)\n  a[3] = tri("x", 4.0)\n  int :: i\n  do i = 1, 3\n    select type a[i] as p\n      case circle\n        println("a")\n        break\n        println("not printed")\n      case default\n        println("d", i)\n    end select\n    println("end", i)\n  end do', 'exit_cycle': '  figure[3] :: a\n  a[1] = circle("cc", 2.0)\n  a[2] = rect(5.0, 2.0)\n  a[3] = tri("x", 4.0)\n  int :: i\n  do i = 1, 3\n    select type a[i] as p\n      case circle\n        cycle\n      case rect\n        println("rect")\n        exit\n      case default\n        println("d")\n    end select\n    println("not reached for rect", i)\n  end do\n  println("done")', 'nested': '  figure[3] :: a\n  a[1] = circle("cc", 2.0)\n  a[2] = rect(5.0, 2.0)\n  a[3] = tri("x", 4.0)\n  select type a[1] as p\n    case circle\n      select type a[2] as q\n        case rect\n          println(p.r, q.w)\n        case default\n          println("no")\n      end select\n      println("inner done", p.label)\n    case default\n      println("no")\n  end select', 'same_name_nested': '  figure[3] :: a\n  a[1] = circle("cc", 2.0)\n  a[2] = rect(5.0, 2.0)\n  a[3] = tri("x", 4.0)\n  select type a[1] as p\n    case circle\n      select type a[2] as p\n        case rect\n          println(p.w)\n        case default\n      end select\n      println(p.r)\n    case default\n  end select', 'funcs': '  figure[3] :: a\n  a[1] = circle("cc", 2.0)\n  a[2] = rect(5.0, 2.0)\n  a[3] = tri("x", 4.0)\n  println(describe(a[1]), describe(a[2]), describe(a[3]), describe(circle()))\n  println(widest(a), scan(a))', 'unassigned_subject': '  figure :: g\n  select type g as p\n    case default\n  end select', 'unassigned_elem': '  figure[2] :: g\n  select type g[1] as p\n    case default\n  end select', 'is_basic': '  figure[3] :: a\n  a[1] = circle("cc", 2.0)\n  a[2] = rect(5.0, 2.0)\n  a[3] = tri("x", 4.0)\n  int :: i\n  do i = 1, 3\n    if a[i] is circle as c then\n      println("circle", c.r)\n    else if a[i] is rect as r then\n      println("rect", r.w)\n    else\n      println("neither")\n    end if\n  end do', 'is_no_as': '  figure[3] :: a\n  a[1] = circle("cc", 2.0)\n  a[2] = rect(5.0, 2.0)\n  a[3] = tri("x", 4.0)\n  if a[1] is circle then\n    println("yes")\n  end if\n  if a[2] is circle then\n    println("no")\n  else if a[2] is sized then\n    println("sized")\n  end if', 'is_interface': '  figure[3] :: a\n  a[1] = circle("cc", 2.0)\n  a[2] = rect(5.0, 2.0)\n  a[3] = tri("x", 4.0)\n  if a[3] is tagged as t then\n    println(t.name())\n  end if\n  if a[3] is sized as s then\n    println(s.area())\n  end if', 'is_same_name_twice': '  figure[3] :: a\n  a[1] = circle("cc", 2.0)\n  a[2] = rect(5.0, 2.0)\n  a[3] = tri("x", 4.0)\n  if a[1] is circle as x then\n    println(x.r)\n  end if\n  if a[2] is rect as x then\n    println(x.w)\n  end if', 'is_write_field': '  figure[3] :: a\n  a[1] = circle("cc", 2.0)\n  a[2] = rect(5.0, 2.0)\n  a[3] = tri("x", 4.0)\n  if a[2] is rect as r then\n    r.w = 100.0\n    a[2] = r\n  end if\n  println(a[2].area())', 'is_loop_temps': '  figure[3] :: a\n  a[1] = circle("cc", 2.0)\n  a[2] = rect(5.0, 2.0)\n  a[3] = tri("x", 4.0)\n  int :: i\n  real :: s = 0.0\n  do i = 1, 300\n    a[1] = circle(text(i), i * 1.0)\n    if a[1] is circle as c then\n      s = s + c.r + len(c.label)\n    end if\n    select type a[1] as p\n      case circle\n        s = s + len(p.label)\n      case default\n    end select\n  end do\n  println(s)', 'is_unassigned': '  figure[2] :: g\n  if g[1] is circle then\n    println(1)\n  end if'}
CASE_DEFS = 'function grade(int :: g) -> string\n  select case g\n    case 90:100\n      return "A"\n    case 80:89\n      return "B"\n    case 1, 3, 5\n      return "odd"\n    case :0\n      return "neg"\n    case 101:\n      return "over"\n    case default\n      return "other"\n  end select\n  return "unreachable"\nend function\n\nfunction kind_of(string :: s) -> int\n  select case trim(s)\n    case "a":"f"\n      return 1\n    case "x", "y"\n      return 2\n    case "m":"w"\n      return 3\n  end select\n  return 0\nend function\n\nfunction lab(int32 :: n) -> string\n  return select case n\n    case 1 -> "one"\n    case 2, 3 -> "few"\n    case default -> text(n) + "!"\n  end select\nend function\n'
CASE_CASES = {'ints': '  int :: i\n  do i = -2, 104\n    println(i, grade(i))\n  end do', 'strings': '  println(kind_of("b"), kind_of("x"), kind_of("zz"), kind_of("c "), kind_of(""), kind_of("Q"))', 'no_default_no_match': '  int :: g = 7\n  select case g\n    case 1\n      println("one")\n  end select\n  println("after")', 'logical': '  logical :: b = true\n  select case b\n    case true\n      println("t")\n    case false\n      println("f")\n  end select\n  b = false\n  select case b\n    case true\n      println("t")\n    case default\n      println("d")\n  end select', 'fallthrough': '  int :: g = 3\n  select case fallthrough g\n    case 3\n      println("bronze")\n    case 2\n      println("silver")\n      break\n    case 1\n      println("gold")\n  end select\n  g = 2\n  select case fallthrough g\n    case 3\n      println("bronze")\n    case 2\n      println("silver")\n      break\n    case 1\n      println("gold")\n  end select\n  g = 1\n  select case fallthrough g\n    case 3\n      println("bronze")\n    case 2\n      println("silver")\n      break\n    case 1\n      println("gold")\n  end select\n  g = 9\n  select case fallthrough g\n    case 3\n      println("bronze")\n    case default\n      println("def")\n    case 1\n      println("gold")\n  end select', 'break': '  int :: i\n  do i = 1, 4\n    select case i\n      case 2\n        println("two")\n        break\n        println("not printed")\n      case default\n        println("d", i)\n    end select\n    println("end", i)\n  end do', 'exit_cycle': '  int :: i\n  do i = 1, 6\n    select case i\n      case 2\n        cycle\n      case 5\n        exit\n    end select\n    println(i)\n  end do', 'default_middle': '  int :: g = 4\n  select case g\n    case 1\n      println("1")\n    case default\n      println("d")\n    case 4\n      println("4")\n  end select', 'int32_subject': '  int32 :: g = 5\n  select case g\n    case 1, 3, 5\n      println("odd")\n    case default\n      println("even")\n  end select', 'string_subject_temp_loop': '  string :: s = "ab"\n  int :: i\n  int :: n = 0\n  do i = 1, 300\n    select case upper(s) + text(i)\n      case "AB1":"AB9"\n        n = n + 1\n        cycle\n      case default\n        n = n + 2\n    end select\n  end do\n  println(n)', 'expr': '  println(lab(1), lab(3), lab(9))\n  int :: g = 85\n  real :: r = select case g\n    case 85 -> 1.5\n    case default -> 2.5\n  end select\n  println(r)\n  int :: k = select case g\n    case 85 -> g + 1\n    case default -> 0\n  end select\n  println(k, select case g\n    case 1 -> true\n    case default -> false\n  end select)', 'expr_only_chosen_arm': '  int :: g = 1\n  int :: z = 0\n  println(select case g\n    case 1 -> 5\n    case default -> 1 / z\n  end select)', 'expr_string_loop': '  int :: i\n  int :: n = 0\n  do i = 1, 300\n    n = n + len(select case i\n      case 1:100 -> text(i) + "abc"\n      case default -> "z"\n    end select)\n  end do\n  println(n)', 'nested': '  int :: a = 2\n  int :: b = 3\n  select case a\n    case 2\n      select case b\n        case 3\n          println("2,3")\n          break\n        case default\n          println("2,?")\n      end select\n      println("after inner")\n    case default\n      println("d")\n  end select', 'real_subject': '  real :: x = 1.5\n  select case x\n    case 1\n      println(1)\n  end select', 'const_value': '  const int :: k = 3\n  int :: g = 3\n  select case g\n    case k\n      println("k")\n    case default\n      println("d")\n  end select', 'expr_mixed_arms': '  int :: g = 1\n  real :: r = select case g\n    case 1 -> 1\n    case default -> 2.5\n  end select\n  println(r)'}
FIELD_DEFS = 'interface figure\n  function name(self) -> string\n  function area(self) -> real\n  subroutine grow(inout self, real :: k)\nend interface\n\nrecord circle is figure\n  string :: label = "circle"\n  real :: r = 1.0\n  function name(self) -> string\n    return self.label\n  end function\n  function area(self) -> real\n    return 3.0 * self.r ** 2\n  end function\n  subroutine grow(inout self, real :: k)\n    @self.r = self.r * k\n  end subroutine\nend record\n\nrecord rect is figure\n  real :: w = 2.0\n  function name(self) -> string\n    return "rect"\n  end function\n  function area(self) -> real\n    return self.w\n  end function\n  subroutine grow(inout self, real :: k)\n    @self.w = self.w * k\n  end subroutine\nend record\n\nrecord scene\n  figure[3] :: items\n  figure :: top\n  real[3] :: v = 1.5\n  int32[2] :: n\n  logical[2] :: flags\n  rect[2] :: rs\n  int :: count = 0\nend record\n\nrecord holder\n  scene :: inner\n  string :: tag = "h"\nend record\n\nrecord plain\n  real[2] :: v = 2.0\n  int :: k = 1\nend record\n\nsubroutine add(inout scene :: s, figure :: f)\n  @s.count = s.count + 1\n  @s.items[s.count] = f\nend subroutine\n\nfunction total(scene :: s) -> real\n  real :: t = 0.0\n  int :: i\n  do i = 1, s.count\n    t = t + s.items[i].area()\n  end do\n  return t\nend function\n\nfunction topname(scene :: s) -> string\n  return s.top.name()\nend function\n\nfunction full() -> scene\n  scene :: s\n  call add(@s, circle("a", 2.0))\n  call add(@s, rect(3.0))\n  call add(@s, circle("b", 1.0))\n  s.top = rect(7.0)\n  return s\nend function\n\nfunction unfull() -> scene\n  scene :: s\n  return s\nend function\nsubroutine show_f(figure :: f)\n  println(f.name(), f.area())\nend subroutine\n'
FIELD_CASES = {'build_and_total': '  scene :: sc = full()\n  println(sc.count, total(sc), sc.items[2].name(), sc.top.name(), topname(sc))', 'print_full': '  scene :: sc = full()\n  println(sc)', 'print_unassigned_items': '  scene :: sc\n  println(sc)', 'print_unassigned_top': '  scene :: sc = full()\n  sc.top = circle()\n  call add(@sc, rect())\n  scene :: sd\n  sd.items[1] = rect()\n  sd.items[2] = rect()\n  sd.items[3] = rect()\n  println(1, sd)', 'print_nested_unassigned': '  holder :: h\n  println(h)', 'print_nested_unassigned2': '  holder :: h\n  h.inner = full()\n  h.inner.top = circle()\n  println(h)\n  holder :: g\n  g.inner.items[1] = rect()\n  g.inner.items[2] = rect()\n  g.inner.items[3] = rect()\n  println(g)', 'copy': '  scene :: sc = full()\n  scene :: sd = sc\n  sd.items[1] = rect(100.0)\n  sd.v[2] = 9.0\n  sd.rs[1].w = 5.0\n  call @sd.items[2].grow(2.0)\n  println(sc.items[1].area(), sd.items[1].area(), sc.v[2], sd.v[2], sc.items[2].area(), sd.items[2].area(), sc.rs[1].w, sd.rs[1].w)', 'copy_assign': '  scene :: sc = full()\n  scene :: sd\n  sd = sc\n  sc.items[3] = rect(1.0)\n  println(sd.items[3].name(), sc.items[3].name())\n  sd = full()\n  println(sd.count)', 'unassigned_item': '  scene :: sc\n  println(sc.items[1].name())', 'unassigned_top': '  scene :: sc\n  println(sc.top.name())', 'unassigned_top_nested': '  holder :: h\n  println(h.inner.top.name())', 'unassigned_item_is': '  scene :: sc\n  if sc.items[1] is circle then\n    println(1)\n  end if', 'unassigned_in_call': '  scene :: sc\n  println(topname(sc))', 'oob_read': '  scene :: sc = full()\n  println(sc.items[4].name())', 'oob_write': '  scene :: sc\n  sc.items[0] = rect()', 'oob_number': '  scene :: sc\n  println(sc.v[4])', 'oob_number_write': '  scene :: sc\n  sc.v[0] = 1.0', 'oob_order': '  scene :: sc\n  int :: i = 9\n  sc.v[i] = 1.0 / 0.0', 'oob_order2': '  scene :: sc\n  sc.v[2] = sc.v[5]', 'number_arrays': '  scene :: sc\n  sc.v[1] = 4.0\n  sc.n[2] = 5\n  sc.flags[1] = true\n  println(sc.v[1] + sc.v[2], sc.n[1], sc.n[2] + 1, sc.flags[1], sc.flags[2])', 'number_array_defaults': '  plain :: p\n  println(p, p.v[1] * 2.0, size(p.v))\n  p.v[2] = 3.0\n  plain :: q = p\n  q.v[1] = 0.0\n  println(p, q)', 'int32_overflow': '  scene :: sc\n  sc.n[1] = 2147483647\n  sc.n[1] = sc.n[1] + 1', 'record_elems': '  scene :: sc\n  sc.rs[2].w = 8.0\n  println(sc.rs[1].w, sc.rs[2].area())', 'is_field': '  scene :: sc = full()\n  if sc.top is rect as r then\n    println("rect", r.w)\n  end if\n  if sc.items[1] is circle as c then\n    println(c.label, c.r)\n  else if sc.items[1] is rect then\n    println("r")\n  end if', 'select_field': '  scene :: sc = full()\n  int :: i\n  do i = 1, 3\n    select type sc.items[i] as p\n      case circle\n        println("circle", p.label)\n      case default\n        println("other", p.name())\n    end select\n  end do', 'sub_on_field': '  scene :: sc = full()\n  call @sc.items[1].grow(2.0)\n  call @sc.top.grow(3.0)\n  println(sc.items[1].area(), sc.top.area())', 'pass_field': '  scene :: sc = full()\n  call show_f(sc.top)\n  call show_f(sc.items[3])\n  call show_f(sc.rs[1])', 'constructor': '  scene :: sc = scene(count = 2)\n  println(sc.count, sc.v[3])\n  sc.items[1] = rect()\n  holder :: h = holder(sc, "x")\n  println(h.tag, h.inner.count)\n  scene :: s2 = scene(top = circle("t", 5.0), count = 1)\n  println(s2.top.name(), s2.count)', 'loop_temps': '  scene :: sc\n  int :: i\n  real :: s = 0.0\n  do i = 1, 300\n    sc = full()\n    sc.items[2] = circle(text(i), i * 1.0)\n    sc.top = sc.items[2]\n    s = s + total(sc) + len(sc.top.name())\n  end do\n  println(s)', 'holder_copy': '  holder :: h\n  h.inner = full()\n  holder :: g = h\n  g.inner.items[1] = rect(50.0)\n  g.tag = "g"\n  println(h.inner.items[1].area(), g.inner.items[1].area(), h.tag, g.tag)', 'array_of_scenes': '  scene[2] :: ss\n  ss[1] = full()\n  ss[2] = ss[1]\n  ss[2].items[1] = rect(9.0)\n  println(ss[1].items[1].area(), ss[2].items[1].area(), ss[2].count)', 'elem_chain_unassigned': '  scene[2] :: ss\n  println(ss[1].items[1].name())', 'elem_chain_unassigned2': '  holder[2] :: hs\n  println(hs[2].inner.top.name())'}
OPT_DEFS = 'record address\n  string :: city = "x"\n  int :: zip = 1\nend record\nrecord person\n  string :: name = "n"\n  address? :: home\n  real? :: score\n  int32? :: age\nend record\nrecord pair\n  string :: a = "a"\n  string? :: b\nend record\nfunction step_or(int? :: step) -> int\n  return step ?? 5\nend function\nfunction maybe(int :: k) -> int?\n  if k > 0 then\n    return k\n  end if\n  return null\nend function\nfunction need(int :: k) -> int\n  return k + 1\nend function\nfunction plainret(int? :: k) -> int\n  return k\nend function\nfunction optret(int :: k) -> real?\n  return k\nend function\nfunction nores(int :: k) -> int?\n  if k > 5 then\n    return 1\n  end if\nend function\nfunction ifmt(real? :: x, string? :: s, logical? :: b) -> string\n  return text(x ?? 0.5) + (s ?? "-") + tf(b ?? false)\nend function\nfunction city_of(address? :: a) -> string\n  return a.city\nend function\nfunction maybe_addr(int :: k) -> address?\n  if k > 0 then\n    return address("k" + text(k), k)\n  end if\n  return null\nend function\nfunction pick(string? :: a, string? :: b) -> string?\n  if present(a) then\n    return a\n  end if\n  return b\nend function\n'
OPT_CASES = {'print_null': '  int? :: n\n  println(n)\n  println(null)', 'unary_null': '  int? :: n\n  println(-n)', 'present_ops': '  int? :: n = 4\n  println(-n, n + 1, n * 2.5, n > 3, n)', 'plus_null': '  int? :: n\n  println(n + 1)', 'arg_present': '  int? :: n = 4\n  println(need(n))', 'arg_null': '  int? :: n\n  println(need(n))', 'cond_null': '  int? :: n\n  if n > 1 then\n    println(1)\n  end if', 'assign_plain': '  int? :: n = 3\n  int :: m = n\n  println(m)', 'assign_plain_null': '  int? :: n\n  int :: m = n\n  println(m)', 'present_forms': '  int? :: n\n  println(present(n), n == null, n /= null, n ?? 9)\n  n = 4\n  println(present(n), n == null, n /= null, n ?? 9)\n  n = null\n  println(n)', 'copy_opt': '  int? :: n = 7\n  int? :: k = n\n  k = null\n  println(n, k)', 'real_from_int': '  real? :: x = 2\n  println(x, x * 2.0)', 'string_opt': '  string? :: s\n  println(s ?? "d", present(s))\n  s = "abc"\n  println(s, s == "abc", s ?? "d")', 'logical_opt': '  logical? :: b\n  println(b ?? true)\n  b = false\n  println(b, not b)', 'not_null': '  logical? :: b\n  println(not b)', 'params': '  println(step_or(), step_or(3), step_or(null))', 'results': '  println(maybe(2), maybe(0), maybe(2) ?? 0, maybe(0) ?? 7, present(maybe(0)))', 'result_plus_null': '  println(maybe(0) + 1)', 'plainret_ok': '  println(plainret(4))', 'plainret_null': '  println(plainret(null))', 'optret_conv': '  println(optret(3), optret(3) ?? 1.5)', 'no_return': '  println(nores(1), nores(9))', 'ifmt': '  println(ifmt(1.5, "a", true), ifmt(null, null, null))', 'fields_print': '  person :: p\n  println(p, present(p.home), p.home == null, present(p.score))', 'fields_set': '  person :: p\n  p.home = address("Pgh", 5)\n  p.score = 2.5\n  p.age = 7\n  println(p, p.home.city, present(p.home), p.home.zip + 1, p.score * 2.0, p.age + 1)', 'fields_null_read': '  person :: p\n  println(p.home.city)', 'fields_reset': '  person :: p\n  p.home = address("A")\n  p.home = null\n  println(p)', 'fields_coalesce': '  person :: p\n  address :: a = p.home ?? address("none")\n  println(a)', 'fields_plain_null': '  person :: p\n  address :: a = p.home\n  println(a)', 'fields_copy': '  person :: p\n  person :: q = p\n  q.home = address()\n  println(p, q)\n  p.home = address("p")\n  q = p\n  p.home = null\n  println(p, q)', 'int32_opt': '  int32? :: n = 5\n  println(n + 1, n)\n  n = 2147483647\n  println(n + 1)', 'self_update': '  int? :: n = 5\n  n = n + 1\n  println(n)', 'self_update_null': '  int? :: n\n  n = n + 1\n  println(n)', 'from_call': '  int? :: n\n  n = need(1)\n  println(n)', 'compare_opt': '  int? :: n = 3\n  println(n == 3, n < 4, n == null)\n  n = null\n  println(n == 3)', 'compare_two_opt': '  int? :: a = 1\n  int? :: b\n  println(a == b)\n  a = null\n  println(a == b, a /= b)', 'string_compare': '  string? :: s = "a"\n  println(s == "a", s /= null, s == "b")\n  s = null\n  println(s == "a", s == null)', 'coalesce_chain': '  int? :: a\n  int? :: b\n  int? :: c = 5\n  println(a ?? b ?? c, a ?? b)', 'coalesce_lazy': '  int? :: n = 1\n  int :: z = 0\n  println(n ?? 1 / z)\n  n = null\n  println(n ?? 1 / z)', 'coalesce_int32_big': '  int32? :: n\n  println(n ?? 99999999999)', 'coalesce_real': '  real? :: x\n  println(x ?? 1)\n  real32? :: y\n  println(y ?? 0.5)', 'coalesce_plain_left': '  int :: m = 2\n  int? :: n = 3\n  println(m ?? 4, n ?? m)', 'through_param': '  address :: a = address("c", 3)\n  println(city_of(a))\n  println(city_of(null))', 'string_pick': '  println(pick("a", "b"), pick(null, "b"), pick(null, null))', 'pair_strings': '  pair :: p\n  p.b = "hello"\n  pair :: q = p\n  q.b = null\n  println(p, q)\n  p.b = p.b ?? "z"\n  println(p, len(p.a))', 'loop_temps': '  person :: p\n  int :: i\n  int :: s = 0\n  do i = 1, 300\n    p.home = maybe_addr(i)\n    s = s + len(p.home.city) + len(pick(text(i), null) ?? "")\n  end do\n  println(s)', 'loop_deep': '  pair :: p\n  string? :: s\n  int :: i\n  int :: n = 0\n  do i = 1, 300\n    s = text(i)\n    p.b = s\n    n = n + len(p.b ?? "") + len(s ?? "")\n    s = null\n    p.b = null\n  end do\n  println(n)', 'constructor_opt': '  person :: p = person("a", null, 1.5, 3)\n  println(p)\n  person :: q = person("b", address("c", 3), null, null)\n  println(q, q.home.zip)', 'constructor_named': '  person :: p = person(name = "x", score = 2.0)\n  println(p)', 'two_null_ops': '  int? :: a\n  int? :: b\n  println(a + b)', 'mixed_arith': '  int? :: n = 3\n  real :: r = 1.5\n  println(n * r, r + n)'}
MODULE_DEFS = 'module consts\n  public const int :: n = 7\n  public const int32 :: small = 12\n  public const real :: pi2 = 6.28\n  public const real32 :: half = 0.5\n  public const string :: greeting = "hello"\n  public const logical :: yes = true\n  public const real :: tau = 2.0 * pi2\n  public const int :: sq3 = 9\n  const int :: hidden = 99\n\n  public function use_hidden() -> int\n    return hidden + n\n  end function\n\n  function helper(int :: x) -> int\n    return x + 1\n  end function\n\n  public function twice(int :: x) -> int\n    return helper(helper(x))\n  end function\nend module\n\nmodule other\n  use consts: n, twice\n\n  public int :: counter = 0\n  public real :: acc = 1.5\n  public string :: name = "base"\n  public int32 :: small_count = 5\n\n  function helper(int :: x) -> int\n    return x * 10\n  end function\n\n  public function scaled(int :: x) -> int\n    return helper(x) + twice(x) + n\n  end function\n\n  public subroutine bump(int :: by)\n    @counter = counter + by\n    @acc = acc * 2.0\n    @name = name + "!"\n    @small_count = small_count + 1\n  end subroutine\n\n  public subroutine reset()\n    @counter = 0\n  end subroutine\n\n  public subroutine into(inout int :: v)\n    @v = v + counter\n  end subroutine\n\n  public subroutine setit(out int :: v)\n    @v = counter * 2\n  end subroutine\nend module\n\nmodule shapes\n  public record pt\n    real :: x = 0.0\n    real :: y = 0.0\n\n    function norm2(self) -> real\n      return self.x ** 2 + self.y ** 2\n    end function\n  end record\n\n  public interface figure\n    function area(self) -> real\n  end interface\n\n  public record sq is figure\n    real :: s = 2.0\n    function area(self) -> real\n      return self.s ** 2\n    end function\n  end record\n\n  public function origin() -> pt\n    return pt(0.0, 0.0)\n  end function\n\n  public function mid(pt :: a, pt :: b) -> pt\n    return pt((a.x + b.x) / 2.0, (a.y + b.y) / 2.0)\n  end function\nend module\n\nmodule uses_shapes\n  use shapes: pt, mid, figure, sq\n\n  public function centroid(pt :: a, pt :: b, pt :: c) -> pt\n    return mid(mid(a, b), c)\n  end function\n\n  public function total(figure :: f) -> real\n    return f.area() * 2.0\n  end function\nend module\n\nfunction inner(int :: k) -> int\n  use consts: n, twice\n  return twice(k) + n\nend function\n'
MODULE_CASES = {'consts': '  use consts: n, small, pi2, half, greeting, yes, tau, sq3, use_hidden, twice\n  println(n, small, pi2, half, greeting, yes, tau, sq3, use_hidden(), twice(5))\n  println(n + 1, small + 1, pi2 * 2.0, half + half, greeting + "!", not yes, len(greeting))', 'const_in_loop': '  use consts: n\n  int :: i\n  int :: s = 0\n  do i = 1, n\n    s = s + i\n  end do\n  println(s)', 'two_helpers': '  use consts: twice\n  use other: scaled\n  println(twice(3), scaled(3))', 'vars': '  use other: counter, acc, name, small_count, bump, reset\n  println(counter, acc, name, small_count)\n  call bump(3)\n  call bump(4)\n  println(counter, acc, name, small_count)\n  @counter = counter * 10\n  println(counter)\n  call reset()\n  println(counter)', 'var_inout': '  use other: counter, bump, into\n  int :: x = 1\n  call bump(5)\n  call into(@x)\n  println(x)\n  call into(@counter)\n  println(counter)', 'var_out': '  use other: counter, bump, setit\n  int :: x = 1\n  call bump(5)\n  call setit(@x)\n  println(x)\n  call setit(@counter)\n  println(counter)', 'var_write_string': '  use other: name\n  @name = name + "?"\n  println(name, len(name))', 'int32_var_overflow': '  use other: small_count\n  @small_count = 2147483647\n  @small_count = small_count + 1', 'records': '  use shapes: pt, mid, origin\n  pt :: a = pt(2.0, 4.0)\n  println(mid(a, origin()), a.norm2(), origin())', 'iface': '  use shapes: figure, sq\n  figure :: f = sq(3.0)\n  println(f.area(), f)', 'cross_module': '  use shapes: pt\n  use uses_shapes: centroid\n  println(centroid(pt(0.0, 0.0), pt(3.0, 0.0), pt(0.0, 3.0)))', 'cross_iface': '  use shapes: sq\n  use uses_shapes: total\n  println(total(sq(2.0)))', 'proc_level_use': '  println(inner(2))', 'shadow_local': '  use other: counter\n  println(counter)'}
MAP_DEFS = 'function total(map[string, int] :: m) -> int\n  int :: t = 0\n  string :: k\n  int :: v\n  do k, v in m\n    t = t + v\n  end do\n  return t\nend function\n\nsubroutine bump(inout map[string, int] :: m, string :: k)\n  @m[k] = (get(m, k) ?? 0) + 1\nend subroutine\n\nsubroutine fill(out set[int] :: s, int :: n)\n  int :: i\n  do i = 1, n\n    call add(@s, i * i)\n  end do\nend subroutine\n\nsubroutine clear_all(inout map[string, int] :: m)\n  string :: k\n  int :: v\n  do k, v in m\n    call remove(@m, k)\n  end do\nend subroutine\n\nfunction has_both(set[string] :: s, string :: a, string :: b) -> logical\n  return has(s, a) and has(s, b)\nend function\n\nsubroutine shout(inout string :: s)\n  @s = s + "!"\nend subroutine\n\n'
MAP_CASES = {'basic': '  map[string, int] :: age\n  age["ann"] = 31\n  age["bob"] = 27\n  println(age["ann"], age["bob"], has(age, "ann"), has(age, "zed"), size(age))\n  println(age)', 'empty': '  map[string, int] :: e\n  set[int] :: s\n  println(e, s, size(e), size(s), has(e, "x"), get(e, "x") ?? -1)', 'order_overwrite': '  map[string, int] :: m\n  m["a"] = 1\n  m["b"] = 2\n  m["c"] = 3\n  m["a"] = 10\n  println(m)', 'order_remove_readd': '  map[string, int] :: m\n  m["a"] = 1\n  m["b"] = 2\n  m["c"] = 3\n  call remove(@m, "a")\n  m["a"] = 4\n  println(m, size(m))', 'order_remove_mid': '  set[int] :: s\n  int :: i\n  do i = 1, 10\n    call add(@s, i)\n  end do\n  call remove(@s, 3)\n  call remove(@s, 7)\n  call add(@s, 3)\n  call add(@s, 99)\n  println(s, size(s), keys(s))', 'types_real': '  map[string, real] :: m\n  m["pi"] = 3.14159\n  m["i"] = 2\n  println(m, m["pi"] + m["i"], get(m, "q") ?? 0.5, values(m))', 'types_string': '  map[string, string] :: m\n  m["k"] = "v"\n  m[""] = ""\n  m["sp ace"] = "a b"\n  println(m, m["k"] + m["sp ace"], len(m[""]), get(m, "k") ?? "none", get(m, "z") ?? "none")', 'types_logical': '  map[int, logical] :: m\n  m[3] = true\n  m[-1] = false\n  println(m, m[3], not m[-1], values(m), keys(m))', 'types_intkey': '  map[int, int] :: m\n  m[5] = 50\n  m[-5] = -50\n  m[9223372036854775807] = 1\n  m[-9223372036854775807 - 1] = 2\n  println(m, m[-5], size(m))', 'int32_key': '  map[int, int] :: m\n  int32 :: k = 7\n  m[k] = 70\n  println(m[7], m[k], has(m, k))', 'set_ops': '  set[string] :: s\n  call add(@s, "x")\n  call add(@s, "y z")\n  call add(@s, "x")\n  println(s, size(s), has(s, "x"), has(s, "q"))\n  call remove(@s, "x")\n  println(s)', 'read_missing': '  map[string, int] :: m\n  println(m["a"])', 'read_missing_quote': '  map[string, int] :: m\n  println(m["it\'s"])', 'remove_missing_map': '  map[string, int] :: m\n  call remove(@m, "x")', 'remove_missing_set': '  set[int] :: s\n  call remove(@s, -3)', 'copy_semantics': '  map[string, int] :: a\n  a["x"] = 1\n  map[string, int] :: b = a\n  b["x"] = 2\n  b["y"] = 3\n  println(a, b)\n  a = b\n  b["z"] = 9\n  println(a, b)\n  a = a\n  println(a)', 'copy_strings': '  map[string, string] :: a\n  a["x"] = "one"\n  map[string, string] :: b = a\n  b["x"] = "two"\n  println(a, b)\n  b = a\n  a["x"] = "three"\n  println(a, b)', 'equality': '  map[string, int] :: a = {"x": 1, "y": 2}\n  map[string, int] :: b = {"y": 2, "x": 1}\n  println(a == b, a /= b, a == {"x": 1}, {"y": 2, "x": 1} == a, a == {}, {} == a)\n  b["x"] = 5\n  println(a == b, a /= b)', 'equality_set': '  set[int] :: a = {1, 2, 3}\n  set[int] :: b = {3, 2, 1}\n  println(a == b, a == {1, 2}, {} == a, a /= {3, 2, 1, 4})', 'equality_empty': '  map[string, int] :: a\n  set[string] :: s\n  println(a == {}, s == {}, a /= {}, {} == s)', 'equality_real_nan': '  map[string, real] :: a\n  a["x"] = nan()\n  map[string, real] :: b = a\n  println(a == b, a /= b, a == a)', 'equality_strings': '  map[string, string] :: a = {"k": "v"}\n  map[string, string] :: b = {"k": "v"}\n  println(a == b)\n  b["k"] = "w"\n  println(a == b, a == {"k": "v"})', 'literal_decl': '  map[string, real] :: m = {"a": 1.5, "b": 2}\n  map[string, string] :: n = {"k": "v", "": ""}\n  map[int, logical] :: l = {3: true, -1: false}\n  set[string] :: s = {"x", "y z"}\n  println(m, n, l, s)', 'literal_assign': '  map[string, int] :: m\n  m = {"a": 1, "b": 2}\n  println(m)\n  m = {"z": 26}\n  println(m)\n  m = {}\n  println(m, size(m))', 'literal_dup': '  map[string, int] :: m = {"a": 1, "a": 2}', 'literal_dup_var': '  string :: k = "z"\n  map[string, int] :: m = {k: 1, "z": 2}', 'literal_dup_set': '  set[int] :: s = {1, 2, 1}', 'literal_exprs': '  int :: n = 5\n  string :: p = "k"\n  map[string, int] :: m = {p + "1": n * 2, p + "2": n + 1}\n  println(m)', 'loop_map': '  map[string, int] :: m = {"a": 1, "b": 2, "c": 3}\n  string :: k\n  int :: v\n  do k, v in m\n    println(k, v)\n  end do\n  println(k, v)', 'loop_set': '  set[int] :: s = {5, 3, 9}\n  int :: x\n  do x in s\n    println(x)\n  end do\n  println(x)', 'loop_empty_keeps_vars': '  map[string, int] :: m\n  string :: k = "keep"\n  int :: v = 7\n  do k, v in m\n    println("never")\n  end do\n  println(k, v)', 'loop_snapshot': '  set[int] :: s = {1, 2}\n  int :: x\n  do x in s\n    call add(@s, x + 10)\n    println(x)\n  end do\n  println(s, x)', 'loop_snapshot_values': '  map[string, int] :: m = {"a": 1, "b": 2}\n  string :: k\n  int :: v\n  do k, v in m\n    m["b"] = 100\n    m["c"] = 3\n    println(k, v)\n  end do\n  println(m)', 'loop_remove_during': '  map[string, int] :: m = {"a": 1, "b": 2, "c": 3}\n  string :: k\n  int :: v\n  do k, v in m\n    call remove(@m, "b")\n    println(k, v, size(m))\n  end do', 'loop_exit_cycle': '  set[int] :: s = {1, 2, 3, 4, 5, 6}\n  int :: x\n  do x in s\n    if x == 2 then\n      cycle\n    end if\n    if x == 5 then\n      exit\n    end if\n    println(x)\n  end do\n  println("done", x)', 'loop_labels': '  set[int] :: a = {1, 2, 3}\n  set[int] :: b = {10, 20, 30}\n  int :: x\n  int :: y\n  outer: do x in a\n    inner: do y in b\n      if y == 20 then\n        cycle outer\n      end if\n      if x == 3 then\n        exit outer\n      end if\n      println(x, y)\n    end do inner\n  end do outer\n  println(x, y)', 'loop_array': '  int[4] :: a = [4, 3, 2, 1]\n  int :: x\n  int :: t = 0\n  do x in a\n    a[1] = 100\n    t = t + x\n  end do\n  println(t, a)', 'loop_array_real': '  real[3] :: a = [1.5, 2.5, 3.5]\n  real :: x\n  do x in a\n    println(x)\n  end do', 'loop_array_matrix': '  int[2, 2] :: a = reshape([1, 2, 3, 4], [2, 2])\n  int :: x\n  do x in a\n    println(x)\n  end do', 'loop_keys_values': '  map[int, int] :: m = {3: 30, 1: 10}\n  int :: k\n  do k in keys(m)\n    println(k, m[k])\n  end do\n  int :: v\n  do v in values(m)\n    println(v)\n  end do', 'loop_strings_vars': '  map[string, string] :: m = {"a": "x", "b": "y"}\n  string :: k\n  string :: v\n  do k, v in m\n    println(k + "=" + v)\n  end do', 'loop_nested_same': '  set[int] :: s = {1, 2}\n  int :: x\n  int :: y\n  do x in s\n    do y in s\n      println(x, y)\n    end do\n  end do', 'counting': '  map[string, int] :: count\n  count["a"] = (get(count, "a") ?? 0) + 1\n  count["a"] = (get(count, "a") ?? 0) + 1\n  count["b"] = (get(count, "b") ?? 0) + 1\n  println(count)', 'params_in': '  map[string, int] :: m = {"a": 1, "b": 2, "c": 3}\n  println(total(m), total({"x": 10}), total({}))', 'params_inout': '  map[string, int] :: m\n  call bump(@m, "a")\n  call bump(@m, "b")\n  call bump(@m, "a")\n  println(m)', 'params_out': '  set[int] :: s = {1000}\n  call fill(@s, 5)\n  println(s)\n  call fill(@s, 0)\n  println(s, size(s))', 'params_clear': '  map[string, int] :: m = {"a": 1, "b": 2}\n  call clear_all(@m)\n  println(m, size(m))', 'params_set_in': '  set[string] :: s = {"a", "b"}\n  println(has_both(s, "a", "b"), has_both(s, "a", "z"), has_both({"p", "q"}, "p", "q"))', 'growth': '  map[int, int] :: m\n  int :: i\n  int :: t = 0\n  do i = 1, 5000\n    m[i * 7 - 3000] = i\n  end do\n  do i = 1, 5000\n    t = t + m[i * 7 - 3000]\n  end do\n  println(size(m), t)', 'churn': '  set[int] :: s\n  int :: i\n  do i = 1, 3000\n    call add(@s, i)\n    if mod(i, 3) == 0 then\n      call remove(@s, i - 1)\n    end if\n  end do\n  println(size(s), has(s, 2999), has(s, 3000), has(s, 2))\n  int :: x\n  int :: t = 0\n  do x in s\n    t = t * 31 + x\n    t = mod(t, 1000003)\n  end do\n  println(t)', 'string_growth': '  map[string, int] :: m\n  int :: i\n  do i = 1, 2000\n    m[text(i) + "key"] = i\n  end do\n  println(size(m), m["1500key"], has(m, "2001key"))', 'in_cond': '  map[string, int] :: m = {"a": 1}\n  if has(m, "a") and m["a"] == 1 then\n    println("yes")\n  end if\n  if not has(m, "b") then\n    println("no b")\n  end if', 'get_use': '  map[string, int] :: m = {"a": 5}\n  int? :: a = get(m, "a")\n  int? :: b = get(m, "b")\n  println(a, b, present(a), present(b))'}
MAP_REFUSED = [('  map[int, real[]] :: w\n  w[1] = [1.5]\n  println(w == w)', '== of maps whose values are arrays'), ('  map[string, set[string]] :: g\n  string :: k\n  set[string] :: s\n  do k, s in g\n    call add(@g["a"], k)\n  end do', 'a change inside a set or array'), ('  map[string, set[int]] :: m\n  call fill(@m["a"], 3)', 'an entry of a map passed as out'), ('  map[string, int] :: m\n  println(m[1])', "the map 'm' has string keys, got int"), ('  map[string, int] :: m\n  call add(@m, "a")', "add needs a set, but 'm' is a map"), ('  set[int] :: s\n  call add(s, 1)', 'add changes its first argument, so mark it'), ('  set[int] :: s\n  println(s[1])', "'s' is a set, which has no entries to index"), ('  set[int] :: s\n  println(values(s))', 'values() needs a map, got set'), ('  map[string, int] :: a\n  map[string, real] :: b\n  println(a == b)', 'cannot compare a map with a map: their types differ'), ('  map[string, int] :: m\n  println(m + m)', "a map cannot be used with '+'"), ('  map[string, int] :: m\n  if m then\n    println(1)\n  end if', 'a map or set used in an expression'), ('  set[int] :: s\n  println({1, 2})', 'a map or set literal where its type is not known')]
RFIELD_DEFS = 'record Book\n  string :: title\n  map[string, int] :: stock\n  set[string] :: tags\nend record\n\nfunction total(Book :: b) -> int\n  int :: t = 0\n  string :: k\n  int :: v\n  do k, v in b.stock\n    t = t + v\n  end do\n  return t\nend function\n\nsubroutine addtag(inout Book :: b, string :: t)\n  call add(@b.tags, t)\n  println(size(b.tags))\nend subroutine\n\nrecord Shelf\n  Book :: b\nend record\n\n'
RFIELD_CASES = {'basic': '  Book :: b\n  Book :: c\n  b.title = "x"\n  b.stock["a"] = 3\n  b.stock["b"] = 4\n  call add(@b.tags, "red")\n  println(total(b))\n  call addtag(@b, "blue")\n  c = b\n  c.stock["a"] = 10\n  println(b.stock["a"], c.stock["a"])\n  println(has(b.stock, "a"), has(c.tags, "zz"))\n  println(b)\n  c.stock = {"q": 1}\n  println(c)\n  println(get(c.stock, "q") ?? 0)\n', 'rm': '  Book :: b\n  call remove(@b.stock, "zz")\n', 'nokey': '  Book :: b\n  println(b.stock["zz"])\n', 'ctor': '  Book :: b = Book(title="t", stock={"a": 1}, tags={"x", "y"})\n  println(b)\n  Book :: c = Book(title="u")\n  println(c, c.stock == {"a": 1})\n', 'nested': '  Shelf :: s\n  s.b.stock["z"] = 1\n  call add(@s.b.tags, "t")\n  Shelf :: t = s\n  t.b.stock["z"] = 2\n  println(s.b.stock["z"], t.b.stock["z"], s, t.b)\n  string :: k\n  do k in s.b.tags\n    println(k)\n  end do\n'}
NEST_DEFS = 'record graph\n  map[string, set[string]] :: edges\n  map[string, int[]] :: rows\n  map[int, real[]] :: weights\nend record\n\nfunction build() -> map[string, set[string]]\n  map[string, set[string]] :: g\n  set[string] :: s\n  call add(@s, "x")\n  g["a"] = s\n  call add(@s, "y")\n  g["b"] = s\n  return g\nend function\n\nfunction oneset(int :: n) -> set[int]\n  set[int] :: s\n  int :: i\n  do i = 1, n\n    call add(@s, i * i)\n  end do\n  return s\nend function\n\nfunction pick(map[string, set[string]] :: g, string :: k) -> int\n  return size(g[k])\nend function\n\nfunction nums() -> map[string, int]\n  return {"a": 1, "b": 2}\nend function\n\nsubroutine grow(inout map[string, set[string]] :: g, string :: k, string :: x)\n  call add(@g[k], x)\nend subroutine\n\nsubroutine grow_set(inout set[string] :: s, string :: x)\n  call add(@s, x)\nend subroutine\n\nsubroutine bump(inout map[string, int[]] :: m, string :: k)\n  @m[k][1] = m[k][1] + 1\nend subroutine\n\nfunction ret_none(int :: n) -> map[string, set[string]]\n  map[string, set[string]] :: g\n  if n > 0 then\n    return g\n  end if\nend function\n\n'
NEST_CASES = {'build': '  map[string, set[string]] :: g\n  g = build()\n  println(g, pick(g, "b"), size(build()))\n', 'nums_result': '  map[string, int] :: m\n  m = nums()\n  println(m, size(nums()), nums() == m)\n', 'setres': '  set[int] :: s\n  s = oneset(5)\n  println(s, size(oneset(3)))\n  s = oneset(0)\n  println(s)\n', 'copy_semantics': '  map[string, set[string]] :: g\n  map[string, set[string]] :: h\n  set[string] :: s\n  call add(@s, "p")\n  g["a"] = s\n  call add(@s, "q")\n  g["b"] = s\n  h = g\n  call add(@h["a"], "h-only")\n  call remove(@g["b"], "p")\n  println(g, h, g == h, g == g)\n  g["a"] = g["a"]\n  g["c"] = g["b"]\n  call add(@g["c"], "c")\n  println(g)\n  g = g\n  g = h\n  println(g == h)\n', 'params': '  map[string, set[string]] :: g\n  set[string] :: s\n  g["a"] = s\n  call grow(@g, "a", "x")\n  call grow_set(@g["a"], "y")\n  println(g)\n  call grow(@g, "nope", "x")\n', 'arrays': '  map[string, int[]] :: m\n  int[3] :: a = [1, 2, 3]\n  m["k"] = a\n  a[1] = 100\n  m["k"][3] = 30\n  m["j"] = [7, 8]\n  call bump(@m, "j")\n  println(m, m["k"][1], m["j"][2], size(m["j"]), sum(m["k"]), a)\n  m["k"] = m["k"]\n  m["k"] = m["j"]\n  m["j"][1] = 0\n  println(m)\n  map[string, int[]] :: n = m\n  n["k"][1] = -1\n  println(m, n)\n', 'realarr': '  map[int, real[]] :: w\n  w[1] = [1.5, 2.5]\n  w[2] = [0.5]\n  w[1][2] = 4\n  println(w, w[1][1] * 2.0, sum(w[1]))\n', 'loop_set': '  map[string, set[string]] :: g\n  set[string] :: s\n  string :: x\n  call add(@s, "a")\n  call add(@s, "b")\n  g["k"] = s\n  do x in g["k"]\n    call add(@g["k"], x + "!")\n    println(x)\n  end do\n  println(g)\n', 'loop_arr': '  map[string, int[]] :: m\n  int :: x\n  m["a"] = [1, 2, 3]\n  do x in m["a"]\n    m["a"][3] = 0\n    println(x)\n  end do\n  println(m)\n', 'fields': '  graph :: net\n  graph :: copy\n  set[string] :: s\n  call add(@s, "z")\n  net.edges["a"] = s\n  net.rows["r"] = [1, 2, 3]\n  net.weights[5] = [0.25]\n  copy = net\n  call add(@copy.edges["a"], "w")\n  call add(@copy.edges["a"], "w2")\n  println(net)\n  println(copy)\n  println(size(net.edges["a"]), has(net.edges["a"], "z"))\n', 'err_key': '  map[string, set[string]] :: g\n  println(size(g["nope"]))\n', 'err_add': '  map[string, set[string]] :: g\n  call add(@g["nope"], "x")\n', 'err_rm': '  map[string, set[string]] :: g\n  set[string] :: s\n  g["a"] = s\n  call remove(@g["a"], "zz")\n', 'err_idx': '  map[string, int[]] :: m\n  m["a"] = [1, 2]\n  println(m["a"][3])\n', 'err_idx0': '  map[string, int[]] :: m\n  m["a"] = [1, 2]\n  m["a"][0] = 5\n', 'err_key_arr': '  map[string, int[]] :: m\n  println(m["q"][1])\n', 'err_order': '  map[string, int[]] :: m\n  int :: z = 0\n  m["a"] = [1]\n  m["q"][1] = 1 / z\n', 'err_order2': '  map[string, int[]] :: m\n  int :: z = 0\n  m["a"] = [1]\n  m["a"][5] = 1 / z\n', 'many': '  map[int, set[int]] :: g\n  int :: i\n  int :: j\n  do i = 1, 300\n    do j = 1, 5\n      if not has(g, i) then\n        set[int] :: e\n        g[i] = e\n      end if\n      call add(@g[i], i * j)\n    end do\n  end do\n  call remove(@g, 7)\n  println(size(g), size(g[8]), has(g[300], 1500))\n', 'missing_return': '  map[string, set[string]] :: g\n  g = ret_none(0)\n', 'intkeys': '  map[int, int[]] :: m\n  m[3] = [1, 2]\n  m[-1] = [5]\n  println(m, m[3][2], m[-1][1])\n  int :: i\n  do i in keys(m)\n    println(i)\n  end do\n'}
MULTI_DEFS = 'function divmod(int :: a, int :: b) -> (int :: q, int :: r)\n  return a / b, mod(a, b)\nend function\n\nfunction bounds(real :: x) -> (real :: lo, real :: hi)\n  return x - 1.0, x + 1.0\nend function\n\nfunction conv(int :: n) -> (real :: a, int32 :: b, real32 :: c)\n  return n, n, n\nend function\n\nfunction early(int :: n) -> (int, int)\n  int :: i\n  do i = 1, n\n    if i * i > n then\n      return i, i * i\n    end if\n  end do\n  return 0, 0\nend function\n\nfunction noreturn(int :: n) -> (int, int)\n  if n > 0 then\n    return n, n\n  end if\nend function\n\nfunction fib2(int :: n) -> (int :: a, int :: b)\n  int :: x\n  int :: y\n  if n == 0 then\n    return 0, 1\n  end if\n  (x, y) = fib2(n - 1)\n  return y, x + y\nend function\n\nfunction sideeffect(int :: n) -> (int, int)\n  println("side", n)\n  return n, n + 1\nend function\n\nfunction strs(int :: n) -> (int, real)\n  return n, 2\nend function\n\nsubroutine outer(inout int :: acc, out int :: last)\n  int :: q\n  (q, @last) = divmod(acc, 3)\n  @acc = acc + q\nend subroutine\n\n'
MULTI_CASES = {'basic': '  int :: q\n  int :: r\n  real :: lo\n  real :: hi\n  (q, r) = divmod(17, 5)\n  (lo, hi) = bounds(2.5)\n  println(q, r, lo, hi)\n  (q, _) = divmod(100, 7)\n  (_, r) = divmod(100, 7)\n  println(q, r)\n  (q, r) = divmod(2 * 25, 3 + 4)\n  println(q, r)\n', 'conv': '  real :: a\n  int32 :: b\n  real32 :: c\n  (a, b, c) = conv(7)\n  println(a, b, c)\n', 'conv_overflow': '  real :: a\n  int32 :: b\n  real32 :: c\n  (a, b, c) = conv(3000000000)\n', 'early': '  int :: i\n  int :: j\n  (i, j) = early(10)\n  println(i, j)\n  (i, j) = early(0)\n  println(i, j)\n', 'noreturn': '  int :: i\n  int :: j\n  (i, j) = noreturn(1)\n  println(i, j)\n  (i, j) = noreturn(0)\n', 'recursion': '  int :: a\n  int :: b\n  (a, b) = fib2(30)\n  println(a, b)\n', 'order': '  int :: a\n  int :: b\n  (a, b) = sideeffect(5)\n  println(a, b)\n  (a, b) = sideeffect(1)\n', 'elements': '  int[3] :: arr\n  real[2] :: rs\n  int :: r\n  (arr[2], r) = divmod(9, 4)\n  (rs[1], rs[2]) = strs(3)\n  println(arr, r, rs)\n  (arr[4], r) = divmod(9, 4)\n', 'params': '  int :: acc = 20\n  int :: last\n  call outer(@acc, @last)\n  println(acc, last)\n', 'divzero': '  int :: q\n  int :: r\n  (q, r) = divmod(1, 0)\n', 'twice_call': '  int :: a\n  int :: b\n  (a, b) = divmod(7, 2)\n  (a, b) = divmod(a + b, 2)\n  println(a, b)\n'}
ARR_DEFS = 'function pair(real :: t) -> real[]\n  return [t, t * 2.0]\nend function\n\nfunction grid(real :: t) -> real[,]\n  return reshape([t, t, t, t, t, t], [2, 3])\nend function\n\nfunction frequencies(int :: n) -> int[]\n  int[5] :: c\n  int :: i\n  do i = 1, 5\n    c[i] = mod(i * n, 3)\n  end do\n  return c\nend function\n\nfunction widen(int[] :: v) -> real[]\n  return v\nend function\n\nfunction evens(int[] :: v) -> logical[]\n  return v > 2\nend function\n\nfunction empty() -> int[]\n  int[0] :: z\n  return z\nend function\n\nfunction early(int :: n) -> int[]\n  allocatable int[] :: r\n  int :: i\n  allocate r[n]\n  do i = 1, n\n    r[i] = i * i\n    if r[i] > 10 then\n      return r\n    end if\n  end do\n  return r\nend function\n\nfunction cube(real :: t) -> real32[]\n  return [t, t]\nend function\n\nfunction noret(int :: n) -> int[]\n  if n > 0 then\n    return [n]\n  end if\nend function\n\nfunction i32(int :: n) -> int32[]\n  return [n, n + 1]\nend function\n\nfunction chain(int :: n) -> int[]\n  int[3] :: a = [n, n, n]\n  return pair2(a)\nend function\n\nfunction pair2(int[] :: v) -> int[]\n  return v * 2\nend function\n\n'
ARR_CASES = {'basic': '  real[2] :: p\n  p = pair(1.5)\n  println(p, pair(2.0), size(pair(3.0)), sum(pair(1.0)))\n  real[2, 3] :: g\n  g = grid(4.0)\n  println(g, grid(1.0), shape(grid(2.0)))\n', 'alloc': '  allocatable real[] :: a\n  a = pair(7.0)\n  println(a, size(a))\n  allocatable int[] :: f\n  f = frequencies(5)\n  println(f)\n  println(sum(frequencies(4)), size(empty()), frequencies(3) + 1)\n', 'conv': '  allocatable real[] :: w\n  w = widen([1, 2, 3])\n  println(w)\n  println(evens([1, 2, 3, 4]))\n  println(cube(1.5), i32(5))\n', 'early': '  println(early(2), early(5), early(100))\n', 'noret': '  println(noret(2))\n  println(noret(0))\n', 'chain': '  println(chain(2))\n', 'i32_overflow': '  println(i32(2147483647))\n', 'nested_args': '  real :: x\n  x = sum(pair(2.0)) + sum(pair(3.0))\n  println(x, maxval(pair(5.0)), pair(1.0) * 2.0)\n', 'loop_free': '  int :: i\n  real :: s = 0.0\n  do i = 1, 200000\n    s = s + sum(pair(real(i)))\n  end do\n  println(s)\n', 'bad_rank': '  real[2] :: p\n  p = grid(1.0)\n'}
PROC_DEFS = 'record pt\n  real :: x = 0.0\n  real :: y = 0.0\nend record\n\nfunction square(real :: x) -> real\n  return x * x\nend function\n\nfunction cube(real :: x) -> real\n  return x * x * x\nend function\n\nfunction inv(real :: x) -> real\n  return 1.0 / x\nend function\n\nfunction integrate(function(real :: x) -> real :: f, real :: a, real :: b) -> real\n  int :: i\n  real :: s = 0.0\n  do i = 0, 9\n    s = s + f(a + (b - a) * real(i) / 10.0)\n  end do\n  return s / 10.0\nend function\n\nfunction pair(real :: t) -> real[]\n  return [t, t * 2.0]\nend function\n\nfunction total(function(real) -> real[] :: f) -> real\n  return sum(f(3.0))\nend function\n\nfunction relay(function(real) -> real[] :: g) -> real\n  return total(g)\nend function\n\nfunction bounds(real :: x) -> (real :: lo, real :: hi)\n  return x - 1.0, x + 1.0\nend function\n\nfunction spread_of(function(real :: x) -> (real :: lo, real :: hi) :: g) -> real\n  real :: lo\n  real :: hi\n  (lo, hi) = g(5.0)\n  return hi - lo\nend function\n\nsubroutine bump(inout int :: n)\n  @n = n + 1\nend subroutine\n\nsubroutine twice(subroutine(inout int) :: cb, inout int :: n)\n  call cb(@n)\n  call cb(@n)\nend subroutine\n\nsubroutine show(string :: name, real :: v)\n  println(name, v)\nend subroutine\n\nsubroutine tell(subroutine(string, real) :: s)\n  call s("alpha", 1.5)\n  call s("beta", 2.5)\nend subroutine\n\nsubroutine setr(real :: x, out real :: r)\n  @r = x * 2.0\nend subroutine\n\nsubroutine outer(subroutine(real, out real) :: f, out real :: r)\n  call f(4.0, @r)\nend subroutine\n\nfunction msize(map[string, int] :: m) -> int\n  return size(m)\nend function\n\nfunction apply(function(map[string, int]) -> int :: f, map[string, int] :: m) -> int\n  return f(m)\nend function\n\nfunction build() -> map[string, int]\n  return {"a": 1, "b": 2}\nend function\n\nfunction use_builder(function() -> map[string, int] :: g) -> int\n  map[string, int] :: m\n  m = g()\n  return size(m)\nend function\n\nfunction norm(pt :: p) -> real\n  return p.x * p.x + p.y * p.y\nend function\n\nfunction rapply(function(pt) -> real :: f, pt :: p) -> real\n  return f(p)\nend function\n\nfunction i32(int32 :: n) -> int32\n  return n + 1\nend function\n\nfunction apply32(function(int32 :: x) -> int32 :: f, int32 :: x) -> int32\n  return f(x)\nend function\n\nfunction loopf(real :: x) -> real\n  return loopf(x)\nend function\n\nfunction callit(function(real) -> real :: f) -> real\n  return f(1.0)\nend function\n\nfunction mean(real[] :: v) -> real\n  return sum(v) / real(size(v))\nend function\n\nfunction reduce(function(real[]) -> real :: f, real[] :: v) -> real\n  return f(v)\nend function\n\n'
PROC_CASES = {'integrate': '  println(integrate(square, 0.0, 1.0), integrate(cube, 0.0, 2.0), integrate(inv, 1.0, 2.0))\n', 'inv_zero': '  println(integrate(inv, 0.0, 1.0))\n', 'arrays': '  println(total(pair), relay(pair))\n', 'multi': '  println(spread_of(bounds))\n', 'subs': '  int :: n = 0\n  call twice(bump, @n)\n  println(n)\n  call tell(show)\n  real :: r\n  call outer(setr, @r)\n  println(r)\n', 'maps': '  map[string, int] :: m = {"x": 1, "y": 2, "z": 3}\n  println(apply(msize, m), use_builder(build))\n', 'records': '  pt :: p = pt(x=3.0, y=4.0)\n  println(rapply(norm, p))\n', 'int32': '  println(apply32(i32, 5))\n  println(apply32(i32, 2147483647))\n', 'depth': '  println(callit(loopf))\n', 'arrcb': '  println(reduce(mean, [1.0, 2.0, 6.0]))\n'}
SYS_CASES = {'j': '  println(bessel_j0(1.0), bessel_j1(2.0), bessel_y0(3.0), bessel_y1(0.5), bessel_jn(2, 1.0), bessel_yn(2, 1.0))\n  println(bessel_j0(0), bessel_jn(0, 5), bessel_jn(-2, 1.0), bessel_jn(3, 0.0), bessel_j1(-1.5), bessel_y1(40.0))\n  real :: x = 2.5\n  int32 :: n = 3\n  println(bessel_jn(n, x), bessel_yn(n, x) + 1.0, bessel_j0(x) * 2.0)\n', 'y0_zero': '  println(bessel_y0(0.0))\n', 'y0_neg': '  println(bessel_y1(-2.0))\n', 'yn_zero': '  println(bessel_yn(3, 0.0))\n', 'yn_zero_int': '  println(bessel_y0(0))\n', 'yn_big': '  println(bessel_yn(100000, 1.0))\n', 'jn_wrap': '  println(bessel_jn(3000000000, 1.0), bessel_jn(100000, 1.0))\n', 'nan_in': '  println(bessel_j0(nan()))\n', 'inf_in': '  println(bessel_j0(infinity()), bessel_j1(infinity()), bessel_y0(infinity()))\n', 'exists': '  println(exists("/definitely/not/here"), exists("/"), exists(""), exists(trim("/tmp  ")))\n', 'args': '  println(argument_count(), argument(1), argument(2) == "", len(argument(100)))\n'}
CX_DEFS = 'record wave\n  complex :: amp\n  real :: freq = 1.0\n  complex[2] :: pair\nend record\n\nfunction rotate(complex :: z, real :: angle) -> complex\n  return z * cmplx(cos(angle), sin(angle))\nend function\n\nfunction scale(complex :: z, real :: k) -> complex\n  return z * k\nend function\n\nsubroutine roots(real :: a, real :: b, real :: c, out complex :: r1, out complex :: r2)\n  @r1 = cmplx(a, b)\n  @r2 = cmplx(c, -b)\nend subroutine\n\nsubroutine turn(inout complex :: z)\n  @z = z * cmplx(0.0, 1.0)\nend subroutine\n\nfunction cvec(int :: n) -> complex[]\n  complex[3] :: v\n  v[1] = cmplx(1.0, 2.0)\n  v[2] = cmplx(3.0, 4.0) * n\n  v[3] = cmplx(-1.0, 0.5)\n  return v\nend function\n\nfunction two(complex :: z) -> (complex :: a, real :: b)\n  return z, abs(z)\nend function\n\n'
CM_CASES = {'basic': '  complex :: z = cmplx(1.5, -0.75)\n  println(sqrt(z), exp(z), log(z), log10(z), sin(z), cos(z), tan(z), asin(z), acos(z), atan(z), sinh(z), cosh(z), tanh(z), asinh(z), acosh(z), atanh(z))\n', 'basic2': '  complex :: z = cmplx(-2.0, 3.0)\n  println(sqrt(z), exp(z), log(z), log10(z), sin(z), cos(z), tan(z), asin(z), acos(z), atan(z), sinh(z), cosh(z), tanh(z), asinh(z), acosh(z), atanh(z))\n', 'neg_sqrt': '  println(sqrt(cmplx(-4.0, 0.0)), sqrt(cmplx(-4.0, -0.0)), sqrt(cmplx(0.0, 0.0)))\n', 'arr': '  complex[3] :: a = [cmplx(1.0, 2.0), cmplx(-1.0, 0.5), cmplx(0.3, -4.0)]\n  println(sqrt(a), exp(a), log(a), log10(a), sin(a), cos(a), tan(a), asin(a), acos(a), atan(a), sinh(a), cosh(a), tanh(a), asinh(a), acosh(a), atanh(a))\n', 'mixed': '  complex :: z = cmplx(0.0, 1.0)\n  complex :: w\n  w = exp(z * 3.14159) + sqrt(z) * 2\n  println(w, abs(log(w)), real(sin(z)))\n', 'inf': '  real :: x = 1.0e308\n  complex :: z = cmplx(x * 10.0, 1.0)\n  println(sqrt(z), exp(z), tanh(z))\n', 'expover': '  println(exp(cmplx(1000.0, 1.0)))\n', 'log0': '  println(log(cmplx(0.0, 0.0)))\n', 'log10_0': '  println(log10(cmplx(0.0, -0.0)))\n', 'atanh1': '  println(atanh(cmplx(1.0, 0.0)))\n', 'atan_i': '  println(atan(cmplx(0.0, 1.0)))\n', 'sinover': '  println(sin(cmplx(1.0, 1000.0)))\n', 'arrerr': '  complex[2] :: a = [cmplx(1.0, 1.0), cmplx(0.0, 0.0)]\n  println(log(a))\n'}
ENT_DEFS = 'subroutine bump(inout int :: n)\n  @n = n + 1\nend subroutine\nsubroutine fresh(out int :: n)\n  @n = 7\nend subroutine\nsubroutine two(inout int :: a, inout int :: b)\n  @a = a + b\nend subroutine\nsubroutine word(inout string :: s)\n  @s = s + "!"\nend subroutine\nsubroutine boom(inout int :: n)\n  @n = n + 1\n  println(1 / 0)\nend subroutine\nsubroutine grow(inout map[string, int] :: g, inout int :: n)\n  @g["new"] = 5\n  @n = 100\nend subroutine\nsubroutine sq(out int[] :: v)\n  int :: i\n  do i = 1, size(v)\n    @v[i] = i * i\n  end do\nend subroutine\nsubroutine dbl(inout int[] :: v)\n  @v[1] = v[1] * 2\nend subroutine\nsubroutine fr(out real :: x)\n  @x = 2.5\nend subroutine\nsubroutine nest(inout int :: n, int :: depth)\n  @n = n + 1\n  if depth > 0 then\n    call nest(@n, depth - 1)\n  end if\nend subroutine\nsubroutine swap(inout int :: a, inout int :: b)\n  int :: t\n  t = a\n  @a = b\n  @b = t\nend subroutine\nsubroutine flip(inout logical :: b)\n  @b = not b\nend subroutine\nsubroutine setl(out logical :: b)\n  @b = true\nend subroutine\nsubroutine halve(inout real :: x)\n  @x = x / 2.0\nend subroutine\nsubroutine bad(out int :: n)\n  println("never")\nend subroutine\nsubroutine viaparam(inout map[string, int] :: g)\n  call bump(@g["a"])\n  call fresh(@g["fresh"])\nend subroutine\nsubroutine tri(inout int :: a, inout int :: b, inout int :: c)\n  @a = a + 1\n  @b = b + 10\n  @c = c + 100\nend subroutine\nrecord shelf\n  map[string, int] :: stock\n  map[string, int[]] :: rows\n  map[string, string] :: names\nend record\n'
ENT_CASES = {'bump': '  map[string, int] :: m\n  map[string, int[]] :: a\n  map[string, string] :: w\n  map[string, real] :: r\n  map[string, logical] :: l\n  int :: n = 0\n  string :: k\n  m["a"] = 1\n  m["b"] = 2\n  a["k"] = [1, 2, 3]\n  w["s"] = "hi"\n  r["x"] = 5.0\n  l["f"] = false\n  call bump(@m["a"])\n  println(m)', 'fresh': '  map[string, int] :: m\n  map[string, int[]] :: a\n  map[string, string] :: w\n  map[string, real] :: r\n  map[string, logical] :: l\n  int :: n = 0\n  string :: k\n  m["a"] = 1\n  m["b"] = 2\n  a["k"] = [1, 2, 3]\n  w["s"] = "hi"\n  r["x"] = 5.0\n  l["f"] = false\n  call fresh(@m["zz"])\n  println(m)', 'missing': '  map[string, int] :: m\n  map[string, int[]] :: a\n  map[string, string] :: w\n  map[string, real] :: r\n  map[string, logical] :: l\n  int :: n = 0\n  string :: k\n  m["a"] = 1\n  m["b"] = 2\n  a["k"] = [1, 2, 3]\n  w["s"] = "hi"\n  r["x"] = 5.0\n  l["f"] = false\n  call bump(@m["zz"])\n  println(m)', 'alias_same': '  map[string, int] :: m\n  map[string, int[]] :: a\n  map[string, string] :: w\n  map[string, real] :: r\n  map[string, logical] :: l\n  int :: n = 0\n  string :: k\n  m["a"] = 1\n  m["b"] = 2\n  a["k"] = [1, 2, 3]\n  w["s"] = "hi"\n  r["x"] = 5.0\n  l["f"] = false\n  call two(@m["a"], @m["a"])\n  println(m)', 'two': '  map[string, int] :: m\n  map[string, int[]] :: a\n  map[string, string] :: w\n  map[string, real] :: r\n  map[string, logical] :: l\n  int :: n = 0\n  string :: k\n  m["a"] = 1\n  m["b"] = 2\n  a["k"] = [1, 2, 3]\n  w["s"] = "hi"\n  r["x"] = 5.0\n  l["f"] = false\n  call two(@m["a"], @m["b"])\n  println(m)', 'swap': '  map[string, int] :: m\n  map[string, int[]] :: a\n  map[string, string] :: w\n  map[string, real] :: r\n  map[string, logical] :: l\n  int :: n = 0\n  string :: k\n  m["a"] = 1\n  m["b"] = 2\n  a["k"] = [1, 2, 3]\n  w["s"] = "hi"\n  r["x"] = 5.0\n  l["f"] = false\n  call swap(@m["a"], @m["b"])\n  println(m)', 'tri': '  map[string, int] :: m\n  map[string, int[]] :: a\n  map[string, string] :: w\n  map[string, real] :: r\n  map[string, logical] :: l\n  int :: n = 0\n  string :: k\n  m["a"] = 1\n  m["b"] = 2\n  a["k"] = [1, 2, 3]\n  w["s"] = "hi"\n  r["x"] = 5.0\n  l["f"] = false\n  call tri(@m["a"], @m["b"], @m["a"])', 'tri_ok': '  map[string, int] :: m\n  map[string, int[]] :: a\n  map[string, string] :: w\n  map[string, real] :: r\n  map[string, logical] :: l\n  int :: n = 0\n  string :: k\n  m["a"] = 1\n  m["b"] = 2\n  a["k"] = [1, 2, 3]\n  w["s"] = "hi"\n  r["x"] = 5.0\n  l["f"] = false\n  m["c"] = 3\n  call tri(@m["a"], @m["b"], @m["c"])\n  println(m)', 'boom': '  map[string, int] :: m\n  map[string, int[]] :: a\n  map[string, string] :: w\n  map[string, real] :: r\n  map[string, logical] :: l\n  int :: n = 0\n  string :: k\n  m["a"] = 1\n  m["b"] = 2\n  a["k"] = [1, 2, 3]\n  w["s"] = "hi"\n  r["x"] = 5.0\n  l["f"] = false\n  call boom(@m["a"])', 'word': '  map[string, int] :: m\n  map[string, int[]] :: a\n  map[string, string] :: w\n  map[string, real] :: r\n  map[string, logical] :: l\n  int :: n = 0\n  string :: k\n  m["a"] = 1\n  m["b"] = 2\n  a["k"] = [1, 2, 3]\n  w["s"] = "hi"\n  r["x"] = 5.0\n  l["f"] = false\n  call word(@w["s"])\n  call word(@w["s"])\n  println(w)', 'sq': '  map[string, int] :: m\n  map[string, int[]] :: a\n  map[string, string] :: w\n  map[string, real] :: r\n  map[string, logical] :: l\n  int :: n = 0\n  string :: k\n  m["a"] = 1\n  m["b"] = 2\n  a["k"] = [1, 2, 3]\n  w["s"] = "hi"\n  r["x"] = 5.0\n  l["f"] = false\n  call sq(@a["k"])\n  call dbl(@a["k"])\n  println(a)', 'sq_missing': '  map[string, int] :: m\n  map[string, int[]] :: a\n  map[string, string] :: w\n  map[string, real] :: r\n  map[string, logical] :: l\n  int :: n = 0\n  string :: k\n  m["a"] = 1\n  m["b"] = 2\n  a["k"] = [1, 2, 3]\n  w["s"] = "hi"\n  r["x"] = 5.0\n  l["f"] = false\n  call sq(@a["zz"])\n  println(a)', 'real': '  map[string, int] :: m\n  map[string, int[]] :: a\n  map[string, string] :: w\n  map[string, real] :: r\n  map[string, logical] :: l\n  int :: n = 0\n  string :: k\n  m["a"] = 1\n  m["b"] = 2\n  a["k"] = [1, 2, 3]\n  w["s"] = "hi"\n  r["x"] = 5.0\n  l["f"] = false\n  call fr(@r["x"])\n  call halve(@r["x"])\n  call fr(@r["y"])\n  println(r)', 'logical': '  map[string, int] :: m\n  map[string, int[]] :: a\n  map[string, string] :: w\n  map[string, real] :: r\n  map[string, logical] :: l\n  int :: n = 0\n  string :: k\n  m["a"] = 1\n  m["b"] = 2\n  a["k"] = [1, 2, 3]\n  w["s"] = "hi"\n  r["x"] = 5.0\n  l["f"] = false\n  call flip(@l["f"])\n  call setl(@l["g"])\n  println(l)', 'nest': '  map[string, int] :: m\n  map[string, int[]] :: a\n  map[string, string] :: w\n  map[string, real] :: r\n  map[string, logical] :: l\n  int :: n = 0\n  string :: k\n  m["a"] = 1\n  m["b"] = 2\n  a["k"] = [1, 2, 3]\n  w["s"] = "hi"\n  r["x"] = 5.0\n  l["f"] = false\n  call nest(@m["a"], 3)\n  println(m)', 'elem_oob': '  map[string, int] :: m\n  map[string, int[]] :: a\n  map[string, string] :: w\n  map[string, real] :: r\n  map[string, logical] :: l\n  int :: n = 0\n  string :: k\n  m["a"] = 1\n  m["b"] = 2\n  a["k"] = [1, 2, 3]\n  w["s"] = "hi"\n  r["x"] = 5.0\n  l["f"] = false\n  call bump(@a["k"][9])', 'elem_missing': '  map[string, int] :: m\n  map[string, int[]] :: a\n  map[string, string] :: w\n  map[string, real] :: r\n  map[string, logical] :: l\n  int :: n = 0\n  string :: k\n  m["a"] = 1\n  m["b"] = 2\n  a["k"] = [1, 2, 3]\n  w["s"] = "hi"\n  r["x"] = 5.0\n  l["f"] = false\n  call bump(@a["q"][1])', 'loop': '  map[string, int] :: m\n  map[string, int[]] :: a\n  map[string, string] :: w\n  map[string, real] :: r\n  map[string, logical] :: l\n  int :: n = 0\n  string :: k\n  m["a"] = 1\n  m["b"] = 2\n  a["k"] = [1, 2, 3]\n  w["s"] = "hi"\n  r["x"] = 5.0\n  l["f"] = false\n  int :: v\n  do k, v in m\n    call bump(@m[k])\n  end do\n  println(m)', 'varkeys': '  map[string, int] :: m\n  map[string, int[]] :: a\n  map[string, string] :: w\n  map[string, real] :: r\n  map[string, logical] :: l\n  int :: n = 0\n  string :: k\n  m["a"] = 1\n  m["b"] = 2\n  a["k"] = [1, 2, 3]\n  w["s"] = "hi"\n  r["x"] = 5.0\n  l["f"] = false\n  string :: k1 = "a"\n  string :: k2 = "a"\n  call swap(@m[k1], @m[k2])', 'varkeys_ok': '  map[string, int] :: m\n  map[string, int[]] :: a\n  map[string, string] :: w\n  map[string, real] :: r\n  map[string, logical] :: l\n  int :: n = 0\n  string :: k\n  m["a"] = 1\n  m["b"] = 2\n  a["k"] = [1, 2, 3]\n  w["s"] = "hi"\n  r["x"] = 5.0\n  l["f"] = false\n  string :: k1 = "a"\n  string :: k2 = "b"\n  call swap(@m[k1], @m[k2])\n  println(m)', 'param': '  map[string, int] :: m\n  map[string, int[]] :: a\n  map[string, string] :: w\n  map[string, real] :: r\n  map[string, logical] :: l\n  int :: n = 0\n  string :: k\n  m["a"] = 1\n  m["b"] = 2\n  a["k"] = [1, 2, 3]\n  w["s"] = "hi"\n  r["x"] = 5.0\n  l["f"] = false\n  call viaparam(@m)\n  println(m)', 'never': '  map[string, int] :: m\n  map[string, int[]] :: a\n  map[string, string] :: w\n  map[string, real] :: r\n  map[string, logical] :: l\n  int :: n = 0\n  string :: k\n  m["a"] = 1\n  m["b"] = 2\n  a["k"] = [1, 2, 3]\n  w["s"] = "hi"\n  r["x"] = 5.0\n  l["f"] = false\n  call bad(@m["a"])', 'never_new': '  map[string, int] :: m\n  map[string, int[]] :: a\n  map[string, string] :: w\n  map[string, real] :: r\n  map[string, logical] :: l\n  int :: n = 0\n  string :: k\n  m["a"] = 1\n  m["b"] = 2\n  a["k"] = [1, 2, 3]\n  w["s"] = "hi"\n  r["x"] = 5.0\n  l["f"] = false\n  call bad(@m["new"])', 'field': '  map[string, int] :: m\n  map[string, int[]] :: a\n  map[string, string] :: w\n  map[string, real] :: r\n  map[string, logical] :: l\n  int :: n = 0\n  string :: k\n  m["a"] = 1\n  m["b"] = 2\n  a["k"] = [1, 2, 3]\n  w["s"] = "hi"\n  r["x"] = 5.0\n  l["f"] = false\n  shelf :: s\n  s.stock["a"] = 1\n  s.rows["r"] = [1, 2]\n  s.names["n"] = "x"\n  call bump(@s.stock["a"])\n  call fresh(@s.stock["b"])\n  call dbl(@s.rows["r"])\n  call word(@s.names["n"])\n  println(s)', 'field_swap': '  map[string, int] :: m\n  map[string, int[]] :: a\n  map[string, string] :: w\n  map[string, real] :: r\n  map[string, logical] :: l\n  int :: n = 0\n  string :: k\n  m["a"] = 1\n  m["b"] = 2\n  a["k"] = [1, 2, 3]\n  w["s"] = "hi"\n  r["x"] = 5.0\n  l["f"] = false\n  shelf :: s\n  s.stock["a"] = 1\n  s.stock["b"] = 2\n  call swap(@s.stock["a"], @s.stock["b"])\n  println(s)\n  call swap(@s.stock["a"], @s.stock["a"])', 'order': '  map[string, int] :: m\n  map[string, int[]] :: a\n  map[string, string] :: w\n  map[string, real] :: r\n  map[string, logical] :: l\n  int :: n = 0\n  string :: k\n  m["a"] = 1\n  m["b"] = 2\n  a["k"] = [1, 2, 3]\n  w["s"] = "hi"\n  r["x"] = 5.0\n  l["f"] = false\n  call fresh(@m["z"])\n  call bump(@m["a"])\n  println(m)', 'two_maps': '  map[string, int] :: m\n  map[string, int[]] :: a\n  map[string, string] :: w\n  map[string, real] :: r\n  map[string, logical] :: l\n  int :: n = 0\n  string :: k\n  m["a"] = 1\n  m["b"] = 2\n  a["k"] = [1, 2, 3]\n  w["s"] = "hi"\n  r["x"] = 5.0\n  l["f"] = false\n  m["x"] = 1\n  map[string, int] :: m2\n  m2["x"] = 5\n  call swap(@m["x"], @m2["x"])\n  println(m, m2)', 'intkeys': '  map[string, int] :: m\n  map[string, int[]] :: a\n  map[string, string] :: w\n  map[string, real] :: r\n  map[string, logical] :: l\n  int :: n = 0\n  string :: k\n  m["a"] = 1\n  m["b"] = 2\n  a["k"] = [1, 2, 3]\n  w["s"] = "hi"\n  r["x"] = 5.0\n  l["f"] = false\n  map[int, int] :: q\n  q[3] = 1\n  call bump(@q[3])\n  call fresh(@q[4])\n  println(q)', 'intkey_alias': '  map[string, int] :: m\n  map[string, int[]] :: a\n  map[string, string] :: w\n  map[string, real] :: r\n  map[string, logical] :: l\n  int :: n = 0\n  string :: k\n  m["a"] = 1\n  m["b"] = 2\n  a["k"] = [1, 2, 3]\n  w["s"] = "hi"\n  r["x"] = 5.0\n  l["f"] = false\n  map[int, int] :: q\n  q[3] = 1\n  int :: i = 3\n  call two(@q[3], @q[i])'}
WHERE_DEFS = 'subroutine clip(inout real[] :: a)\n  where a < 0.0 then\n    @a = 0.0\n  end where\nend subroutine\nfunction sq(real[] :: x) -> real[]\n  real[size(x)] :: r\n  r = x * x\n  return r\nend function\n'
WHERE_CASES = {'basic': '  real[4] :: a = [1.0, -2.0, 3.0, -4.0]\n  real[4] :: b = [0.0, 0.0, 0.0, 0.0]\n  where a > 0.0 then\n    b = a * 2\n  elsewhere\n    b = -1\n  end where\n  println(a, b)\n  where a < 0.0 then\n    a = 0.0\n  end where\n  println(a)\n', 'live_mask': '  logical[3] :: m = [true, false, true]\n  int[3] :: a = [1, 2, 3]\n  where m then\n    m = false\n    a = 10\n  elsewhere\n    a = 20\n  end where\n  println(m, a)\n', 'seq': '  real[3] :: a = [1.0, -2.0, 3.0]\n  real[3] :: b = [0.0, 0.0, 0.0]\n  where a > 0.0 then\n    a = a - 5.0\n    b = a\n  elsewhere\n    b = 7\n  end where\n  println(a, b)\n', 'section': '  int[4] :: n = [1, 2, 3, 4]\n  where n[2:3] > 1 then\n    n[2:3] = 0\n  end where\n  println(n)\n', 'twod': '  real[2, 2] :: g = reshape([1.0, -1.0, 2.0, -2.0], [2, 2])\n  real[2, 2] :: h = g\n  where g < 0.0 then\n    g = 0.0\n    h = g + 100.0\n  end where\n  println(g, h)\n', 'nested': '  real[5] :: a = [-2.0, -1.0, 0.0, 1.0, 2.0]\n  real[5] :: b = [0.0, 0.0, 0.0, 0.0, 0.0]\n  where a > -1.5 then\n    where a < 1.5 then\n      b = 1.0\n    elsewhere\n      b = 2.0\n    end where\n  elsewhere\n    b = 9.0\n  end where\n  println(b)\n  where a > 5.0 then\n    b = 1.0\n  elsewhere\n    where a > 0.5 then\n      b = 2.0\n    elsewhere\n      where a < -1.5 then\n        b = 3.0\n      elsewhere\n        b = 4.0\n      end where\n    end where\n  end where\n  println(b)\n', 'widen': '  real[3] :: r = [0.5, 1.5, 2.5]\n  int[3] :: n = [1, 2, 3]\n  where n > 1 then\n    r = n\n  end where\n  println(r)\n  where n > 1 then\n    r = 7\n  end where\n  println(r)\n', 'param': '  real[4] :: a = [1.0, -2.0, 3.0, -4.0]\n  call clip(@a)\n  println(a)\n', 'alloc': '  allocatable real[] :: a\n  allocate a[3]\n  a = [1.0, -1.0, 2.0]\n  where a < 0.0 then\n    a = 5.0\n  end where\n  println(a)\n', 'int32': '  int32[3] :: n = [1, 2, 3]\n  where n > 1 then\n    n = 0\n  end where\n  println(n)\n', 'logical_target': '  logical[3] :: m = [true, false, true]\n  logical[3] :: k = [false, false, false]\n  where m then\n    k = true\n  end where\n  println(k)\n', 'div_err': '  real[3] :: a = [1.0, -2.0, 3.0]\n  int[3] :: n = [1, 0, 3]\n  int[3] :: q = [0, 0, 0]\n  where a > 100.0 then\n    q = 1 / n\n  end where\n  println(q)\n', 'div_err2': '  int[3] :: n = [1, 0, 3]\n  int[3] :: q = [0, 0, 0]\n  where n > 0 then\n    q = 5\n    q = 1 / n\n  end where\n  println(q)\n', 'shape_target': '  real[3] :: a = [1.0, -2.0, 3.0]\n  real[2] :: b = [0.0, 0.0]\n  where a > 0.0 then\n    b = 1.0\n  end where\n', 'shape_value': '  real[3] :: a = [1.0, -2.0, 3.0]\n  real[3] :: b = [0.0, 0.0, 0.0]\n  real[2] :: c = [1.0, 2.0]\n  where a > 0.0 then\n    b = c\n  end where\n', 'shape_nested': '  real[3] :: a = [1.0, -2.0, 3.0]\n  real[2] :: c = [1.0, 2.0]\n  real[3] :: b = [0.0, 0.0, 0.0]\n  where a > 0.0 then\n    where c > 1.0 then\n      b = 1.0\n    end where\n  end where\n', 'shape_2d_vs_1d': '  real[2, 2] :: g = reshape([1.0, -1.0, 2.0, -2.0], [2, 2])\n  real[4] :: v = [1.0, 2.0, 3.0, 4.0]\n  where g > 0.0 then\n    v = 0.0\n  end where\n', 'oob_section': '  int[4] :: n = [1, 2, 3, 4]\n  where n > 1 then\n    n[2:9] = 0\n  end where\n', 'empty_mask': '  real[3] :: a = [1.0, 2.0, 3.0]\n  where a > 100.0 then\n    a = 0.0\n  end where\n  println(a)\n', 'after_loop': '  real[3] :: a = [1.0, -2.0, 3.0]\n  int :: i\n  do i = 1, 3\n    where a < 0.0 then\n      a = a + 10.0\n    end where\n  end do\n  println(a)\n', 'comments': '  real[3] :: a = [1.0, -2.0, 3.0]\n  where a < 0.0 then\n    ! reset\n    a = 0.0\n  end where\n  println(a)\n', 'v0': '  real[3] :: a = [1.0, -2.0, 3.0]\n  real[2] :: c = [1.0, 2.0]\n  int[3] :: n = [0, 2, 3]\n  real[3] :: b = [0.0, 0.0, 0.0]\n  where a > 0.0 then\n    b = 1.0\n    b = 1 / n[1]\n  end where\n  println(b)\n', 'v1': '  real[3] :: a = [1.0, -2.0, 3.0]\n  real[2] :: c = [1.0, 2.0]\n  int[3] :: n = [0, 2, 3]\n  real[3] :: b = [0.0, 0.0, 0.0]\n  where a > 0.0 then\n    b = 1.0\n    b = a[9]\n  end where\n  println(b)\n', 'v2': '  real[3] :: a = [1.0, -2.0, 3.0]\n  real[2] :: c = [1.0, 2.0]\n  int[3] :: n = [0, 2, 3]\n  real[3] :: b = [0.0, 0.0, 0.0]\n  where a > 0.0 then\n    b = 1.0\n    b = sqrt(a - 10.0)\n  end where\n  println(b)\n', 'v3': '  real[3] :: a = [1.0, -2.0, 3.0]\n  real[2] :: c = [1.0, 2.0]\n  int[3] :: n = [0, 2, 3]\n  real[3] :: b = [0.0, 0.0, 0.0]\n  where a > 0.0 then\n    b = 1.0\n    b = log(a - 10.0)\n  end where\n  println(b)\n', 'v4': '  real[3] :: a = [1.0, -2.0, 3.0]\n  real[2] :: c = [1.0, 2.0]\n  int[3] :: n = [0, 2, 3]\n  real[3] :: b = [0.0, 0.0, 0.0]\n  where a > 0.0 then\n    b = 1.0\n    b = a + c\n  end where\n  println(b)\n', 'v5': '  real[3] :: a = [1.0, -2.0, 3.0]\n  real[2] :: c = [1.0, 2.0]\n  int[3] :: n = [0, 2, 3]\n  real[3] :: b = [0.0, 0.0, 0.0]\n  where a > 0.0 then\n    b = 1.0\n    b = n * 4611686018427387904\n  end where\n  println(b)\n', 'v6': '  real[3] :: a = [1.0, -2.0, 3.0]\n  real[2] :: c = [1.0, 2.0]\n  int[3] :: n = [0, 2, 3]\n  real[3] :: b = [0.0, 0.0, 0.0]\n  where a > 0.0 then\n    b = 1.0\n    b = n ** -1\n  end where\n  println(b)\n', 'v7': '  real[3] :: a = [1.0, -2.0, 3.0]\n  real[2] :: c = [1.0, 2.0]\n  int[3] :: n = [0, 2, 3]\n  real[3] :: b = [0.0, 0.0, 0.0]\n  where a > 0.0 then\n    b = 1.0\n    b = a[0]\n  end where\n  println(b)\n', 'v8': '  real[3] :: a = [1.0, -2.0, 3.0]\n  real[2] :: c = [1.0, 2.0]\n  int[3] :: n = [0, 2, 3]\n  real[3] :: b = [0.0, 0.0, 0.0]\n  where a > 0.0 then\n    b = 1.0\n    b = 1.0 / a[1]\n  end where\n  println(b)\n', 'v9': '  real[3] :: a = [1.0, -2.0, 3.0]\n  real[2] :: c = [1.0, 2.0]\n  int[3] :: n = [0, 2, 3]\n  real[3] :: b = [0.0, 0.0, 0.0]\n  where a > 0.0 then\n    b = 1.0\n    b = a[n[1]+5]\n  end where\n  println(b)\n', 'v10': '  real[3] :: a = [1.0, -2.0, 3.0]\n  real[2] :: c = [1.0, 2.0]\n  int[3] :: n = [0, 2, 3]\n  real[3] :: b = [0.0, 0.0, 0.0]\n  where a > 0.0 then\n    b = 1.0\n    b = exp(a * 1000.0)\n  end where\n  println(b)\n', 'v12': '  real[3] :: a = [1.0, -2.0, 3.0]\n  real[2] :: c = [1.0, 2.0]\n  int[3] :: n = [0, 2, 3]\n  real[3] :: b = [0.0, 0.0, 0.0]\n  where a > 0.0 then\n    b = 1.0\n    b = n / 0\n  end where\n  println(b)\n', 'v13': '  real[3] :: a = [1.0, -2.0, 3.0]\n  real[2] :: c = [1.0, 2.0]\n  int[3] :: n = [0, 2, 3]\n  real[3] :: b = [0.0, 0.0, 0.0]\n  where a > 0.0 then\n    b = 1.0\n    b = asin(a * 10.0)\n  end where\n  println(b)\n', 'v14': '  real[3] :: a = [1.0, -2.0, 3.0]\n  real[2] :: c = [1.0, 2.0]\n  int[3] :: n = [0, 2, 3]\n  real[3] :: b = [0.0, 0.0, 0.0]\n  where a > 0.0 then\n    b = 1.0\n    b = sinh(a * 1000.0)\n  end where\n  println(b)\n', 'v15': '  real[3] :: a = [1.0, -2.0, 3.0]\n  real[2] :: c = [1.0, 2.0]\n  int[3] :: n = [0, 2, 3]\n  real[3] :: b = [0.0, 0.0, 0.0]\n  where a > 0.0 then\n    b = 1.0\n    b = sin(a / 0.0)\n  end where\n  println(b)\n', 'v16': '  real[3] :: a = [1.0, -2.0, 3.0]\n  real[2] :: c = [1.0, 2.0]\n  int[3] :: n = [0, 2, 3]\n  real[3] :: b = [0.0, 0.0, 0.0]\n  where a > 0.0 then\n    b = 1.0\n    b = a[2:9]\n  end where\n  println(b)\n', 'v17': '  real[3] :: a = [1.0, -2.0, 3.0]\n  real[2] :: c = [1.0, 2.0]\n  int[3] :: n = [0, 2, 3]\n  real[3] :: b = [0.0, 0.0, 0.0]\n  where a > 0.0 then\n    b = 1.0\n    b = a[n[1] - 1]\n  end where\n  println(b)\n', 'v18': '  real[3] :: a = [1.0, -2.0, 3.0]\n  real[2] :: c = [1.0, 2.0]\n  int[3] :: n = [0, 2, 3]\n  real[3] :: b = [0.0, 0.0, 0.0]\n  where a > 0.0 then\n    b = 1.0\n    b = -(n * 0 - 9223372036854775807 - 1)\n  end where\n  println(b)\n', 'v19': '  real[3] :: a = [1.0, -2.0, 3.0]\n  real[2] :: c = [1.0, 2.0]\n  int[3] :: n = [0, 2, 3]\n  real[3] :: b = [0.0, 0.0, 0.0]\n  where a > 0.0 then\n    b = 1.0\n    b = a * 1.0e308 * 1.0e308\n  end where\n  println(b)\n', 'v20': '  real[3] :: a = [1.0, -2.0, 3.0]\n  real[2] :: c = [1.0, 2.0]\n  int[3] :: n = [0, 2, 3]\n  real[3] :: b = [0.0, 0.0, 0.0]\n  where a > 0.0 then\n    b = 1.0\n    b = tan(a) + a[2:3]\n  end where\n  println(b)\n', 'mask_err': '  real[3] :: a = [1.0, -2.0, 3.0]\n  real[3] :: b = [0.0, 0.0, 0.0]\n  where a / 0.0 > 1.0 then\n    b = 1.0\n  end where\n', 'mask_idx': '  real[3] :: a = [1.0, -2.0, 3.0]\n  real[3] :: b = [0.0, 0.0, 0.0]\n  where a > 0.0 then\n    where a[1:9] > 1.0 then\n      b = 1.0\n    end where\n  end where\n', 'nested_div': '  real[3] :: a = [1.0, -2.0, 3.0]\n  int[3] :: n = [0, 2, 3]\n  real[3] :: b = [0.0, 0.0, 0.0]\n  where a > 0.0 then\n    b = 2.0\n    where a > 1.0 then\n      b = 5 / n\n    end where\n  end where\n'}
GEN_DEFS = 'function squares(int :: n) -> int[]\n  return [k * k do k = 1, n]\nend function\nfunction total(real[] :: v) -> real\n  return sum(v)\nend function\n'
GEN_CASES = {'basic': '  println([i do i = 1, 5], [i * i do i = 1, 4], [i do i = 10, 1, -3], [i do i = 1, 10, 4])', 'empty': '  println([i do i = 3, 1], size([i do i = 1, 0]), size([i do i = 5, 1]))', 'empty_real': '  println([(0.5 do k = 1, 0)])\n  println(size([(0.5 do k = 1, 0)]), sum([(0.5 do k = 1, 0)]))', 'empty_sum': '  println(sum([i do i = 1, 0]), sum([i * 1.5 do i = 1, 0]), product([i do i = 1, 0]))', 'empty_max': '  println(maxval([i do i = 1, 0]))', 'splice': '  real[3] :: x = [1.0, 2.0, 3.0]\n  int :: n = 2\n  println([x, (0.0 do i = 1, n)], [(0.0 do i = 1, n), x, 9.0], [x, x], [1, x], [x, 1])', 'pairs': '  println([(k, -k do k = 1, 3)], [(k, 0.5 * k do k = 1, 2)])', 'nested': '  println([(10 * row + col do col = 1, 3) do row = 1, 2], [(a * b do a = 1, 2) do b = 1, 3])', 'hide': '  int :: i = 77\n  println([i do i = 1, 3], i)\n  int :: k\n  k = 5\n  println([k + i do i = 1, 2], k, i)', 'assign': '  real[4] :: y\n  real[2] :: x = [1.0, 2.0]\n  y = [x[1], (x[k] * 2.0 do k = 1, 2), 9]\n  println(y)', 'assign_bad': '  real[4] :: y\n  y = [(1.0 do k = 1, 3)]', 'func': '  println(squares(4), total([(0.5 do i = 1, 4)]), sum([i * i do i = 1, 10]))', 'reshape': '  println(reshape([i do i = 1, 6], [2, 3]), reshape([(i * 1.5 do i = 1, 4)], [2, 2]))', 'logical': '  println([i > 2 do i = 1, 4], [i > 2 and i < 5 do i = 1, 6])', 'complex': '  complex :: z = cmplx(1.0, 1.0)\n  println([z * i do i = 1, 3], [z, (cmplx(i, 0.0) do i = 1, 2)])', 'step0': '  println([i do i = 1, 3, 0])', 'step0_var': '  int :: s = 0\n  println([i do i = 1, 3, s])', 'bounds_expr': '  int :: n = 3\n  println([i + n do i = n - 1, 2 * n - 3])', 'zero_len_var': '  int :: n = 0\n  real[2] :: x = [1.0, 2.0]\n  println([x, (1.0 do i = 1, n)], [(x[i] do i = 1, n + 2)])', 'err_inside': '  int[3] :: z = [1, 0, 2]\n  println([10 / z[i] do i = 1, 3])', 'err_index': '  real[3] :: x = [1.0, 2.0, 3.0]\n  println([x[i] do i = 1, 4])', 'widen': '  real[2] :: x = [1.5, 2.5]\n  int[2] :: n = [1, 2]\n  println([n, x], [x, n], [n, (0.5 do i = 1, 1)])', 'in_do': '  int :: j\n  do j = 1, 3\n    println([j * k do k = 1, j])\n  end do', 'as_arg': '  real[3] :: x = [1.0, 2.0, 3.0]\n  println(total([x, (1.0 do i = 1, 2)]), dot_product([(1.0 * i do i = 1, 3)], x))', 'cond': '  real[3] :: x = [1.0, 2.0, 3.0]\n  if sum([x, (1.0 do i = 1, 2)]) > 7.0 then\n    println("big")\n  end if', 'elemwise': '  println([i do i = 1, 3] * 2, [i do i = 1, 3] + [(i * 10 do i = 1, 3)])', 'shape_mismatch': '  println([i do i = 1, 3] + [i do i = 1, 4])', 'transpose': '  println(transpose(reshape([i do i = 1, 6], [2, 3])))'}
TA_DEFS = 'function count(string[] :: w) -> int\n  allocatable string[] :: local\n  local = w\n  local[1] = local[1] + "!"\n  return size(local) * 10 + len(local[1]) + len(w[1])\nend function\n\nfunction distinct(string[] :: words) -> set[string]\n  set[string] :: s\n  int :: i\n  do i = 1, size(words)\n    call add(@s, words[i])\n  end do\n  return s\nend function\n\nsubroutine show(string[] :: w)\n  println(w, size(w))\n  if size(w) > 1 then\n    return\n  end if\n  println("one")\nend subroutine\n\nrecord counter\n  map[string, int] :: n\n\n  function total(self) -> int\n    int :: t = 0\n    allocatable string[] :: ks\n    int :: i\n    ks = keys(self.n)\n    do i = 1, size(ks)\n      t = t + self.n[ks[i]]\n    end do\n    return t\n  end function\n\n  subroutine bump(inout self, string :: k)\n    @self.n[k] = (get(self.n, k) ?? 0) + 1\n  end subroutine\nend record\n'
TA_CASES = {'a_split': '  allocatable string[] :: p\n  p = split("a, b,,c", ",")\n  println(p)\n  println(size(p), "[" + p[2] + "]", p[3] == "")\n  p = split("abc", ",")\n  println(size(p), p[1])\n  p = split("", ",")\n  println(size(p), p)\n  p = split("xx--yy----", "--")\n  println(size(p), p)\n  p = split("aaaa", "aa")\n  println(size(p), p)', 'a_fields': '  allocatable string[] :: p\n  p = fields("  1.5   2.0 3.7 ")\n  println(size(p), p)\n  p = fields("3, 4.5 ,,x;y", ",;")\n  println(size(p), p)\n  p = fields("   ")\n  println(size(p), p)\n  p = fields("a,b c", "")\n  println(p)\n  println(to_real(p[1]) ?? -1.0, to_integer(p[1]) ?? -1)', 'a_emptysep': '  allocatable string[] :: p\n  string :: e = ""\n  p = split("a", e)', 'a_keys': '  map[string, int] :: age\n  allocatable string[] :: ks\n  int :: i\n  int :: total = 0\n  age["x"] = 1\n  age["y"] = 2\n  ks = keys(age)\n  ks[1] = "changed"\n  do i = 1, size(ks)\n    total = total + (get(age, ks[i]) ?? 10)\n  end do\n  println(total, ks, keys(age))\n  age["x"] = 5\n  ks = keys(age)\n  println(ks)', 'a_valuesstr': '  map[int, string] :: m\n  allocatable string[] :: vs\n  m[3] = "three"\n  m[1] = "one"\n  vs = values(m)\n  println(vs, size(vs))\n  println(size(vs))', 'a_allocate': '  allocatable string[] :: s\n  allocatable real[] :: r\n  allocate r[1]\n  allocate s[2]\n  println(r, "[" + s[1] + "]", s)\n  s[2] = "hi"\n  s[1] = s[2] + "!"\n  println(s, allocated(s))\n  deallocate s\n  println(allocated(s))\n  allocate s[3]\n  s[3] = "z"\n  println(s)', 'a_notalloc': '  allocatable string[] :: s\n  println(s[1])', 'a_oob': '  allocatable string[] :: s\n  allocate s[2]\n  s[3] = "x"', 'a_oob2': '  allocatable string[] :: s\n  allocate s[2]\n  println(s[0])', 'a_double': '  allocatable string[] :: s\n  allocate s[2]\n  allocate s[2]', 'a_fixed': '  string[3] :: f\n  string[3] :: g\n  int :: i\n  f[1] = "a"\n  f[3] = "c"\n  g = f\n  g[2] = "mid"\n  println(f, g, size(f))\n  do i = 1, 3\n    f[i] = f[i] + "!"\n  end do\n  println(f)', 'a_loop': '  allocatable string[] :: p\n  int :: i\n  do i = 1, 200\n    p = split("a b c d e f g h", " ")\n    p[i - (i / 8) * 8 + 1] = text(i)\n  end do\n  println(p)', 'a_self': '  allocatable string[] :: p\n  p = split("a,b,c", ",")\n  p = p\n  p = split(p[2] + ",q", ",")\n  println(p)', 'a_early': '  allocatable string[] :: p\n  p = split("a,b", ",")\n  stop 3', 'b_param': '  allocatable string[] :: p\n  string[2] :: f\n  map[string, int] :: m\n  p = split("a b c", " ")\n  println(count(p))\n  f[1] = "q"\n  println(count(f))\n  m["u"] = 1\n  m["vv"] = 2\n  println(count(keys(m)))\n  call show(p)\n  call show(split("x", ","))\n  call show(f)', 'b_distinct': '  allocatable string[] :: words\n  set[string] :: d\n  words = split("a b a c a b", " ")\n  d = distinct(words)\n  println(d, size(d))', 'b_record': '  counter :: c\n  call @c.bump("a")\n  call @c.bump("a")\n  call @c.bump("b")\n  println(c.total(), c.n)', 'b_emptyparam': '  allocatable string[] :: p\n  p = split("", ",")\n  println(count(p))', 'b_unalloc': '  allocatable string[] :: p\n  println(count(p))', 'b_shape': '  string[2] :: f\n  allocatable string[] :: p\n  p = split("a,b,c", ",")\n  f = p', 'b_wherearg': '  allocatable string[] :: p\n  p = fields(" 1 2 3 ")\n  println(to_integer(p[1]) + to_integer(p[3]), p[2] + p[2], upper(p[1]), len(p[3]))'}
SMALL_DEFS = 'function twice(int8 :: x) -> int8\n  return x * 2\nend function\n\nfunction widen(int8 :: x) -> int16\n  return x\nend function\n\nfunction narrow(int :: x) -> int8\n  return x\nend function\n\nfunction big32(int :: x) -> int32\n  return x\nend function\n\nsubroutine show(int16 :: x)\n  println(x)\nend subroutine\n'
SMALL_CASES = {'literal_next': 'int8 :: a = 100\n  println(a + 100, a - 100, a * 1)', 'same_kind_ovf': 'int8 :: a = 100\n  println(a * a)', 'same_kind_add_ovf': 'int8 :: a = 100\n  int8 :: b = 100\n  println(a + b)', 'neg_lowest': 'int8 :: a = -128\n  println(-a)', 'div_lowest': 'int8 :: a = -128\n  int8 :: b = -1\n  println(a / b)', 'div_zero': 'int16 :: a = 5\n  int16 :: z = 0\n  println(a / z)', 'wider_kind': 'int8 :: a = 100\n  int16 :: b = 300\n  println(a * b, a + b, b - a)\n  println(a * b * 2)', 'wider_kind_ovf': 'int16 :: b = 30000\n  int16 :: c = 30000\n  println(b + c)', 'with_int32_int': 'int8 :: a = 5\n  int32 :: b = 7\n  int :: c = 9\n  println(a + b, a * c, b * a, c - a, a / b, a / c)', 'with_reals': 'int8 :: a = 5\n  real32 :: r = 2.5\n  real :: d = 1.5\n  println(a * r, a * d, a / r, r + a, a - d, a == 5.0)', 'mixed_overflow_words': 'int8 :: a = 100\n  int :: b = 9223372036854775807\n  println(a + b)', 'mixed_overflow_words32': 'int32 :: a = 100\n  int :: b = -9223372036854775807 - 1\n  println(a - b)', 'mixed_overflow_mul': 'int16 :: a = 100\n  int :: b = 9223372036854775807\n  println(b * a)', 'lowest_int_literal': 'int :: a = -9223372036854775808\n  println(a, a + 1, -a + 0 * 1)', 'store_ok_and_not': 'int8 :: a\n  int16 :: b = 127\n  a = b\n  println(a)\n  b = -129\n  a = b', 'store_literal': 'int8 :: a = 200', 'store_literal_late': 'int8 :: a\n  a = 200', 'store_int': 'int :: big = 200\n  int8 :: a\n  a = big', 'store_int32': 'int32 :: big = 40000\n  int16 :: a\n  a = big\n  println(a)', 'conversions': 'int :: x = 100\n  println(int8(x), int16(x * 300), int8(127), int8(-128), int16(-3.7), int8(2.5), int8(-2.5), int32(int8(4)), real(int8(3)), real32(int16(3)))', 'conversion_out': 'println(int8(200))', 'conversion_out_neg': 'println(int8(-129))', 'conversion_out16': 'println(int16(40000))', 'conversion_real_out': 'println(int8(1e10))', 'wrap_around': 'int8 :: a = 127\n  int16 :: b = 32767\n  println(a +% a, a +% 1, b +% b, a *% a, -a -% a -% 3, int8(127) +% int8(1), int16(32767) +% int16(1))', 'wrap_mixed': 'int8 :: a = 127\n  int16 :: b = 32767\n  int32 :: c = 2147483647\n  println(a +% b, a +% c, c +% a, b *% c)', 'abs_and_lowest': 'int8 :: a = -5\n  println(abs(a), abs(-a), +a)\n  int16 :: b = -32768\n  println(abs(b))', 'abs_array': 'int8[3] :: v = [-1, 2, -3]\n  println(abs(v))\n  int8[2] :: w = [-128, 2]\n  println(abs(w))', 'huge': 'println(huge(int8(1)), huge(int16(1)), huge(1), huge(int32(1)))', 'compare': 'int8 :: a = 5\n  int16 :: b = 5\n  int :: c = 5\n  println(a == b, a == c, b /= c, a < 6, 4 < a, a >= 5.0, a == 5.0)', 'array_ops': 'int8[3] :: v = [1, 2, 3]\n  int16[3] :: w = [100, 200, 300]\n  println(v + 1, v * v, v + w, w * 100, -v, v < 2, v == v, v + 1.5, v / 2)', 'array_ovf': 'int8[3] :: v = [100, 2, 3]\n  println(v * 2)\n  println(v * v)', 'array_mixed_ovf': 'int8[2] :: v = [100, 100]\n  int16[2] :: w = [300, 300]\n  println(v * w)\n  println(w * w)', 'array_copies': 'int8[3] :: v = [1, 2, 3]\n  int16[3] :: w\n  int[3] :: x\n  w = v\n  x = w\n  println(w, x)\n  v = x + 1\n  println(v)', 'array_copy_ovf': 'int16[2] :: w = [100, 300]\n  int8[2] :: v\n  v = w', 'array_literal_ovf': 'int8[2] :: v = [1, 200]', 'array_fill_ovf': 'int8[3] :: v = 300', 'elements': 'int8[3] :: v = 1\n  int :: i = 2\n  v[i] = 5\n  println(v[i], v[1] + v[i], v[i] * 100, v)\n  v[3] = v[2] * 20', 'element_wide_store': 'int8[3] :: v = 1\n  int16 :: b = 300\n  v[1] = b', 'sections': 'int8[5] :: v = [1, 2, 3, 4, 5]\n  println(v[2:4], v[::2], v[5:1:-1])\n  v[2:3] = 9\n  println(v)\n  v[2:3] = [7, 8]\n  println(v)\n  v[1:2] = int16(100)\n  println(v)', 'section_ovf': 'int8[5] :: v = 1\n  v[2:3] = 200', 'section_itself': 'int8[4] :: v = [1, 2, 3, 4]\n  v[4:1:-1] = v\n  println(v)', 'allocatable': 'allocatable int8[] :: v\n  allocate v[3]\n  v = 5\n  println(v, size(v))\n  v = v + v\n  println(v)\n  v = [1, 2]\n  println(v)\n  int[4] :: w = [1, 2, 3, 4]\n  v = w\n  println(v)', 'allocatable_ovf': 'allocatable int8[] :: v\n  int[2] :: w = [1, 300]\n  v = w', 'allocatable_not_allocated': 'allocatable int16[] :: v\n  println(v + 1)', 'two_dimensions': 'int8[2, 2] :: g = reshape([1, 2, 3, 4], [2, 2])\n  println(g + g, g * 10)\n  int[2,2] :: h = reshape([1, 2, 3, 4], [2, 2])\n  g[2:1:-1, :] = h', 'procedures': 'int8 :: a = 5\n  call show(a)\n  call show(a * 20)\n  int :: b = 300\n  call show(b)\n  println(twice(int8(5)), widen(int8(100)), narrow(100), widen(twice(int8(60))))', 'procedure_arg_ovf': 'int :: b = 40000\n  call show(b)', 'result_ovf': 'println(twice(int8(100)))', 'result_narrow_ovf': 'println(narrow(300))', 'result_int32_ovf': 'println(big32(3000000000))', 'loop_values': 'int8 :: a = 5\n  int :: s = 0\n  int :: i\n  do i = 1, 10\n    s = s + a * i\n  end do\n  println(s)', 'if_cond': 'int8 :: a = 5\n  if a > 3 then\n    println(a)\n  end if'}
SMALL2_CASES = {'do_loops': 'int8 :: i\n  int :: n = 0\n  do i = 120, 127\n    n = n + 1\n  end do\n  println(i, n)', 'do_loop_past_16': 'int16 :: i\n  do i = 32764, 32767\n    println(i)\n  end do\n  println(i)', 'do_loop_down': 'int8 :: i\n  do i = -126, -128, -1\n    println(i)\n  end do\n  println(i)', 'do_loop_step_zero': 'int16 :: i\n  int8 :: st = 0\n  do i = 1, 10, st\n    println(i)\n  end do', 'do_loop_wide_bound': 'int8 :: i\n  int16 :: hi = 300\n  do i = 125, hi\n    println(i)\n  end do', 'do_loop_body_overflow': 'int8 :: i\n  do i = 1, 5\n    i = i * 100\n    println(i)\n  end do', 'do_loop_empty': 'int8 :: i\n  do i = 5, 1\n    println(i)\n  end do\n  println(i)', 'int_loop_narrow_bounds': 'int :: i\n  int8 :: hi = 100\n  int :: s = 0\n  do i = 1, hi\n    s = s + i\n  end do\n  println(s)', 'select_case': 'int8 :: a = 5\n  select case a\n    case 1, 2\n      println(1)\n    case 3:7\n      println(2)\n    case default\n      println(3)\n  end select\n  int16 :: b = 300\n  select case fallthrough b\n    case 300\n      println(4)\n    case 1\n      println(5)\n  end select\n  select case a\n    case 300\n      println(6)\n    case :-100\n      println(7)\n  end select', 'mod_modulo': 'int8 :: a = 100\n  int8 :: b = -7\n  int16 :: c = 9\n  int8 :: k = 100\n  println(mod(a, b), modulo(a, b), mod(a, c), modulo(b, c), mod(a, 7), modulo(7, a))\n  println(mod(a, b) * k, mod(a, c) * 1000)\n  println(modulo(b, a) * k)', 'mod_overflow_kind': 'int8 :: a = 100\n  int8 :: b = 7\n  int8 :: k = 100\n  println(mod(a, b) * k)', 'mod_zero': 'int8 :: a = 7\n  int8 :: z = 0\n  println(mod(a, z))', 'modulo_zero': 'int16 :: a = 7\n  int16 :: z = 0\n  println(modulo(a, z))', 'mod_lowest': 'int8 :: a = -128\n  int8 :: b = -1\n  println(mod(a, b), modulo(a, b))', 'max_min': 'int8 :: a = 100\n  int8 :: b = 7\n  int16 :: c = 300\n  int8 :: k = 100\n  println(max(a, b), min(a, b), max(a, c), min(a, c), max(a, b, 9), min(a, b, c))\n  println(max(a, c) * 1000, min(a, c) * k)\n  println(max(a, b) * k)', 'max_min_reals': 'int8 :: a = 100\n  real32 :: r = 7.5\n  real :: d = 2.25\n  println(max(a, r), min(a, r), max(a, 2.5), min(a, d), max(a, r, d))', 'max_stored_narrow': 'int8 :: r\n  int16 :: b = 300\n  int8 :: a = 2\n  r = max(a, b)', 'bit_functions': 'int8 :: a = -5\n  int16 :: b = 300\n  println(bitnot(a), popcnt(a), leadz(a), trailz(a), bit_size(a), bit_size(b))\n  println(ishft(a, 1), ishft(a, -1), shiftl(a, 2), shiftr(a, 2), shifta(a, 2), btest(a, 7), btest(b, 8))\n  println(ibset(a, 1), ibclr(a, 0), ibits(a, 0, 3), iand(a, 5), ior(a, 5), ieor(a, 5))\n  println(ishft(int8(100), 1), shiftl(int8(100), 1), ishft(b, 8), bitnot(b))', 'bit_functions_mixed': 'int8 :: a = 5\n  int16 :: b = 300\n  int32 :: c = 7\n  int8 :: k = 100\n  println(iand(a, b), ior(a, b) * 100, ieor(a, c) * c, ior(a, k) * k)', 'bit_shift_out_of_range': 'int8 :: a = 5\n  println(ishft(a, 9))', 'bit_position_out_of_range': 'int16 :: a = 5\n  println(btest(a, 16))', 'bit_length_out_of_range': 'int8 :: a = 5\n  println(ibits(a, 6, 3))'}
TEXTPICK_CASES = {'scalar': '  println(max("a", "b"), min("pear", "apple"))\n  println(max("ab", "abc", "abb"), min("ab", "a", "abc", "b"), max("", "a"), min("", "a"))\n  println(max("Z", "a"), min("10", "9"), max("x", "x"))', 'vars': '  string :: a = "left"\n  string :: b = "right"\n  string :: c\n  c = max(a, b + "!")\n  println(c, min(a, b), max(upper(a), a), len(max(a, b)))\n  a = max(a, a)\n  println(a)', 'merge': '  string :: a = "yes"\n  logical :: f = true\n  println(merge(a, "no", f), merge(a, "no", not f), len(merge("ab", "c", f)))\n  a = merge(a, "no", false)\n  println(a)', 'arrays': '  allocatable string[] :: w\n  allocatable string[] :: v\n  w = split("a m z", " ")\n  v = split("b c d", " ")\n  println(max(w, v), min(w, v), max(w, "c"), min("c", w), max(w, v, "k"))\n  w = max(w, v)\n  println(w)', 'marr': '  allocatable string[] :: w\n  allocatable string[] :: v\n  w = split("a m z", " ")\n  v = split("b c d", " ")\n  logical[3] :: m = [true, false, true]\n  println(merge(w, v, m), merge(w, "-", m), merge("+", v, m), merge("+", "-", m), merge(w, v, true), merge(w, v, false))\n  w = merge(w, v, m)\n  println(w)', 'shape': '  println(max(split("a b", " "), split("a b c", " ")))', 'shape3': '  println(max(split("a b", " "), split("a b", " "), split("a b c", " ")))', 'mshape': '  logical[2] :: m = [true, false]\n  println(merge(split("a b c", " "), "x", m))', 'empty': '  println(max(split("", ","), "a"), size(min(split("", ","), "a")))'}
TAOPS_CASES = {'join_plus': '  string[4] :: a = ["ab", "cd", "", "ef"]\n  string[4] :: b = ["x", "y", "z", "w"]\n  string[3] :: c = ["p", "q", "r"]\n  string :: s = "S"\n  println(a + b, a + s, s + a, a + "", "" + a, a + b + a)', 'compare': '  string[4] :: a = ["ab", "cd", "", "ef"]\n  string[4] :: b = ["x", "y", "z", "w"]\n  string[3] :: c = ["p", "q", "r"]\n  string :: s = "S"\n  println(a == b, a == s, a /= s, a < b, a >= "b", "cd" == a, a == a, a <= "cd")', 'count_any_all': '  string[4] :: a = ["ab", "cd", "", "ef"]\n  string[4] :: b = ["x", "y", "z", "w"]\n  string[3] :: c = ["p", "q", "r"]\n  string :: s = "S"\n  println(count(a == ""), any(a < "b"), all(a /= "q"), count(a == a))', 'null_compare': '  string[4] :: a = ["ab", "cd", "", "ef"]\n  string[4] :: b = ["x", "y", "z", "w"]\n  string[3] :: c = ["p", "q", "r"]\n  string :: s = "S"\n  println(a == null, a /= null)', 'shape_plus': '  string[4] :: a = ["ab", "cd", "", "ef"]\n  string[4] :: b = ["x", "y", "z", "w"]\n  string[3] :: c = ["p", "q", "r"]\n  string :: s = "S"\n  println(a + c)', 'shape_plus2': '  string[4] :: a = ["ab", "cd", "", "ef"]\n  string[4] :: b = ["x", "y", "z", "w"]\n  string[3] :: c = ["p", "q", "r"]\n  string :: s = "S"\n  println(c + a)', 'shape_compare': '  string[4] :: a = ["ab", "cd", "", "ef"]\n  string[4] :: b = ["x", "y", "z", "w"]\n  string[3] :: c = ["p", "q", "r"]\n  string :: s = "S"\n  println(a == c)', 'fill': '  string[4] :: a = ["ab", "cd", "", "ef"]\n  string[4] :: b = ["x", "y", "z", "w"]\n  string[3] :: c = ["p", "q", "r"]\n  string :: s = "S"\n  a = "q"\n  println(a)\n  a = s\n  println(a)\n  a = a + "!"\n  println(a)\n  a = b + a\n  println(a)', 'fill_shape': '  string[4] :: a = ["ab", "cd", "", "ef"]\n  string[4] :: b = ["x", "y", "z", "w"]\n  string[3] :: c = ["p", "q", "r"]\n  string :: s = "S"\n  a = a + c', 'sections': '  string[4] :: a = ["ab", "cd", "", "ef"]\n  string[4] :: b = ["x", "y", "z", "w"]\n  string[3] :: c = ["p", "q", "r"]\n  string :: s = "S"\n  println(a[2:3], a[1:4:2], a[4:1:-1], a[3:2], a[:2], a[3:], a[:], a[::2], a[::-1], a[2:3] + b[1:2], size(a[2:3]))', 'section_zero_step': '  string[4] :: a = ["ab", "cd", "", "ef"]\n  string[4] :: b = ["x", "y", "z", "w"]\n  string[3] :: c = ["p", "q", "r"]\n  string :: s = "S"\n  println(a[::0])', 'section_out': '  string[4] :: a = ["ab", "cd", "", "ef"]\n  string[4] :: b = ["x", "y", "z", "w"]\n  string[3] :: c = ["p", "q", "r"]\n  string :: s = "S"\n  println(a[1:9])', 'section_out0': '  string[4] :: a = ["ab", "cd", "", "ef"]\n  string[4] :: b = ["x", "y", "z", "w"]\n  string[3] :: c = ["p", "q", "r"]\n  string :: s = "S"\n  println(a[0:2])', 'section_text': '  string[4] :: a = ["ab", "cd", "", "ef"]\n  string[4] :: b = ["x", "y", "z", "w"]\n  string[3] :: c = ["p", "q", "r"]\n  string :: s = "S"\n  println(join(a[2:4], "-"), a[2:3] == "cd", merge(a, b, a == ""))', 'section_init': '  string[4] :: a = ["ab", "cd", "", "ef"]\n  string[4] :: b = ["x", "y", "z", "w"]\n  string[3] :: c = ["p", "q", "r"]\n  string :: s = "S"\n  string[2] :: d = a[3:4]\n  println(d)\n  d = a[1:2] + "z"\n  println(d)', 'section_init_shape': '  string[4] :: a = ["ab", "cd", "", "ef"]\n  string[4] :: b = ["x", "y", "z", "w"]\n  string[3] :: c = ["p", "q", "r"]\n  string :: s = "S"\n  string[2] :: d = a[1:3]', 'section_store': '  string[4] :: a = ["ab", "cd", "", "ef"]\n  string[4] :: b = ["x", "y", "z", "w"]\n  string[3] :: c = ["p", "q", "r"]\n  string :: s = "S"\n  a[2:3] = "k"\n  println(a)\n  a[2:3] = ["m", "n"]\n  println(a)\n  a[::2] = b[1:2]\n  println(a)\n  a[1:2] = s + s\n  println(a)\n  a[3:2] = "z"\n  println(a)\n  a[:] = c[1:1] + c[2:4 - 1]\n  println(a)', 'section_alias': '  string[4] :: a = ["ab", "cd", "", "ef"]\n  string[4] :: b = ["x", "y", "z", "w"]\n  string[3] :: c = ["p", "q", "r"]\n  string :: s = "S"\n  a[4:1:-1] = a\n  println(a)\n  a[::-1] = a\n  println(a)\n  a[2:4] = a[1:3]\n  println(a)\n  a[:] = a\n  println(a)', 'section_store_shape': '  string[4] :: a = ["ab", "cd", "", "ef"]\n  string[4] :: b = ["x", "y", "z", "w"]\n  string[3] :: c = ["p", "q", "r"]\n  string :: s = "S"\n  a[1:2] = [s, s, s]', 'section_store_shape2': '  string[4] :: a = ["ab", "cd", "", "ef"]\n  string[4] :: b = ["x", "y", "z", "w"]\n  string[3] :: c = ["p", "q", "r"]\n  string :: s = "S"\n  a[2:3] = c', 'section_store_out': '  string[4] :: a = ["ab", "cd", "", "ef"]\n  string[4] :: b = ["x", "y", "z", "w"]\n  string[3] :: c = ["p", "q", "r"]\n  string :: s = "S"\n  a[0:1] = "z"', 'alloc': '  string[4] :: a = ["ab", "cd", "", "ef"]\n  string[4] :: b = ["x", "y", "z", "w"]\n  string[3] :: c = ["p", "q", "r"]\n  string :: s = "S"\n  allocatable string[] :: v\n  allocate v[3]\n  v = "k"\n  println(v)\n  v = v + "!" + v\n  println(v, v == "k!k", v[2:3])\n  v[2:3] = "z"\n  println(v)\n  v[:] = v\n  println(v)', 'alloc_not_allocated': '  string[4] :: a = ["ab", "cd", "", "ef"]\n  string[4] :: b = ["x", "y", "z", "w"]\n  string[3] :: c = ["p", "q", "r"]\n  string :: s = "S"\n  allocatable string[] :: v\n  v = "k"', 'alloc_not_allocated2': '  string[4] :: a = ["ab", "cd", "", "ef"]\n  string[4] :: b = ["x", "y", "z", "w"]\n  string[3] :: c = ["p", "q", "r"]\n  string :: s = "S"\n  allocatable string[] :: v\n  println(v + "k")', 'alloc_not_allocated3': '  string[4] :: a = ["ab", "cd", "", "ef"]\n  string[4] :: b = ["x", "y", "z", "w"]\n  string[3] :: c = ["p", "q", "r"]\n  string :: s = "S"\n  allocatable string[] :: v\n  println(v[1:2])', 'alloc_not_allocated4': '  string[4] :: a = ["ab", "cd", "", "ef"]\n  string[4] :: b = ["x", "y", "z", "w"]\n  string[3] :: c = ["p", "q", "r"]\n  string :: s = "S"\n  allocatable string[] :: v\n  v[1:2] = "z"', 'alloc_empty': '  string[4] :: a = ["ab", "cd", "", "ef"]\n  string[4] :: b = ["x", "y", "z", "w"]\n  string[3] :: c = ["p", "q", "r"]\n  string :: s = "S"\n  allocatable string[] :: v\n  v = split("", ",")\n  v = "k"\n  println(v, size(v), v + "!", v == "k")', 'split_values': '  string[4] :: a = ["ab", "cd", "", "ef"]\n  string[4] :: b = ["x", "y", "z", "w"]\n  string[3] :: c = ["p", "q", "r"]\n  string :: s = "S"\n  println(split("a b c", " ") + "!", split("a b c", " ") == "b", fields("a b c") + split("x,y,z", ","))', 'loop': '  string[4] :: a = ["ab", "cd", "", "ef"]\n  string[4] :: b = ["x", "y", "z", "w"]\n  string[3] :: c = ["p", "q", "r"]\n  string :: s = "S"\n  string :: e\n  do e in a + "?"\n    println(e)\n  end do\n  int :: i\n  do i = 1, 3\n    a[i] = a[i] + b[i] + s\n  end do\n  println(a)', 'long': '  string[4] :: a = ["ab", "cd", "", "ef"]\n  string[4] :: b = ["x", "y", "z", "w"]\n  string[3] :: c = ["p", "q", "r"]\n  string :: s = "S"\n  string[2] :: l = [repeat("ab", 1000), "c"]\n  println(len(join(l + l, "")))', 'if': '  string[4] :: a = ["ab", "cd", "", "ef"]\n  string[4] :: b = ["x", "y", "z", "w"]\n  string[3] :: c = ["p", "q", "r"]\n  string :: s = "S"\n  if any(a == "cd") then\n  println("hit")\n  end if', 'fill_from_itself': '  string[4] :: a = ["ab", "cd", "", "ef"]\n  a = a[2]\n  println(a)\n  a[2:3] = a[1]\n  println(a)\n  a[1:4:3] = a[4]\n  println(a)'}

FILE_DEFS = 'subroutine fnote(file :: f, string :: s)\n  writeln(f, s, 42)\nend subroutine\n\nmodule logs\n  public file :: log\n  public subroutine start(string :: name)\n    @log = open(name, "write")\n  end subroutine\n  public subroutine note(string :: s)\n    writeln(log, s, len(s))\n  end subroutine\nend module\n\nsubroutine dump(file :: f)\n  string? :: s = read_line(f)\n  int :: n = 0\n  do while present(s)\n    n = n + 1\n    println(n, (s ?? ""))\n    s = read_line(f)\n  end do\nend subroutine\n\n'
FILE_CASES = {'roundtrip': '  file :: f = open("@DIR@/a.txt", "write")\n  writeln(f, "Range:", 3.5)\n  write(f, "x")\n  write(f, "y")\n  writeln(f, "")\n  writeln(f)\n  writeln(f, 1, true, [1, 2], 2.5e10)\n  close f\n  file :: g = open("@DIR@/a.txt", "read")\n  string? :: s = read_line(g)\n  do while present(s)\n    println("[" + (s ?? "") + "]")\n    s = read_line(g)\n  end do\n  println(present(read_line(g)))\n  close g', 'append': '  file :: f = open("@DIR@/b.txt", "write")\n  writeln(f, "one")\n  close f\n  f = open("@DIR@/b.txt", "append")\n  writeln(f, "two")\n  close f\n  f = open("@DIR@/b.txt", "read")\n  println(read_line(f), read_line(f), read_line(f))', 'unopened': '  file :: f\n  writeln(f, 1)', 'unopened_read': '  file :: f\n  println(read_line(f))', 'wrongmode': '  file :: f = open("@DIR@/a.txt", "read")\n  writeln(f, 1)', 'wrongmode2': '  file :: f = open("@DIR@/c.txt", "write")\n  println(read_line(f))', 'appendread': '  file :: f = open("@DIR@/c.txt", "append")\n  println(read_line(f))', 'closetwice': '  file :: f = open("@DIR@/c.txt", "write")\n  close f\n  close f', 'writeclosed': '  file :: f = open("@DIR@/c.txt", "write")\n  close f\n  writeln(f, 1)', 'missing': '  file :: f = open("/nonexistent/x", "read")', 'dir': '  file :: f = open("@DIR@", "read")', 'dirw': '  file :: f = open("@DIR@", "write")', 'badmode': '  file :: f = open("@DIR@/c.txt", "rw")', 'stdin': '  println(read_line())\n  println(read_line() ?? "none")', 'share': '  file :: f = open("@DIR@/d.txt", "write")\n  file :: g = f\n  writeln(g, "via g")\n  close f\n  writeln(g, "again")', 'linesplit': '  file :: f = open("@DIR@/e.txt", "write")\n  write(f, "a")\n  writeln(f, "b")\n  close f\n  f = open("@DIR@/e.txt", "read")\n  println(read_line(f) ?? "-", read_line(f) ?? "-")', 'param': '  file :: f = open("@DIR@/p.txt", "write")\n  call fnote(f, "hello")\n  call fnote(f, "again")\n  close f\n  f = open("@DIR@/p.txt", "read")\n  call dump(f)', 'module': '  use logs: start, note, log\n  call start("@DIR@/m.txt")\n  call note("hello")\n  call note("world")\n  close log\n  file :: g = open("@DIR@/m.txt", "read")\n  call dump(g)', 'modunopened': '  use logs: note\n  call note("hello")', 'manywrites': '  file :: f = open("@DIR@/w.txt", "write")\n  int :: i\n  do i = 1, 3000\n    writeln(f, i, "some text to fill the buffer", i * 2.5)\n  end do\n  close f\n  f = open("@DIR@/w.txt", "read")\n  call dump(f)', 'nameexpr': '  string :: n = "@DIR@" + "/ex.txt"\n  file :: f = open(n, "write")\n  writeln(f, n)\n  close f\n  println(exists(n))\n  f = open(n, "read")\n  println(read_line(f))'}

OUTREC_DEFS = 'record point\n  real :: x\n  real :: y\nend record\n\nrecord r\n  int :: a = 1\n  int :: b\n  string :: s = "dflt"\n  string :: t\nend record\n\nrecord rd\n  int :: a = 1\n  int :: b = 2\nend record\n\nsubroutine full(out point :: p)\n  @p.x = 1.5\n  @p.y = p.x + 1.0\nend subroutine\n\nsubroutine half(out point :: p)\n  @p.x = 1.0\nend subroutine\n\nsubroutine peek(out point :: p)\n  @p.y = p.x\nend subroutine\n\nsubroutine fill(out r :: x)\n  @x.b = x.a + 1\n  @x.t = x.s + "!"\nend subroutine\n\nsubroutine fill_bad(out r :: x)\n  @x.b = x.a + 1\nend subroutine\n\nsubroutine noop(out rd :: x)\nend subroutine\n\nsubroutine whole(out point :: p)\n  @p = point(7.0, 8.0)\nend subroutine\n\nsubroutine maybe(out point :: p, logical :: go)\n  if go then\n    @p.x = 1.0\n    @p.y = 2.0\n  end if\nend subroutine\n\nsubroutine name(out string :: s)\n  @s = "hello"\nend subroutine\n\nsubroutine nothing(out string :: s)\n  println("x")\nend subroutine\n\nsubroutine readfirst(out string :: s)\n  println(s)\nend subroutine\n\n'
OUTREC_CASES = {'full': '  point :: p\n  call full(@p)\n  println(p)', 'half': '  point :: p\n  call half(@p)\n  println(p)', 'peek': '  point :: p = point(1.0, 2.0)\n  call peek(@p)', 'fill': '  r :: v\n  call fill(@v)\n  println(v)', 'fillbad': '  r :: v\n  call fill_bad(@v)\n  println(v)', 'noop': '  rd :: v\n  v.a = 9\n  call noop(@v)\n  println(v)', 'whole': '  point :: p\n  call whole(@p)\n  println(p)', 'maybe_yes': '  point :: p\n  call maybe(@p, true)\n  println(p)', 'maybe_no': '  point :: p\n  call maybe(@p, false)\n  println(p)', 'text': '  string :: s = "old"\n  call name(@s)\n  println(s)', 'textnothing': '  string :: s = "old"\n  call nothing(@s)', 'textread': '  string :: s = "old"\n  call readfirst(@s)', 'twice': '  point :: p\n  call full(@p)\n  call full(@p)\n  call whole(@p)\n  println(p.x, p.y)', 'loop': '  r :: v\n  int :: i\n  do i = 1, 3\n    call fill(@v)\n    println(v.t)\n  end do'}
OUTI_DEFS = 'interface figure\n  function name(self) -> string\n  function area(self) -> real\nend interface\n\nrecord circle is figure\n  string :: label = "circle"\n  real :: r = 1.0\n\n  function name(self) -> string\n    return self.label\n  end function\n\n  function area(self) -> real\n    return 3.0 * self.r ** 2\n  end function\n\n  subroutine grow(inout self, real :: factor)\n    @self.r = self.r * factor\n  end subroutine\nend record\n\nrecord rect is figure\n  string :: label = "rect"\n  real :: w = 1.0\n  real :: h = 1.0\n\n  function name(self) -> string\n    return self.label\n  end function\n\n  function area(self) -> real\n    return self.w * self.h\n  end function\nend record\n\nsubroutine describe(figure :: f)\n  println(f.name(), f.area())\nend subroutine\n\nsubroutine make(out figure :: g)\n  @g = rect()\nend subroutine\n\nsubroutine lazy(out figure :: g)\n  println(1)\nend subroutine\n\nsubroutine swap(inout figure :: g)\n  @g = rect()\nend subroutine\n\nsubroutine widen(inout figure :: f)\n  @f = circle("big", 5.0)\nend subroutine\n\nsubroutine keep(inout figure :: f)\n  println(f.name())\nend subroutine\n\nsubroutine peek(out figure :: g)\n  println(g.name())\n  @g = g\nend subroutine\n\n'
OUTI_CASES = {'make_iface': '  figure :: f\n  call make(@f)\n  call describe(f)', 'lazy': '  figure :: f\n  call lazy(@f)', 'lazy_set': '  figure :: f = rect()\n  call lazy(@f)\n  call describe(f)', 'make_over': '  figure :: f = circle()\n  call make(@f)\n  call describe(f)', 'peek_set': '  figure :: f = circle("c", 2.0)\n  call peek(@f)\n  call describe(f)', 'peek_unset': '  figure :: f\n  call peek(@f)', 'rec_out_wrongkind': '  circle :: c\n  call make(@c)', 'rec_inout_wrongkind': '  circle :: c\n  call swap(@c)', 'rec_inout_same': '  circle :: c = circle("mine", 2.0)\n  call widen(@c)\n  println(c)', 'rec_inout_keep': '  circle :: c = circle("mine", 2.0)\n  call keep(@c)\n  println(c.r)', 'rec_out_same': '  circle :: c = circle("mine", 2.0)\n  call peek(@c)\n  println(c.label)', 'rect_widen': '  rect :: c\n  call widen(@c)'}

FUNCS_CASES = {'m1_many': '  println(0.5, gamma(0.5), log_gamma(0.5))\n  println(1.0, gamma(1.0), log_gamma(1.0))\n  println(1.5, gamma(1.5), log_gamma(1.5))\n  println(2.0, gamma(2.0), log_gamma(2.0))\n  println(2.5, gamma(2.5), log_gamma(2.5))\n  println(3.0, gamma(3.0), log_gamma(3.0))\n  println(5.5, gamma(5.5), log_gamma(5.5))\n  println(10.0, gamma(10.0), log_gamma(10.0))\n  println(0.1, gamma(0.1), log_gamma(0.1))\n  println(0.01, gamma(0.01), log_gamma(0.01))\n  println(1e-10, gamma(1e-10), log_gamma(1e-10))\n  println(1e-25, gamma(1e-25), log_gamma(1e-25))\n  println(-0.5, gamma(-0.5), log_gamma(-0.5))\n  println(-1.5, gamma(-1.5), log_gamma(-1.5))\n  println(-2.5, gamma(-2.5), log_gamma(-2.5))\n  println(-0.1, gamma(-0.1), log_gamma(-0.1))\n  println(-10.5, gamma(-10.5), log_gamma(-10.5))\n  println(-100.5, gamma(-100.5), log_gamma(-100.5))\n  println(-199.5, gamma(-199.5), log_gamma(-199.5))\n  println(-200.5, gamma(-200.5), log_gamma(-200.5))\n  println(-250.5, gamma(-250.5), log_gamma(-250.5))\n  println(20.0, gamma(20.0), log_gamma(20.0))\n  println(22.0, gamma(22.0), log_gamma(22.0))\n  println(23.0, gamma(23.0), log_gamma(23.0))\n  println(24.0, gamma(24.0), log_gamma(24.0))\n  println(25.5, gamma(25.5), log_gamma(25.5))\n  println(100.0, gamma(100.0), log_gamma(100.0))\n  println(141.5, gamma(141.5), log_gamma(141.5))\n  println(170.5, gamma(170.5), log_gamma(170.5))\n  println(171.5, gamma(171.5), log_gamma(171.5))\n  println(172.0, gamma(172.0), log_gamma(172.0))\n  println(199.0, gamma(199.0), log_gamma(199.0))\n  println(200.0, gamma(200.0), log_gamma(200.0))\n  println(200.5, gamma(200.5), log_gamma(200.5))\n  println(100000.0, gamma(100000.0), log_gamma(100000.0))\n  println(1e+300, gamma(1e+300), log_gamma(1e+300))\n  println(-1e-25, gamma(-1e-25), log_gamma(-1e-25))\n  println(-1e-320, gamma(-1e-320), log_gamma(-1e-320))\n  println(1e-320, gamma(1e-320), log_gamma(1e-320))', 'm1_edge0': '  println(gamma(0.0))', 'm1_edgel0': '  println(log_gamma(0.0))', 'm1_edge1': '  println(gamma(-0.0))', 'm1_edgel1': '  println(log_gamma(-0.0))', 'm1_edge2': '  println(gamma(-1.0))', 'm1_edgel2': '  println(log_gamma(-1.0))', 'm1_edge3': '  println(gamma(-3.0))', 'm1_edgel3': '  println(log_gamma(-3.0))', 'm1_edge4': '  println(gamma(0))', 'm1_edgel4': '  println(log_gamma(0))', 'm1_edge5': '  println(gamma(-2))', 'm1_edgel5': '  println(log_gamma(-2))', 'm1_edge6': '  println(gamma(infinity()))', 'm1_edgel6': '  println(log_gamma(infinity()))', 'm1_edge7': '  println(gamma(-infinity()))', 'm1_edgel7': '  println(log_gamma(-infinity()))', 'm1_edge8': '  println(gamma(nan()))', 'm1_edgel8': '  println(log_gamma(nan()))', 'm1_ints': '  int :: i\n  do i = 1, 30\n    println(i, gamma(i), log_gamma(i))\n  end do', 'm1_arr': '  real[3] :: a = [0.5, 1.5, 2.5]\n  println(gamma(a), log_gamma(a))', 'm1_arrbad': '  real[3] :: a = [0.5, 0.0, 2.5]\n  println(gamma(a))', 'm1_r32': '  real32 :: x\n  int :: i\n  do i = 1, 40\n    x = real32(i) * real32(0.37) - real32(5.0)\n    println(x, gamma(x), log_gamma(x))\n  end do', 'm1_r32pole': '  real32 :: x = real32(0.0)\n  println(gamma(x))', 'm1_r32big': '  real32 :: x = real32(50.0)\n  println(gamma(x))', 'm1_hyp': '  println(hypot(3.0, 4.0))\n  println(hypot(1e-05, 1e-05))\n  println(hypot(1.0, 1.0))\n  println(hypot(0.1, 0.2))\n  println(hypot(1e+200, 1e+200))\n  println(hypot(1e+308, 1e+308))\n  println(hypot(5e-324, 5e-324))\n  println(hypot(1e-310, 3e-310))\n  println(hypot(0.0, 0.0))\n  println(hypot(-3.0, 4.0))\n  println(hypot(123456.789, 987654.321))\n  println(hypot(1e-200, 1e+200))\n  println(hypot(2.2250738585072014e-308, 1e-308))', 'm1_hypint': '  println(hypot(3, 4), hypot(5, 12.0), hypot(1, 1))', 'm1_hyp_special': '  println(hypot(infinity(), nan()), hypot(nan(), 1.0), hypot(infinity(), 1.0))', 'm1_hyp32': '  real32 :: a = real32(3.0)\n  real32 :: b = real32(4.5)\n  println(hypot(a, b), hypot(a, 2.0), hypot(a, 7))', 'm1_hyp32big': '  real32 :: a = real32(3e38)\n  println(hypot(a, a))', 'm1_hyp_fuzz': '  real :: x = 1.0\n  real :: y = 1.0\n  int :: i\n  real :: s = 0.0\n  do i = 1, 4000\n    x = x * 1.0123 + 0.0001\n    y = y * 0.9971 + 0.3\n    s = s + hypot(x, y) + hypot(y / x, x * 0.001)\n    if i / 500 * 500 == i then\n      println(i, hypot(x, y), s)\n    end if\n  end do', 'm2_field': '  println(field("a,b,,c", 2, ",") ?? "none", field("a,b,,c", 3, ",") ?? "none", field("a,b,,c", 5, ",") ?? "none")\n  println(field(" 1.5  2.0 ", 2) ?? "-", field("a b", 3) ?? "none", field("", 1) ?? "none")\n  string :: label = field("k:v", 1, ":") ?? "?"\n  real? :: value = to_real(field("k:2.5", 2, ":"))\n  println(label, value, to_integer(field("k:2.5", 2, ":")), to_integer(field("7 8", 2)) ?? -1)', 'm2_fieldzero': '  println(field("a", 0))', 'm2_fieldneg': '  println(field("a b", -1) ?? "x")', 'm2_fieldnull': '  string? :: s\n  println(field(s, 0) ?? "none", to_integer(s) ?? -1)', 'm2_fieldopt': '  string? :: s = "12,34"\n  println(field(s, 2, ",") ?? "none", to_integer(field(s, 1, ",")), to_real(s) ?? 0.5)', 'm2_join': '  allocatable string[] :: w\n  w = split("a b c", " ")\n  println(join(w, ", "), join(split("a b c", " "), "-"), join(split("", ","), "+") + "|", join(split("x", ","), "+"))\n  w = split("a,,b", ",")\n  println(join(w, ""))', 'm2_achar': '  println(len("abc"), iachar("A"), achar(66), achar(33) + achar(126) + achar(32) + "|")', 'm2_achar_bad': '  println(achar(-1))', 'm2_achar_big': '  println(achar(1114112))', 'm2_random': '  real :: r = random()\n  println(r >= 0.0 and r < 1.0)\n  int :: i\n  logical :: ok = true\n  do i = 1, 1000\n    r = random()\n    ok = ok and r >= 0.0 and r < 1.0\n  end do\n  println(ok, random() /= random())'}
WRAP_CASES = {'int': '  println(0 +% 0, 0 -% 0, 0 *% 0)\n  println(0 +% 1, 0 -% 1, 0 *% 1)\n  println(0 +% -1, 0 -% -1, 0 *% -1)\n  println(0 +% 3, 0 -% 3, 0 *% 3)\n  println(0 +% 1103515245, 0 -% 1103515245, 0 *% 1103515245)\n  println(0 +% 9223372036854775807, 0 -% 9223372036854775807, 0 *% 9223372036854775807)\n  println(0 +% -9223372036854775807, 0 -% -9223372036854775807, 0 *% -9223372036854775807)\n  println(0 +% 4611686018427387904, 0 -% 4611686018427387904, 0 *% 4611686018427387904)\n  println(0 +% 3037000500, 0 -% 3037000500, 0 *% 3037000500)\n  println(1 +% 0, 1 -% 0, 1 *% 0)\n  println(1 +% 1, 1 -% 1, 1 *% 1)\n  println(1 +% -1, 1 -% -1, 1 *% -1)\n  println(1 +% 3, 1 -% 3, 1 *% 3)\n  println(1 +% 1103515245, 1 -% 1103515245, 1 *% 1103515245)\n  println(1 +% 9223372036854775807, 1 -% 9223372036854775807, 1 *% 9223372036854775807)\n  println(1 +% -9223372036854775807, 1 -% -9223372036854775807, 1 *% -9223372036854775807)\n  println(1 +% 4611686018427387904, 1 -% 4611686018427387904, 1 *% 4611686018427387904)\n  println(1 +% 3037000500, 1 -% 3037000500, 1 *% 3037000500)\n  println(-1 +% 0, -1 -% 0, -1 *% 0)\n  println(-1 +% 1, -1 -% 1, -1 *% 1)\n  println(-1 +% -1, -1 -% -1, -1 *% -1)\n  println(-1 +% 3, -1 -% 3, -1 *% 3)\n  println(-1 +% 1103515245, -1 -% 1103515245, -1 *% 1103515245)\n  println(-1 +% 9223372036854775807, -1 -% 9223372036854775807, -1 *% 9223372036854775807)\n  println(-1 +% -9223372036854775807, -1 -% -9223372036854775807, -1 *% -9223372036854775807)\n  println(-1 +% 4611686018427387904, -1 -% 4611686018427387904, -1 *% 4611686018427387904)\n  println(-1 +% 3037000500, -1 -% 3037000500, -1 *% 3037000500)\n  println(3 +% 0, 3 -% 0, 3 *% 0)\n  println(3 +% 1, 3 -% 1, 3 *% 1)\n  println(3 +% -1, 3 -% -1, 3 *% -1)\n  println(3 +% 3, 3 -% 3, 3 *% 3)\n  println(3 +% 1103515245, 3 -% 1103515245, 3 *% 1103515245)\n  println(3 +% 9223372036854775807, 3 -% 9223372036854775807, 3 *% 9223372036854775807)\n  println(3 +% -9223372036854775807, 3 -% -9223372036854775807, 3 *% -9223372036854775807)\n  println(3 +% 4611686018427387904, 3 -% 4611686018427387904, 3 *% 4611686018427387904)\n  println(3 +% 3037000500, 3 -% 3037000500, 3 *% 3037000500)\n  println(1103515245 +% 0, 1103515245 -% 0, 1103515245 *% 0)\n  println(1103515245 +% 1, 1103515245 -% 1, 1103515245 *% 1)\n  println(1103515245 +% -1, 1103515245 -% -1, 1103515245 *% -1)\n  println(1103515245 +% 3, 1103515245 -% 3, 1103515245 *% 3)\n  println(1103515245 +% 1103515245, 1103515245 -% 1103515245, 1103515245 *% 1103515245)\n  println(1103515245 +% 9223372036854775807, 1103515245 -% 9223372036854775807, 1103515245 *% 9223372036854775807)\n  println(1103515245 +% -9223372036854775807, 1103515245 -% -9223372036854775807, 1103515245 *% -9223372036854775807)\n  println(1103515245 +% 4611686018427387904, 1103515245 -% 4611686018427387904, 1103515245 *% 4611686018427387904)\n  println(1103515245 +% 3037000500, 1103515245 -% 3037000500, 1103515245 *% 3037000500)\n  println(9223372036854775807 +% 0, 9223372036854775807 -% 0, 9223372036854775807 *% 0)\n  println(9223372036854775807 +% 1, 9223372036854775807 -% 1, 9223372036854775807 *% 1)\n  println(9223372036854775807 +% -1, 9223372036854775807 -% -1, 9223372036854775807 *% -1)\n  println(9223372036854775807 +% 3, 9223372036854775807 -% 3, 9223372036854775807 *% 3)\n  println(9223372036854775807 +% 1103515245, 9223372036854775807 -% 1103515245, 9223372036854775807 *% 1103515245)\n  println(9223372036854775807 +% 9223372036854775807, 9223372036854775807 -% 9223372036854775807, 9223372036854775807 *% 9223372036854775807)\n  println(9223372036854775807 +% -9223372036854775807, 9223372036854775807 -% -9223372036854775807, 9223372036854775807 *% -9223372036854775807)\n  println(9223372036854775807 +% 4611686018427387904, 9223372036854775807 -% 4611686018427387904, 9223372036854775807 *% 4611686018427387904)\n  println(9223372036854775807 +% 3037000500, 9223372036854775807 -% 3037000500, 9223372036854775807 *% 3037000500)\n  println(-9223372036854775807 +% 0, -9223372036854775807 -% 0, -9223372036854775807 *% 0)\n  println(-9223372036854775807 +% 1, -9223372036854775807 -% 1, -9223372036854775807 *% 1)\n  println(-9223372036854775807 +% -1, -9223372036854775807 -% -1, -9223372036854775807 *% -1)\n  println(-9223372036854775807 +% 3, -9223372036854775807 -% 3, -9223372036854775807 *% 3)\n  println(-9223372036854775807 +% 1103515245, -9223372036854775807 -% 1103515245, -9223372036854775807 *% 1103515245)\n  println(-9223372036854775807 +% 9223372036854775807, -9223372036854775807 -% 9223372036854775807, -9223372036854775807 *% 9223372036854775807)\n  println(-9223372036854775807 +% -9223372036854775807, -9223372036854775807 -% -9223372036854775807, -9223372036854775807 *% -9223372036854775807)\n  println(-9223372036854775807 +% 4611686018427387904, -9223372036854775807 -% 4611686018427387904, -9223372036854775807 *% 4611686018427387904)\n  println(-9223372036854775807 +% 3037000500, -9223372036854775807 -% 3037000500, -9223372036854775807 *% 3037000500)\n  println(4611686018427387904 +% 0, 4611686018427387904 -% 0, 4611686018427387904 *% 0)\n  println(4611686018427387904 +% 1, 4611686018427387904 -% 1, 4611686018427387904 *% 1)\n  println(4611686018427387904 +% -1, 4611686018427387904 -% -1, 4611686018427387904 *% -1)\n  println(4611686018427387904 +% 3, 4611686018427387904 -% 3, 4611686018427387904 *% 3)\n  println(4611686018427387904 +% 1103515245, 4611686018427387904 -% 1103515245, 4611686018427387904 *% 1103515245)\n  println(4611686018427387904 +% 9223372036854775807, 4611686018427387904 -% 9223372036854775807, 4611686018427387904 *% 9223372036854775807)\n  println(4611686018427387904 +% -9223372036854775807, 4611686018427387904 -% -9223372036854775807, 4611686018427387904 *% -9223372036854775807)\n  println(4611686018427387904 +% 4611686018427387904, 4611686018427387904 -% 4611686018427387904, 4611686018427387904 *% 4611686018427387904)\n  println(4611686018427387904 +% 3037000500, 4611686018427387904 -% 3037000500, 4611686018427387904 *% 3037000500)\n  println(3037000500 +% 0, 3037000500 -% 0, 3037000500 *% 0)\n  println(3037000500 +% 1, 3037000500 -% 1, 3037000500 *% 1)\n  println(3037000500 +% -1, 3037000500 -% -1, 3037000500 *% -1)\n  println(3037000500 +% 3, 3037000500 -% 3, 3037000500 *% 3)\n  println(3037000500 +% 1103515245, 3037000500 -% 1103515245, 3037000500 *% 1103515245)\n  println(3037000500 +% 9223372036854775807, 3037000500 -% 9223372036854775807, 3037000500 *% 9223372036854775807)\n  println(3037000500 +% -9223372036854775807, 3037000500 -% -9223372036854775807, 3037000500 *% -9223372036854775807)\n  println(3037000500 +% 4611686018427387904, 3037000500 -% 4611686018427387904, 3037000500 *% 4611686018427387904)\n  println(3037000500 +% 3037000500, 3037000500 -% 3037000500, 3037000500 *% 3037000500)', 'int32': '  int32 :: a\n  int32 :: b\n  a = 0\n  b = 0\n  println(a +% b, a -% b, a *% b)\n  a = 0\n  b = 1\n  println(a +% b, a -% b, a *% b)\n  a = 0\n  b = -1\n  println(a +% b, a -% b, a *% b)\n  a = 0\n  b = 3\n  println(a +% b, a -% b, a *% b)\n  a = 0\n  b = 65536\n  println(a +% b, a -% b, a *% b)\n  a = 0\n  b = 46341\n  println(a +% b, a -% b, a *% b)\n  a = 0\n  b = 2147483647\n  println(a +% b, a -% b, a *% b)\n  a = 0\n  b = -2147483647\n  println(a +% b, a -% b, a *% b)\n  a = 0\n  b = 1103515245\n  println(a +% b, a -% b, a *% b)\n  a = 1\n  b = 0\n  println(a +% b, a -% b, a *% b)\n  a = 1\n  b = 1\n  println(a +% b, a -% b, a *% b)\n  a = 1\n  b = -1\n  println(a +% b, a -% b, a *% b)\n  a = 1\n  b = 3\n  println(a +% b, a -% b, a *% b)\n  a = 1\n  b = 65536\n  println(a +% b, a -% b, a *% b)\n  a = 1\n  b = 46341\n  println(a +% b, a -% b, a *% b)\n  a = 1\n  b = 2147483647\n  println(a +% b, a -% b, a *% b)\n  a = 1\n  b = -2147483647\n  println(a +% b, a -% b, a *% b)\n  a = 1\n  b = 1103515245\n  println(a +% b, a -% b, a *% b)\n  a = -1\n  b = 0\n  println(a +% b, a -% b, a *% b)\n  a = -1\n  b = 1\n  println(a +% b, a -% b, a *% b)\n  a = -1\n  b = -1\n  println(a +% b, a -% b, a *% b)\n  a = -1\n  b = 3\n  println(a +% b, a -% b, a *% b)\n  a = -1\n  b = 65536\n  println(a +% b, a -% b, a *% b)\n  a = -1\n  b = 46341\n  println(a +% b, a -% b, a *% b)\n  a = -1\n  b = 2147483647\n  println(a +% b, a -% b, a *% b)\n  a = -1\n  b = -2147483647\n  println(a +% b, a -% b, a *% b)\n  a = -1\n  b = 1103515245\n  println(a +% b, a -% b, a *% b)\n  a = 3\n  b = 0\n  println(a +% b, a -% b, a *% b)\n  a = 3\n  b = 1\n  println(a +% b, a -% b, a *% b)\n  a = 3\n  b = -1\n  println(a +% b, a -% b, a *% b)\n  a = 3\n  b = 3\n  println(a +% b, a -% b, a *% b)\n  a = 3\n  b = 65536\n  println(a +% b, a -% b, a *% b)\n  a = 3\n  b = 46341\n  println(a +% b, a -% b, a *% b)\n  a = 3\n  b = 2147483647\n  println(a +% b, a -% b, a *% b)\n  a = 3\n  b = -2147483647\n  println(a +% b, a -% b, a *% b)\n  a = 3\n  b = 1103515245\n  println(a +% b, a -% b, a *% b)\n  a = 65536\n  b = 0\n  println(a +% b, a -% b, a *% b)\n  a = 65536\n  b = 1\n  println(a +% b, a -% b, a *% b)\n  a = 65536\n  b = -1\n  println(a +% b, a -% b, a *% b)\n  a = 65536\n  b = 3\n  println(a +% b, a -% b, a *% b)\n  a = 65536\n  b = 65536\n  println(a +% b, a -% b, a *% b)\n  a = 65536\n  b = 46341\n  println(a +% b, a -% b, a *% b)\n  a = 65536\n  b = 2147483647\n  println(a +% b, a -% b, a *% b)\n  a = 65536\n  b = -2147483647\n  println(a +% b, a -% b, a *% b)\n  a = 65536\n  b = 1103515245\n  println(a +% b, a -% b, a *% b)\n  a = 46341\n  b = 0\n  println(a +% b, a -% b, a *% b)\n  a = 46341\n  b = 1\n  println(a +% b, a -% b, a *% b)\n  a = 46341\n  b = -1\n  println(a +% b, a -% b, a *% b)\n  a = 46341\n  b = 3\n  println(a +% b, a -% b, a *% b)\n  a = 46341\n  b = 65536\n  println(a +% b, a -% b, a *% b)\n  a = 46341\n  b = 46341\n  println(a +% b, a -% b, a *% b)\n  a = 46341\n  b = 2147483647\n  println(a +% b, a -% b, a *% b)\n  a = 46341\n  b = -2147483647\n  println(a +% b, a -% b, a *% b)\n  a = 46341\n  b = 1103515245\n  println(a +% b, a -% b, a *% b)\n  a = 2147483647\n  b = 0\n  println(a +% b, a -% b, a *% b)\n  a = 2147483647\n  b = 1\n  println(a +% b, a -% b, a *% b)\n  a = 2147483647\n  b = -1\n  println(a +% b, a -% b, a *% b)\n  a = 2147483647\n  b = 3\n  println(a +% b, a -% b, a *% b)\n  a = 2147483647\n  b = 65536\n  println(a +% b, a -% b, a *% b)\n  a = 2147483647\n  b = 46341\n  println(a +% b, a -% b, a *% b)\n  a = 2147483647\n  b = 2147483647\n  println(a +% b, a -% b, a *% b)\n  a = 2147483647\n  b = -2147483647\n  println(a +% b, a -% b, a *% b)\n  a = 2147483647\n  b = 1103515245\n  println(a +% b, a -% b, a *% b)\n  a = -2147483647\n  b = 0\n  println(a +% b, a -% b, a *% b)\n  a = -2147483647\n  b = 1\n  println(a +% b, a -% b, a *% b)\n  a = -2147483647\n  b = -1\n  println(a +% b, a -% b, a *% b)\n  a = -2147483647\n  b = 3\n  println(a +% b, a -% b, a *% b)\n  a = -2147483647\n  b = 65536\n  println(a +% b, a -% b, a *% b)\n  a = -2147483647\n  b = 46341\n  println(a +% b, a -% b, a *% b)\n  a = -2147483647\n  b = 2147483647\n  println(a +% b, a -% b, a *% b)\n  a = -2147483647\n  b = -2147483647\n  println(a +% b, a -% b, a *% b)\n  a = -2147483647\n  b = 1103515245\n  println(a +% b, a -% b, a *% b)\n  a = 1103515245\n  b = 0\n  println(a +% b, a -% b, a *% b)\n  a = 1103515245\n  b = 1\n  println(a +% b, a -% b, a *% b)\n  a = 1103515245\n  b = -1\n  println(a +% b, a -% b, a *% b)\n  a = 1103515245\n  b = 3\n  println(a +% b, a -% b, a *% b)\n  a = 1103515245\n  b = 65536\n  println(a +% b, a -% b, a *% b)\n  a = 1103515245\n  b = 46341\n  println(a +% b, a -% b, a *% b)\n  a = 1103515245\n  b = 2147483647\n  println(a +% b, a -% b, a *% b)\n  a = 1103515245\n  b = -2147483647\n  println(a +% b, a -% b, a *% b)\n  a = 1103515245\n  b = 1103515245\n  println(a +% b, a -% b, a *% b)', 'mixlit': '  int32 :: seed = 12345\n  int :: i\n  do i = 1, 50\n    seed = seed *% 1103515245 +% 12345\n    println(seed)\n  end do', 'mixkind': '  int32 :: a = 2147483647\n  int :: b = 5\n  println(a +% b, b *% a, a -% b)', 'arr': '  int[3] :: a = [1, 9223372036854775807, -5]\n  int[3] :: b = [2, 2, 9223372036854775807]\n  println(a +% b, a *% 3, 7 -% a, a -% b)', 'arr32': '  int32[3] :: a = [1, 2147483647, -5]\n  int32[3] :: r = a *% a +% 2147483647\n  println(r, a -% 7)', 'shape': '  int[3] :: a = 1\n  int[2] :: b = 2\n  println(a +% b)', 'prec': '  println(1 +% 2 *% 3, (1 +% 2) *% 3, 10 -% 2 -% 3, 2 + 3 *% 4 - 1)', 'fuzz': '  int :: h = 1469598103934665603\n  int :: i\n  do i = 1, 300\n    h = (h +% i) *% 1099511628211\n  end do\n  println(h)', 'opt': '  int? :: a = 3\n  println((a ?? 0) +% 1)'}
ALIAS_DEFS = 'record point\n  real :: x\n  real :: y\n  real[3] :: v = [0.0, 0.0, 0.0]\nend record\nrecord box\n  point :: lo\n  point :: hi\nend record\nsubroutine swap(inout int :: a, inout int :: b)\n  int :: t\n  t = a\n  @a = b\n  @b = t\nend subroutine\nsubroutine swapr(inout real :: a, inout real :: b)\n  real :: t\n  t = a\n  @a = b\n  @b = t\nend subroutine\nsubroutine swaps(inout string :: a, inout string :: b)\n  string :: t\n  t = a\n  @a = b\n  @b = t\nend subroutine\nsubroutine setboth(out int :: a, out int :: b)\n  @a = 1\n  @b = 2\nend subroutine\nsubroutine addto(inout int :: a, inout int :: b, int :: k)\n  @a = a + k\n  @b = b + k\nend subroutine\n'
ALIAS_CASES = {'arr': '  int[4] :: a = [1,2,3,4]\n  call swap(@a[1], @a[4])\n  call swap(@a[2], @a[3])\n  println(a)', 'arr_same': '  int[4] :: a = [1,2,3,4]\n  int :: i = 2\n  call swap(@a[i], @a[i])\n  println(a)', 'arr_same_expr': '  int[4] :: a = [1,2,3,4]\n  int :: i = 1\n  call swap(@a[i + 1], @a[3 - i])\n  println(a)', 'arr_diff_expr': '  int[4] :: a = [1,2,3,4]\n  int :: i = 1\n  call swap(@a[i], @a[i + 1])\n  println(a)', 'arr_oob': '  int[4] :: a = [1,2,3,4]\n  call swap(@a[1], @a[5])', 'mat': '  int[2,2] :: g = reshape([1,2,3,4],[2,2])\n  call swap(@g[1,2], @g[2,1])\n  println(g)\n  call swap(@g[1,1], @g[1,1])', 'fields': '  point :: p = point(x = 1.0, y = 2.0)\n  call swapr(@p.x, @p.y)\n  println(p)', 'fields_same': '  point :: p = point(x = 1.0, y = 2.0)\n  call swapr(@p.x, @p.x)', 'fields_arr': '  point :: p = point(x = 1.0, y = 2.0)\n  call swapr(@p.v[1], @p.v[3])\n  println(p)\n  call swapr(@p.v[2], @p.v[2])', 'fields_arr_x': '  point :: p = point(x = 1.0, y = 2.0)\n  call swapr(@p.x, @p.v[1])\n  println(p)', 'elem_fields': '  point[2] :: ps\n  ps[1] = point(x = 1.0, y = 1.0)\n  ps[2] = point(x = 2.0, y = 2.0)\n  call swapr(@ps[1].x, @ps[2].x)\n  call swapr(@ps[1].x, @ps[1].y)\n  println(ps)\n  call swapr(@ps[2].y, @ps[2].y)', 'nested': '  box :: b = box(point(x = 1.0, y = 2.0), point(x = 3.0, y = 4.0))\n  call swapr(@b.lo.x, @b.hi.x)\n  println(b)\n  call swapr(@b.lo.x, @b.lo.y)\n  println(b)', 'nested_same': '  box :: b = box(point(x = 1.0, y = 2.0), point(x = 3.0, y = 4.0))\n  call swapr(@b.lo.x, @b.lo.x)', 'text': '  string[2] :: s\n  s[1] = "a"\n  s[2] = "b"\n  call swaps(@s[1], @s[2])\n  println(s)\n  call swaps(@s[1], @s[1])', 'outs': '  int[3] :: a\n  call setboth(@a[1], @a[3])\n  println(a[1], a[3])\n  call setboth(@a[2], @a[2])', 'three': '  int[3] :: a = [1,2,3]\n  call addto(@a[1], @a[2], 10)\n  println(a)\n  call addto(@a[1], @a[1], 10)', 'var_twice': '  int :: x = 1\n  call swap(@x, @x)', 'local_arr_var': '  int[3] :: a = [1,2,3]\n  int :: x = 5\n  call swap(@a[1], @x)\n  println(a, x)'}
ELEM_DEFS = 'function twice(int :: n) -> int\n  return n * 2\nend function\nfunction shrink(real :: x, real :: limit) -> real\n  if x > limit then\n    return limit\n  end if\n  return x\nend function\nfunction inv(int :: n) -> real\n  return 1.0 / n\nend function\nfunction pos(real :: x) -> logical\n  return x > 0.0\nend function\nfunction big(int :: n) -> int\n  return n * 4611686018427387904\nend function\nfunction mix(int :: n, real :: x, logical :: up) -> real\n  if up then\n    return n * x\n  end if\n  return n - x\nend function\nfunction conj2(complex :: z) -> complex\n  return z * z\nend function\nfunction half32(real32 :: x) -> real32\n  return x / real32(2.0)\nend function\nfunction small(int32 :: n) -> int32\n  return n + 1\nend function\nfunction sq(real :: x) -> real\n  return x * x\nend function\nfunction three(real :: a, real :: b, real :: c) -> real\n  return a + b * c\nend function\nfunction asreal(int :: n) -> real\n  return n\nend function\n'
ELEM_CASES = {'lit': '  println(twice([1, 2, 3]))', 'bcast': '  real[4] :: v = [0.5, 3.0, 9.0, 1.5]\n  println(shrink(v, 2.0), shrink(2.5, v))', 'same': '  real[4] :: v = [0.5, 3.0, 9.0, 1.5]\n  real[4] :: w = [1.0, 1.0, 2.0, 2.0]\n  println(shrink(v, w))', 'mismatch': '  real[4] :: v = [0.5, 3.0, 9.0, 1.5]\n  real[2] :: w = [1.0, 1.0]\n  println(shrink(v, w))', 'mismatch2': '  real[2,3] :: v\n  real[3,2] :: w\n  v = 1.0\n  w = 2.0\n  println(shrink(v, w))', 'mat': '  real[2, 2] :: m = reshape([1.0, 9.0, 9.0, 1.0], [2, 2])\n  real[2, 2] :: r = shrink(m, 5.0)\n  println(shape(r), r, sum(shrink(m, 2.0)))', 'inerr': '  int[3] :: a = [1, 2, 0]\n  println(inv(a))', 'inerr2': '  int[3] :: a = [1, 2, 0]\n  real[3] :: r = inv(a)\n  println(r)', 'logic': '  real[3] :: a = [1.0, -2.0, 0.0]\n  println(pos(a), count(pos(a)))', 'ovf': '  int[3] :: a = [1, 2, 3]\n  println(big(a))', 'mix': '  int[3] :: a = [1, 2, 3]\n  real[3] :: x = [0.5, 1.5, 2.5]\n  logical[3] :: u = [true, false, true]\n  println(mix(a, x, u), mix(a, 2.0, true), mix(2, x, u))', 'cplx': '  complex[2] :: z = [cmplx(1.0, 2.0), cmplx(0.0, 1.0)]\n  println(conj2(z))', 'r32': '  real32[3] :: x = [real32(1.0), real32(3.0), real32(5.5)]\n  println(half32(x))', 'i32': '  int32[3] :: x = [1, 2, 3]\n  println(small(x))', 'i32ovf': '  int32[2] :: x = [2147483646, 2147483647]\n  println(small(x))', 'empty': '  allocatable real[] :: e\n  allocate e[0]\n  println(size(sq(e)))', 'three': '  real[3] :: a = [1.0, 2.0, 3.0]\n  real[3] :: b = [4.0, 5.0, 6.0]\n  println(three(a, b, 2.0), three(a, 1.0, b), three(1.0, a, b))', 'nested': '  real[3] :: a = [1.0, 2.0, 3.0]\n  println(sq(sq(a)), sum(sq(a * 2.0)) + 1.0)', 'nestedint': '  int[3] :: a = [1, 2, 3]\n  println(sq(asreal(a)))', 'slice': '  real[5] :: a = [1.0, 2.0, 3.0, 4.0, 5.0]\n  println(sq(a[2:4]))', 'assignwrong': '  real[3] :: a = [1.0, 2.0, 3.0]\n  real[2] :: r\n  r = sq(a)'}

MODVAR_DEFS = 'module state\n  public int32 :: seed = 7\n  public real32[3] :: table = [1.5, 2.5, 3.5]\n  public int[2, 2] :: grid = reshape([1, 3, 2, 4], [2, 2])\n  public allocatable int[] :: data\n  public allocatable real[] :: pre\n  public logical[2] :: flags = [true, false]\n  public const complex :: ii = cmplx(0.0, 1.0)\n  public complex :: zz = cmplx(1.5, -2.0)\n  public complex[2] :: zs = [cmplx(1.0, 2.0), cmplx(3.0, 4.0)]\n  public record point\n    real :: x\n    real :: y\n  end record\n  public const point :: origin = point(1.0, 2.0)\n  public point :: here = point(3.0, 4.0)\n  public subroutine setup(int :: k)\n    int :: i\n    allocate @data[k]\n    do i = 1, k\n      @data[i] = i * i\n    end do\n  end subroutine\n  public function total() -> int\n    return sum(data)\n  end function\n  public subroutine teardown()\n    deallocate @data\n  end subroutine\n  public subroutine bump()\n    @seed = seed + 1\n    @table[2] = table[2] * 2.0\n    @grid[2, 1] = grid[2, 1] + 10\n    @here.x = here.x + 1.0\n  end subroutine\nend module state\n\n'
MODVAR_CASES = {'fixed': '  use state: seed, table, grid, flags, bump\n  println(seed, table, grid, flags)\n  call bump()\n  call bump()\n  println(seed, table[2], grid, sum(grid))\n  @table[1] = 9.0\n  println(table)', 'alloc': '  use state: setup, total, teardown, data\n  println(allocated(data))\n  call setup(4)\n  println(data, total(), allocated(data))\n  allocate @data[2]\n  ', 'alloc2': '  use state: setup, total, teardown, data\n  allocate @data[2]\n  println(data)\n  @data[1] = 5\n  println(total())\n  deallocate @data\n  println(allocated(data))\n  call setup(3)\n  println(data)\n  call teardown()\n  println(allocated(data))', 'unalloc_read': '  use state: data\n  println(data[1])', 'unalloc_sum': '  use state: total\n  println(total())', 'assignwhole': '  use state: data, pre\n  @data = [1, 2, 3]\n  @pre = [1.5, 2.5]\n  println(data, pre, size(data))\n  @data = [7]\n  println(data)', 'complex': '  use state: ii, zz, zs\n  println(ii, zz, zs, ii * zz, abs(zz))\n  @zz = zz * ii\n  @zs[2] = zz\n  println(zz, zs)', 'rec': '  use state: point, origin, here, bump\n  println(origin, here, origin.x + here.y)\n  call bump()\n  println(here, here.x)\n  @here = point(0.5, 0.25)\n  println(here)', 'recval': '  use state: point, origin, here\n  point :: p = origin\n  @here = p\n  println(here)'}
MODCOLL_DEFS = 'module registry\n  public map[string, int] :: hits\n  public set[string] :: seen\n  public map[int, real] :: ratios = {1: 0.5, 2: 1.5}\n  public const map[string, int] :: limits = {"a": 1, "b": 2}\n  public const set[string] :: names = {"x", "y"}\n  public map[string, logical] :: flags = {"on": true}\n  public map[string, string] :: words = {"k": "v"}\n  map[string, int] :: hidden\n  public subroutine record(string :: who)\n    @hits[who] = (get(hits, who) ?? 0) + 1\n    call add(@seen, who)\n    @hidden[who] = 1\n  end subroutine\n  public function total() -> int\n    string :: k\n    int :: v\n    int :: t = 0\n    do k, v in hits\n      t = t + v\n    end do\n    return t + size(hidden)\n  end function\n  public subroutine scale(real :: f)\n    int :: k\n    do k in keys(ratios)\n      @ratios[k] = ratios[k] * f\n    end do\n  end subroutine\nend module registry\n\nfunction count_all(map[string, int] :: m) -> int\n  return size(m)\nend function\n\n'
MODCOLL_CASES = {'basic': '  use registry: hits, seen, record, total\n  @hits["z"] = 9\n  call add(@seen, "q")\n  call remove(@seen, "q")\n  println(hits, size(seen), total())\n  call record("a")\n  call record("a")\n  call record("b")\n  println(hits, seen, total(), has(hits, "a"), get(hits, "zz") ?? -1)', 'const': '  use registry: limits, names\n  println(limits, names, limits["b"], has(names, "x"), size(limits))', 'others': '  use registry: ratios, flags, words, scale\n  println(ratios, flags, words)\n  call scale(2.0)\n  @words["n"] = "m"\n  @flags["off"] = false\n  println(ratios, words, flags, words["n"])', 'missing': '  use registry: hits\n  println(hits["nope"])', 'loop': '  use registry: hits, record\n  string :: k\n  int :: v\n  call record("p")\n  call record("q")\n  do k, v in hits\n    println(k, v)\n    call record(k + "!")\n  end do\n  println(size(hits))', 'copy': '  use registry: hits, record\n  map[string, int] :: mine\n  call record("a")\n  mine = hits\n  call record("b")\n  println(mine, hits)', 'pass': '  use registry: hits, record\n  call record("a")\n  println(count_all(hits))'}
TEXTINIT_CASES = {'copy': '  allocatable string[] :: a\n  a = split("a b", " ")\n  string[2] :: f = a\n  a[1] = "changed to a much longer text"\n  println(f, a)\n  f[2] = "n"\n  a = f\n  println(a, f)', 'one_value': '  string :: x = "q"\n  string[3] :: f = x + "0123456789012345678901234567890"\n  x = "gone"\n  f[2] = "m"\n  println(f)\n  string[2] :: g = "lit"\n  println(g)', 'picked': '  allocatable string[] :: a\n  a = split("a b", " ")\n  string[2] :: f = max(a, "az")\n  println(f)'}
TEXTLIT_DEFS = 'function names() -> string[]\n  return ["Ada", "Bo"]\nend function\n\nfunction numbered(string :: stem, int :: n) -> string[]\n  allocatable string[] :: r\n  int :: i\n  allocate r[n]\n  do i = 1, n\n    r[i] = stem + text(i)\n  end do\n  return r\nend function\n\nfunction same(string[] :: w) -> string[]\n  return w\nend function\n\nfunction wrap(int :: n) -> string[]\n  if n == 0 then\n    return ["done"]\n  end if\n  return same(wrap(n - 1))\nend function\n\nfunction falls(int :: n) -> string[]\n  if n > 0 then\n    return ["yes"]\n  end if\nend function\n\nfunction empty() -> string[]\n  allocatable string[] :: r\n  return r\nend function\n\nfunction none() -> string[]\n  return split("", ",")\nend function\n\nfunction pieces(string :: s) -> string[]\n  return split(s, ",")\nend function\n\nfunction show(string[] :: w) -> string\n  return join(w, "/")\nend function\n\nfunction joined(string :: a, string :: b) -> string[]\n  return [a + b, b + a, a, upper(b)]\nend function\n\nrecord bag\n  string :: tag = "t"\n\n  function labels(self) -> string[]\n    return [self.tag, self.tag + self.tag]\n  end function\nend record\n\nsubroutine list(string[] :: w)\n  string :: x\n  do x in w\n    println(x)\n  end do\n  println(size(w), w)\nend subroutine\n'
TEXTLIT_CASES = {'lit': '  println(["Ada", "Bo"], ["one"], ["", ""])\n  println(join(["a", "b"], "-"), size(["a", "b", "c"]))', 'lit_vars': '  string :: x = "first"\n  allocatable string[] :: w\n  w = [x, x + "!", upper(x), x[1:3]]\n  x = "changed to something long"\n  println(w, x)\n  w = [w[2], w[1]]\n  println(w, size(w))', 'lit_fixed': '  string[2] :: a = ["q", "rs"]\n  println(a)\n  a = [a[2], a[1]]\n  println(a)\n  a[1] = "z"\n  println(a)', 'lit_bad_init': '  string[2] :: a = ["x"]\n  println(a)', 'lit_bad_assign': '  string[2] :: a\n  a = ["x", "y", "z"]\n  println(a)', 'lit_oob': '  allocatable string[] :: a\n  a = ["x", "y"]\n  println(a[3])', 'lit_loop': '  string :: w\n  do w in ["u", "v", "w"]\n    if w == "v" then\n      cycle\n    end if\n    println(w)\n  end do\n  println(w)', 'lit_pick': '  println(max(["a", "z"], "m"), min(["a", "z"], ["b", "b"]), merge(["a", "b"], "x", [true, false]))', 'lit_param': '  call list(["p", "q"])\n  println(show(["m", "n", "o"]))', 'lit_cond': '  int :: i = 0\n  do while i < size(["a", "b", "c"])\n    i = i + 1\n  end do\n  if join(["a", "b"], "") == "ab" then\n    println(i)\n  end if', 'lit_many': '  allocatable string[] :: a\n  int :: i\n  do i = 1, 300\n    a = [text(i), text(i + 1), "k" + text(i)]\n  end do\n  println(a)', 'lit_coalesce': '  string? :: s\n  println([s ?? "none", field("a b", 2) ?? "-"])', 'lit_bad_item': '  allocatable string[] :: a\n  string[1] :: b = ["q"]\n  a = ["x", b[2]]', 'res': '  println(names())\n  allocatable string[] :: w\n  w = names()\n  w[1] = "Cy"\n  println(w, names(), size(names()))', 'res_built': '  println(numbered("v", 4), numbered("w", 0))\n  println(show(numbered("n", 3)))', 'res_same': '  allocatable string[] :: a\n  a = ["a longer piece of text", "b"]\n  allocatable string[] :: b\n  b = same(a)\n  a[1] = "gone"\n  println(a, b)\n  a = same(a)\n  println(a)', 'res_recursive': '  println(wrap(20))', 'res_init': '  string[2] :: a = names()\n  println(a)\n  a = joined("x", "yy")\n  println(a)', 'res_init_bad': '  string[3] :: a = names()\n  println(a)', 'res_assign_bad': '  string[3] :: a\n  a = names()\n  println(a)', 'res_falls': '  println(falls(1))\n  println(falls(0))', 'res_empty': '  println("before")\n  println(empty())', 'res_none': '  println(none(), size(none()))\n  println(pieces("a,,b"))', 'res_loop': '  string :: x\n  do x in numbered("i", 3)\n    println(x)\n  end do\n  call list(pieces("m,n"))', 'res_pick': '  println(max(names(), "B"), merge(names(), "-", [false, true]))', 'res_join': '  println(joined("ab", "c"))', 'res_method': '  bag :: b\n  println(b.labels())\n  allocatable string[] :: w\n  w = b.labels()\n  b.tag = "u"\n  println(w, b.labels())', 'res_zero': '  int :: i\n  do i = 1, 400\n    if size(numbered("z", 3)) /= 3 then\n      println(i)\n    end if\n  end do\n  println("ok")'}
REFILL_DEFS = 'record rt\n  string :: s = "d"\n  int :: n = 0\nend record\n\n'
REFILL_CASES = {'first': '  rt[3] :: v = [rt("first text long enough", 1), rt("second text long enough", 2), rt("third text long enough", 3)]\n  v = v[1]\n  println(v)', 'middle': '  rt[3] :: v = [rt("first text long enough", 1), rt("second text long enough", 2), rt("third text long enough", 3)]\n  v = v[2]\n  println(v)', 'element': '  rt[3] :: v = [rt("first text long enough", 1), rt("second text long enough", 2), rt("third text long enough", 3)]\n  rt[2] :: w = v[1]\n  v = w[2]\n  println(v, w)'}
STILL_FINE = {'declared_in_block': 'program t\n  if 1 == 1 then\n    int :: v = 3\n    println(v)\n  end if\nend program\n', 'declared_outside': 'program t\n  int :: v = 1\n  if v == 1 then\n    println(v)\n  end if\nend program\n', 'generator_name': 'program t\n  int[3] :: a = [(v do v = 1, 3)]\n  int :: v = 2\n  println(a, v)\nend program\n', 'copy_in_both': 'module keep\n  public int :: mv\n\n  public subroutine s(int :: a)\n    @mv = mv + 1\n    println(a, mv)\n  end subroutine\nend module\n\nprogram t\n  use keep: mv, s\n  @mv = 1\n  call s(mv)\nend program\n', 'never_assigned': 'module keep\n  public string :: mv\n\n  public subroutine s(string :: a)\n    println(a, mv)\n  end subroutine\nend module\n\nprogram t\n  use keep: mv, s\n  @mv = "old"\n  call s(mv)\nend program\n', 'inout_only_itself': 'module keep\n  public string :: mv\n\n  public subroutine s(inout string :: a)\n    @a = a + "!"\n  end subroutine\nend module\n\nprogram t\n  use keep: mv, s\n  @mv = "old"\n  call s(@mv)\n  println(mv)\n  call s(@mv)\nend program\n'}
MAXMIN_DEFS = 'function sq(real[] :: x) -> real[]\n  real[size(x)] :: r\n  r = x * x\n  return r\nend function\n\nrecord bag\n  int[3] :: n = [4, 5, 6]\nend record\n'
MAXMIN_CASES = {'two': '  int[3] :: a = [3, 9, 2]\n  int[3] :: b = [5, 1, 7]\n  real[3] :: r = [2.5, -1.0, 9.5]\n  real32[3] :: s = [2.5, -1.0, 9.5]\n  int32[3] :: w = [8, -8, 3]\n  println(max(a, b), min(a, b))', 'scalar': '  int[3] :: a = [3, 9, 2]\n  int[3] :: b = [5, 1, 7]\n  real[3] :: r = [2.5, -1.0, 9.5]\n  real32[3] :: s = [2.5, -1.0, 9.5]\n  int32[3] :: w = [8, -8, 3]\n  println(max(a, 4), min(a, 4), max(4, a), min(4, a, b))', 'mixed': '  int[3] :: a = [3, 9, 2]\n  int[3] :: b = [5, 1, 7]\n  real[3] :: r = [2.5, -1.0, 9.5]\n  real32[3] :: s = [2.5, -1.0, 9.5]\n  int32[3] :: w = [8, -8, 3]\n  println(max(a, 1.5, b), min(a, r), max(r, 3), min(2, r, a))', 'many': '  int[3] :: a = [3, 9, 2]\n  int[3] :: b = [5, 1, 7]\n  real[3] :: r = [2.5, -1.0, 9.5]\n  real32[3] :: s = [2.5, -1.0, 9.5]\n  int32[3] :: w = [8, -8, 3]\n  println(max(a, b, a + b, a - b, 0), min(a, b, a * b, -a, 100))', 'r32': '  int[3] :: a = [3, 9, 2]\n  int[3] :: b = [5, 1, 7]\n  real[3] :: r = [2.5, -1.0, 9.5]\n  real32[3] :: s = [2.5, -1.0, 9.5]\n  int32[3] :: w = [8, -8, 3]\n  println(max(s, s), min(s, real32(0.5)), max(s, 3), min(s, w))\n  println(max(s, r), min(s, 2.5), max(s, a, 0))', 'i32': '  int[3] :: a = [3, 9, 2]\n  int[3] :: b = [5, 1, 7]\n  real[3] :: r = [2.5, -1.0, 9.5]\n  real32[3] :: s = [2.5, -1.0, 9.5]\n  int32[3] :: w = [8, -8, 3]\n  println(max(w, w), min(w, 4), max(w, a), min(w, a, 2))', 'int_big': '  int[3] :: a = [3, 9, 2]\n  int[3] :: b = [5, 1, 7]\n  real[3] :: r = [2.5, -1.0, 9.5]\n  real32[3] :: s = [2.5, -1.0, 9.5]\n  int32[3] :: w = [8, -8, 3]\n  int[2] :: c = [9007199254740993, -9007199254740993]\n  println(max(c, 9007199254740992.0), min(c, -9007199254740992.0), max(c, 0), min(c, c))', 'zeros': '  int[3] :: a = [3, 9, 2]\n  int[3] :: b = [5, 1, 7]\n  real[3] :: r = [2.5, -1.0, 9.5]\n  real32[3] :: s = [2.5, -1.0, 9.5]\n  int32[3] :: w = [8, -8, 3]\n  real[2] :: z = [0.0, -0.0]\n  println(max(z, -z), min(z, -z), max(-z, 0), min(z, 0))', 'nan': '  int[3] :: a = [3, 9, 2]\n  int[3] :: b = [5, 1, 7]\n  real[3] :: r = [2.5, -1.0, 9.5]\n  real32[3] :: s = [2.5, -1.0, 9.5]\n  int32[3] :: w = [8, -8, 3]\n  real[3] :: q = [nan(), 1.0, infinity()]\n  println(max(q, 2.0), min(q, 2.0), max(2.0, q), min(2.0, q), max(q, q))', 'assign': '  int[3] :: a = [3, 9, 2]\n  int[3] :: b = [5, 1, 7]\n  real[3] :: r = [2.5, -1.0, 9.5]\n  real32[3] :: s = [2.5, -1.0, 9.5]\n  int32[3] :: w = [8, -8, 3]\n  a = max(a, b)\n  println(a)\n  r = min(r, a, 4.0)\n  println(r)\n  int[3] :: c = max(a, 6)\n  println(c, sum(max(a, b)), maxval(min(a, b)))', 'alloc': '  int[3] :: a = [3, 9, 2]\n  int[3] :: b = [5, 1, 7]\n  real[3] :: r = [2.5, -1.0, 9.5]\n  real32[3] :: s = [2.5, -1.0, 9.5]\n  int32[3] :: w = [8, -8, 3]\n  allocatable int[] :: c\n  c = max(a, 5)\n  println(c, size(c))\n  allocatable int[] :: e\n  allocate e[0]\n  println(max(e, 1), min(e, e), size(max(e, 2.0)))', 'unalloc': '  int[3] :: a = [3, 9, 2]\n  int[3] :: b = [5, 1, 7]\n  real[3] :: r = [2.5, -1.0, 9.5]\n  real32[3] :: s = [2.5, -1.0, 9.5]\n  int32[3] :: w = [8, -8, 3]\n  allocatable int[] :: e\n  println(max(e, 1))', 'matrix': '  int[3] :: a = [3, 9, 2]\n  int[3] :: b = [5, 1, 7]\n  real[3] :: r = [2.5, -1.0, 9.5]\n  real32[3] :: s = [2.5, -1.0, 9.5]\n  int32[3] :: w = [8, -8, 3]\n  int[2, 3] :: m = 4\n  m[1, 2] = 9\n  m[2, 3] = -2\n  println(max(m, 0), min(m, 5, m * m))', 'cube': '  int[3] :: a = [3, 9, 2]\n  int[3] :: b = [5, 1, 7]\n  real[3] :: r = [2.5, -1.0, 9.5]\n  real32[3] :: s = [2.5, -1.0, 9.5]\n  int32[3] :: w = [8, -8, 3]\n  int[2, 2, 2] :: m = 4\n  m[1, 2, 1] = 9\n  println(max(m, 5))', 'section': '  int[3] :: a = [3, 9, 2]\n  int[3] :: b = [5, 1, 7]\n  real[3] :: r = [2.5, -1.0, 9.5]\n  real32[3] :: s = [2.5, -1.0, 9.5]\n  int32[3] :: w = [8, -8, 3]\n  println(max(a[1:2], b[2:3]), min(a[3:1:-1], 4))', 'func': '  int[3] :: a = [3, 9, 2]\n  int[3] :: b = [5, 1, 7]\n  real[3] :: r = [2.5, -1.0, 9.5]\n  real32[3] :: s = [2.5, -1.0, 9.5]\n  int32[3] :: w = [8, -8, 3]\n  println(max(sq(r), r), min(sq(r), 5.0))', 'nested': '  int[3] :: a = [3, 9, 2]\n  int[3] :: b = [5, 1, 7]\n  real[3] :: r = [2.5, -1.0, 9.5]\n  real32[3] :: s = [2.5, -1.0, 9.5]\n  int32[3] :: w = [8, -8, 3]\n  println(max(min(a, b), min(b, 4), 2), abs(min(a - b, 0)))', 'literal': '  int[3] :: a = [3, 9, 2]\n  int[3] :: b = [5, 1, 7]\n  real[3] :: r = [2.5, -1.0, 9.5]\n  real32[3] :: s = [2.5, -1.0, 9.5]\n  int32[3] :: w = [8, -8, 3]\n  println(max([1, 5], [4, 2]), min([1.5], 0))', 'loop': '  int[3] :: a = [3, 9, 2]\n  int[3] :: b = [5, 1, 7]\n  real[3] :: r = [2.5, -1.0, 9.5]\n  real32[3] :: s = [2.5, -1.0, 9.5]\n  int32[3] :: w = [8, -8, 3]\n  int :: i\n  do i = 1, 200\n    a = max(a, b + i)\n  end do\n  println(a)', 'shape2': '  int[3] :: a = [3, 9, 2]\n  int[3] :: b = [5, 1, 7]\n  real[3] :: r = [2.5, -1.0, 9.5]\n  real32[3] :: s = [2.5, -1.0, 9.5]\n  int32[3] :: w = [8, -8, 3]\n  int[2] :: c = 1\n  println(max(a, c))', 'shape2b': '  int[3] :: a = [3, 9, 2]\n  int[3] :: b = [5, 1, 7]\n  real[3] :: r = [2.5, -1.0, 9.5]\n  real32[3] :: s = [2.5, -1.0, 9.5]\n  int32[3] :: w = [8, -8, 3]\n  int[4] :: c = 1\n  println(min(a, c))', 'shape3': '  int[3] :: a = [3, 9, 2]\n  int[3] :: b = [5, 1, 7]\n  real[3] :: r = [2.5, -1.0, 9.5]\n  real32[3] :: s = [2.5, -1.0, 9.5]\n  int32[3] :: w = [8, -8, 3]\n  int[2] :: c = 1\n  int[4] :: d = 1\n  println(max(d, a, c))', 'shape4': '  int[3] :: a = [3, 9, 2]\n  int[3] :: b = [5, 1, 7]\n  real[3] :: r = [2.5, -1.0, 9.5]\n  real32[3] :: s = [2.5, -1.0, 9.5]\n  int32[3] :: w = [8, -8, 3]\n  int[2] :: c = 1\n  int[4] :: d = 1\n  println(max(a, d, b, c, d))', 'shapem': '  int[3] :: a = [3, 9, 2]\n  int[3] :: b = [5, 1, 7]\n  real[3] :: r = [2.5, -1.0, 9.5]\n  real32[3] :: s = [2.5, -1.0, 9.5]\n  int32[3] :: w = [8, -8, 3]\n  int[2, 3] :: m = 1\n  int[3, 2] :: n = 1\n  println(max(m, n))', 'shape_after': '  int[3] :: a = [3, 9, 2]\n  int[3] :: b = [5, 1, 7]\n  real[3] :: r = [2.5, -1.0, 9.5]\n  real32[3] :: s = [2.5, -1.0, 9.5]\n  int32[3] :: w = [8, -8, 3]\n  int[2] :: c = 1\n  println("before", max(a, c), 1 / 0)', 'self': '  int[3] :: a = [3, 9, 2]\n  int[3] :: b = [5, 1, 7]\n  real[3] :: r = [2.5, -1.0, 9.5]\n  real32[3] :: s = [2.5, -1.0, 9.5]\n  int32[3] :: w = [8, -8, 3]\n  a = max(a, a)\n  println(a, max(a[1], a), min(a, a[2]))', 'elementwise_arg': '  int[3] :: a = [3, 9, 2]\n  int[3] :: b = [5, 1, 7]\n  real[3] :: r = [2.5, -1.0, 9.5]\n  real32[3] :: s = [2.5, -1.0, 9.5]\n  int32[3] :: w = [8, -8, 3]\n  println(max(a, maxval(b)), max(maxval(a), minval(b)))'}
LITERAL_WIDTH_CASES = {'maxmin': '  real32 :: s = -0.7\n  real32 :: t = 0.1\n  real :: r = 0.1\n  int32 :: w = -3\n  int :: n = 5\n  real32[2] :: a = [0.1, -9.5]\n  println(max(s, r, 0.1), min(0.1, -0.1, s), max(r, -0.1, a))', 'two': '  real32 :: s = -0.7\n  real32 :: t = 0.1\n  real :: r = 0.1\n  int32 :: w = -3\n  int :: n = 5\n  real32[2] :: a = [0.1, -9.5]\n  println(modulo(s, 0.1), mod(s, 0.1), hypot(t, 2.7), atan2(s, 0.1), sign(0.1, s), dim(0.1, s))', 'mixed': '  real32 :: s = -0.7\n  real32 :: t = 0.1\n  real :: r = 0.1\n  int32 :: w = -3\n  int :: n = 5\n  real32[2] :: a = [0.1, -9.5]\n  println(modulo(s, r), hypot(s, r))\n  println(max(s, 0.1) * 3.0, mod(w, 7) * 100)', 'too_big': '  real32 :: s = -0.7\n  real32 :: t = 0.1\n  real :: r = 0.1\n  int32 :: w = -3\n  int :: n = 5\n  real32[2] :: a = [0.1, -9.5]\n  println(min(s, 1e39))', 'int32_overflow': '  real32 :: s = -0.7\n  real32 :: t = 0.1\n  real :: r = 0.1\n  int32 :: w = -3\n  int :: n = 5\n  real32[2] :: a = [0.1, -9.5]\n  println(mod(w, 7) * 1000000000)', 'shift_width': '  real32 :: s = -0.7\n  real32 :: t = 0.1\n  real :: r = 0.1\n  int32 :: w = -3\n  int :: n = 5\n  real32[2] :: a = [0.1, -9.5]\n  println(shiftr(-7, w + 4), ishft(-7, w))', 'shift_message': '  real32 :: s = -0.7\n  real32 :: t = 0.1\n  real :: r = 0.1\n  int32 :: w = -3\n  int :: n = 5\n  real32[2] :: a = [0.1, -9.5]\n  println(shiftl(40, w + 43))', 'cmplx': '  real32 :: s = -0.7\n  real32 :: t = 0.1\n  real :: r = 0.1\n  int32 :: w = -3\n  int :: n = 5\n  real32[2] :: a = [0.1, -9.5]\n  println(cmplx(s, 0.1), cmplx(0.1, s))', 'int32_lowest': '  real32 :: s = -0.7\n  real32 :: t = 0.1\n  real :: r = 0.1\n  int32 :: w = -3\n  int :: n = 5\n  real32[2] :: a = [0.1, -9.5]\n  println(iand(-2147483648, w), ishft(-2147483648, w + 4), min(w, -2147483648))', 'int32_lowest_overflow': '  real32 :: s = -0.7\n  real32 :: t = 0.1\n  real :: r = 0.1\n  int32 :: w = -3\n  int :: n = 5\n  real32[2] :: a = [0.1, -9.5]\n  println(mod(-2147483648, w + 8) * 1000000000)'}
TEXTLOOP_CASES = {'var': '  string :: name\n  string[3] :: w\n  w[1] = "a"\n  w[2] = "bb"\n  w[3] = "c"\n  do name in w\n    if name == "bb" then\n      cycle\n    end if\n    println(name)\n  end do\n  println(name)', 'change': '  string :: x\n  allocatable string[] :: w\n  w = split("a b c", " ")\n  do x in w\n    w[3] = "zz" + x\n    w[1] = x\n    println(x, w)\n  end do\n  println(w)', 'realloc': '  string :: x\n  allocatable string[] :: w\n  w = split("a b c", " ")\n  do x in w\n    w = split("q", " ")\n    println(x, w)\n  end do', 'keys': '  map[string, int] :: age\n  string :: n\n  age["a"] = 1\n  age["b"] = 2\n  do n in keys(age)\n    age[n + n] = 3\n    println(n)\n  end do\n  println(age)', 'empty': '  string :: x = "keep"\n  do x in split("", ",")\n    println("[" + x + "]")\n  end do\n  allocatable string[] :: e\n  allocate e[0]\n  do x in e\n    println(x)\n  end do\n  println(x)', 'unalloc': '  string :: x\n  allocatable string[] :: e\n  do x in e\n  end do', 'fields': '  string :: x\n  string :: line = "  1  2   3 "\n  int :: s = 0\n  do x in fields(line)\n    s = s + (to_integer(x) ?? 0)\n  end do\n  println(s)'}

MISC_CASES = [('defaults', 'module m\n  public const int :: base = 10\n  public const real :: scale = 2.5\npublic record gadget\n  int :: a = 3 + 1\n  int32 :: b = 3 + 1\n  real :: c = base * 2\n  real :: d = hypot(3.0, 4.0)\n  real32 :: e = real32(2.0 * 3.0)\n  real :: f = scale * 2\n  logical :: g = 3 > 2\n  string :: h = "ab" + "cd"\n  int[3] :: w = [1, 2, 3]\n  real[2] :: x = [0.5, 1]\n  real[2] :: y = 4\n  int :: z = -base\nend record\nend module\n', '  use m: gadget\n  gadget :: t\n  println(t, t.a, t.c, t.w[2], t.x[2], t.y[2])\n  t.w[1] = 99\n  gadget :: u\n  println(u.w[1], t.w[1])\n  gadget :: v = gadget(a = 5)\n  println(v.a, v.c, v.h)\n'), ('case_local', 'module m\n  public const int :: k = 4\n  public const string :: word = "hi"\n  public const int :: lo = 1\n  public const int :: hi = 5\nend module\n', '  const int :: a = 3\n  const int32 :: b = 7\n  int :: i\n  do i = 1, 9\n    select case i\n      case a\n        println(i, "a")\n      case 4:6\n        println(i, "mid")\n      case b, 8\n        println(i, "b")\n      case default\n        println(i, "other")\n    end select\n  end do\n'), ('case_module', 'module m\n  public const int :: k = 4\n  public const string :: word = "hi"\n  public const int :: lo = 1\n  public const int :: hi = 5\nend module\n', '  use m: k, word, lo, hi\n  select case 4\n    case lo:hi\n      println("in")\n    case default\n      println("out")\n  end select\n  select case "hi"\n    case word\n      println("word")\n    case default\n      println("no")\n  end select\n  println(select case 4\n    case k -> "four"\n    case default -> "x"\n  end select)\n'), ('case_overlap', 'module m\n  public const int :: k = 4\n  public const string :: word = "hi"\n  public const int :: lo = 1\n  public const int :: hi = 5\nend module\n', '  const int :: a = 3\n  select case 3\n    case a\n      println("a")\n    case 1:5\n      println("range")\n  end select\n'), ('case_overlap_not_run', 'module m\n  public const int :: k = 4\n  public const string :: word = "hi"\n  public const int :: lo = 1\n  public const int :: hi = 5\nend module\n', '  const int :: a = 3\n  int :: n = 0\n  if n > 0 then\n    select case 3\n      case a\n        println("a")\n      case 1:5\n        println("range")\n    end select\n  end if\n  println("fine")\n'), ('case_empty_range', 'module m\n  public const int :: k = 4\n  public const string :: word = "hi"\n  public const int :: lo = 1\n  public const int :: hi = 5\nend module\n', '  const int :: a = 5\n  const int :: z = 2\n  select case 3\n    case a:z\n      println("a")\n    case default\n      println("d")\n  end select\n'), ('case_sub_first', 'module m\n  public const int :: k = 4\n  public const string :: word = "hi"\n  public const int :: lo = 1\n  public const int :: hi = 5\nend module\n', '  const int :: a = 3\n  int[2] :: v = [1, 2]\n  select case v[5]\n    case a\n      println("a")\n    case 3\n      println("b")\n  end select\n'), ('case_logical', 'module m\n  public const int :: k = 4\n  public const string :: word = "hi"\n  public const int :: lo = 1\n  public const int :: hi = 5\nend module\n', '  const logical :: yes = true\n  select case true\n    case yes\n      println("yes")\n    case default\n      println("no")\n  end select\n'), ('loc_vec', 'module m\n  public const int :: k = 4\n  public const string :: word = "hi"\n  public const int :: lo = 1\n  public const int :: hi = 5\nend module\n', '  int[6] :: v = [3, 9, 2, 9, 1, 9]\n  println(maxloc(v), maxloc(v, 1), maxloc(v, 1, true), minloc(v, 0, true), minloc(v, 1, false), findloc(v, 9), findloc(v, 9, 1, true), findloc(v, 7))\n'), ('loc_mat', 'module m\n  public const int :: k = 4\n  public const string :: word = "hi"\n  public const int :: lo = 1\n  public const int :: hi = 5\nend module\n', '  real[2, 3] :: m = reshape([1.0, 5.0, 3.0, 5.0, 2.0, 4.0], [2, 3])\n  println(maxloc(m), maxloc(m, 1), maxloc(m, 2), maxloc(m, 1, true), minloc(m, 2, true), minloc(m, 0))\n  println(findloc(m, 5.0), findloc(m, 5.0, 1), findloc(m, 5.0, 2, true), findloc(m, 5.0, 0, true), findloc(m, 9.0, 2))\n'), ('loc_3d', 'module m\n  public const int :: k = 4\n  public const string :: word = "hi"\n  public const int :: lo = 1\n  public const int :: hi = 5\nend module\n', '  int[2, 2, 2] :: c = reshape([1, 2, 3, 4, 5, 6, 7, 8], [2, 2, 2])\n  println(maxloc(c), maxloc(c, 1), maxloc(c, 2), maxloc(c, 3), minloc(c, 3, true), findloc(c, 6, 2), findloc(c, 6, 3, true), findloc(c, 6))\n'), ('loc_dim_bad', 'module m\n  public const int :: k = 4\n  public const string :: word = "hi"\n  public const int :: lo = 1\n  public const int :: hi = 5\nend module\n', '  int[3] :: v = [1, 2, 3]\n  println(maxloc(v, 2))\n'), ('loc_dim_bad2', 'module m\n  public const int :: k = 4\n  public const string :: word = "hi"\n  public const int :: lo = 1\n  public const int :: hi = 5\nend module\n', '  real[2, 2] :: m = [[1.0, 2.0], [3.0, 4.0]]\n  println(findloc(m, 1.0, 3))\n'), ('loc_empty', 'module m\n  public const int :: k = 4\n  public const string :: word = "hi"\n  public const int :: lo = 1\n  public const int :: hi = 5\nend module\n', '  allocatable int[] :: a\n  allocate a[0]\n  println(findloc(a, 1), findloc(a, 1, 1, true))\n  println(maxloc(a))\n'), ('loc_empty_dim', 'module m\n  public const int :: k = 4\n  public const string :: word = "hi"\n  public const int :: lo = 1\n  public const int :: hi = 5\nend module\n', '  allocatable int[] :: a\n  allocate a[0]\n  println(minloc(a, 1))\n'), ('loc_ties_back', 'module m\n  public const int :: k = 4\n  public const string :: word = "hi"\n  public const int :: lo = 1\n  public const int :: hi = 5\nend module\n', '  real[4] :: a = [2.0, 7.0, 7.0, 2.0]\n  println(maxloc(a), maxloc(a, 0, true), minloc(a), minloc(a, 1, true))\n'), ('loc_nan', 'module m\n  public const int :: k = 4\n  public const string :: word = "hi"\n  public const int :: lo = 1\n  public const int :: hi = 5\nend module\n', '  real[3] :: a = [1.0, nan(), 5.0]\n  println(maxloc(a), minloc(a, 1, true))\n')]
CX_CASES = {'arith': '  complex :: z = cmplx(3.0, 4.0)\n  complex :: w = cmplx(1.0, -2.0)\n  println(z + w, z - w, z * w, z / w, -z, +z, z ** 2, z ** w, z ** 0.5, z ** -2, z ** 101, z ** 0, z ** 100)\n  println(z + 1, 2 - z, z * 2.5, 6 / z, 2.0 ** z, 3 ** z, z / 2, 1 / z)\n  println(z == w, z /= w, z == cmplx(3.0, 4.0), cmplx(1.0, 0.0) == 1, 1 == cmplx(1.0, 0.0), 1.0 == cmplx(1.0, 0.0), cmplx(1.0, 1.0) == 1.0)\n', 'funcs': '  complex :: z = cmplx(3.0, 4.0)\n  println(abs(z), real(z), aimag(z), conjg(z), cmplx(2.5), cmplx(z), cmplx(1, 2), cmplx(2.5, 1))\n  println(real(3), real(3.5), abs(-2.5))\n', 'arrays': '  complex[2] :: a = [cmplx(1.0, 2.0), cmplx(3.0, -1.0)]\n  complex[2] :: b = [cmplx(0.5, 1.0), cmplx(2.0, 2.0)]\n  println(dot_product(a, b), dot_product(b, a), a * b, a + 1, 2 * a, a / b, a ** 2, -a, a == b)\n  println(sum(a), product(b), abs(a), real(a), aimag(a), conjg(a), a, size(a))\n  complex[2, 2] :: m = reshape([cmplx(0.0, 1.0), cmplx(1.0, 0.0), cmplx(2.0, 0.0), cmplx(0.0, -1.0)], [2, 2])\n  println(matmul(m, m), transpose(m), matmul(m, a), shape(m), m, sum(m))\n  a[2] = cmplx(9.0, 9.0)\n  a[1] = 5\n  println(a, a[1] + a[2])\n', 'records': '  wave :: w\n  w.amp = cmplx(1.0, 2.0)\n  w.pair[2] = cmplx(0.5, 0.5)\n  println(w, w.amp * 2, scale(w.amp, 3.0))\n', 'calls': '  complex :: z = cmplx(1.0, 0.0)\n  complex :: r1\n  complex :: r2\n  call turn(@z)\n  call roots(1.0, 2.0, 3.0, @r1, @r2)\n  println(z, r1, r2, rotate(z, 1.0), cvec(2))\n  complex :: a\n  real :: b\n  (a, b) = two(cmplx(3.0, 4.0))\n  println(a, b)\n', 'widen': '  complex :: z\n  z = 5\n  println(z)\n  z = 2.5\n  println(z)\n  int32 :: n = 3\n  real32 :: r = 1.5\n  z = n\n  println(z)\n  z = r\n  println(z, z + n, z * r, z + r, z == n, n == z)\n', 'defaults': '  complex :: z\n  complex[3] :: v\n  println(z, v)\n', 'alloc': '  allocatable complex[] :: v\n  allocate v[2]\n  v[1] = cmplx(1.0, 1.0)\n  println(v)\n', 'pow0': '  complex :: z = cmplx(0.0, 0.0)\n  println(z ** -1)\n', 'powz': '  complex :: z = cmplx(0.0, 0.0)\n  println(z ** cmplx(1.0, 1.0))\n', 'pow_over2': '  complex :: z = cmplx(1.0e200, 3.0)\n  println(z ** cmplx(2.0, 1.0), 2)\n', 'pow_over3': '  complex :: z = cmplx(1.0e200, 0.0)\n  println(3 ** z)\n', 'abs_over': '  complex :: z = cmplx(1.7e308, 1.7e308)\n  println(abs(z))\n', 'nan_inf': '  complex :: z = cmplx(1.0e300, 1.0e300)\n  println(z * z, z * 1.0e10, z / cmplx(1.0e-300, 1.0e-300))\n', 'signed_zero': '  complex :: z = cmplx(-0.0, 0.0)\n  println(z, z + 0.0, 0.0 - z, z * 1.0, -z, z * 2, sum([z]), product([z]))\n'}
FUNC_DEFS = "function f(int? :: x) -> int\n  return x ?? -9\nend function\n\n"
FUNC_CASES = {'bits1_int64': '  int[12] :: xs = [0, 1, -1, 5, 6, 255, -256, 4294967295, 4294967296, 9223372036854775807, -9223372036854775807 - 1, 1234567890123]\n  int :: i\n  int :: j\n  do i = 1, 12\n    do j = 1, 12\n      println(iand(xs[i], xs[j]), ior(xs[i], xs[j]), ieor(xs[i], xs[j]))\n    end do\n    println(bitnot(xs[i]), popcnt(xs[i]), leadz(xs[i]), trailz(xs[i]), bit_size(xs[i]))\n    do j = 0, 64\n      println(shiftl(xs[i], j), shiftr(xs[i], j), shifta(xs[i], j), ishft(xs[i], j), ishft(xs[i], -j))\n    end do\n    do j = 0, 63\n      println(btest(xs[i], j), ibset(xs[i], j), ibclr(xs[i], j), ibits(xs[i], j, 64 - j), ibits(xs[i], j, 0))\n    end do\n  end do', 'bits1_int32': '  int32[9] :: xs = [0, 1, -1, 5, 6, 255, -256, 2147483647, -2147483647 - 1]\n  int :: i\n  int :: j\n  do i = 1, 9\n    do j = 1, 9\n      println(iand(xs[i], xs[j]), ior(xs[i], xs[j]), ieor(xs[i], xs[j]))\n    end do\n    println(bitnot(xs[i]), popcnt(xs[i]), leadz(xs[i]), trailz(xs[i]), bit_size(xs[i]))\n    do j = 0, 32\n      println(shiftl(xs[i], j), shiftr(xs[i], j), shifta(xs[i], j), ishft(xs[i], j), ishft(xs[i], -j))\n    end do\n    do j = 0, 31\n      println(btest(xs[i], j), ibset(xs[i], j), ibclr(xs[i], j), ibits(xs[i], j, 32 - j), ibits(xs[i], j, 0))\n    end do\n  end do', 'bits1_mixed': '  int32 :: a = -5\n  int :: b = 12\n  println(iand(a, b), ior(b, a), ieor(a, b), ishft(a, 3), shiftr(a, 1), bitnot(a))\n  int32 :: c = iand(a, a)\n  println(c)', 'bits1_literals': '  println(ishft(1, 4), ishft(16, -2), ishft(-1, -28), ishft(1, 31), shiftl(1, 63), shifta(-1, 64), shiftr(-1, 64))', 'bits1_in_expr': '  int :: x = 5\n  println(popcnt(x) + 1, iand(x, 3) * 2, btest(x, 0) and btest(x, 2))', 'bits1_int32_assign': '  int32 :: a = 7\n  int32 :: b = ishft(a, 31)\n  println(b)', 'conv1_tokens': '  println("", "|", to_integer(""), to_real(""), to_logical(""))\n  println(" ", "|", to_integer(" "), to_real(" "), to_logical(" "))\n  println("0", "|", to_integer("0"), to_real("0"), to_logical("0"))\n  println("-0", "|", to_integer("-0"), to_real("-0"), to_logical("-0"))\n  println("+", "|", to_integer("+"), to_real("+"), to_logical("+"))\n  println("-", "|", to_integer("-"), to_real("-"), to_logical("-"))\n  println("1 2", "|", to_integer("1 2"), to_real("1 2"), to_logical("1 2"))\n  println("12abc", "|", to_integer("12abc"), to_real("12abc"), to_logical("12abc"))\n  println("1_000", "|", to_integer("1_000"), to_real("1_000"), to_logical("1_000"))\n  println("0012", "|", to_integer("0012"), to_real("0012"), to_logical("0012"))\n  println("  -12  ", "|", to_integer("  -12  "), to_real("  -12  "), to_logical("  -12  "))\n  println("9223372036854775807", "|", to_integer("9223372036854775807"), to_real("9223372036854775807"), to_logical("9223372036854775807"))\n  println("9223372036854775808", "|", to_integer("9223372036854775808"), to_real("9223372036854775808"), to_logical("9223372036854775808"))\n  println("-9223372036854775809", "|", to_integer("-9223372036854775809"), to_real("-9223372036854775809"), to_logical("-9223372036854775809"))\n  println("99999999999999999999999", "|", to_integer("99999999999999999999999"), to_real("99999999999999999999999"), to_logical("99999999999999999999999"))\n  println("1.0", "|", to_integer("1.0"), to_real("1.0"), to_logical("1.0"))\n  println("1.", "|", to_integer("1."), to_real("1."), to_logical("1."))\n  println(".1", "|", to_integer(".1"), to_real(".1"), to_logical(".1"))\n  println(".", "|", to_integer("."), to_real("."), to_logical("."))\n  println("-.5e2", "|", to_integer("-.5e2"), to_real("-.5e2"), to_logical("-.5e2"))\n  println("1e5", "|", to_integer("1e5"), to_real("1e5"), to_logical("1e5"))\n  println("1E5", "|", to_integer("1E5"), to_real("1E5"), to_logical("1E5"))\n  println("1d5", "|", to_integer("1d5"), to_real("1d5"), to_logical("1d5"))\n  println("1D-5", "|", to_integer("1D-5"), to_real("1D-5"), to_logical("1D-5"))\n  println("1e+5", "|", to_integer("1e+5"), to_real("1e+5"), to_logical("1e+5"))\n  println("1e", "|", to_integer("1e"), to_real("1e"), to_logical("1e"))\n  println("e5", "|", to_integer("e5"), to_real("e5"), to_logical("e5"))\n  println("1e5.5", "|", to_integer("1e5.5"), to_real("1e5.5"), to_logical("1e5.5"))\n  println("1.5.5", "|", to_integer("1.5.5"), to_real("1.5.5"), to_logical("1.5.5"))\n  println("inf", "|", to_integer("inf"), to_real("inf"), to_logical("inf"))\n  println("nan", "|", to_integer("nan"), to_real("nan"), to_logical("nan"))\n  println("NaN", "|", to_integer("NaN"), to_real("NaN"), to_logical("NaN"))\n  println("Infinity", "|", to_integer("Infinity"), to_real("Infinity"), to_logical("Infinity"))\n  println("1e308", "|", to_integer("1e308"), to_real("1e308"), to_logical("1e308"))\n  println("1e309", "|", to_integer("1e309"), to_real("1e309"), to_logical("1e309"))\n  println("-1e309", "|", to_integer("-1e309"), to_real("-1e309"), to_logical("-1e309"))\n  println("1e-320", "|", to_integer("1e-320"), to_real("1e-320"), to_logical("1e-320"))\n  println("1e-400", "|", to_integer("1e-400"), to_real("1e-400"), to_logical("1e-400"))\n  println("0.1", "|", to_integer("0.1"), to_real("0.1"), to_logical("0.1"))\n  println("123456789012345678901234567890", "|", to_integer("123456789012345678901234567890"), to_real("123456789012345678901234567890"), to_logical("123456789012345678901234567890"))\n  println("0.30000000000000004", "|", to_integer("0.30000000000000004"), to_real("0.30000000000000004"), to_logical("0.30000000000000004"))\n  println("t", "|", to_integer("t"), to_real("t"), to_logical("t"))\n  println("T", "|", to_integer("T"), to_real("T"), to_logical("T"))\n  println("F", "|", to_integer("F"), to_real("F"), to_logical("F"))\n  println(".t.", "|", to_integer(".t."), to_real(".t."), to_logical(".t."))\n  println(".F.", "|", to_integer(".F."), to_real(".F."), to_logical(".F."))\n  println("true", "|", to_integer("true"), to_real("true"), to_logical("true"))\n  println("TRUE", "|", to_integer("TRUE"), to_real("TRUE"), to_logical("TRUE"))\n  println(".true.", "|", to_integer(".true."), to_real(".true."), to_logical(".true."))\n  println(".FALSE.", "|", to_integer(".FALSE."), to_real(".FALSE."), to_logical(".FALSE."))\n  println("false", "|", to_integer("false"), to_real("false"), to_logical("false"))\n  println("tru", "|", to_integer("tru"), to_real("tru"), to_logical("tru"))\n  println("yes", "|", to_integer("yes"), to_real("yes"), to_logical("yes"))\n  println("1", "|", to_integer("1"), to_real("1"), to_logical("1"))\n  println("0", "|", to_integer("0"), to_real("0"), to_logical("0"))\n  println(".tr.", "|", to_integer(".tr."), to_real(".tr."), to_logical(".tr."))\n  println("\'5\'", "|", to_integer("\'5\'"), to_real("\'5\'"), to_logical("\'5\'"))\n  println(\'"5"\', "|", to_integer(\'"5"\'), to_real(\'"5"\'), to_logical(\'"5"\'))\n  println("\'t\'", "|", to_integer("\'t\'"), to_real("\'t\'"), to_logical("\'t\'"))\n  println("5 ", "|", to_integer("5 "), to_real("5 "), to_logical("5 "))\n  println(" t", "|", to_integer(" t"), to_real(" t"), to_logical(" t"))\n  println("t t", "|", to_integer("t t"), to_real("t t"), to_logical("t t"))\n  println("+5", "|", to_integer("+5"), to_real("+5"), to_logical("+5"))\n  println("-5", "|", to_integer("-5"), to_real("-5"), to_logical("-5"))\n  println("++5", "|", to_integer("++5"), to_real("++5"), to_logical("++5"))', 'conv1_default': '  string :: s = "x"\n  println(to_integer(s) ?? -1, to_real(s) ?? -1.5, to_logical(s) ?? true)\n  s = "12"\n  println(to_integer(s) ?? -1, (to_real(s) ?? 0.0) * 2.0, to_logical(s) ?? true)', 'conv1_present': '  println(present(to_integer("5")), present(to_real("q")), present(to_logical("T")))', 'conv1_store': '  int? :: a = to_integer("77")\n  real? :: b = to_real("x")\n  logical? :: c = to_logical("f")\n  println(a, b, c)\n  a = to_integer("")\n  println(a)', 'conv1_funcarg': '  println(f(to_integer("12")), f(to_integer("zz")))', 'conv1_loop_build': '  int :: i\n  int :: total = 0\n  do i = 1, 5\n    total = total + (to_integer(text(i * 11)) ?? 0)\n  end do\n  println(total)', 'conv1_concat': '  println("n=" + text(to_integer("8") ?? 0))', 'nan1_basic': '  real :: a = nan()\n  real :: b = infinity()\n  println(a, b, -b, isnan(a), isnan(b), isinf(b), isinf(-b), isinf(1.0), isnan(3), isinf(7))', 'nan1_real32': '  real32 :: a = 1.5\n  real32 :: b = nan()\n  real32 :: c = infinity()\n  println(isnan(a), isnan(b), isinf(c), b, c)', 'nan1_cmp': '  real :: a = nan()\n  println(a == a, a /= a, a < 1.0, a > 1.0, infinity() > 1.0e308, -infinity() < 0.0)', 'nan1_arith': '  real :: a = nan()\n  real :: b = infinity()\n  println(b - b, b * 0.0, a + 1.0, 0.0 * b, b + 1.0, b / b, 1.0 / b, b ** 2.0)', 'nan1_formats': '  println(fixed(nan(), 2), scientific(infinity(), 3, 9), general(-infinity(), 4), text(nan()), right(infinity(), 10))', 'nan1_minmax': '  real :: a = nan()\n  println(max(1.0, a), min(a, 1.0), max(a, 1.0), abs(a), abs(-infinity()))', 'nan1_in_cond': '  real :: a = nan()\n  if isnan(a) then\n    println("nan")\n  else\n    println("number")\n  end if', 'nan1_loop_guard': '  real :: x = 1.0\n  int :: i\n  do i = 1, 3\n    x = x / 0.5\n    if isinf(x) or isnan(x) then\n      exit\n    end if\n  end do\n  println(x, i)', 'text1_adjust': '  println("[" + adjustl("") + "]", "[" + adjustr("") + "]", len(adjustl("")), len(adjustr("")))\n  println("[" + adjustl(" ") + "]", "[" + adjustr(" ") + "]", len(adjustl(" ")), len(adjustr(" ")))\n  println("[" + adjustl("abc") + "]", "[" + adjustr("abc") + "]", len(adjustl("abc")), len(adjustr("abc")))\n  println("[" + adjustl("  abc") + "]", "[" + adjustr("  abc") + "]", len(adjustl("  abc")), len(adjustr("  abc")))\n  println("[" + adjustl("abc  ") + "]", "[" + adjustr("abc  ") + "]", len(adjustl("abc  ")), len(adjustr("abc  ")))\n  println("[" + adjustl("  abc  ") + "]", "[" + adjustr("  abc  ") + "]", len(adjustl("  abc  ")), len(adjustr("  abc  ")))\n  println("[" + adjustl("a b c") + "]", "[" + adjustr("a b c") + "]", len(adjustl("a b c")), len(adjustr("a b c")))\n  println("[" + adjustl("aaa") + "]", "[" + adjustr("aaa") + "]", len(adjustl("aaa")), len(adjustr("aaa")))\n  println("[" + adjustl("abcabcabc") + "]", "[" + adjustr("abcabcabc") + "]", len(adjustl("abcabcabc")), len(adjustr("abcabcabc")))\n  println("[" + adjustl("xyz") + "]", "[" + adjustr("xyz") + "]", len(adjustl("xyz")), len(adjustr("xyz")))\n  println("[" + adjustl("  ") + "]", "[" + adjustr("  ") + "]", len(adjustl("  ")), len(adjustr("  ")))', 'text1_scan': '  println(scan("", "b"), scan("", "ab ", true), scan("", ""), scan("", "z", false), verify("", "a"), verify("", "abc ", true), verify("", ""), verify("", "x", false))\n  println(scan(" ", "b"), scan(" ", "ab ", true), scan(" ", ""), scan(" ", "z", false), verify(" ", "a"), verify(" ", "abc ", true), verify(" ", ""), verify(" ", "x", false))\n  println(scan("abc", "b"), scan("abc", "ab ", true), scan("abc", ""), scan("abc", "z", false), verify("abc", "a"), verify("abc", "abc ", true), verify("abc", ""), verify("abc", "x", false))\n  println(scan("  abc", "b"), scan("  abc", "ab ", true), scan("  abc", ""), scan("  abc", "z", false), verify("  abc", "a"), verify("  abc", "abc ", true), verify("  abc", ""), verify("  abc", "x", false))\n  println(scan("abc  ", "b"), scan("abc  ", "ab ", true), scan("abc  ", ""), scan("abc  ", "z", false), verify("abc  ", "a"), verify("abc  ", "abc ", true), verify("abc  ", ""), verify("abc  ", "x", false))\n  println(scan("  abc  ", "b"), scan("  abc  ", "ab ", true), scan("  abc  ", ""), scan("  abc  ", "z", false), verify("  abc  ", "a"), verify("  abc  ", "abc ", true), verify("  abc  ", ""), verify("  abc  ", "x", false))\n  println(scan("a b c", "b"), scan("a b c", "ab ", true), scan("a b c", ""), scan("a b c", "z", false), verify("a b c", "a"), verify("a b c", "abc ", true), verify("a b c", ""), verify("a b c", "x", false))\n  println(scan("aaa", "b"), scan("aaa", "ab ", true), scan("aaa", ""), scan("aaa", "z", false), verify("aaa", "a"), verify("aaa", "abc ", true), verify("aaa", ""), verify("aaa", "x", false))\n  println(scan("abcabcabc", "b"), scan("abcabcabc", "ab ", true), scan("abcabcabc", ""), scan("abcabcabc", "z", false), verify("abcabcabc", "a"), verify("abcabcabc", "abc ", true), verify("abcabcabc", ""), verify("abcabcabc", "x", false))\n  println(scan("xyz", "b"), scan("xyz", "ab ", true), scan("xyz", ""), scan("xyz", "z", false), verify("xyz", "a"), verify("xyz", "abc ", true), verify("xyz", ""), verify("xyz", "x", false))\n  println(scan("  ", "b"), scan("  ", "ab ", true), scan("  ", ""), scan("  ", "z", false), verify("  ", "a"), verify("  ", "abc ", true), verify("  ", ""), verify("  ", "x", false))', 'text1_replace': '  println("[" + replace("", "a", "XY") + "]", "[" + replace("", "abc", "") + "]", "[" + replace("", " ", "_") + "]", "[" + replace("", "aa", "b") + "]")\n  println("[" + replace(" ", "a", "XY") + "]", "[" + replace(" ", "abc", "") + "]", "[" + replace(" ", " ", "_") + "]", "[" + replace(" ", "aa", "b") + "]")\n  println("[" + replace("abc", "a", "XY") + "]", "[" + replace("abc", "abc", "") + "]", "[" + replace("abc", " ", "_") + "]", "[" + replace("abc", "aa", "b") + "]")\n  println("[" + replace("  abc", "a", "XY") + "]", "[" + replace("  abc", "abc", "") + "]", "[" + replace("  abc", " ", "_") + "]", "[" + replace("  abc", "aa", "b") + "]")\n  println("[" + replace("abc  ", "a", "XY") + "]", "[" + replace("abc  ", "abc", "") + "]", "[" + replace("abc  ", " ", "_") + "]", "[" + replace("abc  ", "aa", "b") + "]")\n  println("[" + replace("  abc  ", "a", "XY") + "]", "[" + replace("  abc  ", "abc", "") + "]", "[" + replace("  abc  ", " ", "_") + "]", "[" + replace("  abc  ", "aa", "b") + "]")\n  println("[" + replace("a b c", "a", "XY") + "]", "[" + replace("a b c", "abc", "") + "]", "[" + replace("a b c", " ", "_") + "]", "[" + replace("a b c", "aa", "b") + "]")\n  println("[" + replace("aaa", "a", "XY") + "]", "[" + replace("aaa", "abc", "") + "]", "[" + replace("aaa", " ", "_") + "]", "[" + replace("aaa", "aa", "b") + "]")\n  println("[" + replace("abcabcabc", "a", "XY") + "]", "[" + replace("abcabcabc", "abc", "") + "]", "[" + replace("abcabcabc", " ", "_") + "]", "[" + replace("abcabcabc", "aa", "b") + "]")\n  println("[" + replace("xyz", "a", "XY") + "]", "[" + replace("xyz", "abc", "") + "]", "[" + replace("xyz", " ", "_") + "]", "[" + replace("xyz", "aa", "b") + "]")\n  println("[" + replace("  ", "a", "XY") + "]", "[" + replace("  ", "abc", "") + "]", "[" + replace("  ", " ", "_") + "]", "[" + replace("  ", "aa", "b") + "]")', 'text1_iachar': '  println(iachar("a"), iachar(" "), iachar("~"), iachar("0"), iachar("A") + 1)', 'text1_replace_vars': '  string :: s = "a-b-c"\n  string :: t = replace(s, "-", "--")\n  s = replace(t, "--", "-")\n  println(t, s, len(t))', 'text1_loop_leak': '  string :: s = "  hello world  "\n  int :: i\n  do i = 1, 3\n    s = adjustr(replace(s, "o", "00"))\n  end do\n  println("[" + s + "]")', 'norm1_small': '  real[3] :: v = [3.0, 4.0, 12.0]\n  println(norm2(v))', 'norm1_tenths': '  real[10] :: v = [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0]\n  println(norm2(v))', 'norm1_cancel': '  real[4] :: v = [1.0e8, 1.0, 1.0e-8, 1.0e8]\n  println(norm2(v), norm2(v) * norm2(v))', 'norm1_empty': '  real[0] :: e\n  println(norm2(e))', 'norm1_matrix': '  real[2, 3] :: m = reshape([1.0, 2.0, 3.0, 4.0, 5.0, 6.0], [2, 3])\n  println(norm2(m))', 'norm1_section': '  real[6] :: v = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]\n  println(norm2(v[2:4]), norm2(v[1:6:2]))', 'norm1_expr': '  real[3] :: v = [1.0, 2.0, 2.0]\n  println(norm2(v * 2.0), norm2(v + v), norm2([3.0, 4.0]))', 'norm1_overflow': '  real[3] :: v = [1.0e154, 1.0e154, 1.0e154]\n  println(norm2(v))', 'norm1_overflow2': '  real[2] :: v = [1.0e154, 1.0e154]\n  println(norm2(v))', 'norm1_huge': '  real[3] :: v = [1.0e200, 1.0, 2.0]\n  println(norm2(v))', 'norm1_inf': '  real[2] :: v = [infinity(), 1.0]\n  println(norm2(v))', 'norm1_nan': '  real[2] :: v = [nan(), 1.0]\n  println(norm2(v))', 'norm1_spread': '  real[8] :: v = [1.0e16, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0e16]\n  println(norm2(v))', 'norm1_loop': '  real[4] :: v = [1.0, 2.0, 3.0, 4.0]\n  real :: t = 0.0\n  int :: i\n  do i = 1, 1000\n    t = t + norm2(v) / real(i)\n  end do\n  println(t)', 'norm1_rand0': '  real[11] :: v = [3.948234964231735e-55, 8.212742919913083e-49, -5.827880059033551e+55, 3.7495658441984883e-07, -6.985542357461894e-51, -59110506078.98916, 9.474497007074874e+19, 5.771029486174987e-11, 9.762551055929201e-56, 2.8960928633167627e-43, 57091368964.67344]\n  println(norm2(v))', 'norm1_rand1': '  real[27] :: v = [1030557124435.9136, 3723975427.2573123, 5.643682931333866e+18, 49641449.51134918, -0.07772287749808071, -3.615823559445663e-30, 6.989944337295713e-30, 5744237.10258671, -8.751374955734289e+32, -2.8793776489018654e-52, 5.119328306475491e-40, -15.198453466050477, -3.920725704743767e+23, 7645708662128.131, -3.401223621911955e-17, -0.005798952042824922, 8.399677805125414e+59, -4.7409833741964453e+24, 6.066942759721971e+27, -6.471288545276687e+26, -2.8459553209414923e-12, -0.002256292805558857, -1.6804837890654457e-47, -5.89544193313104e+36, -1.2934022201868423e-30, -3.909497031332271e+50, -8.058130120013862e-05]\n  println(norm2(v))', 'norm1_rand2': '  real[13] :: v = [-8.833838264415126e+43, -8.639844696985152e-26, -9.86467081001186e+26, -9.577312039639913e-42, 1.7621772849037035e-32, 1.206305984379885e+44, 2.627466192985379e-61, 4.1894650112532795e-14, -9.530979255250953e+27, 4.566437222028747e+50, -3.980696305556508e-11, 4.815228181651948e-10, 1.9060953756680786e-35]\n  println(norm2(v))', 'norm1_wide0': '  real[180] :: v = [1.0809144757162776e+89, 2.59373468630099e-22, 5.451299868717616e-75, 1.019444391112362e+52, 12040.601915720064, 1.123351446296266e-144, 0.007016191168008223, 5.2895431527205944e-14, 3.888524429931936e+89, 1.2021165466988825e+107, 2.740006017407876e-06, 3.609719063222704e-131, 1.114177153105265e-19, 1.5606901711567876e+96, 1853744.515760689, 4.4142880093513394e-139, 3.7607740270274317e-126, 1.2034305726624215e-54, 6523284.2950245915, 1.517102109060063e+80, 2.426306109244239e-35, 1.0637331082283478e+91, 4.1921799371125115e+112, 2.2588172229496027e+37, 2.5620033844443344e+100, 7.290960742301834e-112, 7.853824727874692, 6.29669232900554e+98, 2.0940471370932082e-100, 3.030734419142041e+71, 4.195340508107589e-131, 3.54334362404398e+37, 1.350474904583551e-102, 1.1019670415625387e+38, 1.9247287871963294e+100, 2.5831485271028625e-73, 2.851808140126528e+132, 3.895095413892596e+31, 68909.18089036373, 3.5719858277624893e-37, 1.1036188869753095e-96, 1.1516902680848385e+45, 4.7023213380373775e+58, 7.892083695626855e-36, 2.749868918230101e+90, 3.2865712510115027e+85, 1.5149413095593118e+45, 1.3718335201808118e+147, 2.576499835010388e+20, 2.6814140214943415e+61, 4.374652998400835e-119, 70940587181640.72, 3.974446686565501e-30, 5.5515165477629655e-37, 2.489735773078639e-38, 1.0604437814755625e-40, 9.774514269623388e-127, 2.0706194393554158e-97, 1.9210417897778703e+144, 5.408026558397636e+100, 4.209692276174639e-56, 3.223968442719478e+117, 4.489218303188379e+53, 1.6205880507661763e+75, 9.399613830720878e-144, 1.7240670204113173e-62, 2.137359910862222e-18, 1.2274716706318143e-39, 1.1916199342810126e-110, 8.3096018313766525e+37, 8.36849496685977e-145, 6.575713924758807e+22, 3.5190405041375074e-119, 36809098845042.266, 3.5535251032214954e+28, 8.014411394201401e-111, 7.114786923091821e+40, 1.4795823574067654e-102, 2.005822900399191e+137, 2.1608472026876138e+67, 1.4455715726505042e-122, 6.940122263311191e-108, 1.7748401127765145e+90, 1.1800661334446855e+99, 1.653219114584566e-148, 1.2571813348366495e+101, 1.0086320820017867e-43, 2.944931920311986e+27, 6.605573410388023e+137, 8.281319944086357, 2.1531254711611477e+127, 1.1258749726521374e-135, 1.373966126531452e-26, 6.631394354003416e-103, 1.486506125939969e+88, 1.7850844070419278e+37, 1.312136035055122e+139, 1.305345058089146e-24, 1.0608210657379592e+36, 7.514383010120391e+48, 5.613097507241507e+99, 642969.6576143708, 2.4643737215912444e-59, 1.655188464392724e+123, 0.0003536650757559043, 1.3987182331107408e-149, 4.165098720489198e-17, 4.441663299926e-08, 2.408848163139057e+50, 4.770210040937984e-82, 7.219987726835039e-71, 3.901350920291905e-140, 1.3037771860851647e+123, 2.4671183493398564e+63, 2.732208859837877e-70, 1.6498646959683589e-69, 3.193116147917257e+58, 1.1369665063190099e+92, 9.383125017875561e+148, 4.846636211661408e+46, 7.857115912283389e+124, 1.1206733641870748e+120, 1.8559502701571102e-99, 2.810734455681655e-79, 5.289083353222271e-89, 2.8003467007935172e+79, 2.8072602042240547e-92, 3.763957455802807e-50, 1.1579286345209268e-34, 4.04789030112089e+43, 2.82493454388985e+54, 473734024439847.8, 5.513120875414657e+107, 1.0374432608733758e-149, 9.520415079165541e-17, 2.5792363865928368e-79, 1.163014142746856e-56, 6.225709146814346e-31, 1.1497312511289016e-127, 8.269077794716895e-99, 5.928776414919488e-144, 9.747258818035943e+39, 5.206938307857842e-45, 2.0586616852600195e+65, 3.8604446841973967e-140, 5.056875736988324e+46, 8.344394774883929e+63, 2.9162114084632994e-138, 1.3338781039086723e+30, 5.983349538409364e-90, 9.155646767272518e+101, 8.181904051489213e+53, 4.15759998323406e+115, 3.2600940986046613e+68, 1.872378090765825e-118, 3.0988070291779455e-89, 1.1753105270687528e-141, 1.052784306937641e+130, 5.7947613528255315e+44, 8.297104504957852e+79, 6.140720722928026e-63, 6.348556131877486e-111, 5.941034638659981e+81, 8.044120902387681e-61, 2.1625691661751663e-21, 9.368641686523928e-44, 7.800108026762126e-65, 2.351019680455366e+82, 6.147765072437738e-53, 6.39057515364322e+34, 2.422883418926912e+111, 4.263353778574714e+78, 1.02508722343996e-25, 67105222.98319316, 1.7331839789991967e-44, 8.064747648978771e-137, 5.53754215414038e-85, 2.048065812284098e+104, 1.0178468480695166e+101, 1.593778896320337e-17]\n  println(norm2(v))', 'bound1_vec': '  real[5] :: v = [1.0, 2.0, 3.0, 4.0, 5.0]\n  println(lbound(v), ubound(v), lbound(v, 1), ubound(v, 1))', 'bound1_mat': '  int[2, 3] :: m = reshape([1, 2, 3, 4, 5, 6], [2, 3])\n  println(lbound(m), ubound(m), ubound(m, 2), ubound(m, 1), lbound(m, 2))', 'bound1_cube': '  real[2, 3, 4] :: c\n  println(ubound(c), lbound(c), ubound(c, 3))\n  int[3] :: u = ubound(c)\n  println(u[1] * u[2] * u[3], sum(ubound(c)))', 'bound1_section': '  real[6] :: v = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]\n  println(ubound(v[2:4]), ubound(v[1:6:2]))', 'bound1_alloc': '  allocatable real[] :: a\n  allocate a[7]\n  println(ubound(a), lbound(a), ubound(a, 1))\n  allocate a[3]\n  println(ubound(a))', 'bound1_loop': '  real[4] :: v = [1.0, 2.0, 3.0, 4.0]\n  int :: i\n  do i = lbound(v, 1), ubound(v, 1)\n    println(v[i])\n  end do', 'loc1_vec_int': '  int[6] :: v = [3, 1, 4, 1, 5, 9]\n  println(findloc(v, 1), findloc(v, 9), findloc(v, 7), findloc(v, 3), maxloc(v), minloc(v))', 'loc1_vec_real': '  real[5] :: v = [2.5, 0.5, 2.5, -1.0, 0.5]\n  println(findloc(v, 2.5), findloc(v, 0.5), findloc(v, 9.0), maxloc(v), minloc(v))', 'loc1_vec_logical': '  logical[4] :: v = [false, true, false, true]\n  println(findloc(v, true), findloc(v, false))', 'loc1_mat': '  int[2, 3] :: m = reshape([5, 1, 9, 2, 9, 0], [2, 3])\n  println(maxloc(m), minloc(m), findloc(m, 9), findloc(m, 2), findloc(m, 7))', 'loc1_mat_real': '  real[3, 2] :: m = reshape([1.5, 2.5, 0.5, 4.5, 4.5, 3.5], [3, 2])\n  println(maxloc(m), minloc(m), findloc(m, 4.5), findloc(m, 0.5), findloc(m, 8.0))', 'loc1_cube': '  int[2, 2, 3] :: c = reshape([1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12], [2, 2, 3])\n  println(maxloc(c), minloc(c), findloc(c, 7), findloc(c, 12), findloc(c, 99))\n  int[3] :: p = findloc(c, 6)\n  println(p[1] + p[2] * 10 + p[3] * 100)', 'loc1_use_result': '  real[2, 3] :: m = reshape([1.0, 2.0, 3.0, 9.0, 5.0, 6.0], [2, 3])\n  int[2] :: at = maxloc(m)\n  println(m[at[1], at[2]], at)', 'loc1_section': '  int[6] :: v = [3, 1, 4, 1, 5, 9]\n  println(findloc(v[2:5], 1), maxloc(v[1:6:2]), findloc(v[3:6], 9))', 'loc1_expr': '  int[4] :: v = [1, 2, 3, 4]\n  println(findloc(v * 2, 6), maxloc(v + v), findloc(v, 2 + 2))', 'loc1_nan': '  real[3] :: v = [1.0, nan(), 3.0]\n  println(findloc(v, nan()), maxloc(v), minloc(v), findloc(v, 3.0))', 'loc1_empty': '  real[0] :: v\n  println(findloc(v, 1.0))', 'loc1_empty_mat': '  real[0, 3] :: v\n  println(findloc(v, 1.0), maxloc(v))', 'loc1_loop': '  int[5] :: v = [5, 4, 3, 2, 1]\n  int :: i\n  int :: t = 0\n  do i = 1, 5\n    t = t + findloc(v, i) * i\n  end do\n  println(t)', 'pack1_pack_vec': '  int[6] :: v = [3, 1, 4, 1, 5, 9]\n  println(pack(v, v > 2), pack(v, v > 100), pack(v, v == 1), size(pack(v, v > 3)))', 'pack1_pack_real': '  real[4] :: v = [1.5, -2.5, 3.5, -4.5]\n  println(pack(v, v < 0.0), sum(pack(v, v > 0.0)))', 'pack1_pack_mat': '  int[2, 3] :: m = reshape([1, 2, 3, 4, 5, 6], [2, 3])\n  println(pack(m, m > 2), pack(m, m == 99))', 'pack1_pack_cube': '  int[2, 2, 2] :: c = reshape([1, 2, 3, 4, 5, 6, 7, 8], [2, 2, 2])\n  println(pack(c, c > 5))', 'pack1_pack_scalar_mask': '  int[3] :: v = [1, 2, 3]\n  println(pack(v, true), pack(v, false), size(pack(v, false)))', 'pack1_pack_logical': '  logical[4] :: v = [true, false, true, false]\n  println(pack(v, v))', 'pack1_pack_mask_shape': '  int[3] :: v = [1, 2, 3]\n  logical[2] :: m = [true, false]\n  println(pack(v, m))', 'pack1_pack_mask_shape2': '  int[2, 3] :: v = reshape([1, 2, 3, 4, 5, 6], [2, 3])\n  logical[3, 2] :: m\n  println(pack(v, m))', 'pack1_pack_section': '  int[6] :: v = [3, 1, 4, 1, 5, 9]\n  println(pack(v[2:5], v[2:5] > 1), pack(v[1:6:2], [true, false, true]))', 'pack1_pack_loop': '  int[5] :: v = [5, 4, 3, 2, 1]\n  int :: i\n  int :: t = 0\n  do i = 1, 4\n    t = t + sum(pack(v, v > i))\n  end do\n  println(t)', 'pack1_spread_scalar': '  println(spread(7, 1, 4), spread(2.5, 1, 0), spread(true, 1, 2))', 'pack1_spread_vec': '  int[3] :: v = [1, 2, 3]\n  println(spread(v, 1, 2))\n  println(spread(v, 2, 2))\n  println(shape(spread(v, 1, 4)), shape(spread(v, 2, 4)))', 'pack1_spread_mat': '  int[2, 3] :: m = reshape([1, 2, 3, 4, 5, 6], [2, 3])\n  println(spread(m, 1, 2))\n  println(spread(m, 2, 2))\n  println(spread(m, 3, 2))\n  println(shape(spread(m, 1, 2)), shape(spread(m, 2, 4)), shape(spread(m, 3, 1)))', 'pack1_spread_real': '  real[2] :: v = [1.5, 2.5]\n  println(spread(v, 2, 3), sum(spread(v, 1, 3)))', 'pack1_spread_zero': '  int[3] :: v = [1, 2, 3]\n  println(shape(spread(v, 1, 0)), size(spread(v, 2, 0)))', 'pack1_spread_bad_dim': '  println(spread([1, 2], 4, 2))', 'pack1_spread_bad_scalar_dim': '  println(spread(5, 2, 2))', 'pack1_spread_neg': '  println(spread([1, 2], 1, -1))', 'pack1_spread_var': '  int :: d = 2\n  int :: n = 3\n  println(spread([1, 2], d, n))', 'pack1_spread_expr': '  int[2] :: v = [1, 2]\n  println(spread(v * 10, 1, 2) + spread(v, 1, 2))', 'pack1_outer_product': '  real[3] :: a = [1.0, 2.0, 3.0]\n  real[2] :: b = [10.0, 20.0]\n  println(spread(a, 2, 2) * spread(b, 1, 3))', 'bits1_shift_neg': '  int :: n = -1\n  println(shiftl(1, n))', 'bits1_ishft_big': '  int :: n = 65\n  println(ishft(1, n))', 'bits1_pos_big32': '  int32 :: a = 3\n  println(btest(a, 32))', 'bits1_len_big': '  println(ibits(5, 3, 62))', 'conv1_into_plain_null': '  int :: a = to_integer("five")\n  println(a)', 'text1_iachar_two': '  println(iachar("ab"))', 'text1_replace_empty': '  println(replace("abc", "", "x"))', 'nan1_int_of_nan': '  println(int(nan()))', 'special_cos_inf': '  println(cos(infinity()))', 'special_sin_neginf': '  println(sin(-infinity()))', 'special_real32_inf': '  real32 :: a = infinity()\n  println(cos(a), sqrt(a), log(a), atanh(a))', 'special_real32_neginf': '  real32 :: a = -infinity()\n  println(sqrt(a), log(a), atanh(a), exp(a))', 'special_mod_inf': '  println(mod(infinity(), 2.0))', 'special_mod_inf_nan': '  println(mod(infinity(), nan()), mod(5.0, infinity()))', 'special_modulo_inf': '  println(modulo(infinity(), 2.0))', 'special_modulo_huge': '  println(modulo(1.0e308, 1.0e-308))', 'special_modulo_nan': '  println(modulo(2.0, infinity()), modulo(nan(), 1.0))'}
FUNC_REFUSED = [('  println(to_integer(5))', 'to_integer(): needs a string, got int'), ('  println(isnan("a"))', 'isnan(): needs numbers, got string'), ('  println(nan(1.0))', 'nan() takes 0 arguments, got 1'), ('  println(scan("abcb", "b", back = true))', 'a named argument of scan()'), ('  real32[3] :: v = [1.0, 2.0, 3.0]\n  println(norm2(v))', 'norm2() of anything but one array of reals'), ('  real[3] :: v\n  int :: d = 1\n  println(ubound(v, d))', 'dimension that is not a literal'), ('  int[3] :: v = [1, 2, 3]\n  println(findloc(v, 2.0))', 'findloc() of anything but an array and one value of the same sort'), ('  println(spread([1, 2], 1, [1, 2]))', 'spread() of anything but'), ('  int :: x = 5\n  println(ishft(x, 1.5))', 'whole numbers'), ('  println(to_integer(5) ?? 1, to_real("2") ?? 0.0)', 'to_integer(): needs a string, got int')]
STRING_DEFS = 'function twice(string :: s) -> string\n  return s + s\nend function\nfunction first(string :: s) -> string\n  if len(s) == 0 then\n    return "(empty)"\n  end if\n  return s[1]\nend function\nfunction rev(string :: s) -> string\n  if len(s) <= 1 then\n    return s\n  end if\n  return rev(s[2:]) + s[1]\nend function\nfunction nothing(string :: s) -> string\n  if len(s) > 3 then\n    return s\n  end if\nend function\nsubroutine app(inout string :: s, string :: t)\n  @s = s + t\nend subroutine\nfunction shout(string :: s) -> string\n  return upper(s) + "!"\nend function\n'
STRING_CASES = {'concat_loop': '  string :: s = ""\n  int :: i\n  do i = 1, 50\n    s = s + "ab"\n  end do\n  println(s, len(s))', 'compare': '  println("a" < "b", "b" < "a", "ab" < "abc", "abc" <= "abc", "B" < "a", "" < "a", "a" == "a ", "a" /= "b", "z" >= "a", "x" > "x")', 'index0': '  string :: s = "abc"\n  println(s[0])', 'index4': '  string :: s = "abc"\n  println(s[4])', 'index_neg': '  string :: s = "abc"\n  int :: i = -1\n  println(s[i])', 'part_ok': '  string :: s = "abcdef"\n  println(s[2:4], s[:2], s[5:], s[1:6], s[3:2], s[7:6], s[:0], s[:])', 'part_hi': '  string :: s = "abc"\n  println(s[2:9])', 'part_lo': '  string :: s = "abc"\n  println(s[0:2])', 'part_rev': '  string :: s = "abc"\n  println(s[3:1])', 'part_empty_str': '  string :: s = ""\n  println(s[1:0], len(s[:]))\n  println(s[1])', 'repeat': '  println(repeat("ab", 3), repeat("x", 0), repeat("", 5) + "|")', 'repeat_neg': '  int :: n = -2\n  println(repeat("a", n))', 'funcs': '  println(twice("ab"), first("xyz"), first(""), rev("hello"), shout("a" + "b"))', 'funcs_nested': '  println(twice(twice(twice("a"))), rev(rev("abc")), first(twice("q")))', 'nothing': '  println(nothing("abcd"))\n  println(nothing("a"))', 'inout': '  string :: s = "a"\n  int :: i\n  do i = 1, 3\n    call app(@s, s)\n  end do\n  println(s)', 'inout_other': '  string :: s = "a"\n  string :: t = "b"\n  call app(@s, t)\n  call app(@t, "zz")\n  println(s, t)', 'if_elif': '  string :: s = "hello"\n  if upper(s) == "X" then\n    println(1)\n  else if contains(s, "ell") and len(s) > 2 then\n    println(2)\n  else\n    println(3)\n  end if', 'while_temp': '  string :: s = ""\n  do while len(s + "x") < 6\n    s = s + "y"\n  end do\n  println(s)', 'exit_loop': '  string :: s = ""\n  int :: i\n  do i = 1, 10\n    s = s + "a"\n    if len(s) == 3 then\n      exit\n    end if\n  end do\n  println(s, i)', 'cycle_loop': '  string :: s = ""\n  int :: i\n  do i = 1, 5\n    if mod(i, 2) == 0 then\n      cycle\n    end if\n    s = s + upper("ab")\n  end do\n  println(s)', 'quotes': '  println(\'say "hi"\', "100%", "%d %s", "it\'s")', 'empty_print': '  println("", "", "a")\n  println()', 'print_mix': '  string :: s = "s"\n  println(1, s, 2.5, true, s + s, len(s))', 'decl_loop': '  int :: i\n  do i = 1, 2\n    string :: s = "a"\n    println(s)\n  end do', 'index_fn': '  println(index("abcabc", "c"), index("abcabc", "c", true), index("abc", ""), index("abc", "", true), index("", ""), index("", "a"), index("ab", "abc"))', 'starts': '  println(starts_with("abc", ""), ends_with("abc", ""), starts_with("ab", "abc"), ends_with("ab", "abc"), contains("", ""), contains("abc", "bc"))', 'trim_ws': '  println("[" + trim("  a b  ") + "]", len_trim("   "), len(trim("   ")), "[" + trim("") + "]")', 'upper_lower': '  println(upper("aBc 1-z"), lower("AbC 1-Z"))', 'swap_via_tmp': '  string :: a = "x"\n  string :: b = "y"\n  string :: t = a\n  a = b\n  b = t\n  println(a, b)', 'self_assign': '  string :: s = "abc"\n  s = s\n  s = s[2:3] + s[1]\n  s = s + s\n  println(s)', 'int_in_text': '  string :: s = "a"\n  s = 5', 'cmp_mixed': '  println("a" == 1)', 'long': '  string :: s = repeat("abcdefghij", 10000)\n  println(len(s), s[99999:], index(s, "j", true))'}


FORMAT_CASES = {'grid': '  real[14] :: xs = [0.0, -0.0, 1.0, -1.0, 0.5, 0.125, 2.5, 12345.678, -0.04, 99999.5, 1.0e-5, 123456789.0, 1.0e22, 0.999]\n  int :: i\n  int :: d\n  int :: w\n  do i = 1, 14\n    do d = 0, 5\n      do w = 0, 14, 7\n        println(fixed(xs[i], d, w), scientific(xs[i], d, w), scientific(xs[i], d + 1, w, "fortran"), general(xs[i], d + 1, w), general(xs[i], d + 1, w, "fortran"))\n      end do\n      println(fixed(xs[i], d), scientific(xs[i], d), general(xs[i], d + 1))\n    end do\n  end do', 'text_kinds': '  int32 :: a = 7\n  real32 :: r = 0.1\n  println(text(a), text(r), text(1.0e22), text(1.0e-7), text(false), text(-5), text(""))', 'pad_cases': '  println("[" + right(5, 0) + "]", "[" + left(5, 0) + "]", "[" + right("ab", 5, "*") + "]", "[" + left("ab", 5, "*") + "]", "[" + right(true, 8) + "]", "[" + right(2.5, 2) + "]", "[" + right(-5, 4, "0") + "]", "[" + right(+5, 4, "0") + "]", "[" + left(-5, 4, "0") + "]", "[" + right("-ab", 6, "0") + "]")', 'width_neg': '  int :: w = -1\n  println(right(1, w))', 'width_neg_left': '  int :: w = -3\n  println(left("a", w))', 'fill_long': '  println(right(1, 4, "ab"))', 'fill_empty': '  println(left(1, 4, ""))', 'fixed_neg_dec': '  int :: d = -1\n  println(fixed(1.5, d))', 'fixed_neg_w': '  int :: w = -1\n  println(fixed(1.5, 2, w))', 'sci_neg': '  int :: d = -1\n  println(scientific(1.5, d))', 'sci_fortran_0': '  println(scientific(1.5, 0, 8, "fortran"))', 'gen_zero_digits': '  println(general(1.5, 0))', 'gen_neg_digits': '  int :: d = -2\n  println(general(1.5, d))', 'gen_fortran_stars': '  println(general(123456.0, 3, 6, "fortran"), general(0.001, 3, 5, "fortran"), general(1.0e150, 3, 12, "fortran"), general(1.0e-150, 3, 12, "fortran"))', 'specials': '  real :: z = 0.0\n  real :: inf = 1.0 / z\n  real :: nan = z / z\n  println(fixed(inf, 2), fixed(-inf, 2, 12), fixed(nan, 2, 2), scientific(inf, 3, 5), general(nan, 3, 4), general(-inf, 3, 3, "fortran"), text(inf), text(nan), right(inf, 4))', 'int_args': '  int :: n = 12345\n  int32 :: m = 67\n  println(fixed(n, 2), fixed(m, 1, 8), scientific(n, 2), general(m, 3), scientific(m, 2, 10, "fortran"))', 'real32_args': '  real32 :: r = 0.1\n  println(fixed(r, 9), scientific(r, 9), general(r, 9), text(r), right(r, 12))', 'in_loop': '  string :: line = ""\n  int :: i\n  do i = 1, 5\n    line = line + right(i * i, 4) + " " + fixed(i / 3.0, 2, 6) + "|"\n  end do\n  println(line)', 'table': '  int :: i\n  do i = 1, 4\n    println(left("row" + text(i), 8) + right(fixed(i * 1.5, 1), 6) + tf(mod(i, 2) == 0))\n  end do'}


FAILING = {
    "too few subscripts": "  int[2, 3] :: m\n  println(m[1])",
    "too many subscripts": "  int[3] :: m\n  m[1, 2] = 0",
    "too few subscripts, array not allocated": "  allocatable int[,] :: m\n  println(m[1])",
    'array function: reshape_bad': '  int[6] :: v = [1, 2, 3, 4, 5, 6]\n  println(reshape(v, [4, 2]))',
    'array function: reshape_neg': '  int[6] :: v = [1, 2, 3, 4, 5, 6]\n  int :: n = -2\n  println(reshape(v, [n, 3]))',
    'array function: merge_shape': '  int[3] :: a = 1\n  int[2] :: b = 2\n  logical :: m = true\n  println(merge(a, b, m))',
    'array function: merge_shape2': '  int[3] :: a = 1\n  logical[2] :: m\n  println(merge(a, 0, m))',
    'array function: maxloc_empty': '  int[0] :: a\n  println(maxloc(a))',
    'array function: cshift_dim': '  int[2, 3] :: m = [1, 2, 3; 4, 5, 6]\n  println(cshift(m, 1, 3))',
    'array function: merge of three shapes': '  int[5] :: a = 1\n  int[3] :: b = 2\n  logical[2] :: m\n  println(merge(a, b, m))',

    "section: index below the range": "  int[6] :: a\n  println(a[0:3])",
    "section: end beyond the range": "  int[6] :: a\n  println(a[3:7])",
    "section: with a step, out of range": "  int[6] :: a\n  println(a[1:9:2])",
    "section: zero step": "  int[6] :: a\n  println(a[1:4:0])",
    "section: negative step without both ends": "  int[6] :: a\n  println(a[3::-1])",
    "section: out of range in the second dimension": "  int[2, 3] :: m\n  println(m[1, 2:5:2])",
    "section: out of range in the first dimension": "  int[2, 3] :: m\n  println(m[1:3, 1])",
    "section: whole number subscript out of range": "  int[2, 3] :: m\n  println(m[3, 1:2])",
    "section: evaluated left to right": "  int[4] :: a\n  int :: k = 0\n  println(a[1 / k:2])",
    "section: end evaluated after the start": "  int[4] :: a\n  println(a[7:1 / 0])",
    "section: of an unallocated array": "  allocatable int[] :: a\n  println(a[1:2])",
    "section: assigned to an unallocated array": "  allocatable int[] :: a\n  a[1:2] = 1",
    "section assigned a value of the wrong length": "  int[6] :: a\n  a[2:4] = [1, 2]",
    "section assigned a value of the wrong rank": "  int[2, 2] :: m\n  m[:, 1] = [1, 2, 3]",
    "section target checked before the value": "  int[6] :: a\n  a[7:8] = 1 / 0",
    "section value evaluated before the shapes are compared": "  int[6] :: a\n  a[2:4] = [1 / 0]",
    "section assigned into int32 too large": "  int32[3] :: a\n  int :: big = 5000000000\n  a[1:2] = big",
    "section of an array of real32 too large": "  real[2] :: big = 1.0e39\n  real32[4] :: a\n  a[1:2] = big",
    "unallocated: print": "  allocatable int[] :: a\n  println(a)",
    "unallocated: size": "  allocatable int[] :: a\n  println(size(a))",
    "unallocated: element read": "  allocatable int[] :: a\n  println(a[1 / 0])",
    "unallocated: element write checked before the value": "  allocatable int[] :: a\n  a[1] = 1 / 0",
    "unallocated: scalar assigned": "  allocatable int[] :: a\n  a = 5",
    "unallocated: in an operation": "  allocatable int[] :: a\n  int[2] :: f = 1\n  println(f + a)",
    "unallocated: copied": "  allocatable int[] :: a\n  int[3] :: f\n  f = a",
    "the value is evaluated before the shape is replaced": "  allocatable int[] :: a\n  a = [1 / 0]",
    "allocated twice": "  allocatable int[] :: a\n  allocate a[2]\n  allocate a[3]",
    "allocated twice, extent not evaluated": "  allocatable int[] :: a\n  allocate a[2]\n  allocate a[1 / 0]",
    "deallocated when not allocated": "  allocatable int[] :: a\n  deallocate a",
    "negative extent": "  allocatable int[] :: a\n  int :: n = -1\n  allocate a[n]",
    "extent that is not a whole number": "  allocatable int[] :: a\n  allocate a[2.5]",
    "index beyond the allocated size": "  allocatable int[] :: a\n  allocate a[3]\n  a[4] = 1",
    "int32 narrowing into an allocatable": "  allocatable int32[] :: a\n  int :: big = 5000000000\n  a = [big]",
    "declared twice (a loop)": "  int :: i\n  do i = 1, 2\n    int :: x = 1\n  end do",
    "dot_product shapes": "  real[3] :: a = 1.0\n  real[2] :: b = 1.0\n  println(dot_product(a, b))",
    "matmul inner dimensions": "  real[2, 3] :: a = 1.0\n  real[2, 3] :: b = 1.0\n  println(matmul(a, b))",
    "int matmul overflow": "  int[1, 1] :: a = 9223372036854775807\n  int[1, 1] :: b = 2\n  println(matmul(a, b))",
    "int dot_product overflow": "  int[2] :: a = 9223372036854775807\n  println(dot_product(a, a))",
    "index too large": "  int[3] :: a\n  println(a[4])",
    "index too small": "  int[3] :: a\n  int :: i = 0\n  println(a[i])",
    "matrix row index": "  real[2, 3] :: m\n  println(m[3, 1])",
    "matrix column index": "  real[2, 3] :: m\n  println(m[1, 4])",
    "an element written out of range": "  int[3] :: a\n  a[0] = 1",
    "the target is checked before the value": "  int[3] :: a\n  a[9] = 1 / 0",
    "shape mismatch in an operation": "  int[3] :: a = 1\n  int[2] :: b = 1\n  println(a + b)",
    "shape mismatch the other way": "  int[2] :: a = 1\n  int[3] :: b = 1\n  println(a + b)",
    "shape mismatch in an assignment": "  int[3] :: a\n  int[2] :: b\n  a = b",
    "initializer shape": "  int[3] :: a = [1, 2]",
    "negative extent": "  int :: n = -2\n  int[n] :: a",
    "int32 overflow": "  int32 :: n = 2147483647\n  n = n + 1",
    "int32 narrowing": "  int :: big = 5000000000\n  int32 :: n = big",
    "int32 array narrowing": "  int :: big = 5000000000\n  int32[2] :: a = big",
    "sum overflow": "  int[2] :: a = 9223372036854775807\n  println(sum(a))",
    "maxval of nothing": "  int[0] :: a\n  println(maxval(a))",
    "an error inside an array operation": "  int[3] :: a = 9223372036854775807\n  println(a + 1)",
    "sqrt of a negative element": "  real[3] :: a = [1.0, -4.0, 9.0]\n  println(sqrt(a))",
    "power too large": "  println(10.0 ** 400)",
    "negative int to a fractional power": "  println((-8) ** 0.5)",
    "int times a huge real": "  real :: x = 1.0e308\n  println(10 * x)",
    "add overflow": "  int :: n = 9223372036854775807\n  n = n + 1",
    "sub overflow": "  int :: n = -9223372036854775807\n  n = n - 2",
    "mul overflow": "  int :: n = 4294967296\n  println(n * n)",
    "neg of the smallest": "  int :: n = -9223372036854775807 - 1\n  println(-n)",
    "division by zero": "  int :: a = 5\n  int :: b = 0\n  println(a / b)",
    "the smallest over minus one": "  int :: n = -9223372036854775807 - 1\n  int :: m = -1\n  println(n / m)",
    "mod by zero": "  int :: a = 5\n  int :: b = 0\n  println(mod(a, b))",
    "real mod by zero": "  real :: a = 5.0\n  real :: b = 0.0\n  println(mod(a, b))",
    "power overflow": "  println(2 ** 63)",
    "power of zero": "  int :: z = 0\n  println(z ** -1)",
    "real overflow": "  real :: x = 1.0e308\n  println(x * 10.0)",
    "real division by zero": "  real :: x = 0.0\n  println(1.0 / x)",
    "sqrt of a negative": "  real :: x = -1.0\n  println(sqrt(x))",
    "sqrt of a negative int": "  int :: x = -4\n  println(sqrt(x))",
    "log of zero": "  real :: x = 0.0\n  println(log(x))",
    "exp too large": "  real :: x = 710.0\n  println(exp(x))",
    "negative fractional power": "  real :: x = -8.0\n  println(x ** (1.0 / 3.0))",
    "zero step": "  int :: i\n  int :: k = 0\n  do i = 1, 3, k\n  end do",
    "abs of the smallest": "  int :: n = -9223372036854775807 - 1\n  println(abs(n))",
    "int of a big real": "  real :: x = 1.0e30\n  println(int(x))",
    "an error after output": "  println(\"before\")\n  int :: z = 0\n  println(1 / z)",
}


@unittest.skipUnless(HAVE_CC, "needs a C compiler")
class ErrorTests(unittest.TestCase):
    def test_real32_errors_and_ieee_answers_are_the_interpreters(self):
        for name, body in REAL32_CASES.items():
            with self.subTest(name):
                done = same_as_interpreter(self, prog(body))
                self.assertEqual(done.returncode, 1, name)
                self.assertIn("error: line", done.stderr)
            with self.subTest(name + " (use ieee)"):
                same_as_interpreter(self, "use ieee\n" + prog(body))

    def test_out_parameter_mistakes_are_the_interpreters(self):
        for name, defs in OUT_DEFS.items():
            with self.subTest(name):
                arg, decl = ("a", "  int[2] :: a = [1, 2]") if "array" in name else ("n", "  int :: n = 3")
                done = same_as_interpreter(self, prog(f"{decl}\n  call s(@{arg}{', 0' if 'never' in name else ''})", defs))
                self.assertEqual(done.returncode, 1, name)
                self.assertIn("error: line", done.stderr)

    def test_math_function_errors_and_ieee_answers_are_the_interpreters(self):
        for name, body in MATH_CASES.items():
            with self.subTest(name):
                same_as_interpreter(self, prog(body))
            if not name.startswith("mod"):                       # (modulo is not compiled in a file that says `use ieee`)
                with self.subTest(name + " (use ieee)"):
                    same_as_interpreter(self, "use ieee\n" + prog(body))

    def test_a_whole_number_mod_by_zero_stops_with_ieee_too(self):
        done = same_as_interpreter(self, "use ieee\n" + prog("  int :: b = 0\n  println(mod(5.0, 0.0))\n  println(mod(5, b))"))
        self.assertEqual(done.returncode, 1)
        self.assertIn("mod(5, 0): division by zero", done.stderr)

    # One method per group of record cases, so that tools/run_tests.py can run the groups side by side.
    def records_behave_as_in_the_interpreter(self, defs, cases):
        for name, body in cases.items():
            with self.subTest(name):
                path = self.write(prog(body, defs))
                built = boreas("emit-c", path)
                if built.returncode != 0:                       # not compiled: refused as a whole, never partial
                    if not rejected_alike(self, path, built):
                        self.assertIn("not supported by the compiler yet", built.stderr)
                    continue
                same_as_interpreter(self, prog(body, defs))
                same_as_interpreter(self, "use ieee\n" + prog(body, defs))

    def test_records_behave_as_in_the_interpreter(self):
        self.records_behave_as_in_the_interpreter(RECORD_DEFS, RECORD_CASES)

    def test_records_2_behave_as_in_the_interpreter(self):
        self.records_behave_as_in_the_interpreter(RECORD_DEFS_2, RECORD_CASES_2)

    def test_records_3_behave_as_in_the_interpreter(self):
        self.records_behave_as_in_the_interpreter(RECORD_DEFS_3, RECORD_CASES_3)

    def test_records_4_behave_as_in_the_interpreter(self):
        self.records_behave_as_in_the_interpreter(RECORD_DEFS_4, RECORD_CASES_4)

    def test_records_5_behave_as_in_the_interpreter(self):
        self.records_behave_as_in_the_interpreter(RECORD_DEFS_5, RECORD_CASES_5)

    def test_interfaces_behave_as_in_the_interpreter(self):
        self.records_behave_as_in_the_interpreter(IFACE_DEFS, IFACE_CASES)

    def test_select_type_behave_as_in_the_interpreter(self):
        self.records_behave_as_in_the_interpreter(SELECT_DEFS, SELECT_CASES)

    def test_record_case_behave_as_in_the_interpreter(self):
        self.records_behave_as_in_the_interpreter(CASE_DEFS, CASE_CASES)

    def test_record_fields_behave_as_in_the_interpreter(self):
        self.records_behave_as_in_the_interpreter(FIELD_DEFS, FIELD_CASES)

    def test_optional_records_behave_as_in_the_interpreter(self):
        self.records_behave_as_in_the_interpreter(OPT_DEFS, OPT_CASES)

    def test_module_records_behave_as_in_the_interpreter(self):
        self.records_behave_as_in_the_interpreter(MODULE_DEFS, MODULE_CASES)

    def test_record_strings_behave_as_in_the_interpreter(self):
        self.records_behave_as_in_the_interpreter(STRING_DEFS, STRING_CASES)

    def test_formats_behave_as_in_the_interpreter(self):
        self.records_behave_as_in_the_interpreter("", FORMAT_CASES)

    def write(self, source):
        handle, path = tempfile.mkstemp(suffix=".bor")
        self.addCleanup(os.remove, path)
        with os.fdopen(handle, "w") as f:
            f.write(source)
        return path

    def test_more_built_in_functions_are_compiled_and_match_the_interpreter(self):
        """Bit functions, to_integer / to_real / to_logical, nan / infinity / isnan, scan / verify / replace / adjustl / iachar,
        norm2, lbound / ubound, findloc, maxloc of a matrix, pack and spread: every one of these is compiled (not refused)."""
        for name, body in FUNC_CASES.items():
            with self.subTest(name):
                source = prog(body, FUNC_DEFS)
                built = boreas("emit-c", self.write(source))
                self.assertEqual(built.returncode, 0, built.stderr[-300:])
                same_as_interpreter(self, source)
        for name in ("nan1_basic", "nan1_arith", "nan1_formats", "norm1_nan", "norm1_inf", "loc1_nan", "special_cos_inf",
                     "special_sin_neginf", "special_real32_inf", "special_mod_inf"):
            with self.subTest(name + " (use ieee)"):
                same_as_interpreter(self, "use ieee\n" + prog(FUNC_CASES[name]))

    def test_maps_and_sets_are_compiled_and_match_the_interpreter(self):
        """Maps and sets of whole numbers and text (locals and parameters): the order the entries were added in, copies, the
        errors, `do ... in`, literals, `==`, and the sizes that make the table grow: all compiled, none refused."""
        for name, body in MAP_CASES.items():
            with self.subTest(name):
                source = prog(body, MAP_DEFS)
                built = boreas("emit-c", self.write(source))
                self.assertEqual(built.returncode, 0, built.stderr[-300:])
                same_as_interpreter(self, source)

    def test_maps_and_sets_as_record_fields_are_compiled_and_match_the_interpreter(self):
        """A record can hold maps and sets: they start empty, are copied with the record, and work like variables."""
        for name, body in RFIELD_CASES.items():
            with self.subTest(name):
                source = prog(body, RFIELD_DEFS)
                built = boreas("emit-c", self.write(source))
                self.assertEqual(built.returncode, 0, built.stderr[-300:])
                same_as_interpreter(self, source)

    def test_maps_of_sets_and_arrays_and_map_results_are_compiled_and_match_the_interpreter(self):
        """Sets and arrays that live in a map (changed in place, copied in and out), maps and sets given back by functions."""
        for name, body in NEST_CASES.items():
            with self.subTest(name):
                source = prog(body, NEST_DEFS)
                built = boreas("emit-c", self.write(source))
                self.assertEqual(built.returncode, 0, built.stderr[-300:])
                same_as_interpreter(self, source)

    def test_loops_over_maps_of_sets_and_arrays_match_the_interpreter(self):
        """`do key, value in m`: the loop keeps the values the map held when it started; a body that replaces, removes or reassigns them
        does not disturb it, and an array of another shape than the loop variable stops the program."""
        for name, body in LOOP_NEST_CASES.items():
            with self.subTest(name):
                source = prog(body, LOOP_NEST_DEFS)
                built = boreas("emit-c", self.write(source))
                self.assertEqual(built.returncode, 0, built.stderr[-300:])
                same_as_interpreter(self, source)

    def test_entries_of_a_map_used_inside_a_procedure_match_the_interpreter(self):
        for name, source in ENTRY_IN_PROC.items():
            with self.subTest(name):
                same_as_interpreter(self, source)

    def test_functions_with_several_results_are_compiled_and_match_the_interpreter(self):
        """`(q, r) = divmod(a, b)`: results of numbers and logicals, `_`, targets of any kind, conversions, errors."""
        for name, body in MULTI_CASES.items():
            with self.subTest(name):
                source = prog(body, MULTI_DEFS)
                built = boreas("emit-c", self.write(source))
                self.assertEqual(built.returncode, 0, built.stderr[-300:])
                same_as_interpreter(self, source)

    def test_functions_that_return_arrays_are_compiled_and_match_the_interpreter(self):
        """`-> real[]`, `-> real[,]`, `-> int[]`...: the array a function gives back, its conversions and errors."""
        for name, body in ARR_CASES.items():
            with self.subTest(name):
                source = prog(body, ARR_DEFS)
                built = boreas("emit-c", self.write(source))
                self.assertEqual(built.returncode, 0, built.stderr[-300:])
                same_as_interpreter(self, source)

    def test_procedure_parameters_are_compiled_and_match_the_interpreter(self):
        """Callbacks: functions and subroutines passed by name, with results of numbers, arrays, several values, maps and
        records, passed on, called many times, and the errors inside them."""
        for name, body in PROC_CASES.items():
            with self.subTest(name):
                source = prog(body, PROC_DEFS)
                built = boreas("emit-c", self.write(source))
                self.assertEqual(built.returncode, 0, built.stderr[-300:])
                same_as_interpreter(self, source)

    def test_bessel_functions_exists_and_the_command_line_are_compiled_and_match_the_interpreter(self):
        """bessel_j0 ... bessel_yn (the C library's, with the interpreter's errors), exists, argument_count, argument."""
        for name, body in SYS_CASES.items():
            with self.subTest(name):
                source = prog(body)
                built = boreas("emit-c", self.write(source))
                self.assertEqual(built.returncode, 0, built.stderr[-300:])
                same_as_interpreter(self, source)

    def test_complex_numbers_are_compiled_and_match_the_interpreter(self):
        """complex values (scalars, arrays, fields, parameters, results) with Python's own arithmetic, abs, real, aimag, conjg, cmplx,
        sum, product, dot_product, matmul, transpose, printing, and the errors."""
        for name, body in CX_CASES.items():
            with self.subTest(name):
                source = prog(body, CX_DEFS)
                built = boreas("emit-c", self.write(source))
                self.assertEqual(built.returncode, 0, built.stderr[-300:])
                same_as_interpreter(self, source)

    def test_the_complex_functions_are_compiled_and_match_the_interpreter(self):
        """sqrt, exp, log, log10, the trigonometric and hyperbolic functions and their inverses of a complex number or array,
        with their special values and the errors (which are the interpreter's with or without `use ieee`)."""
        for name, body in CM_CASES.items():
            for ieee in (False, True):
                with self.subTest(name, ieee=ieee):
                    source = ("use ieee\n" if ieee else "") + prog(body)
                    built = boreas("emit-c", self.write(source))
                    self.assertEqual(built.returncode, 0, built.stderr[-300:])
                    same_as_interpreter(self, source)

    def test_map_entries_passed_as_out_or_inout_are_compiled_and_match_the_interpreter(self):
        """`call bump(@m["a"])`, `call fresh(@m["new"])`, entries of an array or record-field map, an element `@m["k"][2]`, two entries
        of one map (equal keys are the interpreter's aliasing error), and the missing-key and never-assigned errors."""
        for name, body in ENT_CASES.items():
            with self.subTest(name):
                source = prog(body, ENT_DEFS)
                built = boreas("emit-c", self.write(source))
                self.assertEqual(built.returncode, 0, built.stderr[-300:])
                same_as_interpreter(self, source)

    def test_where_is_compiled_and_matches_the_interpreter(self):
        """`where mask ... elsewhere ... end where`: masks, nesting, sections, a mask that changes as the body runs, and the error
        messages and lines (an operator's error names the `where`, a subscript's or a math function's its own line)."""
        for name, body in WHERE_CASES.items():
            for ieee in (False, True):
                with self.subTest(name, ieee=ieee):
                    source = ("use ieee\n" if ieee else "") + prog(body, WHERE_DEFS)
                    built = boreas("emit-c", self.write(source))
                    self.assertEqual(built.returncode, 0, built.stderr[-300:])
                    same_as_interpreter(self, source)

    def test_generators_in_array_literals_are_compiled_and_match_the_interpreter(self):
        """`[i * i do i = 1, 4]`, `[x, (0.0 do i = 1, n)]`, `[(k, -k do k = 1, 3)]`, nested generators, arrays spliced into a literal,
        empty ones, a loop variable that hides another, and the errors."""
        for name, body in GEN_CASES.items():
            for ieee in (False, True):
                with self.subTest(name, ieee=ieee):
                    source = ("use ieee\n" if ieee else "") + prog(body, GEN_DEFS)
                    built = boreas("emit-c", self.write(source))
                    self.assertEqual(built.returncode, 0, built.stderr[-300:])
                    same_as_interpreter(self, source)

    def test_int8_and_int16_match_the_interpreter(self):
        """Arithmetic (checked in the kind of the operands: a literal does not take the kind of an int8, a wider kind wins),
        what is stored, conversions, wrapping operators, arrays, sections, allocatable arrays, procedure arguments and results,
        and every error with the interpreter's words."""
        for name, body in SMALL_CASES.items():
            with self.subTest(name):
                source = prog("  " + body, SMALL_DEFS)
                built = boreas("emit-c", self.write(source))
                self.assertEqual(built.returncode, 0, built.stderr[-300:])
                same_as_interpreter(self, source)

    def test_int8_and_int16_loops_select_mod_max_min_and_bits_match_the_interpreter(self):
        """A do loop (its variable is checked each step and once past the end), select case, mod, modulo, max, min (each the
        kind of its operands, a literal making it an int), and the bit functions at the width of the kind."""
        for name, body in SMALL2_CASES.items():
            with self.subTest(name):
                source = prog("  " + body, SMALL_DEFS)
                built = boreas("emit-c", self.write(source))
                self.assertEqual(built.returncode, 0, built.stderr[-300:])
                same_as_interpreter(self, source)

    def test_int8_and_int16_next_to_every_kind_at_the_ends_of_their_ranges(self):
        for ka, kb in [("int8", "int8"), ("int8", "int16"), ("int8", "int32"), ("int8", "int"), ("int16", "int16"), ("int16", "int"), ("int16", "real32")]:
            lo, hi = {"int8": ("-128", "127"), "int16": ("-32768", "32767"), "int32": ("-2147483648", "2147483647"), "int": ("-9223372036854775807 - 1", "9223372036854775807"),
                      "real32": ("-2.5", "2.5")}[kb]
            for op in ("+", "-", "*", "/", "+%"):
                if op == "+%" and kb == "real32":
                    continue
                for a, b in (("-128" if ka == "int8" else "-32768", hi), ("127" if ka == "int8" else "32767", lo), ("100", "100")):
                    with self.subTest(f"{ka} {a} {op} {kb} {b}"):
                        source = prog(f"  {ka} :: a = {a}\n  {kb} :: b = {b}\n  println(a {op} b)\n  println(b {op} a)")
                        built = boreas("emit-c", self.write(source))
                        self.assertEqual(built.returncode, 0, built.stderr[-300:])
                        same_as_interpreter(self, source)

    def test_max_min_and_merge_of_texts_match_the_interpreter(self):
        """Single texts and arrays of them: the greatest or least in the order of the characters, or the one the mask chooses."""
        for name, body in TEXTPICK_CASES.items():
            with self.subTest(name):
                source = prog(body)
                built = boreas("emit-c", self.write(source))
                self.assertEqual(built.returncode, 0, built.stderr[-300:])
                same_as_interpreter(self, source)

    def test_operators_sections_and_fills_on_arrays_of_texts_match_the_interpreter(self):
        """`+` and the comparisons with a text or an array of texts on either side, one text filling a whole array or a section,
        sections read and written (including a section stored from the array itself, which the interpreter reads first), the
        shape errors, and allocatable arrays that are not allocated."""
        for name, body in TAOPS_CASES.items():
            with self.subTest(name):
                source = prog(body)
                built = boreas("emit-c", self.write(source))
                self.assertEqual(built.returncode, 0, built.stderr[-300:])
                same_as_interpreter(self, source)

    def test_a_section_stored_from_the_array_itself_matches_the_interpreter(self):
        """`x[4:1:-1] = x` reverses the array: the interpreter has the whole value before it stores any of it (for every kind)."""
        for kind, init in (("int", "[1, 2, 3, 4]"), ("real", "[1.0, 2.0, 3.0, 4.0]"), ("int32", "[1, 2, 3, 4]"), ("logical", "[true, true, false, false]")):
            for stmt in ("x[4:1:-1] = x", "x[::-1] = x", "x[2:4] = x[1:3]", "x[1:3] = x[2:4]"):
                with self.subTest(f"{kind}: {stmt}"):
                    source = prog(f"  {kind}[4] :: x = {init}\n  {stmt}\n  println(x)")
                    built = boreas("emit-c", self.write(source))
                    self.assertEqual(built.returncode, 0, built.stderr[-300:])
                    same_as_interpreter(self, source)

    def test_an_array_of_texts_given_a_first_value_matches_the_interpreter(self):
        """Every element owns a copy of its text (these used to share the source's, and print rubbish)."""
        for name, body in TEXTINIT_CASES.items():
            with self.subTest(name):
                source = prog(body)
                built = boreas("emit-c", self.write(source))
                self.assertEqual(built.returncode, 0, built.stderr[-300:])
                same_as_interpreter(self, source)

    def test_written_lists_of_texts_and_functions_giving_arrays_of_texts_match_the_interpreter(self):
        """`["Ada", name]` wherever an array of texts can go, and `-> string[]`, with the errors of each."""
        for name, body in TEXTLIT_CASES.items():
            with self.subTest(name):
                source = TEXTLIT_DEFS + prog(body)
                built = boreas("emit-c", self.write(source))
                self.assertEqual(built.returncode, 0, built.stderr[-300:])
                same_as_interpreter(self, source)

    def test_an_array_of_records_filled_from_one_of_its_own_matches_the_interpreter(self):
        """The value is copied first: filling used to free the text it was still copying from."""
        for name, body in REFILL_CASES.items():
            with self.subTest(name):
                source = REFILL_DEFS + prog(body)
                built = boreas("emit-c", self.write(source))
                self.assertEqual(built.returncode, 0, built.stderr[-300:])
                same_as_interpreter(self, source)

    def test_the_neighbours_of_what_is_refused_for_safety_still_compile(self):
        """A variable used after its declaration, and a module variable passed where nothing can go wrong."""
        for name, source in STILL_FINE.items():
            with self.subTest(name):
                built = boreas("emit-c", self.write(source))
                self.assertEqual(built.returncode, 0, built.stderr[-300:])
                same_as_interpreter(self, source)

    def test_max_and_min_over_arrays_of_numbers_match_the_interpreter(self):
        """Element by element, with single values used for every element, and the message for shapes that differ."""
        for name, body in MAXMIN_CASES.items():
            with self.subTest(name):
                source = MAXMIN_DEFS + prog(body)
                built = boreas("emit-c", self.write(source))
                self.assertEqual(built.returncode, 0, built.stderr[-300:])
                same_as_interpreter(self, source)

    def test_a_literal_next_to_a_real32_or_int32_argument_takes_its_kind(self):
        """In a call of a built-in function, as in the interpreter (it changes the value, the width and the messages)."""
        for name, body in LITERAL_WIDTH_CASES.items():
            with self.subTest(name):
                same_as_interpreter(self, prog(body))

    def test_the_ends_of_the_integer_ranges_and_huge_digit_counts_match_the_interpreter(self):
        """sign, dim and abs at the lowest values (the value, or the message), and counts and widths at and past the limit of 1000000."""
        for name, body in EXTREME_CASES.items():
            with self.subTest(name):
                same_as_interpreter(self, prog(body))

    def test_files_are_compiled_and_match_the_interpreter(self):
        """open, write, writeln, close, read_line (of a file and of the input), files passed to procedures and kept in modules,
        and the errors (a file never opened, closed, opened for the other use, missing, a directory, a bad mode)."""
        for name, body in FILE_CASES.items():
            for ieee in (False, True):
                with self.subTest(name, ieee=ieee), tempfile.TemporaryDirectory() as tmp:
                    source = ("use ieee\n" if ieee else "") + prog(body.replace("@DIR@", tmp), FILE_DEFS)
                    built = boreas("emit-c", self.write(source))
                    self.assertEqual(built.returncode, 0, built.stderr[-300:])
                    same_as_interpreter(self, source)

    def test_lines_are_read_the_way_the_interpreter_reads_them(self):
        """A file ends a line at \\n, \\r\\n or a lone \\r, the input only at \\n (the \\r before it is dropped); no last newline is fine."""
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "in.txt"), "wb") as f:
                f.write(b"a\r\nb\rc\n\nlast")
            source = prog(f'  file :: f = open("{tmp}/in.txt", "read")\n  call dump(f)\n  string? :: s = read_line()\n'
                          '  do while present(s)\n    println("<" + (s ?? "") + ">", len(s ?? ""))\n    s = read_line()\n  end do', FILE_DEFS)
            path = os.path.join(tmp, "p.bor")
            with open(path, "w") as f:
                f.write(source)
            exe = os.path.join(tmp, "p")
            built = boreas("build", path, "-o", exe)
            self.assertEqual(built.returncode, 0, built.stderr)
            stdin = b"one\r\ntwo\nthree\rfour"
            compiled = subprocess.run([exe], capture_output=True, input=stdin, timeout=60)
            interpreted = subprocess.run([sys.executable, "-m", "boreas", path], cwd=ROOT, capture_output=True, input=stdin, timeout=60)
            self.assertEqual(compiled.stdout, interpreted.stdout)
            self.assertEqual(compiled.returncode, interpreted.returncode)
            self.assertIn(b"three\rfour", compiled.stdout)

    def test_a_loop_over_an_array_of_texts_matches_the_interpreter(self):
        """`do name in words`: the loop walks a copy, so the body may change or reallocate the array; also over split(), keys() and the like."""
        for name, body in TEXTLOOP_CASES.items():
            with self.subTest(name):
                source = prog(body)
                built = boreas("emit-c", self.write(source))
                self.assertEqual(built.returncode, 0, built.stderr[-300:])
                same_as_interpreter(self, source)

    def test_out_records_and_text_and_records_given_to_interfaces_match_the_interpreter(self):
        """An out record starts with only the defaults given and every field must be assigned (reading one early, or leaving one
        out, is an error); out text; an out or inout interface; a record passed where an interface is wanted must come back the same kind."""
        for label, defs, cases in (("out", OUTREC_DEFS, OUTREC_CASES), ("iface", OUTI_DEFS, OUTI_CASES)):
            for name, body in cases.items():
                for ieee in (False, True):
                    with self.subTest(label + " " + name, ieee=ieee):
                        source = ("use ieee\n" if ieee else "") + prog(body, defs)
                        built = boreas("emit-c", self.write(source))
                        self.assertEqual(built.returncode, 0, built.stderr[-300:])
                        same_as_interpreter(self, source)

    def test_two_places_of_one_variable_passed_as_inout_or_out_match_the_interpreter(self):
        """swap(@a[1], @a[2]): elements, fields and elements of records of one variable, passed by address; when two are the same place the
        program stops with the interpreter's message."""
        for name, body in ALIAS_CASES.items():
            with self.subTest(name):
                source = prog(body, ALIAS_DEFS)
                built = boreas("emit-c", self.write(source))
                if name == "var_twice":                        # the same whole variable twice: `boreas check` stops it before it runs
                    self.assertIn("arguments must not alias", built.stderr)
                    self.assertNotEqual(built.returncode, 0)
                    continue
                self.assertEqual(built.returncode, 0, built.stderr[-300:])
                same_as_interpreter(self, source)

    def test_a_function_of_single_values_given_arrays_is_called_for_each_element_like_the_interpreter(self):
        """shrink(v, 2.0), shrink(v, w): each element in turn; arrays must share a shape; an error inside reports its own line."""
        for name, body in ELEM_CASES.items():
            with self.subTest(name):
                source = prog(body, ELEM_DEFS)
                built = boreas("emit-c", self.write(source))
                self.assertEqual(built.returncode, 0, built.stderr[-300:])
                same_as_interpreter(self, source)

    def test_the_wrap_around_operators_match_the_interpreter(self):
        """+% -% *% wrap around at the width of the result (int or int32), for single values and whole arrays."""
        for name, body in WRAP_CASES.items():
            with self.subTest(name):
                source = prog(body)
                built = boreas("emit-c", self.write(source))
                self.assertEqual(built.returncode, 0, built.stderr[-300:])
                same_as_interpreter(self, source)

    def test_gamma_log_gamma_hypot_field_join_achar_and_random_match_the_interpreter(self):
        """gamma, log_gamma and hypot are CPython's own algorithms (so the last digit agrees), with their errors; field, join, achar, random."""
        for name, body in FUNCS_CASES.items():
            for ieee in (False, True):
                with self.subTest(name, ieee=ieee):
                    source = ("use ieee\n" if ieee else "") + prog(body)
                    built = boreas("emit-c", self.write(source))
                    self.assertEqual(built.returncode, 0, built.stderr[-300:])
                    same_as_interpreter(self, source)

    def test_module_variables_of_arrays_complex_records_maps_and_sets_match_the_interpreter(self):
        """A module's fixed and allocatable arrays, complex numbers, records, maps and sets (each starting with the value the module gives it)."""
        for label, defs, cases in (("arrays", MODVAR_DEFS, MODVAR_CASES), ("collections", MODCOLL_DEFS, MODCOLL_CASES)):
            for name, body in cases.items():
                for ieee in (False, True):
                    with self.subTest(label + " " + name, ieee=ieee):
                        source = ("use ieee\n" if ieee else "") + prog(body, defs)
                        built = boreas("emit-c", self.write(source))
                        self.assertEqual(built.returncode, 0, built.stderr[-300:])
                        same_as_interpreter(self, source)

    def test_arrays_of_text_are_compiled_and_match_the_interpreter(self):
        """split, fields and keys give arrays of text; allocate, elements, size, printing, copying, passing to a procedure,
        and the errors (an empty separator, a text array that is not allocated, an index out of range)."""
        for name, body in TA_CASES.items():
            for ieee in (False, True):
                with self.subTest(name, ieee=ieee):
                    source = ("use ieee\n" if ieee else "") + prog(body, TA_DEFS)
                    built = boreas("emit-c", self.write(source))
                    self.assertEqual(built.returncode, 0, built.stderr[-300:])
                    same_as_interpreter(self, source)

    def test_a_procedure_nothing_calls_is_left_out_whatever_it_holds(self):
        """The interpreter never looks inside a procedure that is not called, so the compiler does not either (this one has a
        subscript of a whole number and an allocatable text); one that is called, directly or through another, is still checked."""
        defs = ("subroutine bump(inout int :: v)\n  @v[1] = 1\nend subroutine\n\n"
                "function words() -> int\n  allocatable string[,] :: s\n  return 1\nend function\n\n"
                "function helper() -> int\n  return 7\nend function\n\n"
                "function through() -> int\n  return helper()\nend function\n\n")
        done = same_as_interpreter(self, prog("  println(through())", defs))
        self.assertEqual(done.stdout, "7\n")
        refused = boreas("emit-c", self.write(prog("  println(words())", defs)))
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("the declaration of 's'", refused.stderr)

    def test_case_constants_field_defaults_and_maxloc_options_are_compiled_and_match_the_interpreter(self):
        """`case a` and `case lo:hi` with constants (and the interpreter's errors for values that overlap or are empty, which it only
        finds when the select runs), a field default that is a constant expression, maxloc/minloc/findloc with `dim` and `back`."""
        for name, defs, body in MISC_CASES:
            for ieee in (False, True):
                with self.subTest(name, ieee=ieee):
                    source = ("use ieee\n" if ieee else "") + prog(body, defs)
                    built = boreas("emit-c", self.write(source))
                    self.assertEqual(built.returncode, 0, built.stderr[-300:])
                    same_as_interpreter(self, source)

    def test_a_function_that_ends_without_returning_names_the_line_of_the_call(self):
        defs = "function f(real :: a) -> real\n  if a > 0.0 then\n    return a\n  end if\nend function\n"
        done = same_as_interpreter(self, prog("  println(f(1.0))\n  println(f(-1.0))", defs))
        self.assertIn("line 8:", done.stderr)

    def test_every_error_is_the_interpreters(self):
        for name, body in FAILING.items():
            with self.subTest(name):
                done = same_as_interpreter(self, prog(body))
                self.assertEqual(done.returncode, 1, name)
                self.assertIn("error: line", done.stderr)

    def test_an_error_inside_a_function_names_the_line_there(self):
        defs = "function inv(int :: n) -> int\n  return 100 / n\nend function\n"
        done = same_as_interpreter(self, prog("  println(inv(0))", defs))
        self.assertIn("line 2:", done.stderr)


@unittest.skipUnless(HAVE_CC, "needs a C compiler")
class OrderTests(unittest.TestCase):
    DEFS = "function f(int :: x) -> int\n  println(\"f\", x)\n  return x\nend function\n"

    def test_operands_and_arguments_go_left_to_right(self):
        same_as_interpreter(self, prog("  println(f(1) + f(2) * f(3), f(4) - f(5))", self.DEFS))
        same_as_interpreter(self, prog("  int :: z = 0\n  println(f(1), f(2) / z, f(3))", self.DEFS))

    def test_and_and_or_do_not_short_circuit(self):
        same_as_interpreter(self, prog("  if f(1) > 5 and f(2) > 0 then\n    println(\"yes\")\n  end if\n"
                                       "  if f(3) > 0 or f(4) > 0 then\n    println(\"no\")\n  end if", self.DEFS))

    def test_elif_conditions_are_only_evaluated_when_reached(self):
        same_as_interpreter(self, prog("  if f(1) > 5 then\n    println(\"a\")\n  else if f(2) > 5 then\n"
                                       "    println(\"b\")\n  else\n    println(\"c\")\n  end if", self.DEFS))


@unittest.skipUnless(HAVE_CC, "needs a C compiler")
class FeatureTests(unittest.TestCase):
    def test_recursion(self):
        defs = "function fib(int :: n) -> int\n  if n < 2 then\n    return n\n  end if\n  return fib(n - 1) + fib(n - 2)\nend function\n"
        same_as_interpreter(self, prog("  println(fib(20))", defs))

    def test_labeled_loops(self):
        same_as_interpreter(self, prog("  int :: i\n  int :: j\n  outer: do i = 1, 4\n    do j = 1, 4\n"
                                       "      if j == 3 then\n        cycle outer\n      end if\n      if i == 3 then\n"
                                       "        exit outer\n      end if\n      println(i, j)\n    end do\n  end do outer\n  println(i, j)"))

    def test_loop_variables_end_one_step_past(self):
        same_as_interpreter(self, prog("  int :: i\n  do i = 1, 3\n  end do\n  println(i)\n  do i = 5, 1, -2\n  end do\n"
                                       "  println(i)\n  do i = 3, 1\n  end do\n  println(i)\n  do i = 1, 9\n    if i == 4 then\n      exit\n    end if\n  end do\n  println(i)"))

    def test_use_ieee(self):
        same_as_interpreter(self, "use ieee\n" + prog("  real :: z = 0.0\n  println(1.0 / z, -1.0 / z, z / z, sqrt(-1.0), log(z), exp(1000.0))\n"
                                                       "  println(1.0e308 * 10.0, (-8.0) ** 0.5)"))

    def test_stop_codes(self):
        done = same_as_interpreter(self, prog("  println(\"a\")\n  stop 3\n  println(\"b\")"))
        self.assertEqual(done.returncode, 3)

    def test_numbers_print_like_python(self):
        same_as_interpreter(self, prog("  println(0.1 + 0.2, 1.0e22, 1.0e-7, 123456789012345.6, 5.0e-324, 1.7976931348623157e308, -0.0)"))

    def test_endless_recursion_stops_with_the_interpreters_message(self):
        done = same_as_interpreter(self, "subroutine down(int :: n)\n  call down(n + 1)\nend subroutine\nprogram t\n  call down(1)\nend program\n")
        self.assertIn("nested more than 10000 calls deep", done.stderr)
        defs = "function deep(int :: n) -> int\n  if n == 0 then\n    return 0\n  end if\n  return 1 + deep(n - 1)\nend function\n"
        same_as_interpreter(self, prog("  println(deep(9000))", defs))

    def test_a_program_that_declares_its_own_pi(self):
        same_as_interpreter(self, prog("  real :: pi = 3.5\n  pi = 4.0\n  println(pi)"))
        same_as_interpreter(self, prog("  const real :: pi = 3.0\n  println(pi * 2)"))
        same_as_interpreter(self, prog("  println(pi * 2)"))

    def test_error_messages_show_whole_numbers_as_whole_numbers(self):
        for body in ("  real :: x = 1.0e308\n  println(10 * x)", "  int :: n = 10\n  println(10.0 ** 400, n)",
                     "  println((-8) ** 0.5)", "  real :: z = 0.0\n  println(5 / z)"):
            same_as_interpreter(self, prog(body))

    def test_a_long_loop(self):
        same_as_interpreter(self, prog("  int :: i\n  int :: s = 0\n  do i = 1, 200000\n    s = s + mod(i, 7)\n  end do\n  println(s)"))

    def test_mixed_int_and_real(self):
        same_as_interpreter(self, prog("  int :: n = 3\n  real :: x = 2.5\n  println(n * x, n + x, n / x, x ** n, n ** 2, max(n, x), min(n, x), n < x)"))


@unittest.skipUnless(HAVE_CC, "needs a C compiler")
class RefusalTests(unittest.TestCase):
    def test_a_loop_over_a_map_of_sets_or_arrays_that_changes_one_inside_is_refused(self):
        """The interpreter's loop sees such a change; the compiled loop walks a copy."""
        for body in LOOP_NEST_REFUSED:
            self.refused(prog(body, LOOP_NEST_REFUSED_DEFS), "a change inside a set or array")
        over = "  string :: k\n  int[1] :: v\n  do k, v in %s\n    println(k)\n  end do"
        self.refused(prog("  r :: b\n" + over % "b.m", "record r\n  map[string, int[]] :: m\nend record\n\n"), "not a local variable or a parameter")
        self.refused(prog("  string :: k\n  allocatable int[] :: v\n  map[string, int[]] :: m\n  do k, v in m\n    println(k)\n  end do"), "the loop variable 'v'")
        self.refused(prog("  string :: k\n  real[1] :: v\n  map[string, int[]] :: m\n  do k, v in m\n    println(k)\n  end do"), "the loop variable 'v'")

    def refused(self, source, text):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "p.bor")
            open(path, "w").write(source)
            done = boreas("emit-c", path)
            self.assertNotEqual(done.returncode, 0)
            if not rejected_alike(self, path, done):           # (a type error stops both before anything runs)
                self.assertIn("not supported by the compiler yet", done.stderr)
            self.assertIn(text, done.stderr)
            self.assertEqual(done.stdout, "")                  # never partial code

    def test_what_out_records_cannot_do_yet_is_refused(self):
        rec = "record big\n  int[2] :: v\nend record\n\n"
        self.refused(prog("  big :: b\n  call s(@b)", rec + "subroutine s(out big :: b)\n  println(1)\nend subroutine\n"), "out parameter 'b'")
        pt = "record pt\n  real :: x\n  real :: y\nend record\n\n"
        self.refused(prog("  pt :: p\n  call s(@p)", pt + "subroutine s(out pt :: p)\n  println(p)\nend subroutine\n"), "used as a whole")
        inner = "record inner\n  int :: k\nend record\n\nrecord outer\n  inner :: i\nend record\n\n"
        self.refused(prog("  outer :: o\n  call s(@o)", inner + "subroutine s(out outer :: o)\n  println(1)\nend subroutine\n"),
                     "a field that is a record")
        home = "record address\n  string :: city\nend record\n\nrecord person\n  address? :: home\nend record\n\n"
        for body in ['  @p.home.city = "Oslo"', "  println(p.home.city)"]:
            with self.subTest(body):
                self.refused(prog("  person :: p\n  call s(@p)", home + f"subroutine s(out person :: p)\n{body}\nend subroutine\n"),
                             "a field or function of a field of the out record 'p'")
        shape = ("interface figure\n  subroutine grow(inout self, real :: k)\nend interface\n\nrecord circle is figure\n  real :: r = 1.0\n"
                 "  subroutine grow(inout self, real :: k)\n    @self.r = self.r * k\n  end subroutine\nend record\n\n"
                 "record scene\n  figure :: top\nend record\n\n")
        self.refused(prog("  scene :: sc\n  call s(@sc)", shape + "subroutine s(out scene :: x)\n  call @x.top.grow(2.0)\nend subroutine\n"),
                     "a field or function of a field of the out record 'x'")
        arr = "record w\n  real[3] :: v = 0.5\nend record\n\n"
        self.refused(prog("  w :: x\n  call s(@x)", arr + "subroutine s(out w :: x)\n  @x.v[2] = 9.0\nend subroutine\n"), "used as a whole")

    def test_a_variable_used_before_its_declaration_has_run_is_refused(self):
        """The interpreter stops there; the compiled program used to read whatever was in memory."""
        for body in ["  println(v)\n  int :: v = 2", "  int :: v = v + 1", "  int[size(v)] :: v", "  v = 5\n  int :: v",
                     "  if 1 == 2 then\n    int :: v = 3\n  end if\n  println(v)",
                     "  int :: i\n  do i = 1, 2\n    if i == 2 then\n      println(v)\n    else\n      int :: v = i\n    end if\n  end do",
                     "  int[2] :: v = [v[2], v[1]]"]:
            with self.subTest(body):
                self.refused(prog(body), "'v' used where its declaration may not have run")

    def test_a_module_variable_passed_to_a_procedure_that_may_assign_it_is_refused(self):
        why = "the module variable 'mv' passed to a procedure that may assign it"
        used = "the module variable 'mv' passed to a procedure that may use it"
        def module(decl, body, more=""):
            return (f"module keep\n  public {decl}\n\n  public subroutine s({body}\n  end subroutine\n{more}end module\n\n")
        def main(setup, arg, names="mv, s"):
            return f"program t\n  use keep: {names}\n  {setup}\n  call s({arg})\nend program\n"
        text = 'string :: a)\n    @mv = "new"\n    println(a)'
        self.refused(module("string :: mv", text) + main('@mv = "old"', "mv"), why)
        self.refused(module("string :: mv", "string :: a)\n    call other()\n    println(a)",
                            '\n  public subroutine other()\n    @mv = "new"\n  end subroutine\n') + main('@mv = "old"', "mv"), why)
        self.refused(module("int :: mv", "inout int :: a)\n    @mv = mv + 1\n    @a = a + 10") + main("@mv = 1", "@mv"), used)
        self.refused(module("allocatable int[] :: mv", "int[] :: a)\n    @mv = [7, 8, 9]\n    println(a)") + main("@mv = [1, 2]", "mv"), why)
        # an inout or out parameter is a value of its own in the interpreter: looking at the variable inside the call tells them apart
        self.refused(module("int :: mv", "inout int :: a)\n    @a = a + 10\n    println(mv)") + main("@mv = 1", "@mv"), used)
        self.refused(module("int[2] :: mv", "inout int[] :: a)\n    @a[1] = 5\n    println(mv)") + main("@mv = [1, 2]", "@mv"), used)
        self.refused(module("string :: mv", 'out string :: a)\n    @a = "x"\n    println(mv)') + main('@mv = "old"', "@mv"), used)
        self.refused(module("int :: mv", "inout int :: a)\n    @a = a + 10\n    println(peek())",
                            "\n  public function peek() -> int\n    return mv\n  end function\n") + main("@mv = 1", "@mv"), used)

    def test_a_module_constant_passed_as_inout_is_refused(self):
        defs = ("module cfg\n  public const map[string, int] :: limits = {\"a\": 1}\nend module\n\n"
                "subroutine grow(inout map[string, int] :: m)\n  @m[\"z\"] = 1\nend subroutine\n\n")
        self.refused(prog("  use cfg: limits\n  call grow(@limits)", defs), "'limits' is a constant and cannot be passed as inout")

    def test_what_arrays_of_text_cannot_do_yet_is_refused(self):
        for body, why in [("  allocatable string[] :: p\n  p = split(\"a\", \",\")\n  println(upper(p))", "an array of texts as an argument"),
                          ("  allocatable string[] :: p\n  p = [\"a\", \"b\"]\n  println([p, \"c\"])", "an array literal"),
                          ("  string? :: s\n  println([\"a\", s])", "an array literal"),
                          ("  println([\"a\", 1])", "an array literal"),
                          ("  allocatable string[] :: p\n  p = split(3, \",\")", "split(): needs a string, got int")]:
            with self.subTest(why):
                self.refused(prog(body), why)
        for k, a, o in (("string", '["x", "y"]', '"x"'), ("int", "[1, 2]", "1")):
            for expr in ("a == o", "a /= o", "o == a"):
                with self.subTest(f"{k} array next to an optional: {expr}"):
                    self.refused(prog(f"  {k}[2] :: a = {a}\n  {k}? :: o = {o}\n  println({expr})"), "an optional operand")
        for body in ['  int? :: o = 3\n  int[2] :: f = o\n  println(f)', '  int? :: o = 3\n  int[2] :: f\n  f = o\n  println(f)',
                     '  string? :: o = "v"\n  string[2] :: f = o\n  println(f)']:
            with self.subTest(body):                      # (these failed in the C compiler too)
                self.refused(prog(body), "an array given a value that may be absent")

    def test_what_is_not_handled_is_refused_as_a_whole(self):
        self.refused(prog("  allocatable string[,] :: a\n  println(1)"), "the declaration of 'a'")
        self.refused(prog("  int[2, 2, 2, 2] :: a\n  println(1)"), "the declaration of 'a'")
        self.refused(prog('  map[string, int[]] :: m\n  m["b"] = [1, 2, 3, 4]\n  call s(@m["b"][1:2], @m["b"][3:4])',
                          "subroutine s(inout int[] :: v, inout int[] :: w)\n  @v = 0\nend subroutine\n"),
                     "'m' passed as inout and as another argument of the same call")
        self.refused(prog("  int[4] :: a = 1\n  call s(@a[1:2], a)", "subroutine s(inout int[] :: x, int[] :: y)\n  @x = y[1]\nend subroutine\n"),
                     "'a' passed as inout and as another argument of the same call")
        self.refused(prog("  real[3] :: a = [1.0, 2.0, 3.0]\n  int[3] :: b = [1, 2, 3]\n  println(matmul(a, b))"), "matmul()")
        self.refused(prog('  println(present(try_open("x", "read")))'), "the function 'try_open'")
        self.refused(prog("  int[2, 3] :: m\n  println(m[1:2])"), "wrong number of subscripts")
        self.refused("use ieee\n" + prog("  println(modulo(5, 3))"), "modulo() in a file that says `use ieee`")
        self.refused(prog("  real32 :: x = 1.0\n  int :: n = 2\n  println(n ** x)"), "a real32 power whose base is not a real32")
        self.refused(prog("  string[2, 2] :: s\n  println(1)"), "the declaration of 's'")
        self.refused(prog("  string :: s = \"h\u00e9\"\n  println(s)"), "outside ASCII")
        self.refused("subroutine s(out string :: x)\n  @x[1] = \"a\"\nend subroutine\n\n" + prog("  string :: w = \"abc\"\n  call s(@w)"),
                     "an assignment to part of a text that is an out parameter")
        self.refused("interface f\n  function a(self) -> int\nend interface\nrecord r is f\n  function a(self) -> int\n    return 1\n  end function\nend record\nprogram t\n  f :: x = 3\nend program\n", "a value that is not a f")
        self.refused(SELECT_DEFS + "program t\n  figure :: f = circle()\n  select type f as p\n    case circle\n      p = circle()\n    case default\n  end select\nend program\n", "an assignment to 'p'")
        self.refused(SELECT_DEFS + "program t\n  if describe(circle()) is circle as c then\n    println(1)\n  end if\nend program\n", "an `is ... as` on a value that is not a record")
        self.refused(prog("  int :: n = 3\n  if n is circle as c then\n    println(1)\n  end if", SELECT_DEFS), "an `is ... as` on a value that is not a record")
        self.refused(prog("  int :: k = 3\n  int :: g = 3\n  select case g\n    case k\n      println(1)\n  end select"), "case value 'k' is not a scalar const")
        self.refused(prog("  real :: x = 1.5\n  select case x\n    case 1\n      println(1)\n  end select"), "select case needs an integer, string or logical value, got real")
        self.refused("interface f\n  function a(self) -> int\nend interface\nrecord r is f\n  f :: x\n  function a(self) -> int\n    return 1\n  end function\nend record\nprogram t\nend program\n", "can be itself")
        self.refused(prog('  string? :: t = "q"\n  map[string, int] :: m\n  m = {t: 5}\n  println(m)'), "a key that is not text")
        self.refused(prog("  int? :: k = 2\n  println([k, 1])"), "where a plain value is needed")
        self.refused(OPT_DEFS + "program t\n  person :: p\n  p.home = address(\"a\")\n  p.home.city = \"z\"\nend program\n", "through a record that may be absent")
        for body, text in FUNC_REFUSED:
            self.refused(prog(body), text)
        for body, text in MAP_REFUSED:
            self.refused(prog(body, MAP_DEFS), text)
        self.refused(prog("  int :: n\n  real :: x\n  (x, n) = strs(4)", MULTI_DEFS), "a conversion from real to int")
        self.refused(prog('  complex :: z = cmplx(1.0, 2.0)\n  println(floor(z))'), "floor() of a complex number")
        self.refused(prog('  complex :: z = cmplx(1.0, 2.0)\n  println(maxval([z, z]))'), "maxval() of a complex number")
        self.refused(prog('  complex :: z = cmplx(1.0, 2.0)\n  allocatable complex[] :: v\n  allocate v[2]\n  println(sum(v))'), "may be empty")
        self.refused(prog('  println(argument(0))'), "argument() of anything but a literal position")
        self.refused(prog('  real :: x = 1.5\n  println(bessel_jn(x, 1.0))'), "a whole-number order")
        self.refused(MODULE_DEFS + "program t\n  use other: counter\n  counter = 5\nend program\n", "wrong `@` mark")
        self.refused("module m\n  public file? :: v\nend module\nprogram t\n  use m: v\n  println(present(v))\nend program\n", "module constant or variable 'v'")
        self.refused("module m\n  public int :: k = 1\nend module\nprogram t\n  use m: k\n  int :: k\n  println(1)\nend program\n", "a name imported here")
        self.refused("record p\n  string[2] :: s = [\"\u00e9\", \"b\"]\nend record\nprogram t\n  p :: x\n  println(x)\nend program\n", "the default of field 's'")
        self.refused("record p\n  string :: s = \"h\u00e9\"\nend record\nprogram t\nend program\n", "the default of field 's'")
        self.refused("record p\n  string :: s\nend record\nprogram t\n  p :: q\n  q.s = 5\nend program\n", "cannot assign int to string")
        self.refused(prog('  int :: n = 1\n  println(present(try_open("x", "read")), n)'), "the function 'try_open'")
        self.refused(prog("  const int :: i = 1\n  do i = 1, 2\n  end do"), "'i' is a constant and cannot be assigned")
        self.refused("function f(int :: n) -> int\n  n = 2\n  return n\nend function\nprogram t\n  println(f(1))\nend program\n", "'n' is an 'in' parameter and cannot be assigned")
        self.refused(prog("  int[2] :: n = 1\n  call s(@n[1], @n)", "subroutine s(out int :: k, out int[] :: j)\n  @k = 1\n  @j = [2, 3]\nend subroutine\n"),
                     "passed as out and also as another argument")

    def test_calls_that_the_interpreter_rejects_are_refused(self):
        defs = "subroutine s(inout real[] :: x, real[] :: y)\n  @x[1] = 9.0\nend subroutine\n"
        self.refused(prog("  real[2] :: a = 1.0\n  call s(@a, a)", defs), "is passed as inout and also as another argument")
        self.refused(prog("  int :: n = 1\n  call s(n)", "subroutine s(inout int :: k)\n  @k = 2\nend subroutine\n"), "so mark it: @n")
        self.refused(prog("  const int :: n = 1\n  call t(@n)", "subroutine t(inout int :: k)\n  @k = 2\nend subroutine\n"),
                     "'n' is a constant and cannot be passed as inout")
        self.refused(prog("  int[3] :: a = [1, 2, 3]\n  int[2, 2] :: m = 1\n  println(mod(a, m))"), "mod() of an array")       # (arrays of two ranks)

    def test_a_program_with_a_type_error_stops_before_it_runs_as_in_the_interpreter(self):
        source = prog('  println("before")\n  int :: n = 2.5\n  println("after")', 'subroutine never()\n  int :: k\n  k = "x"\nend subroutine\n')
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "p.bor")
            open(path, "w").write(source)
            for done in (boreas("emit-c", path), boreas("build", path, "-o", os.path.join(tmp, "p"))):
                self.assertTrue(rejected_alike(self, path, done), done.stderr)
                self.assertEqual(done.stderr, "error: line 3: cannot assign string to int\n")   # the first by line
                self.assertEqual(done.stdout, "")
            self.assertFalse(os.path.exists(os.path.join(tmp, "p")))

    def test_the_line_is_named(self):
        self.refused(prog('  int :: n = 1\n  println(present(try_open("x", "read")), n)'), "(line 3)")


ARRAY_FIELD_GROUPS = [
    ('record r\n  int[3] :: v = 7\n  int[3] :: w = [1, 2, 3]\n  int[2] :: z\n  real[2] :: q\n  int32[2] :: n\nend record\nfunction total(int[] :: v) -> int\n  return sum(v)\nend function\n',
     {'print fields': 'r :: x\n  println(x.v, x.w, x.z, x.q, x.n)', 'assign whole': 'r :: x\n  x.w = [4, 5, 6]\n  println(x.w)', 'assign scalar': 'r :: x\n  x.w = 9\n  println(x.w)', 'assign wrong len': 'r :: x\n  x.w = [4, 5]\n  println(x.w)', 'assign int to real': 'r :: x\n  x.q = [1, 2]\n  println(x.q)', 'assign int32': 'r :: x\n  x.n = [1, 2]\n  println(x.n)', 'arith': 'r :: x\n  println(x.w * 2, sum(x.w), x.w + x.v)', 'copy': 'r :: x\n  r :: y\n  y = x\n  y.w[1] = 100\n  println(x.w, y.w)', 'from array': 'r :: x\n  int[3] :: a = [7, 8, 9]\n  x.w = a\n  a[1] = 0\n  println(x.w, a)', 'to array': 'r :: x\n  int[3] :: a\n  a = x.w\n  println(a)', 'pass in': 'r :: x\n  println(total(x.w))'}),
    ('record r\n  int[3] :: w = [1, 2, 3]\n  real[2] :: q = [0.5, 1.5]\n  int32[2] :: n\n  logical[2] :: b = true\nend record\nrecord outer\n  r :: inner\n  int[2] :: k = 4\nend record\nsubroutine double(inout int[] :: v)\n  int :: i\n  do i = 1, size(v)\n    @v[i] = v[i] * 2\n  end do\nend subroutine\nsubroutine fill(out r :: x)\n  @x.w = [9, 9, 9]\n  @x.q = [1.0, 2.0]\n  @x.n = [1, 2]\n  @x.b = false\nend subroutine\nsubroutine half(out r :: x)\n  @x.w = [9, 9, 9]\nend subroutine\nfunction sumf(r :: x) -> int\n  return sum(x.w) + size(x.q)\nend function\nfunction mk() -> r\n  r :: y\n  y.w = [7, 7, 7]\n  return y\nend function\n',
     {'inout field': 'r :: x\n  call double(@x.w)\n  println(x.w)', 'nested': 'outer :: o\n  o.inner.w = [4, 5, 6]\n  o.k = 1\n  println(o.inner.w, o.k, sum(o.inner.w))', 'array of records': 'r[2] :: a\n  a[2].w = [3, 3, 3]\n  println(a[1].w, a[2].w)', 'function call field': 'println(mk().w, sumf(mk()))', 'self assign': 'r :: x\n  x.w = x.w * 2\n  x.w = x.w + x.w\n  println(x.w)', 'int32 overflow': 'r :: x\n  int[2] :: big = [3000000000, 1]\n  x.n = big\n  println(x.n)', 'int32 scalar': 'r :: x\n  x.n = 3000000000\n  println(x.n)', 'logical': 'r :: x\n  x.b = [true, false]\n  println(x.b, count(x.b), any(x.b))', 'merge where': 'r :: x\n  println(merge(x.w, 0, x.w > 1))', 'print compare': 'r :: x\n  println(x.w == [1, 2, 3], x.w > 1)', 'loop': 'r :: x\n  int :: i\n  do i = 1, size(x.w)\n    x.w[i] = x.w[i] + i\n  end do\n  println(x.w)', 'each': 'r :: x\n  int :: v\n  do v in x.w\n    println(v)\n  end do', 'copy then change': 'r :: x\n  r :: y = x\n  y.w = 0\n  println(x.w, y.w)', 'optional record': 'r? :: x\n  println(1)', 'matmul dot': 'r :: x\n  println(dot_product(x.w, x.w))', 'shape mismatch binary': 'r :: x\n  println(x.w + [1, 2])'}),
    ('record seg\n  real :: a = 1.5\n  int[3] :: tags\n  real[2] :: q = 0.5\n  int32[2] :: n = [1, 2]\nend record\n',
     {'named': 'seg :: s = seg(tags = [4, 5, 6])\n  println(s.tags, s.q, s.n, s.a)', 'positional': 'seg :: s = seg(2.5, [4, 5, 6], [1.0, 2.0])\n  println(s)', 'wrong len': 'seg :: s = seg(tags = [1, 2])\n  println(s.tags)', 'in call': 'println(seg(tags = [1, 2, 3]).tags)'}),
]



@unittest.skipUnless(HAVE_CC, "needs a C compiler")
class ArrayFieldTests(unittest.TestCase):
    """A whole array field of a record (`x.w`): read as an array, assigned a value or an array, given in a constructor, passed
    and copied with its record, all the way the interpreter does it (the section `x.w[1:2]` is still refused)."""
    def test_array_fields_match_the_interpreter(self):
        for defs, cases in ARRAY_FIELD_GROUPS:
            for name, body in cases.items():
                with self.subTest(name):
                    same_as_interpreter(self, prog("  " + body, defs))

    def test_a_section_of_an_array_field(self):
        for body in ("r :: x\n  println(x.w[2:3])", "r :: x\n  x.w[1:2] = [8, 9]\n  println(x)"):
            with self.subTest(body):
                same_as_interpreter(self, prog("  " + body, ARRAY_FIELD_GROUPS[0][0]))


ENTRY_SECTION_DEFS = 'subroutine bump(inout int :: n)\n  @n = n + 1\nend subroutine\nsubroutine two(inout int :: a, inout int :: b)\n  @a = a + 1\n  @b = b + 10\nend subroutine\n'
ENTRY_SECTION_CASES = {'read section': 'map[string, int[]] :: m\n  m["a"] = [1, 2, 3]\n  m["b"] = [4, 5, 6]\n  println(m["a"][2:3], sum(m["a"][1:2]))', 'read all': 'map[string, int[]] :: m\n  m["a"] = [1, 2, 3]\n  m["b"] = [4, 5, 6]\n  println(m["a"][:], m["a"][::2])', 'to array': 'map[string, int[]] :: m\n  m["a"] = [1, 2, 3]\n  m["b"] = [4, 5, 6]\n  int[2] :: w = m["b"][1:2]\n  println(w)', 'assign section': 'map[string, int[]] :: m\n  m["a"] = [1, 2, 3]\n  m["b"] = [4, 5, 6]\n  m["b"][2:3] = [8, 9]\n  println(m["b"])', 'assign step': 'map[string, int[]] :: m\n  m["a"] = [1, 2, 3]\n  m["b"] = [4, 5, 6]\n  m["b"][1:3:2] = [8, 9]\n  println(m["b"])', 'assign all': 'map[string, int[]] :: m\n  m["a"] = [1, 2, 3]\n  m["b"] = [4, 5, 6]\n  m["b"][:] = [8, 9, 10]\n  println(m["b"])', 'assign scalar': 'map[string, int[]] :: m\n  m["a"] = [1, 2, 3]\n  m["b"] = [4, 5, 6]\n  m["b"][2:3] = 0\n  println(m["b"])', 'self times': 'map[string, int[]] :: m\n  m["a"] = [1, 2, 3]\n  m["b"] = [4, 5, 6]\n  m["b"][:] = m["b"] * 2\n  println(m["b"])', 'oob': 'map[string, int[]] :: m\n  m["a"] = [1, 2, 3]\n  m["b"] = [4, 5, 6]\n  println(m["a"][2:9])', 'back': 'map[string, int[]] :: m\n  m["a"] = [1, 2, 3]\n  m["b"] = [4, 5, 6]\n  int :: s = -1\n  println(m["a"][::s])', 'back2': 'map[string, int[]] :: m\n  m["a"] = [1, 2, 3]\n  m["b"] = [4, 5, 6]\n  println(m["a"][3:1:-1])', 'zero step': 'map[string, int[]] :: m\n  m["a"] = [1, 2, 3]\n  m["b"] = [4, 5, 6]\n  int :: s = 0\n  println(m["a"][1:2:s])', 'missing key': 'map[string, int[]] :: m\n  m["a"] = [1, 2, 3]\n  m["b"] = [4, 5, 6]\n  println(m["zz"][1:2])', 'shape mismatch': 'map[string, int[]] :: m\n  m["a"] = [1, 2, 3]\n  m["b"] = [4, 5, 6]\n  m["b"][1:2] = [1, 2, 3]', 'inout elem': 'map[string, int[]] :: m\n  m["a"] = [1, 2, 3]\n  m["b"] = [4, 5, 6]\n  call bump(@m["a"][2])\n  println(m["a"])', 'real map': 'map[string, real[]] :: q\n  q["a"] = [1.5, 2.5, 3.5]\n  q["a"][2:3] = [9, 8]\n  println(q["a"][2:3], q)'}
ENTRY_SECTION_MODULE = 'module reg\n  public map[string, int[]] :: rows\n  public subroutine put()\n    @rows["a"] = [1, 2, 3]\n    @rows["a"][2] = 9\n    @rows["a"][1:2] = [4, 5]\n  end subroutine\n  public function peek() -> int\n    return rows["a"][3] + sum(rows["a"][1:2])\n  end function\nend module reg\n'
ENTRY_SECTION_MODULE_PROGRAM = 'program t\n  use reg: rows, put, peek\n  call put()\n  println(rows, peek())\nend program\n'


@unittest.skipUnless(HAVE_CC, "needs a C compiler")
class EntrySectionTests(unittest.TestCase):
    """A section of an array that lives in a map (`m["a"][2:3]`), read or assigned, and `m[k][i]` of a module's map, the way
    the interpreter does it: the key is looked up first, then the section checked."""
    def test_sections_of_map_entries_match_the_interpreter(self):
        for name, body in ENTRY_SECTION_CASES.items():
            with self.subTest(name):
                same_as_interpreter(self, prog("  " + body, ENTRY_SECTION_DEFS))

    def test_a_modules_map_of_arrays_matches_the_interpreter(self):
        same_as_interpreter(self, ENTRY_SECTION_MODULE + ENTRY_SECTION_MODULE_PROGRAM)


OUT_RECORD_DEFS = """interface figure
  function name(self) -> string
end interface

record circle is figure
  real :: r = 1.0
  function name(self) -> string
    return "circle"
  end function
end record

record address
  string :: city
end record

record person
  string :: name
  address? :: home
  int? :: age
end record

record book
  int :: pages = 1
  map[string, int] :: stock
  set[string] :: tags
  string :: title
end record

record scene
  figure[2] :: items
  figure :: highlight
  int :: count = 0
  real[3] :: w = 0.5
end record

"""

# whole programs: an out record whose fields are optional, maps and sets, interfaces, or arrays with a default
OUT_RECORD_CASES = {
    'two calls loop': """subroutine fresh(out book :: b, int :: k)
  @b.title = "t"
  @b.pages = k
  if (k == 2) then
    @b.pages = 9
  end if
end subroutine
program t
  book :: b
  int :: i
  do i = 1, 3
    call fresh(@b, i)
    println(b)
  end do
end program t
""",
    'opt read before': """subroutine fill(out person :: p)
  @p.name = "x"
  println(present(p.home))
end subroutine
program t
  person :: p
  call fill(@p)
end program t
""",
    'opt assigned': """subroutine fill(out person :: p)
  @p.name = "x"
  @p.home = address("Oslo")
  @p.age = 3
  println(present(p.home), p.age)
end subroutine
program t
  person :: p
  call fill(@p)
  println(p.name, p.home.city, p.age)
end program t
""",
    'opt null': """subroutine fill(out person :: p)
  @p.name = "x"
  @p.home = null
  @p.age = null
  println(present(p.home), present(p.age))
end subroutine
program t
  person :: p
  p.home = address("Bergen")
  call fill(@p)
  println(p.name, present(p.home), present(p.age))
end program t
""",
    'opt age missing': """subroutine fill(out person :: p)
  @p.name = "x"
  @p.home = null
end subroutine
program t
  person :: p
  call fill(@p)
end program t
""",
    'map field in proc': """subroutine fresh(out book :: b)
  @b.title = "t"
  println(size(b.stock), size(b.tags))
  call add(@b.tags, "new")
  println(b.stock, b.tags)
end subroutine
program t
  book :: b
  b.stock["old"] = 1
  call add(@b.tags, "old")
  call fresh(@b)
  println(b)
  call fresh(@b)
  println(b)
end program t
""",
    'map field whole': """subroutine fresh(out book :: b)
  map[string, int] :: m
  m["z"] = 26
  @b.title = "t"
  @b.stock = m
end subroutine
program t
  book :: b
  call fresh(@b)
  println(b)
end program t
""",
    'title missing': """subroutine fresh(out book :: b)
  @b.pages = 2
end subroutine
program t
  book :: b
  call fresh(@b)
end program t
""",
    'read title before': """subroutine fresh(out book :: b)
  println(b.pages)
  println(b.title)
end subroutine
program t
  book :: b
  call fresh(@b)
end program t
""",
    'iface empty read after': """subroutine fill(out scene :: s)
  @s.count = 4
end subroutine
program t
  scene :: sc
  sc.highlight = circle()
  println(sc.highlight.name())
  call fill(@sc)
  println(sc.count, sc.w)
  println(sc.highlight.name())
end program t
""",
    'iface assigned': """subroutine fill(out scene :: s)
  @s.highlight = circle(2.0)
  @s.w = [1.0, 2.0, 3.0]
end subroutine
program t
  scene :: sc
  call fill(@sc)
  println(sc.highlight.name(), sc.count, sc.w)
  println(sc.items[1].name())
end program t
""",
    'print whole in proc': """subroutine fill(out scene :: s)
  println(s.w, s.count)
end subroutine
program t
  scene :: sc
  sc.count = 7
  call fill(@sc)
  println(sc.count)
end program t
""",
}


class OutRecordFieldTests(unittest.TestCase):
    """An out record starts as the interpreter's blank record: plain and optional fields with no value (each must be
    assigned before it is read, and before the call ends), maps and sets empty, interfaces empty (they may stay so),
    and a field with a default holding it."""
    def test_out_records_with_more_kinds_of_field_match_the_interpreter(self):
        for name, body in OUT_RECORD_CASES.items():
            with self.subTest(name):
                same_as_interpreter(self, OUT_RECORD_DEFS + body)


TEXT_PART_DEFS = """function loud(string :: x) -> string
  println("evaluated " + x)
  return x
end function

subroutine cap(inout string :: s, int :: k)
  @s[k] = "Z"
  @s[k:k] = loud("Y")
end subroutine

"""

# s[i] = "x" and s[lo:hi] = "..." (the bounds are checked before the value is worked out, and its length after)
TEXT_PART_CASES = {
    'index out first': """program t
  string :: s = "abc"
  s[9] = loud("x")
end program t
""",
    'index zero': """program t
  string :: s = "abc"
  s[0] = "x"
end program t
""",
    'slice outside first': """program t
  string :: s = "abc"
  s[2:5] = loud("xyzw")
end program t
""",
    'lo past hi+1': """program t
  string :: s = "abc"
  s[3:1] = ""
end program t
""",
    'empty part': """program t
  string :: s = "abc"
  s[3:2] = ""
  s[4:3] = ""
  s[1:0] = ""
  println(s)
end program t
""",
    'empty part wrong': """program t
  string :: s = "abc"
  s[2:1] = "q"
end program t
""",
    'open ends': """program t
  string :: s = "abcdef"
  s[:2] = "XY"
  s[5:] = "UV"
  println(s)
  s[:] = "123456"
  println(s)
  s[:] = s
  println(s)
  s[2:3] = s[5:6]
  println(s)
end program t
""",
    'empty string': """program t
  string :: s = ""
  s[:] = ""
  println("[" + s + "]")
  s[1] = "x"
end program t
""",
    'int32 index and loop': """program t
  string :: s = "hello world"
  int32 :: i
  do i = 1, 11, 2
    s[i] = "_"
  end do
  println(s)
end program t
""",
    'inout with side effect': """program t
  string :: w = "abcd"
  call cap(@w, 2)
  println(w)
  call cap(@w, 7)
end program t
""",
    'length with loud': """program t
  string :: s = "abc"
  s[1:2] = loud("x")
end program t
""",
    'in function local': """function shout(string :: x) -> string
  string :: y
  y = x
  y[1] = "!"
  return y
end function
program t
  println(shout("hey"), shout("a"))
  println(shout(""))
end program t
""",
    'step read in expr': """program t
  string :: s = "abcdef"
  println(loud("a") + s[1:5:2])
end program t
""",
    'step assign': """program t
  string :: s = "abcdef"
  s[1:5:2] = loud("abc")
end program t
""",
    'step after ok': """program t
  string :: s = "abcdef"
  s[1] = "z"
  println(s)
  println(s[::1])
end program t
""",
}

TEXT_PART_MODULE = """module keep
  public string :: g = "abc"

  public function f(string :: x) -> string
    return x
  end function
end module

subroutine poke()
  use keep: g
  @g[2:3] = "QQ"
end subroutine

program t
  use keep: g, f
  @g[1] = f("x")
  call poke()
  println(g)
end program
"""


class TextPartTests(unittest.TestCase):
    """Assigning to part of a text, as the interpreter does it: the target's bounds first, then the value, which must have
    the part's length; a step (`s[1:5:2]`) is the interpreter's error when it is reached."""
    def test_parts_of_texts_match_the_interpreter(self):
        for name, body in TEXT_PART_CASES.items():
            with self.subTest(name):
                same_as_interpreter(self, TEXT_PART_DEFS + body)

    def test_part_of_a_module_text_matches_the_interpreter(self):
        same_as_interpreter(self, TEXT_PART_MODULE)


# sum, product, maxval, minval, count, any and all with a dimension: one answer for each line along it
REDUCTION_DIM_CASES = {
    'overflow line': """program t
  int[2, 2] :: m = reshape([9223372036854775807, 1, 1, 1], [2, 2])
  println(sum(m, 1))
  println(sum(m, 2))
end program t
""",
    'int32 overflow': """program t
  int32[2, 2] :: m = reshape([2147483647, 1, 1, 1], [2, 2])
  println(sum(m, 1), product(m, 2))
  println(sum(m, 2))
end program t
""",
    'empty lines': """program t
  int[0, 3] :: m
  println(sum(m, 1), product(m, 1))
  println(sum(m, 2))
  println(maxval(m, 2))
  println(minval(m, 1))
end program t
""",
    'real32 rounding': """program t
  real32[3, 2] :: m = reshape([0.1, 0.2, 0.3, 1.0e7, 1.0, 1.0], [3, 2])
  println(sum(m, 1), sum(m, 2), product(m, 1))
end program t
""",
    'reals': """program t
  real[3, 2] :: m = reshape([0.1, 0.2, 0.3, 1.0e16, 1.0, -1.0e16], [3, 2])
  println(sum(m, 1), sum(m, 2), maxval(m, 1), minval(m, 2), product(m, 2))
end program t
""",
    'complex': """program t
  complex[2, 2] :: z = reshape([cmplx(1.0, 2.0), cmplx(3.0, -1.0), cmplx(0.5, 0.5), cmplx(2.0, 0.0)], [2, 2])
  println(sum(z, 1), product(z, 2))
end program t
""",
    'three d': """program t
  int[2, 3, 4] :: a
  int :: i
  a = reshape([(i * i - 7 * i do i = 1, 24)], [2, 3, 4])
  println(sum(a, 1))
  println(sum(a, 2))
  println(sum(a, 3))
  println(maxval(a, 2), minval(a, 3))
  println(sum(a, 4))
end program t
""",
    'logicals': """program t
  logical[2, 3] :: m = reshape([true, false, true, true, false, false], [2, 3])
  println(count(m, 1), count(m, 2), any(m, 1), all(m, 2), any(m, 2), all(m, 1))
  println(count(m, 0))
end program t
""",
    'vector dims': """program t
  int[4] :: v = [3, -1, 4, 1]
  logical[3] :: b = [true, false, true]
  println(sum(v, 1), product(v, 1), maxval(v, 1), minval(v, 1), count(b, 1), any(b, 1), all(b, 1))
  println(sum(v, 2))
end program t
""",
    'sections and expressions': """program t
  int[3, 4] :: m
  int :: i
  m = reshape([(i do i = 1, 12)], [3, 4])
  println(sum(m[2:3, :], 1), sum(m[:, ::2], 2), sum(m * 2 - 1, 1), count(m > 5, 1), maxval(abs(m - 6), 2))
end program t
""",
    'in a function and loop': """function colsum(real[,] :: m) -> real[]
  return sum(m, 1)
end function
program t
  real[2, 3] :: m
  int :: k
  do k = 1, 3
    m = reshape([1.5, 2.5, 3.5, 4.5, 5.5, 6.5], [2, 3]) * k
    println(colsum(m), maxval(m, 1))
  end do
end program t
""",
}


class ReductionDimTests(unittest.TestCase):
    """`sum(m, 1)` and the like, as the interpreter has them: the lines in the order it takes them (the first of the other
    dimensions varying fastest), each added, checked or compared as for a whole array; a dimension out of range is its error."""
    def test_reductions_along_a_dimension_match_the_interpreter(self):
        for name, source in REDUCTION_DIM_CASES.items():
            with self.subTest(name):
                same_as_interpreter(self, source)


ELEMENT_CASES = {
    'each function': """program t
  int :: b = 0
  int[2,2] :: m = reshape([1,2,3,4],[2,2])
  int32[3] :: s = int32([7, -8, 9])
  println(mod([5, -6], 4), modulo([5, -6], 4), mod(m, 3), modulo(-7, [2, 3]))
  println(mod([5.5, -6.0], 4), modulo([5.5, -6.0], real32(4.0)))
  println(iand([1, 2, 3], 1), ior(m, 8), ieor(s, int32(1)), popcnt([1, 3, 7]), bitnot([0, 1]))
  println(ishft([1, 2], [1, -1]), btest([1, 2], 0), shiftl(s, 2), ibset([0, 0], [0, 3]), leadz(s), trailz([8, 16]), bit_size(s))
  println(mod(s, int32(4)), modulo(s, 4), sign([1, -2], -1), dim([5, 1], 3), atan2([1.0, 2.0], 1.0), hypot([3.0], [4.0]))
  println(mod([5, 6], [b, 1]))
end program t
""",
    'shapes that differ': """program t
  println(mod([5, 6], [1, 2, 3]))
end program t
""",
    'the shapes before a zero': """program t
  println(mod([5, 6], [0, 2, 3]))
end program t
""",
    'modulo by zero names the array': """program t
  int :: b = 0
  println(modulo([5.0, 6.0], b))
end program t
""",
    'a shift out of range': """program t
  println(ishft([1, 2], 70))
end program t
""",
    'sign overflow': """program t
  println(sign([-9223372036854775807-1], 1))
end program t
""",
    'dim overflow': """program t
  println(dim([9223372036854775807], -1))
end program t
""",
    'hypot too large names the array': """program t
  println(hypot([real32(3e38)], real32(3e38)))
end program t
""",
    'hypot of reals': """program t
  println(hypot([1e308, 3.0], 1e308), hypot([3.0, 5.0], [4.0, 12.0]))
end program t
""",
    'use ieee: NaN': """use ieee
program t
  println(mod([5.0, 6.0], 0.0), mod([7, 8], 3))
end program t
""",
    'use ieee: whole numbers by zero': """use ieee
program t
  int :: b = 0
  println(mod([5, 6], b))
end program t
""",
    'mod by 0.0': """program t
  println(mod([5.0, 6.0], 0.0))
end program t
""",
    'a real32 beside the array': """program t
  println(mod(real32(0.1), [0.0]))
end program t
""",
    'a real beside the array': """program t
  real :: x = 1.0/3.0
  println(mod(x, [0.0]))
end program t
""",
    'mod of Infinity': """program t
  println(mod([infinity()], 2.0))
end program t
""",
    'modulo of Infinity': """program t
  println(modulo([infinity()], 2.0))
end program t
""",
    'modulo of NaN': """program t
  println(modulo([nan()], 2.0))
end program t
""",
    'mod of NaN': """program t
  println(mod([nan()], 2.0))
end program t
""",
    'a bit position out of range': """program t
  println(atan2([real32(1e30)], real32(1e-30)), btest([1], 70))
end program t
""",
    'int32 arrays': """program t
  println(mod(int32([5, 6]), 4), modulo(int32([5]), int32(0)))
end program t
""",
    'an empty array': """program t
  allocatable int[] :: e
  allocate e[0]
  println(mod(e, 0), iand(e, 1))
end program t
""",
    'the least int by -1': """program t
  int :: low = -9223372036854775807
  low = low - 1
  println(mod([low, 7], -1), modulo([low], -1))
end program t
""",
    'in an expression': """program t
  int[3] :: v = [10, 20, 30]
  int[3] :: w
  w = mod(v, 7) + iand(v, 6)
  println(w, sum(mod(v, [3, 4, 7])))
end program t
""",
    'a matrix': """program t
  real[2,3] :: m = reshape([1.0,2.0,3.0,4.0,5.0,6.0],[2,3])
  println(modulo(m, 2.5), dim(m, 3.0), sign(m, -1.0))
end program t
""",
    'int8 arrays': """program t
  int8[2] :: q = int8([5, 6])
  println(mod(q, int8(4)), iand(q, int8(3)))
end program t
""",
    'sections': """program t
  int[5] :: v = [1, 2, 3, 4, 5]
  println(mod(v[2:4], 2), ishft(v[::2], 1), iand(v[1:3], v[3:5]))
end program t
""",
}


class EachElementTests(unittest.TestCase):
    """mod, modulo, sign, dim, atan2, hypot and the bit functions of arrays (and single values beside them), element by
    element as the interpreter works them out: the shapes checked first, a division by zero or a result too large named
    by the arrays' shapes, the other messages by the element."""
    def test_functions_of_each_element_match_the_interpreter(self):
        for name, source in ELEMENT_CASES.items():
            with self.subTest(name):
                same_as_interpreter(self, source)


MAP_ALIAS_CASES = {
    'two elements at different indexes': 'subroutine two(inout int :: a, inout int :: b)\n  @a = a + b\nend subroutine\n\nsubroutine one(inout int :: a, int :: b)\n  @a = a + b\nend subroutine\n\nsubroutine mix(inout int[] :: v, inout int :: n)\n  @n = 0\nend subroutine\n\nsubroutine mixi(int[] :: v, inout int :: n)\n  @n = 0\nend subroutine\n\nsubroutine both(inout int[] :: a, inout int[] :: b)\n  @a[1] = 9\nend subroutine\n\nsubroutine whole(inout map[string, int[]] :: w, inout int :: n)\n  @n = 0\nend subroutine\n\nsubroutine wholei(map[string, int[]] :: w, inout int :: n)\n  @n = 0\nend subroutine\n\nprogram t\n  map[string, int[]] :: m\n  map[string, int[]] :: q\n  string :: k = "a"\n  int :: i = 1\n  m["a"] = [1, 2]\n  m["b"] = [5, 6]\n  q["a"] = [7, 8]\n  call two(@m["a"][1], @m["a"][2])\n  println(m)\nend program t\n',
    'two elements at one index (the key in a variable)': 'subroutine two(inout int :: a, inout int :: b)\n  @a = a + b\nend subroutine\n\nsubroutine one(inout int :: a, int :: b)\n  @a = a + b\nend subroutine\n\nsubroutine mix(inout int[] :: v, inout int :: n)\n  @n = 0\nend subroutine\n\nsubroutine mixi(int[] :: v, inout int :: n)\n  @n = 0\nend subroutine\n\nsubroutine both(inout int[] :: a, inout int[] :: b)\n  @a[1] = 9\nend subroutine\n\nsubroutine whole(inout map[string, int[]] :: w, inout int :: n)\n  @n = 0\nend subroutine\n\nsubroutine wholei(map[string, int[]] :: w, inout int :: n)\n  @n = 0\nend subroutine\n\nprogram t\n  map[string, int[]] :: m\n  map[string, int[]] :: q\n  string :: k = "a"\n  int :: i = 1\n  m["a"] = [1, 2]\n  m["b"] = [5, 6]\n  q["a"] = [7, 8]\n  call two(@m["a"][1], @m[k][i])\n  println(m)\nend program t\n',
    'elements of two entries': 'subroutine two(inout int :: a, inout int :: b)\n  @a = a + b\nend subroutine\n\nsubroutine one(inout int :: a, int :: b)\n  @a = a + b\nend subroutine\n\nsubroutine mix(inout int[] :: v, inout int :: n)\n  @n = 0\nend subroutine\n\nsubroutine mixi(int[] :: v, inout int :: n)\n  @n = 0\nend subroutine\n\nsubroutine both(inout int[] :: a, inout int[] :: b)\n  @a[1] = 9\nend subroutine\n\nsubroutine whole(inout map[string, int[]] :: w, inout int :: n)\n  @n = 0\nend subroutine\n\nsubroutine wholei(map[string, int[]] :: w, inout int :: n)\n  @n = 0\nend subroutine\n\nprogram t\n  map[string, int[]] :: m\n  map[string, int[]] :: q\n  string :: k = "a"\n  int :: i = 1\n  m["a"] = [1, 2]\n  m["b"] = [5, 6]\n  q["a"] = [7, 8]\n  call two(@m["a"][1], @m["b"][1])\n  println(m)\nend program t\n',
    'an entry and its element': 'subroutine two(inout int :: a, inout int :: b)\n  @a = a + b\nend subroutine\n\nsubroutine one(inout int :: a, int :: b)\n  @a = a + b\nend subroutine\n\nsubroutine mix(inout int[] :: v, inout int :: n)\n  @n = 0\nend subroutine\n\nsubroutine mixi(int[] :: v, inout int :: n)\n  @n = 0\nend subroutine\n\nsubroutine both(inout int[] :: a, inout int[] :: b)\n  @a[1] = 9\nend subroutine\n\nsubroutine whole(inout map[string, int[]] :: w, inout int :: n)\n  @n = 0\nend subroutine\n\nsubroutine wholei(map[string, int[]] :: w, inout int :: n)\n  @n = 0\nend subroutine\n\nprogram t\n  map[string, int[]] :: m\n  map[string, int[]] :: q\n  string :: k = "a"\n  int :: i = 1\n  m["a"] = [1, 2]\n  m["b"] = [5, 6]\n  q["a"] = [7, 8]\n  call mix(@m["a"], @m["a"][1])\n  println(m)\nend program t\n',
    'an entry and an element of another': 'subroutine two(inout int :: a, inout int :: b)\n  @a = a + b\nend subroutine\n\nsubroutine one(inout int :: a, int :: b)\n  @a = a + b\nend subroutine\n\nsubroutine mix(inout int[] :: v, inout int :: n)\n  @n = 0\nend subroutine\n\nsubroutine mixi(int[] :: v, inout int :: n)\n  @n = 0\nend subroutine\n\nsubroutine both(inout int[] :: a, inout int[] :: b)\n  @a[1] = 9\nend subroutine\n\nsubroutine whole(inout map[string, int[]] :: w, inout int :: n)\n  @n = 0\nend subroutine\n\nsubroutine wholei(map[string, int[]] :: w, inout int :: n)\n  @n = 0\nend subroutine\n\nprogram t\n  map[string, int[]] :: m\n  map[string, int[]] :: q\n  string :: k = "a"\n  int :: i = 1\n  m["a"] = [1, 2]\n  m["b"] = [5, 6]\n  q["a"] = [7, 8]\n  call mix(@m["b"], @m["a"][1])\n  println(m)\nend program t\n',
    'an element of another entry': 'subroutine two(inout int :: a, inout int :: b)\n  @a = a + b\nend subroutine\n\nsubroutine one(inout int :: a, int :: b)\n  @a = a + b\nend subroutine\n\nsubroutine mix(inout int[] :: v, inout int :: n)\n  @n = 0\nend subroutine\n\nsubroutine mixi(int[] :: v, inout int :: n)\n  @n = 0\nend subroutine\n\nsubroutine both(inout int[] :: a, inout int[] :: b)\n  @a[1] = 9\nend subroutine\n\nsubroutine whole(inout map[string, int[]] :: w, inout int :: n)\n  @n = 0\nend subroutine\n\nsubroutine wholei(map[string, int[]] :: w, inout int :: n)\n  @n = 0\nend subroutine\n\nprogram t\n  map[string, int[]] :: m\n  map[string, int[]] :: q\n  string :: k = "a"\n  int :: i = 1\n  m["a"] = [1, 2]\n  m["b"] = [5, 6]\n  q["a"] = [7, 8]\n  call mix(@m["a"], @m["b"][1])\n  println(m)\nend program t\n',
    'elements of two maps': 'subroutine two(inout int :: a, inout int :: b)\n  @a = a + b\nend subroutine\n\nsubroutine one(inout int :: a, int :: b)\n  @a = a + b\nend subroutine\n\nsubroutine mix(inout int[] :: v, inout int :: n)\n  @n = 0\nend subroutine\n\nsubroutine mixi(int[] :: v, inout int :: n)\n  @n = 0\nend subroutine\n\nsubroutine both(inout int[] :: a, inout int[] :: b)\n  @a[1] = 9\nend subroutine\n\nsubroutine whole(inout map[string, int[]] :: w, inout int :: n)\n  @n = 0\nend subroutine\n\nsubroutine wholei(map[string, int[]] :: w, inout int :: n)\n  @n = 0\nend subroutine\n\nprogram t\n  map[string, int[]] :: m\n  map[string, int[]] :: q\n  string :: k = "a"\n  int :: i = 1\n  m["a"] = [1, 2]\n  m["b"] = [5, 6]\n  q["a"] = [7, 8]\n  call two(@m["a"][1], @q["a"][1])\n  println(m)\nend program t\n',
    'a missing key first': 'subroutine two(inout int :: a, inout int :: b)\n  @a = a + b\nend subroutine\n\nsubroutine one(inout int :: a, int :: b)\n  @a = a + b\nend subroutine\n\nsubroutine mix(inout int[] :: v, inout int :: n)\n  @n = 0\nend subroutine\n\nsubroutine mixi(int[] :: v, inout int :: n)\n  @n = 0\nend subroutine\n\nsubroutine both(inout int[] :: a, inout int[] :: b)\n  @a[1] = 9\nend subroutine\n\nsubroutine whole(inout map[string, int[]] :: w, inout int :: n)\n  @n = 0\nend subroutine\n\nsubroutine wholei(map[string, int[]] :: w, inout int :: n)\n  @n = 0\nend subroutine\n\nprogram t\n  map[string, int[]] :: m\n  map[string, int[]] :: q\n  string :: k = "a"\n  int :: i = 1\n  m["a"] = [1, 2]\n  m["b"] = [5, 6]\n  q["a"] = [7, 8]\n  call two(@m["c"][1], @m["a"][1])\n  println(m)\nend program t\n',
    'a missing key second': 'subroutine two(inout int :: a, inout int :: b)\n  @a = a + b\nend subroutine\n\nsubroutine one(inout int :: a, int :: b)\n  @a = a + b\nend subroutine\n\nsubroutine mix(inout int[] :: v, inout int :: n)\n  @n = 0\nend subroutine\n\nsubroutine mixi(int[] :: v, inout int :: n)\n  @n = 0\nend subroutine\n\nsubroutine both(inout int[] :: a, inout int[] :: b)\n  @a[1] = 9\nend subroutine\n\nsubroutine whole(inout map[string, int[]] :: w, inout int :: n)\n  @n = 0\nend subroutine\n\nsubroutine wholei(map[string, int[]] :: w, inout int :: n)\n  @n = 0\nend subroutine\n\nprogram t\n  map[string, int[]] :: m\n  map[string, int[]] :: q\n  string :: k = "a"\n  int :: i = 1\n  m["a"] = [1, 2]\n  m["b"] = [5, 6]\n  q["a"] = [7, 8]\n  call two(@m["a"][1], @m["c"][1])\n  println(m)\nend program t\n',
    'an index out of bounds': 'subroutine two(inout int :: a, inout int :: b)\n  @a = a + b\nend subroutine\n\nsubroutine one(inout int :: a, int :: b)\n  @a = a + b\nend subroutine\n\nsubroutine mix(inout int[] :: v, inout int :: n)\n  @n = 0\nend subroutine\n\nsubroutine mixi(int[] :: v, inout int :: n)\n  @n = 0\nend subroutine\n\nsubroutine both(inout int[] :: a, inout int[] :: b)\n  @a[1] = 9\nend subroutine\n\nsubroutine whole(inout map[string, int[]] :: w, inout int :: n)\n  @n = 0\nend subroutine\n\nsubroutine wholei(map[string, int[]] :: w, inout int :: n)\n  @n = 0\nend subroutine\n\nprogram t\n  map[string, int[]] :: m\n  map[string, int[]] :: q\n  string :: k = "a"\n  int :: i = 1\n  m["a"] = [1, 2]\n  m["b"] = [5, 6]\n  q["a"] = [7, 8]\n  call two(@m["a"][3], @m["a"][1])\n  println(m)\nend program t\n',
    'one array entry twice': 'subroutine two(inout int :: a, inout int :: b)\n  @a = a + b\nend subroutine\n\nsubroutine one(inout int :: a, int :: b)\n  @a = a + b\nend subroutine\n\nsubroutine mix(inout int[] :: v, inout int :: n)\n  @n = 0\nend subroutine\n\nsubroutine mixi(int[] :: v, inout int :: n)\n  @n = 0\nend subroutine\n\nsubroutine both(inout int[] :: a, inout int[] :: b)\n  @a[1] = 9\nend subroutine\n\nsubroutine whole(inout map[string, int[]] :: w, inout int :: n)\n  @n = 0\nend subroutine\n\nsubroutine wholei(map[string, int[]] :: w, inout int :: n)\n  @n = 0\nend subroutine\n\nprogram t\n  map[string, int[]] :: m\n  map[string, int[]] :: q\n  string :: k = "a"\n  int :: i = 1\n  m["a"] = [1, 2]\n  m["b"] = [5, 6]\n  q["a"] = [7, 8]\n  call both(@m["a"], @m[k])\n  println(m)\nend program t\n',
    'two array entries': 'subroutine two(inout int :: a, inout int :: b)\n  @a = a + b\nend subroutine\n\nsubroutine one(inout int :: a, int :: b)\n  @a = a + b\nend subroutine\n\nsubroutine mix(inout int[] :: v, inout int :: n)\n  @n = 0\nend subroutine\n\nsubroutine mixi(int[] :: v, inout int :: n)\n  @n = 0\nend subroutine\n\nsubroutine both(inout int[] :: a, inout int[] :: b)\n  @a[1] = 9\nend subroutine\n\nsubroutine whole(inout map[string, int[]] :: w, inout int :: n)\n  @n = 0\nend subroutine\n\nsubroutine wholei(map[string, int[]] :: w, inout int :: n)\n  @n = 0\nend subroutine\n\nprogram t\n  map[string, int[]] :: m\n  map[string, int[]] :: q\n  string :: k = "a"\n  int :: i = 1\n  m["a"] = [1, 2]\n  m["b"] = [5, 6]\n  q["a"] = [7, 8]\n  call both(@m["a"], @m["b"])\n  println(m)\nend program t\n',
    'several calls': 'subroutine two(inout int :: a, inout int :: b)\n  @a = a + b\nend subroutine\n\nsubroutine one(inout int :: a, int :: b)\n  @a = a + b\nend subroutine\n\nsubroutine mix(inout int[] :: v, inout int :: n)\n  @n = 0\nend subroutine\n\nsubroutine mixi(int[] :: v, inout int :: n)\n  @n = 0\nend subroutine\n\nsubroutine both(inout int[] :: a, inout int[] :: b)\n  @a[1] = 9\nend subroutine\n\nsubroutine whole(inout map[string, int[]] :: w, inout int :: n)\n  @n = 0\nend subroutine\n\nsubroutine wholei(map[string, int[]] :: w, inout int :: n)\n  @n = 0\nend subroutine\n\nprogram t\n  map[string, int[]] :: m\n  map[string, int[]] :: q\n  string :: k = "a"\n  int :: i = 1\n  m["a"] = [1, 2]\n  m["b"] = [5, 6]\n  q["a"] = [7, 8]\n  call two(@m["b"][2], @m["a"][1])\n  call mix(@m[k], @m["b"][i])\n  call two(@m["b"][i], @m["b"][i + 1])\n  println(m)\n  call mix(@m["b"], @m["b"][2])\n  println(m)\nend program t\n',
    'whole-number keys': 'subroutine two(inout real :: a, inout real :: b)\n  @a = a + b\nend subroutine\n\nprogram t\n  map[int, real[]] :: m\n  int :: j = 7\n  m[7] = [1.0, 2.0]\n  call two(@m[7][1], @m[7][2])\n  println(m)\n  call two(@m[7][2], @m[j][2])\nend program t\n',
    'a variable beside them': 'subroutine three(inout int :: a, inout int :: b, inout int :: c)\n  @a = a + b + c\nend subroutine\n\nprogram t\n  map[string, int[]] :: m\n  int :: x = 1\n  m["a"] = [1, 2]\n  call three(@x, @m["a"][1], @m["a"][1])\nend program t\n',
    'a map parameter': 'subroutine two(inout int :: a, inout int :: b)\n  @a = a + b\nend subroutine\n\nsubroutine go(inout map[string, int[]] :: m)\n  call two(@m["a"][1], @m["a"][2])\n  println(m)\n  call two(@m["a"][2], @m["a"][2])\nend subroutine\n\nprogram t\n  map[string, int[]] :: m\n  m["a"] = [1, 2]\n  call go(@m)\nend program t\n',
    'a map field of a record': 'record shelf\n  map[string, int[]] :: m\nend record\n\nsubroutine both(inout int[] :: a, inout int[] :: b)\n  @a[1] = 9\nend subroutine\n\nprogram t\n  shelf :: r\n  string :: k = "a"\n  r.m["a"] = [1, 2]\n  r.m["b"] = [3]\n  call both(@r.m["a"], @r.m["b"])\n  println(r)\n  call both(@r.m["a"], @r.m[k])\nend program t\n',
    'out elements': 'subroutine put(out int :: a, out int :: b)\n  @a = 1\n  @b = 2\nend subroutine\n\nprogram t\n  map[string, int[]] :: m\n  m["a"] = [5, 6]\n  call put(@m["a"][2], @m["a"][1])\n  println(m)\n  call put(@m["a"][2], @m["a"][2])\nend program t\n',
    'an index read from another map (entry and element)': 'subroutine two(inout int :: a, inout int :: b)\n  @a = a + b\nend subroutine\n\nsubroutine one(inout int :: a, int :: b)\n  @a = a + b\nend subroutine\n\nsubroutine mix(inout int[] :: v, inout int :: n)\n  @n = 0\nend subroutine\n\nsubroutine mixi(int[] :: v, inout int :: n)\n  @n = 0\nend subroutine\n\nsubroutine whole(inout map[string, int[]] :: w, inout int :: n)\n  @n = 0\nend subroutine\n\nsubroutine wholei(map[string, int[]] :: w, inout int :: n)\n  @n = 0\nend subroutine\n\nprogram t\n  map[string, int[]] :: m\n  map[string, int[]] :: q\n  map[string, int] :: ix\n  map[string, int[]] :: g\n  string :: k = "a"\n  int :: i = 1\n  m["a"] = [1, 2]\n  m["b"] = [5, 6]\n  q["a"] = [7, 8]\n  ix["k"] = 1\n  g["n"] = [2]\n  call mix(@m["a"], @m["a"][ix["k"]])\n  println(m)\nend program t\n',
    'an index read from another map (two elements)': 'subroutine two(inout int :: a, inout int :: b)\n  @a = a + b\nend subroutine\n\nsubroutine one(inout int :: a, int :: b)\n  @a = a + b\nend subroutine\n\nsubroutine mix(inout int[] :: v, inout int :: n)\n  @n = 0\nend subroutine\n\nsubroutine mixi(int[] :: v, inout int :: n)\n  @n = 0\nend subroutine\n\nsubroutine whole(inout map[string, int[]] :: w, inout int :: n)\n  @n = 0\nend subroutine\n\nsubroutine wholei(map[string, int[]] :: w, inout int :: n)\n  @n = 0\nend subroutine\n\nprogram t\n  map[string, int[]] :: m\n  map[string, int[]] :: q\n  map[string, int] :: ix\n  map[string, int[]] :: g\n  string :: k = "a"\n  int :: i = 1\n  m["a"] = [1, 2]\n  m["b"] = [5, 6]\n  q["a"] = [7, 8]\n  ix["k"] = 1\n  g["n"] = [2]\n  call two(@m["b"][ix["k"]], @m["b"][1])\n  println(m)\nend program t\n',
    'an index read from the same map': 'subroutine two(inout int :: a, inout int :: b)\n  @a = a + b\nend subroutine\n\nsubroutine one(inout int :: a, int :: b)\n  @a = a + b\nend subroutine\n\nsubroutine mix(inout int[] :: v, inout int :: n)\n  @n = 0\nend subroutine\n\nsubroutine mixi(int[] :: v, inout int :: n)\n  @n = 0\nend subroutine\n\nsubroutine whole(inout map[string, int[]] :: w, inout int :: n)\n  @n = 0\nend subroutine\n\nsubroutine wholei(map[string, int[]] :: w, inout int :: n)\n  @n = 0\nend subroutine\n\nprogram t\n  map[string, int[]] :: m\n  map[string, int[]] :: q\n  map[string, int] :: ix\n  map[string, int[]] :: g\n  string :: k = "a"\n  int :: i = 1\n  m["a"] = [1, 2]\n  m["b"] = [5, 6]\n  q["a"] = [7, 8]\n  ix["k"] = 1\n  g["n"] = [2]\n  call two(@m["b"][m["a"][1]], @m["a"][1])\n  println(m)\nend program t\n',
    'an index worked out from the same map': 'subroutine two(inout int :: a, inout int :: b)\n  @a = a + b\nend subroutine\n\nsubroutine one(inout int :: a, int :: b)\n  @a = a + b\nend subroutine\n\nsubroutine mix(inout int[] :: v, inout int :: n)\n  @n = 0\nend subroutine\n\nsubroutine mixi(int[] :: v, inout int :: n)\n  @n = 0\nend subroutine\n\nsubroutine whole(inout map[string, int[]] :: w, inout int :: n)\n  @n = 0\nend subroutine\n\nsubroutine wholei(map[string, int[]] :: w, inout int :: n)\n  @n = 0\nend subroutine\n\nprogram t\n  map[string, int[]] :: m\n  map[string, int[]] :: q\n  map[string, int] :: ix\n  map[string, int[]] :: g\n  string :: k = "a"\n  int :: i = 1\n  m["a"] = [1, 2]\n  m["b"] = [5, 6]\n  q["a"] = [7, 8]\n  ix["k"] = 1\n  g["n"] = [2]\n  call two(@m["a"][m["b"][1] - 3], @m["a"][1])\n  println(m)\nend program t\n',
}


class MapEntryAliasTests(unittest.TestCase):
    """Entries of one map and elements of its array entries passed as out or inout in one call: one place only when the keys
    (and indexes) are equal, which stops the program with the interpreter's message (an element named by its key)."""
    def test_entries_and_elements_of_one_map_match_the_interpreter(self):
        for name, source in MAP_ALIAS_CASES.items():
            with self.subTest(name):
                same_as_interpreter(self, source)


SELECT_TYPE_RECORD_CASES = {
    'own case first': 'interface figure\n  function area(self) -> real\nend interface\n\ninterface named\n  function name(self) -> string\nend interface\n\nrecord circle is figure\n  real :: r = 1.0\n  string :: label = "c"\n  function area(self) -> real\n    return 3.0 * self.r ** 2\n  end function\nend record\n\nrecord rect is figure\n  real :: w = 1.0\n  real :: h = 2.0\n  function area(self) -> real\n    return self.w * self.h\n  end function\nend record\n\nrecord plain\n  int :: n = 4\nend record\n\nrecord holder\n  circle :: c\nend record\n\nprogram t\n  circle :: c = circle(r = 2.0, label = "big")\n  select type c as p\n    case figure\n      println("fig", p.area())\n    case circle\n      println("circle", p.r, p.label)\n    case default\n      println("default")\n  end select\nend program t\n',
    'iface case': 'interface figure\n  function area(self) -> real\nend interface\n\ninterface named\n  function name(self) -> string\nend interface\n\nrecord circle is figure\n  real :: r = 1.0\n  string :: label = "c"\n  function area(self) -> real\n    return 3.0 * self.r ** 2\n  end function\nend record\n\nrecord rect is figure\n  real :: w = 1.0\n  real :: h = 2.0\n  function area(self) -> real\n    return self.w * self.h\n  end function\nend record\n\nrecord plain\n  int :: n = 4\nend record\n\nrecord holder\n  circle :: c\nend record\n\nprogram t\n  rect :: r = rect(w = 3.0)\n  select type r as p\n    case circle\n      println("circle")\n    case named\n      println("named")\n    case figure\n      println("fig", p.area())\n    case default\n      println("default")\n  end select\nend program t\n',
    'default case': 'interface figure\n  function area(self) -> real\nend interface\n\ninterface named\n  function name(self) -> string\nend interface\n\nrecord circle is figure\n  real :: r = 1.0\n  string :: label = "c"\n  function area(self) -> real\n    return 3.0 * self.r ** 2\n  end function\nend record\n\nrecord rect is figure\n  real :: w = 1.0\n  real :: h = 2.0\n  function area(self) -> real\n    return self.w * self.h\n  end function\nend record\n\nrecord plain\n  int :: n = 4\nend record\n\nrecord holder\n  circle :: c\nend record\n\nprogram t\n  plain :: q\n  select type q as p\n    case figure\n      println("fig")\n    case default\n      println("default", p.n)\n  end select\nend program t\n',
    'break and copy': 'interface figure\n  function area(self) -> real\nend interface\n\ninterface named\n  function name(self) -> string\nend interface\n\nrecord circle is figure\n  real :: r = 1.0\n  string :: label = "c"\n  function area(self) -> real\n    return 3.0 * self.r ** 2\n  end function\nend record\n\nrecord rect is figure\n  real :: w = 1.0\n  real :: h = 2.0\n  function area(self) -> real\n    return self.w * self.h\n  end function\nend record\n\nrecord plain\n  int :: n = 4\nend record\n\nrecord holder\n  circle :: c\nend record\n\nprogram t\n  circle :: c\n  select type c as p\n    case circle\n      if p.r > 0.5 then\n        break\n      end if\n      println("not here")\n    case default\n  end select\n  println(c.r)\nend program t\n',
    'element and field': 'interface figure\n  function area(self) -> real\nend interface\n\ninterface named\n  function name(self) -> string\nend interface\n\nrecord circle is figure\n  real :: r = 1.0\n  string :: label = "c"\n  function area(self) -> real\n    return 3.0 * self.r ** 2\n  end function\nend record\n\nrecord rect is figure\n  real :: w = 1.0\n  real :: h = 2.0\n  function area(self) -> real\n    return self.w * self.h\n  end function\nend record\n\nrecord plain\n  int :: n = 4\nend record\n\nrecord holder\n  circle :: c\nend record\n\nprogram t\n  circle[2] :: cs\n  holder :: h\n  cs[2].r = 5.0\n  select type cs[2] as p\n    case circle\n      println("el", p.r)\n    case default\n  end select\n  select type h.c as p\n    case figure\n      println("field", p.area())\n    case default\n  end select\nend program t\n',
    'is true false': 'interface figure\n  function area(self) -> real\nend interface\n\ninterface named\n  function name(self) -> string\nend interface\n\nrecord circle is figure\n  real :: r = 1.0\n  string :: label = "c"\n  function area(self) -> real\n    return 3.0 * self.r ** 2\n  end function\nend record\n\nrecord rect is figure\n  real :: w = 1.0\n  real :: h = 2.0\n  function area(self) -> real\n    return self.w * self.h\n  end function\nend record\n\nrecord plain\n  int :: n = 4\nend record\n\nrecord holder\n  circle :: c\nend record\n\nprogram t\n  circle :: c = circle(r = 0.5)\n  if c is circle as k then\n    println("yes", k.r)\n  end if\n  if c is rect as k2 then\n    println("no", k2.w)\n  else\n    println("not a rect")\n  end if\n  if c is figure then\n    println("figure")\n  end if\n  if c is named then\n    println("named")\n  else if c is rect then\n    println("rect")\n  else\n    println("neither")\n  end if\n  if c is figure as f then\n    println(f.area())\n  end if\nend program t\n',
    'in procedure': 'interface figure\n  function area(self) -> real\nend interface\n\ninterface named\n  function name(self) -> string\nend interface\n\nrecord circle is figure\n  real :: r = 1.0\n  string :: label = "c"\n  function area(self) -> real\n    return 3.0 * self.r ** 2\n  end function\nend record\n\nrecord rect is figure\n  real :: w = 1.0\n  real :: h = 2.0\n  function area(self) -> real\n    return self.w * self.h\n  end function\nend record\n\nrecord plain\n  int :: n = 4\nend record\n\nrecord holder\n  circle :: c\nend record\n\nsubroutine show(circle :: c, inout rect :: r)\n  select type c as p\n    case circle\n      println(p.r)\n    case default\n  end select\n  if r is figure as f then\n    println(f.area())\n  end if\nend subroutine\n\nprogram t\n  circle :: c\n  rect :: r\n  call show(c, @r)\nend program t\n',
    'select int': 'interface figure\n  function area(self) -> real\nend interface\n\ninterface named\n  function name(self) -> string\nend interface\n\nrecord circle is figure\n  real :: r = 1.0\n  string :: label = "c"\n  function area(self) -> real\n    return 3.0 * self.r ** 2\n  end function\nend record\n\nrecord rect is figure\n  real :: w = 1.0\n  real :: h = 2.0\n  function area(self) -> real\n    return self.w * self.h\n  end function\nend record\n\nrecord plain\n  int :: n = 4\nend record\n\nrecord holder\n  circle :: c\nend record\n\nprogram t\n  int :: x = 1\n  println("before")\n  select type x as p\n    case circle\n      println(p.r)\n    case default\n      println("d")\n  end select\nend program t\n',
    'is int': 'interface figure\n  function area(self) -> real\nend interface\n\ninterface named\n  function name(self) -> string\nend interface\n\nrecord circle is figure\n  real :: r = 1.0\n  string :: label = "c"\n  function area(self) -> real\n    return 3.0 * self.r ** 2\n  end function\nend record\n\nrecord rect is figure\n  real :: w = 1.0\n  real :: h = 2.0\n  function area(self) -> real\n    return self.w * self.h\n  end function\nend record\n\nrecord plain\n  int :: n = 4\nend record\n\nrecord holder\n  circle :: c\nend record\n\nprogram t\n  int :: x = 1\n  println("before")\n  if x is circle then\n    println("yes")\n  end if\nend program t\n',
    'select int32': 'interface figure\n  function area(self) -> real\nend interface\n\ninterface named\n  function name(self) -> string\nend interface\n\nrecord circle is figure\n  real :: r = 1.0\n  string :: label = "c"\n  function area(self) -> real\n    return 3.0 * self.r ** 2\n  end function\nend record\n\nrecord rect is figure\n  real :: w = 1.0\n  real :: h = 2.0\n  function area(self) -> real\n    return self.w * self.h\n  end function\nend record\n\nrecord plain\n  int :: n = 4\nend record\n\nrecord holder\n  circle :: c\nend record\n\nprogram t\n  int32 :: x = int32(1)\n  println("before")\n  select type x as p\n    case circle\n      println(p.r)\n    case default\n      println("d")\n  end select\nend program t\n',
    'is int32': 'interface figure\n  function area(self) -> real\nend interface\n\ninterface named\n  function name(self) -> string\nend interface\n\nrecord circle is figure\n  real :: r = 1.0\n  string :: label = "c"\n  function area(self) -> real\n    return 3.0 * self.r ** 2\n  end function\nend record\n\nrecord rect is figure\n  real :: w = 1.0\n  real :: h = 2.0\n  function area(self) -> real\n    return self.w * self.h\n  end function\nend record\n\nrecord plain\n  int :: n = 4\nend record\n\nrecord holder\n  circle :: c\nend record\n\nprogram t\n  int32 :: x = int32(1)\n  println("before")\n  if x is circle then\n    println("yes")\n  end if\nend program t\n',
    'select real32': 'interface figure\n  function area(self) -> real\nend interface\n\ninterface named\n  function name(self) -> string\nend interface\n\nrecord circle is figure\n  real :: r = 1.0\n  string :: label = "c"\n  function area(self) -> real\n    return 3.0 * self.r ** 2\n  end function\nend record\n\nrecord rect is figure\n  real :: w = 1.0\n  real :: h = 2.0\n  function area(self) -> real\n    return self.w * self.h\n  end function\nend record\n\nrecord plain\n  int :: n = 4\nend record\n\nrecord holder\n  circle :: c\nend record\n\nprogram t\n  real32 :: x\n  println("before")\n  select type x as p\n    case circle\n      println(p.r)\n    case default\n      println("d")\n  end select\nend program t\n',
    'is real32': 'interface figure\n  function area(self) -> real\nend interface\n\ninterface named\n  function name(self) -> string\nend interface\n\nrecord circle is figure\n  real :: r = 1.0\n  string :: label = "c"\n  function area(self) -> real\n    return 3.0 * self.r ** 2\n  end function\nend record\n\nrecord rect is figure\n  real :: w = 1.0\n  real :: h = 2.0\n  function area(self) -> real\n    return self.w * self.h\n  end function\nend record\n\nrecord plain\n  int :: n = 4\nend record\n\nrecord holder\n  circle :: c\nend record\n\nprogram t\n  real32 :: x\n  println("before")\n  if x is circle then\n    println("yes")\n  end if\nend program t\n',
    'select string': 'interface figure\n  function area(self) -> real\nend interface\n\ninterface named\n  function name(self) -> string\nend interface\n\nrecord circle is figure\n  real :: r = 1.0\n  string :: label = "c"\n  function area(self) -> real\n    return 3.0 * self.r ** 2\n  end function\nend record\n\nrecord rect is figure\n  real :: w = 1.0\n  real :: h = 2.0\n  function area(self) -> real\n    return self.w * self.h\n  end function\nend record\n\nrecord plain\n  int :: n = 4\nend record\n\nrecord holder\n  circle :: c\nend record\n\nprogram t\n  string :: x = "s"\n  println("before")\n  select type x as p\n    case circle\n      println(p.r)\n    case default\n      println("d")\n  end select\nend program t\n',
    'is string': 'interface figure\n  function area(self) -> real\nend interface\n\ninterface named\n  function name(self) -> string\nend interface\n\nrecord circle is figure\n  real :: r = 1.0\n  string :: label = "c"\n  function area(self) -> real\n    return 3.0 * self.r ** 2\n  end function\nend record\n\nrecord rect is figure\n  real :: w = 1.0\n  real :: h = 2.0\n  function area(self) -> real\n    return self.w * self.h\n  end function\nend record\n\nrecord plain\n  int :: n = 4\nend record\n\nrecord holder\n  circle :: c\nend record\n\nprogram t\n  string :: x = "s"\n  println("before")\n  if x is circle then\n    println("yes")\n  end if\nend program t\n',
    'select logical': 'interface figure\n  function area(self) -> real\nend interface\n\ninterface named\n  function name(self) -> string\nend interface\n\nrecord circle is figure\n  real :: r = 1.0\n  string :: label = "c"\n  function area(self) -> real\n    return 3.0 * self.r ** 2\n  end function\nend record\n\nrecord rect is figure\n  real :: w = 1.0\n  real :: h = 2.0\n  function area(self) -> real\n    return self.w * self.h\n  end function\nend record\n\nrecord plain\n  int :: n = 4\nend record\n\nrecord holder\n  circle :: c\nend record\n\nprogram t\n  logical :: x\n  println("before")\n  select type x as p\n    case circle\n      println(p.r)\n    case default\n      println("d")\n  end select\nend program t\n',
    'is logical': 'interface figure\n  function area(self) -> real\nend interface\n\ninterface named\n  function name(self) -> string\nend interface\n\nrecord circle is figure\n  real :: r = 1.0\n  string :: label = "c"\n  function area(self) -> real\n    return 3.0 * self.r ** 2\n  end function\nend record\n\nrecord rect is figure\n  real :: w = 1.0\n  real :: h = 2.0\n  function area(self) -> real\n    return self.w * self.h\n  end function\nend record\n\nrecord plain\n  int :: n = 4\nend record\n\nrecord holder\n  circle :: c\nend record\n\nprogram t\n  logical :: x\n  println("before")\n  if x is circle then\n    println("yes")\n  end if\nend program t\n',
    'select complex': 'interface figure\n  function area(self) -> real\nend interface\n\ninterface named\n  function name(self) -> string\nend interface\n\nrecord circle is figure\n  real :: r = 1.0\n  string :: label = "c"\n  function area(self) -> real\n    return 3.0 * self.r ** 2\n  end function\nend record\n\nrecord rect is figure\n  real :: w = 1.0\n  real :: h = 2.0\n  function area(self) -> real\n    return self.w * self.h\n  end function\nend record\n\nrecord plain\n  int :: n = 4\nend record\n\nrecord holder\n  circle :: c\nend record\n\nprogram t\n  complex :: x\n  println("before")\n  select type x as p\n    case circle\n      println(p.r)\n    case default\n      println("d")\n  end select\nend program t\n',
    'is complex': 'interface figure\n  function area(self) -> real\nend interface\n\ninterface named\n  function name(self) -> string\nend interface\n\nrecord circle is figure\n  real :: r = 1.0\n  string :: label = "c"\n  function area(self) -> real\n    return 3.0 * self.r ** 2\n  end function\nend record\n\nrecord rect is figure\n  real :: w = 1.0\n  real :: h = 2.0\n  function area(self) -> real\n    return self.w * self.h\n  end function\nend record\n\nrecord plain\n  int :: n = 4\nend record\n\nrecord holder\n  circle :: c\nend record\n\nprogram t\n  complex :: x\n  println("before")\n  if x is circle then\n    println("yes")\n  end if\nend program t\n',
    'select array': 'interface figure\n  function area(self) -> real\nend interface\n\ninterface named\n  function name(self) -> string\nend interface\n\nrecord circle is figure\n  real :: r = 1.0\n  string :: label = "c"\n  function area(self) -> real\n    return 3.0 * self.r ** 2\n  end function\nend record\n\nrecord rect is figure\n  real :: w = 1.0\n  real :: h = 2.0\n  function area(self) -> real\n    return self.w * self.h\n  end function\nend record\n\nrecord plain\n  int :: n = 4\nend record\n\nrecord holder\n  circle :: c\nend record\n\nprogram t\n  int[3] :: x\n  println("before")\n  select type x as p\n    case circle\n      println(p.r)\n    case default\n      println("d")\n  end select\nend program t\n',
    'is array': 'interface figure\n  function area(self) -> real\nend interface\n\ninterface named\n  function name(self) -> string\nend interface\n\nrecord circle is figure\n  real :: r = 1.0\n  string :: label = "c"\n  function area(self) -> real\n    return 3.0 * self.r ** 2\n  end function\nend record\n\nrecord rect is figure\n  real :: w = 1.0\n  real :: h = 2.0\n  function area(self) -> real\n    return self.w * self.h\n  end function\nend record\n\nrecord plain\n  int :: n = 4\nend record\n\nrecord holder\n  circle :: c\nend record\n\nprogram t\n  int[3] :: x\n  println("before")\n  if x is circle then\n    println("yes")\n  end if\nend program t\n',
    'select rarray': 'interface figure\n  function area(self) -> real\nend interface\n\ninterface named\n  function name(self) -> string\nend interface\n\nrecord circle is figure\n  real :: r = 1.0\n  string :: label = "c"\n  function area(self) -> real\n    return 3.0 * self.r ** 2\n  end function\nend record\n\nrecord rect is figure\n  real :: w = 1.0\n  real :: h = 2.0\n  function area(self) -> real\n    return self.w * self.h\n  end function\nend record\n\nrecord plain\n  int :: n = 4\nend record\n\nrecord holder\n  circle :: c\nend record\n\nprogram t\n  real[2, 2] :: x\n  println("before")\n  select type x as p\n    case circle\n      println(p.r)\n    case default\n      println("d")\n  end select\nend program t\n',
    'is rarray': 'interface figure\n  function area(self) -> real\nend interface\n\ninterface named\n  function name(self) -> string\nend interface\n\nrecord circle is figure\n  real :: r = 1.0\n  string :: label = "c"\n  function area(self) -> real\n    return 3.0 * self.r ** 2\n  end function\nend record\n\nrecord rect is figure\n  real :: w = 1.0\n  real :: h = 2.0\n  function area(self) -> real\n    return self.w * self.h\n  end function\nend record\n\nrecord plain\n  int :: n = 4\nend record\n\nrecord holder\n  circle :: c\nend record\n\nprogram t\n  real[2, 2] :: x\n  println("before")\n  if x is circle then\n    println("yes")\n  end if\nend program t\n',
    'select sarray': 'interface figure\n  function area(self) -> real\nend interface\n\ninterface named\n  function name(self) -> string\nend interface\n\nrecord circle is figure\n  real :: r = 1.0\n  string :: label = "c"\n  function area(self) -> real\n    return 3.0 * self.r ** 2\n  end function\nend record\n\nrecord rect is figure\n  real :: w = 1.0\n  real :: h = 2.0\n  function area(self) -> real\n    return self.w * self.h\n  end function\nend record\n\nrecord plain\n  int :: n = 4\nend record\n\nrecord holder\n  circle :: c\nend record\n\nprogram t\n  string[2] :: x\n  println("before")\n  select type x as p\n    case circle\n      println(p.r)\n    case default\n      println("d")\n  end select\nend program t\n',
    'is sarray': 'interface figure\n  function area(self) -> real\nend interface\n\ninterface named\n  function name(self) -> string\nend interface\n\nrecord circle is figure\n  real :: r = 1.0\n  string :: label = "c"\n  function area(self) -> real\n    return 3.0 * self.r ** 2\n  end function\nend record\n\nrecord rect is figure\n  real :: w = 1.0\n  real :: h = 2.0\n  function area(self) -> real\n    return self.w * self.h\n  end function\nend record\n\nrecord plain\n  int :: n = 4\nend record\n\nrecord holder\n  circle :: c\nend record\n\nprogram t\n  string[2] :: x\n  println("before")\n  if x is circle then\n    println("yes")\n  end if\nend program t\n',
    'corpus 48664d5d1ff6': 'interface figure\n  function name(self) -> string\n  function area(self) -> real\nend interface\n\nrecord circle is figure\n  string :: label = "circle"\n  real :: r = 1.0\n\n  function name(self) -> string\n    return self.label\n  end function\n\n  function area(self) -> real\n    return 3.0 * self.r ** 2\n  end function\n\n  subroutine grow(inout self, real :: factor)\n    @self.r = self.r * factor\n  end subroutine\nend record\n\nrecord rect\n  string :: label = "rect"\n  real :: w = 1.0\n  real :: h = 1.0\n\n  function name(self) -> string\n    return self.label\n  end function\n\n  function area(self) -> real\n    return self.w * self.h\n  end function\nend record\n\nsubroutine describe(figure :: f)\n  println(f.name(), f.area())\nend subroutine\n\nprogram t\n  circle :: c = circle(r = 3.0)\n  select type c as p\n    case circle\n      println(p.r)\n    case default\n  end select\nend program t\n',
    'corpus 6803e2e9003f': 'use ieee\n\nmodule animals\n  public interface animal_any\n    subroutine speak(self)\n    subroutine intro(self)\n  end interface\n  public record animal is animal_any\n    string :: name = "animal"\n\n    subroutine speak(self)\n      println(trim(self.name), " makes a sound")\n    end subroutine\n\n    subroutine intro(self)\n      println("I am ", trim(self.name))\n      call self.speak()\n    end subroutine\n  end record\n  public record dog is animal_any\n    string :: name = "animal"\n    int32 :: tricks = 2\n\n    subroutine speak(self)\n      println(trim(self.name), " barks", self.tricks)\n    end subroutine\n\n    subroutine intro(self)\n      println("I am ", trim(self.name))\n      call self.speak()\n    end subroutine\n  end record\n  public record puppy is animal_any\n    string :: name = "animal"\n    int32 :: tricks = 2\n\n    subroutine speak(self)\n      println(trim(self.name), " yips")\n    end subroutine\n\n    subroutine intro(self)\n      println("I am ", trim(self.name))\n      call self.speak()\n    end subroutine\n  end record\nend module animals\n\nsubroutine meet(animal_any :: x)\n  use animals: dog, puppy, animal_any\n  select type x as x_as\n    case dog\n      select type x_as as x_as\n        case puppy\n          println("puppy", x_as.tricks)\n        case default\n          println("dog", x_as.tricks)\n      end select\n    case puppy\n      select type x_as as x_as\n        case puppy\n          println("puppy", x_as.tricks)\n        case default\n          println("dog", x_as.tricks)\n      end select\n    case default\n      println("other")\n  end select\nend subroutine\n\nprogram demo\n  use animals: animal, dog, puppy\n  animal :: a\n  dog :: d\n  puppy :: p\n  d.name = "rex"\n  p.name = "bit"\n  call meet(a)\n  call meet(d)\n  call meet(p)\nend program demo\n',
    'select type on an unallocated array': 'interface figure\n  function area(self) -> real\nend interface\n\ninterface named\n  function name(self) -> string\nend interface\n\nrecord circle is figure\n  real :: r = 1.0\n  string :: label = "c"\n  function area(self) -> real\n    return 3.0 * self.r ** 2\n  end function\nend record\n\nrecord rect is figure\n  real :: w = 1.0\n  real :: h = 2.0\n  function area(self) -> real\n    return self.w * self.h\n  end function\nend record\n\nrecord plain\n  int :: n = 4\nend record\n\nrecord holder\n  circle :: c\nend record\n\nprogram t\n  allocatable int[] :: a\n  select type a as p\n    case default\n  end select\nend program t\n',
    'is on an unallocated array': 'interface figure\n  function area(self) -> real\nend interface\n\ninterface named\n  function name(self) -> string\nend interface\n\nrecord circle is figure\n  real :: r = 1.0\n  string :: label = "c"\n  function area(self) -> real\n    return 3.0 * self.r ** 2\n  end function\nend record\n\nrecord rect is figure\n  real :: w = 1.0\n  real :: h = 2.0\n  function area(self) -> real\n    return self.w * self.h\n  end function\nend record\n\nrecord plain\n  int :: n = 4\nend record\n\nrecord holder\n  circle :: c\nend record\n\nprogram t\n  allocatable int[] :: a\n  if a is circle then\n    println(1)\n  end if\nend program t\n',
    'a record that fits an interface it does not name': 'interface figure\n  function area(self) -> real\nend interface\n\ninterface named\n  function name(self) -> string\nend interface\n\nrecord circle is figure\n  real :: r = 1.0\n  string :: label = "c"\n  function area(self) -> real\n    return 3.0 * self.r ** 2\n  end function\nend record\n\nrecord rect is figure\n  real :: w = 1.0\n  real :: h = 2.0\n  function area(self) -> real\n    return self.w * self.h\n  end function\nend record\n\nrecord plain\n  int :: n = 4\nend record\n\nrecord holder\n  circle :: c\nend record\n\nrecord square\n  real :: s = 2.0\n  function area(self) -> real\n    return self.s ** 2\n  end function\nend record\n\nprogram t\n  square :: q\n  select type q as p\n    case figure\n      println(p.area())\n    case default\n      println("d")\n  end select\n  if q is figure as f then\n    println(f.area())\n  end if\nend program t\n',
}


class SelectTypeRecordTests(unittest.TestCase):
    """select type and `is` on a record (the case is known when compiling: its own, else the first interface it fits, else the
    default with the record itself) and on a number, text or array (the interpreter's error when the program gets there)."""
    def test_select_type_and_is_on_records_and_other_values_match_the_interpreter(self):
        for name, source in SELECT_TYPE_RECORD_CASES.items():
            with self.subTest(name):
                same_as_interpreter(self, source)


SECTION_INOUT_CASES = {
    'neg step': 'subroutine bump(inout int[] :: x)\n  int :: i\n  do i = 1, size(x)\n    @x[i] = x[i] + 100 * i\n  end do\nend subroutine\n\nsubroutine two(inout int[] :: x, inout int[] :: y)\n  @x = x + 1\n  @y = y * 2\nend subroutine\n\nsubroutine grow(inout int[] :: x, inout int :: n)\n  @x = x + n\n  @n = 1\nend subroutine\n\nsubroutine blk(inout real[,] :: b)\n  @b = b * 10.0\nend subroutine\n\nsubroutine flags(inout logical[] :: f)\n  @f = not f\nend subroutine\n\nsubroutine small(inout int32[] :: x)\n  @x = x + int32(1)\nend subroutine\n\nsubroutine bad(inout int[] :: x)\n  int[3] :: y\n  @x = y\nend subroutine\n\nprogram t\n  int[10] :: a = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]\n  int :: n = 4\n  call bump(@a[9:1:-3])\n  println(a)\nend program t\n',
    'empty': 'subroutine bump(inout int[] :: x)\n  int :: i\n  do i = 1, size(x)\n    @x[i] = x[i] + 100 * i\n  end do\nend subroutine\n\nsubroutine two(inout int[] :: x, inout int[] :: y)\n  @x = x + 1\n  @y = y * 2\nend subroutine\n\nsubroutine grow(inout int[] :: x, inout int :: n)\n  @x = x + n\n  @n = 1\nend subroutine\n\nsubroutine blk(inout real[,] :: b)\n  @b = b * 10.0\nend subroutine\n\nsubroutine flags(inout logical[] :: f)\n  @f = not f\nend subroutine\n\nsubroutine small(inout int32[] :: x)\n  @x = x + int32(1)\nend subroutine\n\nsubroutine bad(inout int[] :: x)\n  int[3] :: y\n  @x = y\nend subroutine\n\nprogram t\n  int[10] :: a = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]\n  int :: n = 4\n  call bump(@a[5:4])\n  println(a)\nend program t\n',
    'empty two': 'subroutine bump(inout int[] :: x)\n  int :: i\n  do i = 1, size(x)\n    @x[i] = x[i] + 100 * i\n  end do\nend subroutine\n\nsubroutine two(inout int[] :: x, inout int[] :: y)\n  @x = x + 1\n  @y = y * 2\nend subroutine\n\nsubroutine grow(inout int[] :: x, inout int :: n)\n  @x = x + n\n  @n = 1\nend subroutine\n\nsubroutine blk(inout real[,] :: b)\n  @b = b * 10.0\nend subroutine\n\nsubroutine flags(inout logical[] :: f)\n  @f = not f\nend subroutine\n\nsubroutine small(inout int32[] :: x)\n  @x = x + int32(1)\nend subroutine\n\nsubroutine bad(inout int[] :: x)\n  int[3] :: y\n  @x = y\nend subroutine\n\nprogram t\n  int[10] :: a = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]\n  int :: n = 4\n  call two(@a[5:4], @a[1:10])\n  println(a)\nend program t\n',
    'out of bounds': 'subroutine bump(inout int[] :: x)\n  int :: i\n  do i = 1, size(x)\n    @x[i] = x[i] + 100 * i\n  end do\nend subroutine\n\nsubroutine two(inout int[] :: x, inout int[] :: y)\n  @x = x + 1\n  @y = y * 2\nend subroutine\n\nsubroutine grow(inout int[] :: x, inout int :: n)\n  @x = x + n\n  @n = 1\nend subroutine\n\nsubroutine blk(inout real[,] :: b)\n  @b = b * 10.0\nend subroutine\n\nsubroutine flags(inout logical[] :: f)\n  @f = not f\nend subroutine\n\nsubroutine small(inout int32[] :: x)\n  @x = x + int32(1)\nend subroutine\n\nsubroutine bad(inout int[] :: x)\n  int[3] :: y\n  @x = y\nend subroutine\n\nprogram t\n  int[10] :: a = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]\n  int :: n = 4\n  call bump(@a[2:11])\nend program t\n',
    'zero step': 'subroutine bump(inout int[] :: x)\n  int :: i\n  do i = 1, size(x)\n    @x[i] = x[i] + 100 * i\n  end do\nend subroutine\n\nsubroutine two(inout int[] :: x, inout int[] :: y)\n  @x = x + 1\n  @y = y * 2\nend subroutine\n\nsubroutine grow(inout int[] :: x, inout int :: n)\n  @x = x + n\n  @n = 1\nend subroutine\n\nsubroutine blk(inout real[,] :: b)\n  @b = b * 10.0\nend subroutine\n\nsubroutine flags(inout logical[] :: f)\n  @f = not f\nend subroutine\n\nsubroutine small(inout int32[] :: x)\n  @x = x + int32(1)\nend subroutine\n\nsubroutine bad(inout int[] :: x)\n  int[3] :: y\n  @x = y\nend subroutine\n\nprogram t\n  int[10] :: a = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]\n  int :: n = 4\n  call bump(@a[1:5:0])\nend program t\n',
    'n changes': 'subroutine bump(inout int[] :: x)\n  int :: i\n  do i = 1, size(x)\n    @x[i] = x[i] + 100 * i\n  end do\nend subroutine\n\nsubroutine two(inout int[] :: x, inout int[] :: y)\n  @x = x + 1\n  @y = y * 2\nend subroutine\n\nsubroutine grow(inout int[] :: x, inout int :: n)\n  @x = x + n\n  @n = 1\nend subroutine\n\nsubroutine blk(inout real[,] :: b)\n  @b = b * 10.0\nend subroutine\n\nsubroutine flags(inout logical[] :: f)\n  @f = not f\nend subroutine\n\nsubroutine small(inout int32[] :: x)\n  @x = x + int32(1)\nend subroutine\n\nsubroutine bad(inout int[] :: x)\n  int[3] :: y\n  @x = y\nend subroutine\n\nprogram t\n  int[10] :: a = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]\n  int :: n = 4\n  call grow(@a[1:n], @n)\n  println(a, n)\nend program t\n',
    'disjoint steps': 'subroutine bump(inout int[] :: x)\n  int :: i\n  do i = 1, size(x)\n    @x[i] = x[i] + 100 * i\n  end do\nend subroutine\n\nsubroutine two(inout int[] :: x, inout int[] :: y)\n  @x = x + 1\n  @y = y * 2\nend subroutine\n\nsubroutine grow(inout int[] :: x, inout int :: n)\n  @x = x + n\n  @n = 1\nend subroutine\n\nsubroutine blk(inout real[,] :: b)\n  @b = b * 10.0\nend subroutine\n\nsubroutine flags(inout logical[] :: f)\n  @f = not f\nend subroutine\n\nsubroutine small(inout int32[] :: x)\n  @x = x + int32(1)\nend subroutine\n\nsubroutine bad(inout int[] :: x)\n  int[3] :: y\n  @x = y\nend subroutine\n\nprogram t\n  int[10] :: a = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]\n  int :: n = 4\n  call two(@a[1:10:3], @a[2:10:3])\n  println(a)\nend program t\n',
    'meet steps': 'subroutine bump(inout int[] :: x)\n  int :: i\n  do i = 1, size(x)\n    @x[i] = x[i] + 100 * i\n  end do\nend subroutine\n\nsubroutine two(inout int[] :: x, inout int[] :: y)\n  @x = x + 1\n  @y = y * 2\nend subroutine\n\nsubroutine grow(inout int[] :: x, inout int :: n)\n  @x = x + n\n  @n = 1\nend subroutine\n\nsubroutine blk(inout real[,] :: b)\n  @b = b * 10.0\nend subroutine\n\nsubroutine flags(inout logical[] :: f)\n  @f = not f\nend subroutine\n\nsubroutine small(inout int32[] :: x)\n  @x = x + int32(1)\nend subroutine\n\nsubroutine bad(inout int[] :: x)\n  int[3] :: y\n  @x = y\nend subroutine\n\nprogram t\n  int[10] :: a = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]\n  int :: n = 4\n  call two(@a[1:10:3], @a[10:1:-2])\n  println(a)\nend program t\n',
    'meet neg': 'subroutine bump(inout int[] :: x)\n  int :: i\n  do i = 1, size(x)\n    @x[i] = x[i] + 100 * i\n  end do\nend subroutine\n\nsubroutine two(inout int[] :: x, inout int[] :: y)\n  @x = x + 1\n  @y = y * 2\nend subroutine\n\nsubroutine grow(inout int[] :: x, inout int :: n)\n  @x = x + n\n  @n = 1\nend subroutine\n\nsubroutine blk(inout real[,] :: b)\n  @b = b * 10.0\nend subroutine\n\nsubroutine flags(inout logical[] :: f)\n  @f = not f\nend subroutine\n\nsubroutine small(inout int32[] :: x)\n  @x = x + int32(1)\nend subroutine\n\nsubroutine bad(inout int[] :: x)\n  int[3] :: y\n  @x = y\nend subroutine\n\nprogram t\n  int[10] :: a = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]\n  int :: n = 4\n  call two(@a[10:1:-3], @a[4:5])\nend program t\n',
    'matrix block': 'subroutine bump(inout int[] :: x)\n  int :: i\n  do i = 1, size(x)\n    @x[i] = x[i] + 100 * i\n  end do\nend subroutine\n\nsubroutine two(inout int[] :: x, inout int[] :: y)\n  @x = x + 1\n  @y = y * 2\nend subroutine\n\nsubroutine grow(inout int[] :: x, inout int :: n)\n  @x = x + n\n  @n = 1\nend subroutine\n\nsubroutine blk(inout real[,] :: b)\n  @b = b * 10.0\nend subroutine\n\nsubroutine flags(inout logical[] :: f)\n  @f = not f\nend subroutine\n\nsubroutine small(inout int32[] :: x)\n  @x = x + int32(1)\nend subroutine\n\nsubroutine bad(inout int[] :: x)\n  int[3] :: y\n  @x = y\nend subroutine\n\nprogram t\n  real[3, 3] :: m = reshape([1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0], [3, 3])\n  call blk(@m[1:2, 2:3])\n  println(m)\nend program t\n',
    'matrix rows': 'subroutine bump(inout int[] :: x)\n  int :: i\n  do i = 1, size(x)\n    @x[i] = x[i] + 100 * i\n  end do\nend subroutine\n\nsubroutine two(inout int[] :: x, inout int[] :: y)\n  @x = x + 1\n  @y = y * 2\nend subroutine\n\nsubroutine grow(inout int[] :: x, inout int :: n)\n  @x = x + n\n  @n = 1\nend subroutine\n\nsubroutine blk(inout real[,] :: b)\n  @b = b * 10.0\nend subroutine\n\nsubroutine flags(inout logical[] :: f)\n  @f = not f\nend subroutine\n\nsubroutine small(inout int32[] :: x)\n  @x = x + int32(1)\nend subroutine\n\nsubroutine bad(inout int[] :: x)\n  int[3] :: y\n  @x = y\nend subroutine\n\nprogram t\n  int[3, 3] :: m = 1\n  call two(@m[1, :], @m[:, 1])\nend program t\n',
    'matrix rows ok': 'subroutine bump(inout int[] :: x)\n  int :: i\n  do i = 1, size(x)\n    @x[i] = x[i] + 100 * i\n  end do\nend subroutine\n\nsubroutine two(inout int[] :: x, inout int[] :: y)\n  @x = x + 1\n  @y = y * 2\nend subroutine\n\nsubroutine grow(inout int[] :: x, inout int :: n)\n  @x = x + n\n  @n = 1\nend subroutine\n\nsubroutine blk(inout real[,] :: b)\n  @b = b * 10.0\nend subroutine\n\nsubroutine flags(inout logical[] :: f)\n  @f = not f\nend subroutine\n\nsubroutine small(inout int32[] :: x)\n  @x = x + int32(1)\nend subroutine\n\nsubroutine bad(inout int[] :: x)\n  int[3] :: y\n  @x = y\nend subroutine\n\nprogram t\n  int[3, 3] :: m = 1\n  call two(@m[1, 2:3], @m[2:3, 1])\n  println(m)\nend program t\n',
    'logical': 'subroutine bump(inout int[] :: x)\n  int :: i\n  do i = 1, size(x)\n    @x[i] = x[i] + 100 * i\n  end do\nend subroutine\n\nsubroutine two(inout int[] :: x, inout int[] :: y)\n  @x = x + 1\n  @y = y * 2\nend subroutine\n\nsubroutine grow(inout int[] :: x, inout int :: n)\n  @x = x + n\n  @n = 1\nend subroutine\n\nsubroutine blk(inout real[,] :: b)\n  @b = b * 10.0\nend subroutine\n\nsubroutine flags(inout logical[] :: f)\n  @f = not f\nend subroutine\n\nsubroutine small(inout int32[] :: x)\n  @x = x + int32(1)\nend subroutine\n\nsubroutine bad(inout int[] :: x)\n  int[3] :: y\n  @x = y\nend subroutine\n\nprogram t\n  logical[5] :: f\n  call flags(@f[::2])\n  println(f)\nend program t\n',
    'int32': 'subroutine bump(inout int[] :: x)\n  int :: i\n  do i = 1, size(x)\n    @x[i] = x[i] + 100 * i\n  end do\nend subroutine\n\nsubroutine two(inout int[] :: x, inout int[] :: y)\n  @x = x + 1\n  @y = y * 2\nend subroutine\n\nsubroutine grow(inout int[] :: x, inout int :: n)\n  @x = x + n\n  @n = 1\nend subroutine\n\nsubroutine blk(inout real[,] :: b)\n  @b = b * 10.0\nend subroutine\n\nsubroutine flags(inout logical[] :: f)\n  @f = not f\nend subroutine\n\nsubroutine small(inout int32[] :: x)\n  @x = x + int32(1)\nend subroutine\n\nsubroutine bad(inout int[] :: x)\n  int[3] :: y\n  @x = y\nend subroutine\n\nprogram t\n  int32[3] :: s = int32([1, 2, 3])\n  call small(@s[2:])\n  println(s)\nend program t\n',
    'bad shape': 'subroutine bump(inout int[] :: x)\n  int :: i\n  do i = 1, size(x)\n    @x[i] = x[i] + 100 * i\n  end do\nend subroutine\n\nsubroutine two(inout int[] :: x, inout int[] :: y)\n  @x = x + 1\n  @y = y * 2\nend subroutine\n\nsubroutine grow(inout int[] :: x, inout int :: n)\n  @x = x + n\n  @n = 1\nend subroutine\n\nsubroutine blk(inout real[,] :: b)\n  @b = b * 10.0\nend subroutine\n\nsubroutine flags(inout logical[] :: f)\n  @f = not f\nend subroutine\n\nsubroutine small(inout int32[] :: x)\n  @x = x + int32(1)\nend subroutine\n\nsubroutine bad(inout int[] :: x)\n  int[3] :: y\n  @x = y\nend subroutine\n\nprogram t\n  int[10] :: a = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]\n  int :: n = 4\n  call bad(@a[1:5])\nend program t\n',
    'alloc': 'subroutine bump(inout int[] :: x)\n  int :: i\n  do i = 1, size(x)\n    @x[i] = x[i] + 100 * i\n  end do\nend subroutine\n\nsubroutine two(inout int[] :: x, inout int[] :: y)\n  @x = x + 1\n  @y = y * 2\nend subroutine\n\nsubroutine grow(inout int[] :: x, inout int :: n)\n  @x = x + n\n  @n = 1\nend subroutine\n\nsubroutine blk(inout real[,] :: b)\n  @b = b * 10.0\nend subroutine\n\nsubroutine flags(inout logical[] :: f)\n  @f = not f\nend subroutine\n\nsubroutine small(inout int32[] :: x)\n  @x = x + int32(1)\nend subroutine\n\nsubroutine bad(inout int[] :: x)\n  int[3] :: y\n  @x = y\nend subroutine\n\nprogram t\n  allocatable int[] :: q\n  call bump(@q[1:2])\nend program t\n',
    'alloc ok': 'subroutine bump(inout int[] :: x)\n  int :: i\n  do i = 1, size(x)\n    @x[i] = x[i] + 100 * i\n  end do\nend subroutine\n\nsubroutine two(inout int[] :: x, inout int[] :: y)\n  @x = x + 1\n  @y = y * 2\nend subroutine\n\nsubroutine grow(inout int[] :: x, inout int :: n)\n  @x = x + n\n  @n = 1\nend subroutine\n\nsubroutine blk(inout real[,] :: b)\n  @b = b * 10.0\nend subroutine\n\nsubroutine flags(inout logical[] :: f)\n  @f = not f\nend subroutine\n\nsubroutine small(inout int32[] :: x)\n  @x = x + int32(1)\nend subroutine\n\nsubroutine bad(inout int[] :: x)\n  int[3] :: y\n  @x = y\nend subroutine\n\nprogram t\n  allocatable int[] :: q\n  allocate q[4]\n  call bump(@q[2:3])\n  println(q)\nend program t\n',
    'in proc': 'subroutine bump(inout int[] :: x)\n  int :: i\n  do i = 1, size(x)\n    @x[i] = x[i] + 100 * i\n  end do\nend subroutine\n\nsubroutine two(inout int[] :: x, inout int[] :: y)\n  @x = x + 1\n  @y = y * 2\nend subroutine\n\nsubroutine grow(inout int[] :: x, inout int :: n)\n  @x = x + n\n  @n = 1\nend subroutine\n\nsubroutine blk(inout real[,] :: b)\n  @b = b * 10.0\nend subroutine\n\nsubroutine flags(inout logical[] :: f)\n  @f = not f\nend subroutine\n\nsubroutine small(inout int32[] :: x)\n  @x = x + int32(1)\nend subroutine\n\nsubroutine bad(inout int[] :: x)\n  int[3] :: y\n  @x = y\nend subroutine\n\nsubroutine outer(inout int[] :: v)\n  call bump(@v[2:3])\nend subroutine\n\nprogram t\n  int[4] :: a = 1\n  call outer(@a)\n  println(a)\nend program t\n',
    'corpus 096f71ec0dae': 'subroutine swap(inout int[] :: x, inout int[] :: y)\n  int[5] :: t\n  t = x\n  @x = y\n  @y = t\nend subroutine\n\nprogram t\n  int[10] :: a = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]\n  call swap(@a[1:9:2], @a[2:10:2])\n  println(a)\nend program t\n',
    'corpus 1f4a8234ee00': 'subroutine swap(inout int[] :: x, inout int[] :: y)\n  int[5] :: t\n  t = x\n  @x = y\n  @y = t\nend subroutine\n\nprogram t\n  int[10] :: a = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]\n  call swap(@a[1:9:2], @a[1:5:1])\nend program t\n',
    'corpus 60c44f3c8d3e': 'subroutine two(inout int[] :: a, inout int[] :: b)\n  @a = 7\n  @b = 8\nend subroutine\n\nprogram t\n  int[2, 3] :: m = reshape([1, 2, 3, 4, 5, 6], [2, 3])\n  call two(@m[1, :], @m[2, :])\n  println(m)\nend program t\n',
    'corpus f592c5ab8817': 'subroutine zero_row(inout int[] :: r)\n  @r = 0\nend subroutine\n\nsubroutine total(int[,] :: a, out int :: t)\n  @t = sum(a)\nend subroutine\n\nprogram t\n  int[2, 3] :: m = reshape([1, 2, 3, 4, 5, 6], [2, 3])\n  int :: t\n  call zero_row(@m[2, :])\n  call total(m, @t)\n  println(m, t)\nend program t\n',
}


class SectionInoutTests(unittest.TestCase):
    """A section passed as inout (`call swap(@a[1:9:2], @a[2:10:2])`): a copy that is written back after the call, as the
    interpreter does; two sections of one array that share an element are its aliasing error."""
    def test_sections_passed_as_inout_match_the_interpreter(self):
        for name, source in SECTION_INOUT_CASES.items():
            with self.subTest(name):
                same_as_interpreter(self, source)


TEXT_ARRAY_FUNCTION_CASES = {
    'maxloc minloc': 'program t\n  string[5] :: w = ["pear", "apple", "fig", "apple", "Zed"]\n  string :: k = "apple"\n  println(maxloc(w), minloc(w), maxloc(w, 1, true), minloc(w, 1, true))\nend program t\n',
    'findloc': 'program t\n  string[5] :: w = ["pear", "apple", "fig", "apple", "Zed"]\n  string :: k = "apple"\n  println(findloc(w, k), findloc(w, k, 1, true), findloc(w, "kiwi"), findloc(w, "fig", 1))\nend program t\n',
    'cshift': 'program t\n  string[5] :: w = ["pear", "apple", "fig", "apple", "Zed"]\n  string :: k = "apple"\n  println(cshift(w, 2), cshift(w, -1), cshift(w, 7))\n  w = cshift(w, 1)\n  println(w)\nend program t\n',
    'empty': 'program t\n  allocatable string[] :: e\n  allocate e[0]\n  println(findloc(e, "a"))\n  println(maxloc(e))\nend program t\n',
    'dim bad': 'program t\n  string[5] :: w = ["pear", "apple", "fig", "apple", "Zed"]\n  string :: k = "apple"\n  println(maxloc(w, 2))\nend program t\n',
    'split': 'program t\n  allocatable string[] :: parts\n  parts = split("c b a b", " ")\n  println(minloc(parts), findloc(parts, "b", 1, true), cshift(parts, 1))\nend program t\n',
    'prefix': 'program t\n  println(maxloc(["ab", "abc", "a"]), minloc(["ab", "abc", "a", ""]), findloc(["x", "x "], "x "))\nend program t\n',
    'cshift dim': 'program t\n  string[5] :: w = ["pear", "apple", "fig", "apple", "Zed"]\n  string :: k = "apple"\n  println(cshift(w, 1, 2))\nend program t\n',
    'corpus 103b635ecdcb': 'program t\n  println(findloc([4, 9, 9], 9), findloc([4, 9, 9], 5), findloc(["a", "b"], "b"))\nend program t\n',
    'corpus 916547793465': 'program t\n  println(maxloc(["b", "c", "a"]), minloc(["b", "c", "a"], 1))\nend program t\n',
    'corpus c221c3a70a66': 'program t\n  println(cshift(["a", "b", "c"], 1))\nend program t\n',
}


class TextArrayFunctionTests(unittest.TestCase):
    """maxloc, minloc, findloc and cshift of an array of texts: texts compared in the order of their characters, as the
    interpreter compares them, and every text shifted a copy."""
    def test_loc_functions_and_cshift_of_texts_match_the_interpreter(self):
        for name, source in TEXT_ARRAY_FUNCTION_CASES.items():
            with self.subTest(name):
                same_as_interpreter(self, source)


ARGS_ONCE_CASES = {
    'once each': 'subroutine bump(inout int :: a)\n  @a = a + 100\nend subroutine\n\nsubroutine bumps(inout int[] :: a)\n  @a = a + 100\nend subroutine\n\nsubroutine two(inout int :: a, out int :: b)\n  @a = a + 1\n  @b = 0\nend subroutine\n\nsubroutine look(inout int :: a, int :: b)\n  @a = a + b\nend subroutine\n\nfunction n(int :: i) -> int\n  println("n", i)\n  return i\nend function\n\nfunction k(string :: s) -> string\n  println("key", s)\n  return s\nend function\n\nprogram t\n  int[5] :: v = [1, 2, 3, 4, 5]\n  int[5] :: w = [1, 2, 3, 4, 5]\n  map[string, int] :: m\n  m["a"] = 1\n  call bump(@v[n(2)])\n  call bumps(@v[n(1):n(3)])\n  call bump(@m[k("a")])\n  call two(@v[n(1)], @v[n(2)])\n  call look(@v[n(3)], w[n(4)])\n  println(v, m)\nend program\n',
    'aliased': 'subroutine bump(inout int :: a)\n  @a = a + 100\nend subroutine\n\nsubroutine bumps(inout int[] :: a)\n  @a = a + 100\nend subroutine\n\nsubroutine two(inout int :: a, out int :: b)\n  @a = a + 1\n  @b = 0\nend subroutine\n\nsubroutine look(inout int :: a, int :: b)\n  @a = a + b\nend subroutine\n\nfunction n(int :: i) -> int\n  println("n", i)\n  return i\nend function\n\nfunction k(string :: s) -> string\n  println("key", s)\n  return s\nend function\n\nprogram t\n  int[5] :: v = [1, 2, 3, 4, 5]\n  int[5] :: w = [1, 2, 3, 4, 5]\n  map[string, int] :: m\n  m["a"] = 1\n  call two(@v[n(1)], @v[n(1)])\nend program\n',
}


class ArgsOnceTests(unittest.TestCase):
    """A call's subscripts and keys run once, in the interpreter as in the compiled program."""
    def test_same_as_interpreter(self):
        for name, source in ARGS_ONCE_CASES.items():
            with self.subTest(name):
                same_as_interpreter(self, source)


CONST_TEXT_SET_CASES = {
    'probe text set map': 'function shout(string :: s) -> string\n  return upper(s) + "!"\nend function\n\nsubroutine show(set[string] :: s, map[string, int] :: m)\n  println(size(s), m)\nend subroutine\n\nprogram t\n  const string :: name = "ada"\n  const set[string] :: seen = {"b", "a"}\n  const map[string, int] :: ages = {"x": 1, "y": 2}\n  const set[int] :: odd = {1, 3, 5}\n  string :: copy\n  string :: k\n  string :: x\n  int :: v\n  copy = name\n  copy[1] = "A"\n  println(name, copy, shout(name), name[2:3], len(name))\n  call show(seen, ages)\n  println(has(seen, "a"), ages["y"], has(odd, 3))\n  do k, v in ages\n    println(k, v)\n  end do\n  do x in seen\n    println(x)\n  end do\n  println(seen == {"a", "b"}, keys(ages), get(ages, "z"))\n  println(ages["q"])\nend program t\n',
    'in a function': 'function f(int :: n) -> string\n  const string :: unit = "cm"\n  const set[string] :: big = {"m", "km"}\n  if has(big, unit) then\n    return "big"\n  end if\n  return text(n) + unit\nend function\n\nprogram t\n  println(f(3), f(4))\n  const string :: e = ""\n  println(len(e), e == "", "[" + e + "]")\nend program t\n',
    'in a module': 'module cfg\n  public const string :: title = "Report"\n  public const set[string] :: words = {"a", "b"}\nend module\n\nprogram t\n  use cfg: title, words\n  println(title, words, has(words, "b"))\nend program t\n',
    'corpus 3a329afcc6bc': 'program t\n  const string :: s = "x"\n  println(select case "x"\n    case s -> 1\n    case default -> 2\n  end select)\n  println(select case false\n    case true -> "t"\n    case false -> "f"\n    case default -> "?"\n  end select)\nend program t\n',
    'corpus fa2313ca3ffa': 'use ieee\n\nprogram labels\n  const int32 :: n = 4\n  int32 :: i\n  int32 :: j\n  int32 :: total\n  int32 :: steps\n  int32 :: r\n  const int32 :: limit = 30\n  const string :: greet = "fixed form"\n  int32[n, n] :: grid\n  int32 :: pc\n  total = 0\n  do i = 1, n\n    do j = 1, n\n      grid[i, j] = i * j\n      total = total + grid[i, j]\n    end do\n  end do\n  println("total", total)\n  i = 1\n  do while not i > limit\n    i = i * 2\n  end do\n  println("doubled to", i)\n  r = 0\n  skip_60: do while true\n    do i = 1, n\n      do j = 1, n\n        if grid[i, j] >= 9 then\n          exit skip_60\n        end if\n        r = r + 1\n      end do\n    end do\n    exit\n  end do skip_60\n  println("cells before the first 9 or more:", r)\n  steps = 0\n  i = 27\n  again_100: do while true\n    do while true\n      if i == 1 then\n        exit\n      end if\n      steps = steps + 1\n      do while true\n        if mod(i, 2) == 0 then\n          exit\n        end if\n        i = 3 * i + 1\n        cycle again_100\n        exit\n      end do\n      i = i / 2\n      if steps < 1000 then\n        cycle again_100\n      end if\n      exit\n    end do\n    exit\n  end do again_100\n  println("collatz steps for 27:", steps)\n  do i = 1, 3\n    pc = 0\n    do while true\n      select case fallthrough pc\n        case 0\n          select case i\n            case 1\n              pc = 1\n              cycle\n            case 2\n              pc = 2\n              cycle\n            case 3\n              pc = 3\n              cycle\n          end select\n        case 1\n          println("one")\n          pc = 4\n          cycle\n        case 2\n          println("two")\n          pc = 4\n          cycle\n        case 3\n          println("three")\n        case 4\n          if i - 2 < 0 then\n            pc = 5\n            cycle\n          else if i - 2 == 0 then\n            pc = 6\n            cycle\n          else\n            pc = 7\n            cycle\n          end if\n        case 5\n          println("below")\n          pc = 8\n          cycle\n        case 6\n          println("equal")\n          pc = 8\n          cycle\n        case 7\n          println("above")\n        case 8\n      end select\n      exit\n    end do\n  end do\n  println(greet, index(greet, "form"), 10)\nend program labels\n',
    'corpus 19dc6a3cefbe': 'subroutine grow(inout map[string, int] :: m)\n  @m["z"] = 1\nend subroutine\n\nfunction total(map[string, int] :: m) -> int\n  int :: t = 0\n  int :: v\n  string :: k\n  do k, v in m\n    t = t + v\n  end do\n  return t\nend function\n\nprogram t\n  set[string] :: s = {"a"}\n  const set[string] :: t = s\n  call add(@s, "b")\n  println(s, t)\nend program t\n',
    'corpus d622a2320eef': 'subroutine grow(inout map[string, int] :: m)\n  @m["z"] = 1\nend subroutine\n\nfunction total(map[string, int] :: m) -> int\n  int :: t = 0\n  int :: v\n  string :: k\n  do k, v in m\n    t = t + v\n  end do\n  return t\nend function\n\nprogram t\n  const set[string] :: s = {"a"}\n  set[string] :: t = s\n  call add(@t, "b")\n  println(s, t)\nend program t\n',
}


class ConstTextSetTests(unittest.TestCase):
    def test_same_as_interpreter(self):
        for name, source in CONST_TEXT_SET_CASES.items():
            with self.subTest(name):
                same_as_interpreter(self, source)


SELECT_TYPE_COMPUTED_CASES = {
    'computed subjects': 'interface figure\n  function name(self) -> string\nend interface\n\nrecord circle is figure\n  string :: label = "circle"\n  real :: r = 1.0\n  function name(self) -> string\n    return self.label\n  end function\nend record\n\nrecord rect is figure\n  string :: label = "rect"\n  real :: w = 1.0\n  function name(self) -> string\n    return self.label\n  end function\n  function twin(self) -> rect\n    return rect(label = self.label + "2", w = self.w * 2.0)\n  end function\nend record\n\nfunction pick(int :: i) -> figure\n  if mod(i, 2) == 0 then\n    return rect(label = "r" + text(i), w = real(i))\n  end if\n  return circle(label = "c" + text(i), r = real(i))\nend function\n\nfunction make(int :: i) -> rect\n  return rect(label = "m" + text(i), w = real(i))\nend function\n\nfunction first_rect(int :: n) -> string\n  int :: i\n  do i = 1, n\n    select type pick(i) as p\n      case rect\n        return p.label\n      case default\n        println("skip", p.name())\n    end select\n  end do\n  return "none"\nend function\n\nprogram t\n  int :: i\n  int :: total = 0\n  rect :: q\n  println(first_rect(5))\n  do i = 1, 3000\n    total = total + len(first_rect(3))\n  end do\n  println(total)\n  total = 0\n  do i = 1, 6\n    select type pick(i) as p\n      case circle\n        if i == 5 then\n          exit\n        end if\n        cycle\n      case rect\n        println(p.label, p.w)\n      case default\n        println("?")\n    end select\n  end do\n  println(i)\n  select type make(7) as p\n    case figure\n      println("fig", p.name())\n    case default\n      println("d")\n  end select\n  select type make(8).twin() as p\n    case rect\n      println(p.label, p.w)\n    case default\n      println("d")\n  end select\n  if pick(3) is circle as c then\n    println(c.label, c.r)\n  end if\n  if pick(4) is circle then\n    println("no")\n  else\n    println("not a circle")\n  end if\n  do i = 1, 20000\n    select type pick(i) as p\n      case circle\n        total = total + 1\n      case default\n        total = total + 2\n    end select\n  end do\n  println(total)\n  q = make(2)\n  select type q.twin() as p\n    case circle\n      println("c")\n    case default\n      println(p.name())\n  end select\nend program t\n',
    'a computed number': 'function n() -> int\n  println("called")\n  return 3\nend function\n\nprogram t\n  select type n() as p\n    case default\n      println("d")\n  end select\nend program t\n',
    'corpus 9b6173962b80': 'interface figure\n  function name(self) -> string\n  function area(self) -> real\nend interface\n\nrecord circle is figure\n  string :: label = "circle"\n  real :: r = 1.0\n\n  function name(self) -> string\n    return self.label\n  end function\n\n  function area(self) -> real\n    return 3.0 * self.r ** 2\n  end function\n\n  subroutine grow(inout self, real :: factor)\n    @self.r = self.r * factor\n  end subroutine\nend record\n\nrecord rect\n  string :: label = "rect"\n  real :: w = 1.0\n  real :: h = 1.0\n\n  function name(self) -> string\n    return self.label\n  end function\n\n  function area(self) -> real\n    return self.w * self.h\n  end function\nend record\n\nsubroutine describe(figure :: f)\n  println(f.name(), f.area())\nend subroutine\n\nfunction pick() -> figure\n  return rect(w = 2.0, h = 3.0)\nend function\n\nprogram t\n  select type pick() as p\n    case circle\n      println("c")\n    case default\n      println(p.area())\n  end select\nend program t\n',
}


class SelectTypeComputedTests(unittest.TestCase):
    def test_same_as_interpreter(self):
        for name, source in SELECT_TYPE_COMPUTED_CASES.items():
            with self.subTest(name):
                same_as_interpreter(self, source)


MORE_SECTION_CASES = {
    'out sections': 'subroutine fill(out int[] :: a)\n  println(size(a))\n  @a = 7\nend subroutine\n\nsubroutine grow(out int[] :: a)\n  @a = [1, 2, 3, 4]\nend subroutine\n\nsubroutine none(out int[] :: a)\n  println("none")\nend subroutine\n\nprogram t\n  int[6] :: v = [1, 2, 3, 4, 5, 6]\n  call fill(@v[2:4])\n  println(v)\n  call none(@v[1:2])\n  println(v)\n  call grow(@v[1:2])\n  println(v)\nend program t\n',
    'an out section starts as a copy': 'subroutine peek(out int[] :: a)\n  println(size(a), a[1])\n  @a[2] = 0\nend subroutine\n\nsubroutine peekall(out int[] :: a)\n  println(a)\nend subroutine\n\nprogram t\n  int[6] :: v = [1, 2, 3, 4, 5, 6]\n  call peek(@v[2:4])\n  println(v)\n  call peek(@v)\n  println(v)\n  call peekall(@v[1:3])\nend program t\n',
    'text sections': 'subroutine up(inout string[] :: a)\n  int :: i\n  do i = 1, size(a)\n    @a[i] = upper(a[i]) + "!"\n  end do\nend subroutine\n\nsubroutine both(inout string[] :: a, inout string[] :: b)\n  @a[1] = "x"\n  @b[1] = "y"\nend subroutine\n\nprogram t\n  string[4] :: w = ["a", "b", "c", "d"]\n  call up(@w[2:3])\n  println(w)\n  call both(@w[1:2], @w[3:4])\n  println(w)\n  call both(@w[1:3], @w[3:4])\n  println(w)\nend program t\n',
    'text arrays as inout and out': 'subroutine edit(inout string[] :: a, string :: tag)\n  int :: i\n  do i = 1, size(a)\n    @a[i] = a[i] + tag\n  end do\n  @a[1:2] = "q"\n  println(size(a), a, join(a, "-"))\nend subroutine\n\nsubroutine reset(out string[] :: a)\n  @a = "_"\nend subroutine\n\nsubroutine copyin(out string[] :: a, string[] :: b)\n  @a = b\nend subroutine\n\nsubroutine resize(inout string[] :: a)\n  @a = ["only"]\nend subroutine\n\nsubroutine pass_on(inout string[] :: a)\n  call edit(@a, "!")\n  call reset(@a)\nend subroutine\n\nprogram t\n  string[4] :: w = ["a", "b", "c", "d"]\n  string[4] :: z = ["1", "2", "3", "4"]\n  allocatable string[] :: s\n  call edit(@w, "+")\n  println(w)\n  call reset(@w)\n  println(w)\n  call copyin(@w, z)\n  println(w)\n  call pass_on(@w)\n  println(w)\n  s = split("x y z", " ")\n  call edit(@s, "?")\n  println(s)\n  call copyin(@w, ["p", "q", "r", "s"])\n  println(w)\n  call resize(@w)\nend program t\n',
    'an unallocated text array as out': 'subroutine reset(out string[] :: a)\n  @a = "_"\nend subroutine\n\nprogram t\n  allocatable string[] :: u\n  call reset(@u)\n  println(u)\nend program t\n',
    'out, text and matrix sections': 'subroutine pair(out int[] :: a, inout int[] :: b)\n  @a = 0\n  @b = b + 1\nend subroutine\n\nsubroutine rev(inout string[] :: a)\n  int :: i\n  do i = 1, size(a)\n    @a[i] = text(i) + a[i]\n  end do\nend subroutine\n\nsubroutine row(out real[] :: r)\n  @r = 9.5\nend subroutine\n\nsubroutine twice(inout string[] :: a)\n  call rev(@a[::2])\nend subroutine\n\nprogram t\n  int[6] :: v = [1, 2, 3, 4, 5, 6]\n  real[2, 3] :: m\n  string[5] :: w = ["a", "b", "c", "d", "e"]\n  int :: n = 3\n  m = 1.0\n  call pair(@v[1:3], @v[4:6])\n  println(v)\n  call rev(@w[5:1:-2])\n  println(w)\n  call twice(@w)\n  println(w)\n  call row(@m[2, :])\n  call row(@m[:, n])\n  println(m)\n  call pair(@v[1:n], @v[n:6])\nend program t\n',
    'an out section overlapping an inout one': 'subroutine pair(out int[] :: a, inout int[] :: b)\n  @a = 0\nend subroutine\n\nsubroutine rev(inout string[] :: a)\n  println(a)\nend subroutine\n\nprogram t\n  int[6] :: v = [1, 2, 3, 4, 5, 6]\n  allocatable string[] :: w\n  call pair(@v[4:6], @v[1:4])\nend program t\n',
    'a section of an unallocated text array': 'subroutine pair(out int[] :: a, inout int[] :: b)\n  @a = 0\nend subroutine\n\nsubroutine rev(inout string[] :: a)\n  println(a)\nend subroutine\n\nprogram t\n  int[6] :: v = [1, 2, 3, 4, 5, 6]\n  allocatable string[] :: w\n  call rev(@w[1:2])\nend program t\n',
    'sections of a map entry': 'subroutine bump(inout int[] :: a)\n  @a = a + 100\nend subroutine\n\nsubroutine zero(out real[] :: a)\n  println(size(a))\n  @a = 0.0\nend subroutine\n\nfunction k(string :: s) -> string\n  println("key", s)\n  return s\nend function\n\nfunction n(int :: i) -> int\n  println("n", i)\n  return i\nend function\n\nprogram t\n  map[string, int[]] :: m\n  map[string, real[]] :: r\n  m["b"] = [1, 2, 3, 4, 5]\n  r["x"] = [1.5, 2.5, 3.5]\n  call bump(@m["b"][2:3])\n  println(m)\n  call bump(@m["b"][1:5:2])\n  println(m)\n  call bump(@m["b"][5:1:-1])\n  call bump(@m["b"][:])\n  println(m)\n  call zero(@r["x"][2:])\n  println(r)\n  call bump(@m["b"][4:9])\nend program t\n',
    'a section of a missing entry': 'subroutine bump(inout int[] :: a)\n  @a = a + 100\nend subroutine\n\nsubroutine zero(out real[] :: a)\n  println(size(a))\n  @a = 0.0\nend subroutine\n\nfunction k(string :: s) -> string\n  println("key", s)\n  return s\nend function\n\nfunction n(int :: i) -> int\n  println("n", i)\n  return i\nend function\n\nprogram t\n  map[string, int[]] :: m\n  map[string, real[]] :: r\n  m["b"] = [1, 2, 3, 4, 5]\n  r["x"] = [1.5, 2.5, 3.5]\n  call bump(@m["b"][2:3])\n  println(m)\n  call bump(@m["b"][1:5:2])\n  println(m)\n  call bump(@m["b"][5:1:-1])\n  call bump(@m["b"][:])\n  println(m)\n  call zero(@r["x"][2:])\n  println(r)\n  call bump(@m["z"][1:2])\nend program t\n',
    'a zero step on a map entry': 'subroutine bump(inout int[] :: a)\n  @a = a + 100\nend subroutine\n\nsubroutine zero(out real[] :: a)\n  println(size(a))\n  @a = 0.0\nend subroutine\n\nfunction k(string :: s) -> string\n  println("key", s)\n  return s\nend function\n\nfunction n(int :: i) -> int\n  println("n", i)\n  return i\nend function\n\nprogram t\n  map[string, int[]] :: m\n  map[string, real[]] :: r\n  m["b"] = [1, 2, 3, 4, 5]\n  r["x"] = [1.5, 2.5, 3.5]\n  call bump(@m["b"][2:3])\n  println(m)\n  call bump(@m["b"][1:5:2])\n  println(m)\n  call bump(@m["b"][5:1:-1])\n  call bump(@m["b"][:])\n  println(m)\n  call zero(@r["x"][2:])\n  println(r)\n  call bump(@m["b"][::0])\nend program t\n',
    'corpus b3fb860e45b7': 'subroutine bump(inout int[] :: a)\n  @a[1] = a[1] + 100\nend subroutine\n\nprogram t\n  map[string, int[]] :: m\n  m["b"] = [1, 2, 3]\n  call bump(@m["b"][2:3])\nend program t\n',
    'corpus f817278e4a07': 'subroutine bump(inout int[] :: a)\n  @a[1] = a[1] + 100\nend subroutine\n\nprogram t\n  map[string, int[]] :: m\n  m["b"] = [1, 2, 3]\n  call bump(@m["b"][:])\nend program t\n',
}


class MoreSectionTests(unittest.TestCase):
    def test_same_as_interpreter(self):
        for name, source in MORE_SECTION_CASES.items():
            with self.subTest(name):
                same_as_interpreter(self, source)


PROC_ARG_ERROR_CASES = {
    'old refusal: another signature': 'record pt\n  real :: x = 0.0\n  real :: y = 0.0\nend record\n\nfunction square(real :: x) -> real\n  return x * x\nend function\n\nfunction cube(real :: x) -> real\n  return x * x * x\nend function\n\nfunction inv(real :: x) -> real\n  return 1.0 / x\nend function\n\nfunction integrate(function(real :: x) -> real :: f, real :: a, real :: b) -> real\n  int :: i\n  real :: s = 0.0\n  do i = 0, 9\n    s = s + f(a + (b - a) * real(i) / 10.0)\n  end do\n  return s / 10.0\nend function\n\nfunction pair(real :: t) -> real[]\n  return [t, t * 2.0]\nend function\n\nfunction total(function(real) -> real[] :: f) -> real\n  return sum(f(3.0))\nend function\n\nfunction relay(function(real) -> real[] :: g) -> real\n  return total(g)\nend function\n\nfunction bounds(real :: x) -> (real :: lo, real :: hi)\n  return x - 1.0, x + 1.0\nend function\n\nfunction spread_of(function(real :: x) -> (real :: lo, real :: hi) :: g) -> real\n  real :: lo\n  real :: hi\n  (lo, hi) = g(5.0)\n  return hi - lo\nend function\n\nsubroutine bump(inout int :: n)\n  @n = n + 1\nend subroutine\n\nsubroutine twice(subroutine(inout int) :: cb, inout int :: n)\n  call cb(@n)\n  call cb(@n)\nend subroutine\n\nsubroutine show(string :: name, real :: v)\n  println(name, v)\nend subroutine\n\nsubroutine tell(subroutine(string, real) :: s)\n  call s("alpha", 1.5)\n  call s("beta", 2.5)\nend subroutine\n\nsubroutine setr(real :: x, out real :: r)\n  @r = x * 2.0\nend subroutine\n\nsubroutine outer(subroutine(real, out real) :: f, out real :: r)\n  call f(4.0, @r)\nend subroutine\n\nfunction msize(map[string, int] :: m) -> int\n  return size(m)\nend function\n\nfunction apply(function(map[string, int]) -> int :: f, map[string, int] :: m) -> int\n  return f(m)\nend function\n\nfunction build() -> map[string, int]\n  return {"a": 1, "b": 2}\nend function\n\nfunction use_builder(function() -> map[string, int] :: g) -> int\n  map[string, int] :: m\n  m = g()\n  return size(m)\nend function\n\nfunction norm(pt :: p) -> real\n  return p.x * p.x + p.y * p.y\nend function\n\nfunction rapply(function(pt) -> real :: f, pt :: p) -> real\n  return f(p)\nend function\n\nfunction i32(int32 :: n) -> int32\n  return n + 1\nend function\n\nfunction apply32(function(int32 :: x) -> int32 :: f, int32 :: x) -> int32\n  return f(x)\nend function\n\nfunction loopf(real :: x) -> real\n  return loopf(x)\nend function\n\nfunction callit(function(real) -> real :: f) -> real\n  return f(1.0)\nend function\n\nfunction mean(real[] :: v) -> real\n  return sum(v) / real(size(v))\nend function\n\nfunction reduce(function(real[]) -> real :: f, real[] :: v) -> real\n  return f(v)\nend function\n\nprogram t\n  println(callit(bump))\nend program\n',
    'old refusal: a variable': 'record pt\n  real :: x = 0.0\n  real :: y = 0.0\nend record\n\nfunction square(real :: x) -> real\n  return x * x\nend function\n\nfunction cube(real :: x) -> real\n  return x * x * x\nend function\n\nfunction inv(real :: x) -> real\n  return 1.0 / x\nend function\n\nfunction integrate(function(real :: x) -> real :: f, real :: a, real :: b) -> real\n  int :: i\n  real :: s = 0.0\n  do i = 0, 9\n    s = s + f(a + (b - a) * real(i) / 10.0)\n  end do\n  return s / 10.0\nend function\n\nfunction pair(real :: t) -> real[]\n  return [t, t * 2.0]\nend function\n\nfunction total(function(real) -> real[] :: f) -> real\n  return sum(f(3.0))\nend function\n\nfunction relay(function(real) -> real[] :: g) -> real\n  return total(g)\nend function\n\nfunction bounds(real :: x) -> (real :: lo, real :: hi)\n  return x - 1.0, x + 1.0\nend function\n\nfunction spread_of(function(real :: x) -> (real :: lo, real :: hi) :: g) -> real\n  real :: lo\n  real :: hi\n  (lo, hi) = g(5.0)\n  return hi - lo\nend function\n\nsubroutine bump(inout int :: n)\n  @n = n + 1\nend subroutine\n\nsubroutine twice(subroutine(inout int) :: cb, inout int :: n)\n  call cb(@n)\n  call cb(@n)\nend subroutine\n\nsubroutine show(string :: name, real :: v)\n  println(name, v)\nend subroutine\n\nsubroutine tell(subroutine(string, real) :: s)\n  call s("alpha", 1.5)\n  call s("beta", 2.5)\nend subroutine\n\nsubroutine setr(real :: x, out real :: r)\n  @r = x * 2.0\nend subroutine\n\nsubroutine outer(subroutine(real, out real) :: f, out real :: r)\n  call f(4.0, @r)\nend subroutine\n\nfunction msize(map[string, int] :: m) -> int\n  return size(m)\nend function\n\nfunction apply(function(map[string, int]) -> int :: f, map[string, int] :: m) -> int\n  return f(m)\nend function\n\nfunction build() -> map[string, int]\n  return {"a": 1, "b": 2}\nend function\n\nfunction use_builder(function() -> map[string, int] :: g) -> int\n  map[string, int] :: m\n  m = g()\n  return size(m)\nend function\n\nfunction norm(pt :: p) -> real\n  return p.x * p.x + p.y * p.y\nend function\n\nfunction rapply(function(pt) -> real :: f, pt :: p) -> real\n  return f(p)\nend function\n\nfunction i32(int32 :: n) -> int32\n  return n + 1\nend function\n\nfunction apply32(function(int32 :: x) -> int32 :: f, int32 :: x) -> int32\n  return f(x)\nend function\n\nfunction loopf(real :: x) -> real\n  return loopf(x)\nend function\n\nfunction callit(function(real) -> real :: f) -> real\n  return f(1.0)\nend function\n\nfunction mean(real[] :: v) -> real\n  return sum(v) / real(size(v))\nend function\n\nfunction reduce(function(real[]) -> real :: f, real[] :: v) -> real\n  return f(v)\nend function\n\nprogram t\n  real :: square = 1.0\n  println(callit(square))\nend program\n',
    'after the arguments before it': 'function sq(real :: x) -> real\n  return x * x\nend function\n\nfunction half(int :: n) -> real\n  return n / 2.0\nend function\n\nfunction apply(real :: a, function(real :: x) -> real :: f) -> real\n  return f(a)\nend function\n\nfunction note(real :: v) -> real\n  println("note", v)\n  return v\nend function\n\nsubroutine each(inout int[] :: v, function(real :: x) -> real :: f)\n  @v = v + 1\nend subroutine\n\nfunction pass_on(function(real :: x) -> real :: g) -> real\n  return apply(2.0, g)\nend function\n\nprogram t\n  int[4] :: w = [1, 2, 3, 4]\n  int :: n = 0\n  println(apply(3.0, sq), pass_on(sq))\n  if n > 0 then\n    println(apply(1.0, half))\n  end if\n  println("before", apply(note(5.0), half))\nend program t\n',
    'after an inout section': 'function sq(real :: x) -> real\n  return x * x\nend function\n\nfunction half(int :: n) -> real\n  return n / 2.0\nend function\n\nfunction apply(real :: a, function(real :: x) -> real :: f) -> real\n  return f(a)\nend function\n\nfunction note(real :: v) -> real\n  println("note", v)\n  return v\nend function\n\nsubroutine each(inout int[] :: v, function(real :: x) -> real :: f)\n  @v = v + 1\nend subroutine\n\nfunction pass_on(function(real :: x) -> real :: g) -> real\n  return apply(2.0, g)\nend function\n\nprogram t\n  int[4] :: w = [1, 2, 3, 4]\n  int :: n = 0\n  println(apply(3.0, sq), pass_on(sq))\n  if n > 0 then\n    println(apply(1.0, half))\n  end if\n  call each(@w[2:3], half)\nend program t\n',
    'a variable hiding a function': 'function sq(real :: x) -> real\n  return x * x\nend function\n\nfunction half(int :: n) -> real\n  return n / 2.0\nend function\n\nfunction apply(real :: a, function(real :: x) -> real :: f) -> real\n  return f(a)\nend function\n\nfunction note(real :: v) -> real\n  println("note", v)\n  return v\nend function\n\nsubroutine each(inout int[] :: v, function(real :: x) -> real :: f)\n  @v = v + 1\nend subroutine\n\nfunction pass_on(function(real :: x) -> real :: g) -> real\n  return apply(2.0, g)\nend function\n\nprogram t\n  int[4] :: w = [1, 2, 3, 4]\n  int :: n = 0\n  println(apply(3.0, sq), pass_on(sq))\n  if n > 0 then\n    println(apply(1.0, half))\n  end if\n  real :: sq2 = 1.0\n  println(n + int(apply(1.0, sq2)))\nend program t\n',
    'a procedure parameter passed on': 'function apply(real :: a, function(real :: x) -> real :: f) -> real\n  return f(a)\nend function\n\nfunction wrong(function(int :: n) -> real :: g) -> real\n  return apply(1.0, g)\nend function\n\nfunction half(int :: n) -> real\n  return n / 2.0\nend function\n\nprogram t\n  println(wrong(half))\nend program t\n',
    'corpus 21828db23612': 'function pair(real :: t) -> real[]\n  return [t, t * 2.0]\nend function\n\nfunction grid(real :: t) -> real[,]\n  return reshape([t, t, t, t], [2, 2])\nend function\n\nfunction bounds(real :: x) -> (real :: lo, real :: hi)\n  return x - 1.0, x + 1.0\nend function\n\nfunction value_and_slope(real :: x) -> (real, real)\n  return x * x, 2.0 * x\nend function\n\nfunction one(real :: x) -> real\n  return x\nend function\n\nfunction total(function(real) -> real[,] :: f) -> real\n  return 1.0\nend function\n\nprogram t\n  println(total(pair))\nend program t\n',
    'corpus 3d5dca5fb052': 'function integrate(function(real :: x) -> real :: f, real :: a) -> real\n  return f(a) + f(a + 1.0)\nend function\n\nfunction square(real :: x) -> real\n  return x * x\nend function\n\nfunction cube(int :: n) -> real\n  return 1.0\nend function\n\nsubroutine bump(string :: label, inout int :: n)\n  @n = n + 1\n  println(label, n)\nend subroutine\n\nsubroutine twice(subroutine(string, inout int) :: cb, inout int :: n)\n  call cb("a", @n)\n  call cb("b", @n)\nend subroutine\n\nprogram p\n  println(integrate(1.0 + 2.0, 1.0))\nend program p\n',
    'corpus 73d5d3ab2560': 'function integrate(function(real :: x) -> real :: f, real :: a) -> real\n  return f(a) + f(a + 1.0)\nend function\n\nfunction square(real :: x) -> real\n  return x * x\nend function\n\nfunction cube(int :: n) -> real\n  return 1.0\nend function\n\nsubroutine bump(string :: label, inout int :: n)\n  @n = n + 1\n  println(label, n)\nend subroutine\n\nsubroutine twice(subroutine(string, inout int) :: cb, inout int :: n)\n  call cb("a", @n)\n  call cb("b", @n)\nend subroutine\n\nprogram p\n  real :: square = 1.0\n  println(integrate(square, 1.0))\nend program p\n',
    'corpus 80bfe258f480': 'function integrate(function(real :: x) -> real :: f, real :: a) -> real\n  return f(a) + f(a + 1.0)\nend function\n\nfunction square(real :: x) -> real\n  return x * x\nend function\n\nfunction cube(int :: n) -> real\n  return 1.0\nend function\n\nsubroutine bump(string :: label, inout int :: n)\n  @n = n + 1\n  println(label, n)\nend subroutine\n\nsubroutine twice(subroutine(string, inout int) :: cb, inout int :: n)\n  call cb("a", @n)\n  call cb("b", @n)\nend subroutine\n\nprogram p\n  int :: n = 0\n  call twice(square, @n)\nend program p\n',
    'corpus 9e6206ef8f6a': 'function pair(real :: t) -> real[]\n  return [t, t * 2.0]\nend function\n\nfunction grid(real :: t) -> real[,]\n  return reshape([t, t, t, t], [2, 2])\nend function\n\nfunction bounds(real :: x) -> (real :: lo, real :: hi)\n  return x - 1.0, x + 1.0\nend function\n\nfunction value_and_slope(real :: x) -> (real, real)\n  return x * x, 2.0 * x\nend function\n\nfunction one(real :: x) -> real\n  return x\nend function\n\nfunction spread_of(function(real :: x) -> (real :: lo, real :: hi) :: g) -> real\n  real :: a\n  real :: b\n  (a, b) = g(3.0)\n  return b - a\nend function\n\nprogram t\n  println(spread_of(pair))\nend program t\n',
    'corpus b76e5cd3c125': 'function integrate(function(real :: x) -> real :: f, real :: a) -> real\n  return f(a) + f(a + 1.0)\nend function\n\nfunction square(real :: x) -> real\n  return x * x\nend function\n\nfunction cube(int :: n) -> real\n  return 1.0\nend function\n\nsubroutine bump(string :: label, inout int :: n)\n  @n = n + 1\n  println(label, n)\nend subroutine\n\nsubroutine twice(subroutine(string, inout int) :: cb, inout int :: n)\n  call cb("a", @n)\n  call cb("b", @n)\nend subroutine\n\nprogram p\n  println(integrate(sin, 1.0))\nend program p\n',
    'corpus ecb7902a2561': 'function two(real :: x) -> (real :: a, real :: b)\n  return x, x\nend function\n\nfunction g(function(real) -> real :: f) -> real\n  return f(1.0)\nend function\n\nprogram t\n  println(g(two))\nend program t\n',
}


class ProcArgErrorTests(unittest.TestCase):
    """A procedure argument the interpreter stops at (another signature, a variable, a built-in, ...): the same message there."""
    def test_same_as_interpreter(self):
        for name, source in PROC_ARG_ERROR_CASES.items():
            with self.subTest(name):
                same_as_interpreter(self, source)


METHOD_ERROR_CASES = {
    'a wrong count after the arguments': 'interface figure\n  function area(self) -> real\nend interface\n\nrecord circle is figure\n  real :: r = 1.0\n  int[3] :: v = [1, 2, 3]\n  function area(self) -> real\n    return 3.0 * self.r ** 2\n  end function\n  function scaled(self, real :: k, real? :: extra) -> real\n    return self.r * k\n  end function\n  function perimeter(self) -> real\n    return 6.0 * self.r\n  end function\nend record\n\nrecord square is figure\n  real :: s = 2.0\n  function area(self) -> real\n    return self.s ** 2\n  end function\nend record\n\nfunction note(real :: v) -> real\n  println("note", v)\n  return v\nend function\n\nfunction pick(int :: i) -> figure\n  if i == 1 then\n    return circle()\n  end if\n  return square()\nend function\n\nprogram t\n  circle :: c\n  int :: n = 0\n  if n > 0 then\n    println(c.perimeter2())\n  end if\n  println("start")\n  println(c.area(note(1.0)))\nend program t\n',
    'a wrong count with an optional parameter': 'interface figure\n  function area(self) -> real\nend interface\n\nrecord circle is figure\n  real :: r = 1.0\n  int[3] :: v = [1, 2, 3]\n  function area(self) -> real\n    return 3.0 * self.r ** 2\n  end function\n  function scaled(self, real :: k, real? :: extra) -> real\n    return self.r * k\n  end function\n  function perimeter(self) -> real\n    return 6.0 * self.r\n  end function\nend record\n\nrecord square is figure\n  real :: s = 2.0\n  function area(self) -> real\n    return self.s ** 2\n  end function\nend record\n\nfunction note(real :: v) -> real\n  println("note", v)\n  return v\nend function\n\nfunction pick(int :: i) -> figure\n  if i == 1 then\n    return circle()\n  end if\n  return square()\nend function\n\nprogram t\n  circle :: c\n  println(c.scaled(1.0, 2.0, note(3.0)))\nend program t\n',
    'not listed by the interface': 'interface figure\n  function area(self) -> real\nend interface\n\ninterface sized\n  function area(self) -> real\nend interface\n\nrecord circle is figure\n  real :: r = 1.0\n  function area(self) -> real\n    return 3.0 * self.r ** 2\n  end function\n  function name(self) -> string\n    return "circle"\n  end function\nend record\n\nrecord blob is figure\n  real :: a = 2.0\n  function area(self) -> real\n    return self.a\n  end function\nend record\n\nsubroutine show(figure :: f)\n  if f is sized as p then\n    println("sized", p.area())\n    println(p.name())\n  end if\nend subroutine\n\nprogram t\n  figure :: f = blob()\n  figure :: g = circle()\n  call show(g)\nend program t\n',
    'not available through the interface': 'interface figure\n  function area(self) -> real\nend interface\n\ninterface sized\n  function area(self) -> real\nend interface\n\nrecord circle is figure\n  real :: r = 1.0\n  function area(self) -> real\n    return 3.0 * self.r ** 2\n  end function\n  function name(self) -> string\n    return "circle"\n  end function\nend record\n\nrecord blob is figure\n  real :: a = 2.0\n  function area(self) -> real\n    return self.a\n  end function\nend record\n\nsubroutine show(figure :: f)\n  if f is sized as p then\n    println("sized", p.area())\n    println(p.name())\n  end if\nend subroutine\n\nprogram t\n  figure :: f = blob()\n  figure :: g = circle()\n  call show(f)\nend program t\n',
    'corpus 39186f08c841': 'record circle\n  string :: label = "circle"\n  real :: r = 1.0\n\n  function area(self) -> real\n    return 3.0 * self.r ** 2\n  end function\n\n  function twice(self) -> real\n    return 2.0 * self.area()\n  end function\n\n  subroutine grow(inout self, real :: factor)\n    @self.r = self.r * factor\n  end subroutine\n\n  subroutine show(self)\n    println(self.label, self.r)\n  end subroutine\nend record\n\nprogram t\n  circle :: c\n  println(c.area(1.0))\nend program t\n',
    'corpus 56019ea6b23a': 'record circle\n  string :: label = "circle"\n  real :: r = 1.0\n\n  function area(self) -> real\n    return 3.0 * self.r ** 2\n  end function\n\n  function twice(self) -> real\n    return 2.0 * self.area()\n  end function\n\n  subroutine grow(inout self, real :: factor)\n    @self.r = self.r * factor\n  end subroutine\n\n  subroutine show(self)\n    println(self.label, self.r)\n  end subroutine\nend record\n\nprogram t\n  circle :: c\n  println(c.grow(2.0))\nend program t\n',
    'corpus 7e8d4c184064': 'interface figure\n  function name(self) -> string\n  function area(self) -> real\nend interface\n\ninterface sized\n  function area(self) -> real\nend interface\n\nrecord circle is figure\n  string :: label = "circle"\n  real :: r = 1.0\n\n  function name(self) -> string\n    return self.label\n  end function\n\n  function area(self) -> real\n    return 3.0 * self.r ** 2\n  end function\n\n  subroutine grow(inout self, real :: factor)\n    @self.r = self.r * factor\n  end subroutine\nend record\n\nrecord rect\n  string :: label = "rect"\n  real :: w = 1.0\n  real :: h = 1.0\n\n  function name(self) -> string\n    return self.label\n  end function\n\n  function area(self) -> real\n    return self.w * self.h\n  end function\nend record\n\nsubroutine describe(figure :: f)\n  println(f.name(), f.area())\nend subroutine\n\nprogram t\n  figure :: f = rect()\n  if f is sized as p then\n    println(p.name())\n  end if\nend program t\n',
    'corpus c5c75f1c410a': 'record team\n  int[3] :: tags\nend record\n\nprogram t\n  team :: tm\n  println(tm.tags(2))\nend program t\n',
    'corpus e33acc2371a7': 'record r\n  int[3] :: v\nend record\n\nprogram t\n  r :: a\n  println(a.v(2))\nend program t\n',
    'corpus e91dea3d5e8d': 'record circle\n  string :: label = "circle"\n  real :: r = 1.0\n\n  function area(self) -> real\n    return 3.0 * self.r ** 2\n  end function\n\n  function twice(self) -> real\n    return 2.0 * self.area()\n  end function\n\n  subroutine grow(inout self, real :: factor)\n    @self.r = self.r * factor\n  end subroutine\n\n  subroutine show(self)\n    println(self.label, self.r)\n  end subroutine\nend record\n\nprogram t\n  circle :: c\n  println(c.perimeter())\nend program t\n',
}


class MethodErrorTests(unittest.TestCase):
    """A call of a record's function that the interpreter stops at (no such function, a subroutine, the wrong count, ...)."""
    def test_same_as_interpreter(self):
        for name, source in METHOD_ERROR_CASES.items():
            with self.subTest(name):
                same_as_interpreter(self, source)


CHAIN_ERROR_CASES = {
    'old refusal: two subscripts on an entry': 'program t\n  map[string, int[]] :: m\n  m["a"] = [1, 2]\n  println(m["a"][1, 2])\nend program\n',
    'a map of numbers: its key first': 'function n(int :: i) -> int\n  println("n", i)\n  return i\nend function\n\nfunction k(string :: s) -> string\n  println("k", s)\n  return s\nend function\n\nprogram t\n  map[string, int] :: m\n  map[string, int[]] :: g\n  map[string, set[int]] :: s\n  int[3] :: a = [1, 2, 3]\n  allocatable int[] :: u\n  int :: x\n  x = m[k("a")][n(2)]\nend program t\n',
    'a missing key first': 'function n(int :: i) -> int\n  println("n", i)\n  return i\nend function\n\nfunction k(string :: s) -> string\n  println("k", s)\n  return s\nend function\n\nprogram t\n  map[string, int] :: m\n  map[string, int[]] :: g\n  map[string, set[int]] :: s\n  int[3] :: a = [1, 2, 3]\n  allocatable int[] :: u\n  int :: x\n  x = g[k("zz")][n(1), n(2)]\nend program t\n',
    'another rank': 'function n(int :: i) -> int\n  println("n", i)\n  return i\nend function\n\nfunction k(string :: s) -> string\n  println("k", s)\n  return s\nend function\n\nprogram t\n  map[string, int] :: m\n  map[string, int[]] :: g\n  map[string, set[int]] :: s\n  int[3] :: a = [1, 2, 3]\n  allocatable int[] :: u\n  int :: x\n  g["b"] = [1]\n  x = g[k("b")][n(1), n(2)]\nend program t\n',
    'an unallocated array': 'function n(int :: i) -> int\n  println("n", i)\n  return i\nend function\n\nfunction k(string :: s) -> string\n  println("k", s)\n  return s\nend function\n\nprogram t\n  map[string, int] :: m\n  map[string, int[]] :: g\n  map[string, set[int]] :: s\n  int[3] :: a = [1, 2, 3]\n  allocatable int[] :: u\n  int :: x\n  x = u[n(1)][n(2)]\nend program t\n',
    'a map of sets': 'function n(int :: i) -> int\n  println("n", i)\n  return i\nend function\n\nfunction k(string :: s) -> string\n  println("k", s)\n  return s\nend function\n\nprogram t\n  map[string, int] :: m\n  map[string, int[]] :: g\n  map[string, set[int]] :: s\n  int[3] :: a = [1, 2, 3]\n  allocatable int[] :: u\n  int :: x\n  x = s[k("a")][n(1)]\nend program t\n',
    'as a target: the value never runs': 'function n(int :: i) -> int\n  println("n", i)\n  return i\nend function\n\nfunction k(string :: s) -> string\n  println("k", s)\n  return s\nend function\n\nprogram t\n  map[string, int] :: m\n  map[string, int[]] :: g\n  map[string, set[int]] :: s\n  int[3] :: a = [1, 2, 3]\n  allocatable int[] :: u\n  int :: x\n  m[k("a")][n(1)] = n(5)\nend program t\n',
    'after the arguments before it': 'function n(int :: i) -> int\n  println("n", i)\n  return i\nend function\n\nfunction k(string :: s) -> string\n  println("k", s)\n  return s\nend function\n\nprogram t\n  map[string, int] :: m\n  map[string, int[]] :: g\n  map[string, set[int]] :: s\n  int[3] :: a = [1, 2, 3]\n  allocatable int[] :: u\n  int :: x\n  println(n(7), a[1][2])\nend program t\n',
    'never reached': 'function n(int :: i) -> int\n  println("n", i)\n  return i\nend function\n\nfunction k(string :: s) -> string\n  println("k", s)\n  return s\nend function\n\nprogram t\n  map[string, int] :: m\n  map[string, int[]] :: g\n  map[string, set[int]] :: s\n  int[3] :: a = [1, 2, 3]\n  allocatable int[] :: u\n  int :: x\n  if x > 0 then\n    println(a[1][2])\n  end if\n  println("fine")\nend program t\n',
    'corpus 14da799060cb': 'program t\n  map[string, int] :: m\n  int :: x\n  m["a"] = 1\n  x = m["a"][2]\nend program t\n',
    'corpus 4a813670d5ea': 'record graph\n  map[string, set[string]] :: edges\n  map[string, int[]] :: rows\nend record\n\nsubroutine double(inout int[] :: v)\n  int :: i\n  do i = 1, size(v)\n    @v[i] = v[i] * 2\n  end do\nend subroutine\n\nsubroutine start(out set[string] :: s)\n  call add(@s, "first")\nend subroutine\n\nsubroutine tag(inout set[string] :: s, string :: x)\n  call add(@s, x)\nend subroutine\n\nfunction members(map[string, set[string]] :: g, string :: k) -> int\n  return size(g[k])\nend function\n\nfunction build() -> map[string, set[string]]\n  map[string, set[string]] :: g\n  set[string] :: s\n  call add(@s, "x")\n  g["a"] = s\n  return g\nend function\n\nprogram t\n  map[string, int[]] :: m\n  int :: x\n  int[3] :: a = [1, 2, 3]\n  println(a[1][1])\nend program t\n',
    'corpus 7ba8e8a8a106': 'record graph\n  map[string, set[string]] :: edges\n  map[string, int[]] :: rows\nend record\n\nsubroutine double(inout int[] :: v)\n  int :: i\n  do i = 1, size(v)\n    @v[i] = v[i] * 2\n  end do\nend subroutine\n\nsubroutine start(out set[string] :: s)\n  call add(@s, "first")\nend subroutine\n\nsubroutine tag(inout set[string] :: s, string :: x)\n  call add(@s, x)\nend subroutine\n\nfunction members(map[string, set[string]] :: g, string :: k) -> int\n  return size(g[k])\nend function\n\nfunction build() -> map[string, set[string]]\n  map[string, set[string]] :: g\n  set[string] :: s\n  call add(@s, "x")\n  g["a"] = s\n  return g\nend function\n\nprogram t\n  map[string, int[]] :: m\n  int :: x\n  m["a"] = [1]\n  println(m["a"][1, 1])\nend program t\n',
    'corpus cbe25d1c91fe': 'record graph\n  map[string, set[string]] :: edges\n  map[string, int[]] :: rows\nend record\n\nsubroutine double(inout int[] :: v)\n  int :: i\n  do i = 1, size(v)\n    @v[i] = v[i] * 2\n  end do\nend subroutine\n\nsubroutine start(out set[string] :: s)\n  call add(@s, "first")\nend subroutine\n\nsubroutine tag(inout set[string] :: s, string :: x)\n  call add(@s, x)\nend subroutine\n\nfunction members(map[string, set[string]] :: g, string :: k) -> int\n  return size(g[k])\nend function\n\nfunction build() -> map[string, set[string]]\n  map[string, set[string]] :: g\n  set[string] :: s\n  call add(@s, "x")\n  g["a"] = s\n  return g\nend function\n\nprogram t\n  map[string, set[string]] :: m\n  set[string] :: none\n  m["a"] = none\n  println(m["a"][1])\nend program t\n',
}


class ChainErrorTests(unittest.TestCase):
    """A second subscript the interpreter stops at (an array, a map of single values or sets, an entry of another rank)."""
    def test_same_as_interpreter(self):
        for name, source in CHAIN_ERROR_CASES.items():
            with self.subTest(name):
                same_as_interpreter(self, source)


OPTIONAL_CONVERSION_CASES = {
    'converted, and real32() of an absent value': 'function show(int32? :: p) -> string\n  return text(p ?? 0)\nend function\n\nfunction half(int? :: q) -> real?\n  return q\nend function\n\nprogram t\n  int32? :: a\n  int32 :: n\n  real? :: r\n  real32? :: f\n  real32 :: g\n  int? :: q = 4\n  int? :: none\n  a = to_integer("5")\n  println(a)\n  a = to_integer("x")\n  println(a)\n  n = to_integer("7")\n  r = to_integer("3")\n  f = to_real("2.5")\n  g = to_real("1.25")\n  println(n, r, f, g, show(q), show(none), half(q), half(none))\n  f = q\n  println(f, real(r), real32(r), real(q))\n  r = none\n  println(r)\n  println(real32(r))\nend program t\n',
    'an absent value into a plain place': 'function show(int32? :: p) -> string\n  return text(p ?? 0)\nend function\n\nfunction half(int? :: q) -> real?\n  return q\nend function\n\nprogram t\n  int32? :: a\n  int32 :: n\n  real? :: r\n  real32? :: f\n  real32 :: g\n  int? :: q = 4\n  int? :: none\n  a = to_integer("5")\n  println(a)\n  a = to_integer("x")\n  println(a)\n  n = to_integer("7")\n  r = to_integer("3")\n  f = to_real("2.5")\n  g = to_real("1.25")\n  println(n, r, f, g, show(q), show(none), half(q), half(none))\n  f = q\n  println(f, real(r), real32(r), real(q))\n  r = none\n  println(r)\n  n = to_integer("x")\nend program t\n',
    'too large for an int32': 'function show(int32? :: p) -> string\n  return text(p ?? 0)\nend function\n\nfunction half(int? :: q) -> real?\n  return q\nend function\n\nprogram t\n  int32? :: a\n  int32 :: n\n  real? :: r\n  real32? :: f\n  real32 :: g\n  int? :: q = 4\n  int? :: none\n  a = to_integer("5")\n  println(a)\n  a = to_integer("x")\n  println(a)\n  n = to_integer("7")\n  r = to_integer("3")\n  f = to_real("2.5")\n  g = to_real("1.25")\n  println(n, r, f, g, show(q), show(none), half(q), half(none))\n  f = q\n  println(f, real(r), real32(r), real(q))\n  r = none\n  println(r)\n  a = to_integer("99999999999")\nend program t\n',
    'too large for a real32': 'function show(int32? :: p) -> string\n  return text(p ?? 0)\nend function\n\nfunction half(int? :: q) -> real?\n  return q\nend function\n\nprogram t\n  int32? :: a\n  int32 :: n\n  real? :: r\n  real32? :: f\n  real32 :: g\n  int? :: q = 4\n  int? :: none\n  a = to_integer("5")\n  println(a)\n  a = to_integer("x")\n  println(a)\n  n = to_integer("7")\n  r = to_integer("3")\n  f = to_real("2.5")\n  g = to_real("1.25")\n  println(n, r, f, g, show(q), show(none), half(q), half(none))\n  f = q\n  println(f, real(r), real32(r), real(q))\n  r = none\n  println(r)\n  f = to_real("1e300")\nend program t\n',
    'an argument': 'function show(int32? :: p) -> string\n  return text(p ?? 0)\nend function\n\nfunction half(int? :: q) -> real?\n  return q\nend function\n\nprogram t\n  int32? :: a\n  int32 :: n\n  real? :: r\n  real32? :: f\n  real32 :: g\n  int? :: q = 4\n  int? :: none\n  a = to_integer("5")\n  println(a)\n  a = to_integer("x")\n  println(a)\n  n = to_integer("7")\n  r = to_integer("3")\n  f = to_real("2.5")\n  g = to_real("1.25")\n  println(n, r, f, g, show(q), show(none), half(q), half(none))\n  f = q\n  println(f, real(r), real32(r), real(q))\n  r = none\n  println(r)\n  println(show(to_integer("99999999999")))\nend program t\n',
    'corpus 50901d7b0d96': 'use ieee\n\nsubroutine read_int(out int32 :: n)\n  string? :: ios_line\n  int32? :: ios_int32\n  ios_line = read_line()\n  ios_int32 = to_integer(field(ios_line, 1, ","))\n  if present(ios_int32) then\n    @n = ios_int32\n  end if\n  do while not present(ios_int32)\n    if not present(ios_line) then\n      stop 3\n    end if\n    println("again")\n    ios_line = read_line()\n    ios_int32 = to_integer(field(ios_line, 1, ","))\n    if present(ios_int32) then\n      @n = ios_int32\n    end if\n  end do\nend subroutine\n\nprogram p\n  int32 :: k\n  call read_int(@k)\n  println(k)\nend program p\n',
    'corpus a1bcdcbc513b': 'use ieee\n\nprogram r\n  int32 :: n\n  allocatable string[] :: read_parts\n  read_parts = fields(read_line() ?? "", ",")\n  n = to_integer(read_parts[1])\n  println(n)\nend program r\n',
    'corpus ce7fe627ab92': 'use ieee\n\nprogram p\n  int32 :: a\n  int32 :: ios\n  real32 :: x\n  string? :: ios_line\n  int32? :: ios_int32\n  real? :: ios_real\n  ios_line = read_line()\n  ios_int32 = to_integer(field(ios_line, 1, ","))\n  if not present(ios_line) then\n    ios = -1\n  else if present(ios_int32) then\n    a = ios_int32\n    ios = 0\n  else\n    ios = 1\n  end if\n  ios_line = read_line()\n  ios_int32 = to_integer(field(ios_line, 1, ","))\n  ios_real = to_real(field(ios_line, 2, ","))\n  if not present(ios_line) then\n    ios = -1\n  else if present(ios_int32) and present(ios_real) then\n    a = ios_int32\n    x = real32(ios_real)\n    ios = 0\n  else\n    ios = 1\n  end if\n  println(ios)\nend program p\n',
    'corpus e205d3e47e42': 'use ieee\n\nprogram p\n  int32 :: a\n  int32 :: b\n  int32 :: ios\n  real32 :: x\n  string? :: ios_line\n  int32? :: ios_int32\n  int32? :: ios_int32_2\n  real? :: ios_real\n  a = 0\n  b = 0\n  ios_line = read_line()\n  ios_int32 = to_integer(field(ios_line, 1, ","))\n  ios_int32_2 = to_integer(field(ios_line, 2, ","))\n  if not present(ios_line) then\n    ios = -1\n  else if present(ios_int32) and present(ios_int32_2) then\n    a = ios_int32\n    b = ios_int32_2\n    ios = 0\n  else\n    ios = 1\n  end if\n  println(a, b, ios)\n  ios_line = read_line()\n  ios_int32 = to_integer(field(ios_line, 1, ","))\n  ios_int32_2 = to_integer(field(ios_line, 2, ","))\n  if not present(ios_line) then\n    ios = -1\n  else if present(ios_int32) and present(ios_int32_2) then\n    a = ios_int32\n    b = ios_int32_2\n    ios = 0\n  else\n    ios = 1\n  end if\n  println(a, b, ios)\n  ios_line = read_line()\n  ios_int32 = to_integer(field(ios_line, 1, ","))\n  ios_real = to_real(field(ios_line, 2, ","))\n  if not present(ios_line) then\n    ios = -1\n  else if present(ios_int32) and present(ios_real) then\n    a = ios_int32\n    x = real32(ios_real)\n    ios = 0\n  else\n    ios = 1\n  end if\n  println(a, x, ios)\n  ios_line = read_line()\n  ios_int32 = to_integer(field(ios_line, 1, ","))\n  ios_int32_2 = to_integer(field(ios_line, 2, ","))\n  if not present(ios_line) then\n    ios = -1\n  else if present(ios_int32) and present(ios_int32_2) then\n    a = ios_int32\n    b = ios_int32_2\n    ios = 0\n  else\n    ios = 1\n  end if\n  println(ios)\nend program p\n',
    'int() and int32() of a present value': 'program t\n  real? :: x = 2.7\n  int32? :: k = 5\n  real32? :: y = -1.5\n  println(int(x), int32(x), int16(x), int64(x), int(k), int32(k), int(y), int32(y))\n  x = 3.0e10\n  println(int(x))\n  println(int32(x))\nend program t\n',
    'int() of an absent value': 'program t\n  real? :: x\n  println(1)\n  println(int(x))\nend program t\n',
    'int32() of an absent value': 'program t\n  int? :: n\n  println(int32(n))\nend program t\n',
    'int8() of an absent value': 'program t\n  real32? :: x\n  println(int8(x))\nend program t\n',
}


class OptionalConversionTests(unittest.TestCase):
    """An optional number stored as another kind of number, and real(), real32(), int() and the other int conversions of one."""
    def test_same_as_interpreter(self):
        for name, source in OPTIONAL_CONVERSION_CASES.items():
            with self.subTest(name):
                same_as_interpreter(self, source)


RESULTS_CASES = {'text results, swapped': 'record pt\n  real :: x = 0.0\n  real :: y = 0.0\nend record\n\nrecord tag\n  string :: name = "t"\n  int :: n = 0\nend record\n\nfunction split2(string :: s) -> (string :: a, string :: b)\n  return left(s, 2), s[3:]\nend function\n\nfunction mk(int :: k) -> (tag :: t, pt :: p, string? :: note)\n  if k > 1 then\n    return tag("k" + text(k), k), pt(1.0 * k, 2.0), "big"\n  end if\n  return tag(), pt(), null\nend function\n\nfunction arrs(int :: n) -> (real[] :: v, string[] :: w, int :: c)\n  return [1, 2, 3] * n, split("a b c", " "), n\nend function\n\nfunction narrow(int :: k) -> (int32 :: a, real :: b)\n  return k, k\nend function\n\nfunction noret(int :: k) -> (string :: a, int :: b)\n  if k > 0 then\n    return "x", 1\n  end if\nend function\n\nsubroutine fill(out string :: s, inout string :: t)\n  (@s, @t) = split2(t + "yz")\nend subroutine\n\nprogram t\n  string :: a\n  string :: b\n  (a, b) = split2("hello")\n  println(a, "|", b)\n  (b, a) = split2(a + b)\n  println(a, b)\nend program t\n', 'records, optional text, a discarded result': 'record pt\n  real :: x = 0.0\n  real :: y = 0.0\nend record\n\nrecord tag\n  string :: name = "t"\n  int :: n = 0\nend record\n\nfunction split2(string :: s) -> (string :: a, string :: b)\n  return left(s, 2), s[3:]\nend function\n\nfunction mk(int :: k) -> (tag :: t, pt :: p, string? :: note)\n  if k > 1 then\n    return tag("k" + text(k), k), pt(1.0 * k, 2.0), "big"\n  end if\n  return tag(), pt(), null\nend function\n\nfunction arrs(int :: n) -> (real[] :: v, string[] :: w, int :: c)\n  return [1, 2, 3] * n, split("a b c", " "), n\nend function\n\nfunction narrow(int :: k) -> (int32 :: a, real :: b)\n  return k, k\nend function\n\nfunction noret(int :: k) -> (string :: a, int :: b)\n  if k > 0 then\n    return "x", 1\n  end if\nend function\n\nsubroutine fill(out string :: s, inout string :: t)\n  (@s, @t) = split2(t + "yz")\nend subroutine\n\nprogram t\n  tag :: t\n  pt :: p\n  string? :: n\n  (t, p, n) = mk(3)\n  println(t, p, n)\n  (t, p, n) = mk(0)\n  println(t, p, n ?? "none")\n  (t, _, _) = mk(5)\n  println(t.name)\nend program t\n', 'arrays of reals and of texts': 'record pt\n  real :: x = 0.0\n  real :: y = 0.0\nend record\n\nrecord tag\n  string :: name = "t"\n  int :: n = 0\nend record\n\nfunction split2(string :: s) -> (string :: a, string :: b)\n  return left(s, 2), s[3:]\nend function\n\nfunction mk(int :: k) -> (tag :: t, pt :: p, string? :: note)\n  if k > 1 then\n    return tag("k" + text(k), k), pt(1.0 * k, 2.0), "big"\n  end if\n  return tag(), pt(), null\nend function\n\nfunction arrs(int :: n) -> (real[] :: v, string[] :: w, int :: c)\n  return [1, 2, 3] * n, split("a b c", " "), n\nend function\n\nfunction narrow(int :: k) -> (int32 :: a, real :: b)\n  return k, k\nend function\n\nfunction noret(int :: k) -> (string :: a, int :: b)\n  if k > 0 then\n    return "x", 1\n  end if\nend function\n\nsubroutine fill(out string :: s, inout string :: t)\n  (@s, @t) = split2(t + "yz")\nend subroutine\n\nprogram t\n  allocatable real[] :: v\n  allocatable string[] :: w\n  int :: c\n  (v, w, c) = arrs(2)\n  println(v, w, c, size(w))\nend program t\n', 'a result that does not fit int32': 'record pt\n  real :: x = 0.0\n  real :: y = 0.0\nend record\n\nrecord tag\n  string :: name = "t"\n  int :: n = 0\nend record\n\nfunction split2(string :: s) -> (string :: a, string :: b)\n  return left(s, 2), s[3:]\nend function\n\nfunction mk(int :: k) -> (tag :: t, pt :: p, string? :: note)\n  if k > 1 then\n    return tag("k" + text(k), k), pt(1.0 * k, 2.0), "big"\n  end if\n  return tag(), pt(), null\nend function\n\nfunction arrs(int :: n) -> (real[] :: v, string[] :: w, int :: c)\n  return [1, 2, 3] * n, split("a b c", " "), n\nend function\n\nfunction narrow(int :: k) -> (int32 :: a, real :: b)\n  return k, k\nend function\n\nfunction noret(int :: k) -> (string :: a, int :: b)\n  if k > 0 then\n    return "x", 1\n  end if\nend function\n\nsubroutine fill(out string :: s, inout string :: t)\n  (@s, @t) = split2(t + "yz")\nend subroutine\n\nprogram t\n  int32 :: a\n  real :: b\n  (a, b) = narrow(7)\n  println(a, b)\n  (a, b) = narrow(99999999999)\n  println(a)\nend program t\n', 'a function that ends without a return': 'record pt\n  real :: x = 0.0\n  real :: y = 0.0\nend record\n\nrecord tag\n  string :: name = "t"\n  int :: n = 0\nend record\n\nfunction split2(string :: s) -> (string :: a, string :: b)\n  return left(s, 2), s[3:]\nend function\n\nfunction mk(int :: k) -> (tag :: t, pt :: p, string? :: note)\n  if k > 1 then\n    return tag("k" + text(k), k), pt(1.0 * k, 2.0), "big"\n  end if\n  return tag(), pt(), null\nend function\n\nfunction arrs(int :: n) -> (real[] :: v, string[] :: w, int :: c)\n  return [1, 2, 3] * n, split("a b c", " "), n\nend function\n\nfunction narrow(int :: k) -> (int32 :: a, real :: b)\n  return k, k\nend function\n\nfunction noret(int :: k) -> (string :: a, int :: b)\n  if k > 0 then\n    return "x", 1\n  end if\nend function\n\nsubroutine fill(out string :: s, inout string :: t)\n  (@s, @t) = split2(t + "yz")\nend subroutine\n\nprogram t\n  string :: a\n  int :: b\n  (a, b) = noret(1)\n  println(a, b)\n  (a, b) = noret(0)\nend program t\n', 'inout and out targets': 'record pt\n  real :: x = 0.0\n  real :: y = 0.0\nend record\n\nrecord tag\n  string :: name = "t"\n  int :: n = 0\nend record\n\nfunction split2(string :: s) -> (string :: a, string :: b)\n  return left(s, 2), s[3:]\nend function\n\nfunction mk(int :: k) -> (tag :: t, pt :: p, string? :: note)\n  if k > 1 then\n    return tag("k" + text(k), k), pt(1.0 * k, 2.0), "big"\n  end if\n  return tag(), pt(), null\nend function\n\nfunction arrs(int :: n) -> (real[] :: v, string[] :: w, int :: c)\n  return [1, 2, 3] * n, split("a b c", " "), n\nend function\n\nfunction narrow(int :: k) -> (int32 :: a, real :: b)\n  return k, k\nend function\n\nfunction noret(int :: k) -> (string :: a, int :: b)\n  if k > 0 then\n    return "x", 1\n  end if\nend function\n\nsubroutine fill(out string :: s, inout string :: t)\n  (@s, @t) = split2(t + "yz")\nend subroutine\n\nprogram t\n  string :: s\n  string :: t = "wx"\n  call fill(@s, @t)\n  println(s, t)\nend program t\n', 'many calls in a loop': 'record pt\n  real :: x = 0.0\n  real :: y = 0.0\nend record\n\nrecord tag\n  string :: name = "t"\n  int :: n = 0\nend record\n\nfunction split2(string :: s) -> (string :: a, string :: b)\n  return left(s, 2), s[3:]\nend function\n\nfunction mk(int :: k) -> (tag :: t, pt :: p, string? :: note)\n  if k > 1 then\n    return tag("k" + text(k), k), pt(1.0 * k, 2.0), "big"\n  end if\n  return tag(), pt(), null\nend function\n\nfunction arrs(int :: n) -> (real[] :: v, string[] :: w, int :: c)\n  return [1, 2, 3] * n, split("a b c", " "), n\nend function\n\nfunction narrow(int :: k) -> (int32 :: a, real :: b)\n  return k, k\nend function\n\nfunction noret(int :: k) -> (string :: a, int :: b)\n  if k > 0 then\n    return "x", 1\n  end if\nend function\n\nsubroutine fill(out string :: s, inout string :: t)\n  (@s, @t) = split2(t + "yz")\nend subroutine\n\nprogram t\n  int :: i\n  int :: total = 0\n  string :: a\n  string :: b\n  tag :: t\n  pt :: p\n  string? :: n\n  allocatable real[] :: v\n  allocatable string[] :: w\n  int :: c\n  do i = 1, 300\n    (a, b) = split2("hello" + text(i))\n    (t, p, n) = mk(i)\n    (v, w, c) = arrs(i)\n    total = total + len(a) + len(b) + t.n + len(n ?? "") + c + size(w)\n  end do\n  println(total)\nend program t\n', 'interface and record functions with several results, and an interface function giving an array': 'interface figure\n  function parts(self) -> (string :: name, real :: area)\n  function sides(self) -> real[]\nend interface\n\nrecord sq is figure\n  real :: s = 2.0\n\n  function parts(self) -> (string :: name, real :: area)\n    return "square", self.s * self.s\n  end function\n\n  function sides(self) -> real[]\n    return [self.s, self.s, self.s, self.s]\n  end function\nend record\n\nrecord tri is figure\n  real :: a = 3.0\n  string :: label = "tri"\n\n  function parts(self) -> (string :: name, real :: area)\n    return self.label + "!", self.a * 0.5\n  end function\n\n  function sides(self) -> real[]\n    return [self.a, self.a, self.a]\n  end function\nend record\n\nprogram t\n  figure[2] :: all\n  all[1] = sq(3.0)\n  all[2] = tri(4.0, "t2")\n  string :: n\n  real :: a\n  int :: i\n  real :: total = 0.0\n  do i = 1, 2\n    (n, a) = all[i].parts()\n    println(n, a, all[i].sides(), sum(all[i].sides()))\n  end do\n  figure :: one = tri()\n  do i = 1, 300\n    (n, a) = one.parts()\n    total = total + a + sum(one.sides()) + len(n)\n  end do\n  println(total)\n  tri :: r = tri(1.0, "plain")\n  (n, _) = r.parts()\n  println(n)\nend program t\n', 'an interface function giving an array of texts': 'interface named\n  function parts(self) -> string[]\nend interface\n\nrecord r is named\n  function parts(self) -> string[]\n    return ["a"]\n  end function\nend record\n\nprogram t\n  r :: q\n  named :: n = r()\n  println(q.parts(), n.parts(), join(n.parts(), "+"))\nend program t\n', 'a function giving an array of records': 'record tag\n  string :: name = "t"\n  int :: n = 0\nend record\n\nfunction tags(int :: k) -> tag[]\n  tag[3] :: a\n  int :: i\n  do i = 1, 3\n    a[i] = tag("n" + text(i * k), i)\n  end do\n  return a\nend function\n\nfunction two() -> tag[]\n  tag[2] :: a\n  return a\nend function\n\nprogram t\n  tag[3] :: x\n  int :: i\n  int :: total = 0\n  x = tags(2)\n  println(x)\n  println(tags(1))\n  do i = 1, 300\n    x = tags(i)\n    total = total + len(x[3].name)\n  end do\n  println(total)\nend program t\n', 'an array of records of another size': 'record tag\n  string :: name = "t"\n  int :: n = 0\nend record\n\nfunction tags(int :: k) -> tag[]\n  tag[3] :: a\n  int :: i\n  do i = 1, 3\n    a[i] = tag("n" + text(i * k), i)\n  end do\n  return a\nend function\n\nfunction two() -> tag[]\n  tag[2] :: a\n  return a\nend function\n\nprogram t\n  tag[3] :: x\n  int :: i\n  int :: total = 0\n  x = tags(2)\n  println(x)\n  println(tags(1))\n  do i = 1, 300\n    x = tags(i)\n    total = total + len(x[3].name)\n  end do\n  println(total)\n  x = two()\nend program t\n', 'an array of texts as the only result': 'function names() -> string[]\n  return ["a", "bc"]\nend function\n\nprogram t\n  println(names(), size(names()))\nend program t\n', 'complex, an optional type used nowhere else, an array literal of records': 'record tag\n  string :: name = "t"\n  int :: n = 0\nend record\n\nfunction f(int :: k) -> (real32? :: r, int :: n)\n  if k > 0 then\n    return 1.5, k\n  end if\n  return null, k\nend function\n\nfunction g() -> tag[]\n  return [tag("a", 1), tag("b", 2)]\nend function\n\nfunction c(real :: x) -> (complex :: z, real :: m)\n  return cmplx(x, 2.0), abs(cmplx(x, 2.0))\nend function\n\nprogram t\n  int :: n\n  complex :: z\n  real :: m\n  (_, n) = f(3)\n  println(n)\n  println(g())\n  (z, m) = c(1.5)\n  println(z, m)\nend program t\n'}


class ResultsTests(unittest.TestCase):
    """Several results of any type (text, records, optional values, arrays), from plain functions, a record's functions and an
    interface's; an interface function giving an array; a function giving an array of records."""
    def test_same_as_interpreter(self):
        for name, source in RESULTS_CASES.items():
            with self.subTest(name):
                same_as_interpreter(self, source)


class CFlagsTests(unittest.TestCase):
    # GCC refuses each of these even with warnings off; clang must too, so such a mistake in the C shows up on any machine.
    MISTAKES = {
        "pointer": "struct A { int x; };\nstruct B { int y; };\nstatic void f(struct A *a) { (void)a; }\n"
                   "int main(void) { struct B b; f(&b); return 0; }\n",
        "function pointer": "struct A { int x; };\nstruct B { int y; };\nstatic void g(struct B *b) { (void)b; }\n"
                            "int main(void) { void (*fp)(struct A *) = g; (void)fp; return 0; }\n",
        "int from pointer": "int main(void) { int b; int x = &b; return x; }\n",
        "undeclared function": "int main(void) { return undeclared_fn(1); }\n",
        "return value": "static void v(void) { return 1; }\nint main(void) { v(); return 0; }\n",
    }

    def test_what_gcc_refuses_in_the_c_is_an_error_on_every_compiler(self):
        from boreas.cgen import build, find_compiler
        if find_compiler() is None:
            self.skipTest("no C compiler")
        for name, src in self.MISTAKES.items():
            with self.subTest(name), tempfile.TemporaryDirectory() as tmp:
                self.assertIsNotNone(build(src, os.path.join(tmp, "prog")))


# sections of a record's array field: read, assigned, passed, and the interpreter's messages
FIELD_SECTION_DEFS = 'record vec\n  real[4] :: v\n  int[3] :: n\n  logical[2] :: b\nend record\nrecord holder\n  vec :: inner\nend record\nsubroutine show(real[] :: a)\n  println(size(a), a)\nend subroutine\nfunction total(vec :: x) -> real\n  return sum(x.v[2:3])\nend function\nsubroutine fill(inout vec :: x)\n  @x.v[1:2] = -1.0\nend subroutine\nsubroutine zero(inout real[] :: a)\n  @a = 0.0\nend subroutine\nsubroutine put(out real[] :: a)\n  @a = [7.0, 8.0]\nend subroutine\nsubroutine two(inout real[] :: a, inout real[] :: b)\n  @a = 1.0\n  @b = 2.0\nend subroutine\nfunction firsts(vec :: x) -> real[]\n  return x.v[1:2] + x.v[3:4]\nend function\n'
FIELD_SECTION_HEAD = 'program t\n  vec :: x\n  holder :: h\n  vec[2] :: xs\n  int :: k = 2\n  x.v = [1.0, 2.0, 3.0, 4.0]\n  x.n = [5, 6, 7]\n'
FIELD_SECTION_CASES = {
    'read': '  println(x.v[2:3], x.v[::2], x.v[4:1:-1], x.v[k:], x.v[:k])',
    'exprs': '  println(sum(x.v[1:3]), x.v[1:2] * 2.0, x.n[2:3] + 1, maxval(x.n[1:2]), size(x.v[2:4]))',
    'assign': '  x.v[2:3] = [8.0, 9.0]\n  x.n[1:3:2] = 0\n  x.b[1:1] = true\n  println(x.v, x.n, x.b)',
    'nested': '  h.inner.v[3:4] = [5.0, 6.0]\n  println(h.inner.v[2:4], h)',
    'element': '  xs[2].v[1:2] = [3.0, 4.0]\n  println(xs[2].v[1:3], xs[1].v[2:2])',
    'call in': '  call show(x.v[2:4])\n  println(total(x))',
    'inout record': '  call fill(@x)\n  println(x.v)',
    'inout section': '  call zero(@x.v[1:2])\n  println(x.v)',
    'out of range': '  println("before")\n  println(x.v[3:5])',
    'zero step': '  println("before")\n  println(x.v[1:4:0])',
    'backwards open': '  println("before")\n  println(x.v[:2:-1])',
    'below one': '  println("before")\n  x.v[0:2] = 1.0',
    'wrong size': '  println("before")\n  x.v[1:3] = [1.0, 2.0]',
    'ints into reals': '  x.v[1:2] = [7, 8]\n  println(x.v)',
    'reals into ints': '  println("before")\n  x.n[1:2] = [1.5, 2.5]\n  println(x.n)',
    'self overlap': '  x.v[2:4] = x.v[1:3]\n  println(x.v)',
    'loop': '  int :: i\n  real :: s = 0.0\n  do i = 1, 3\n    s = s + sum(x.v[i:i + 1])\n  end do\n  println(s)',
    'out section': '  call put(@x.v[3:4])\n  println(x.v)',
    'size of a section': '  println(size(x.v[2:4]), size(x.v[::3]), size(x.n[k:k]))',
    'inout int section into real': '  call zero(@x.n[1:2])\n  println(x.n)',
    'a field of an in parameter': '  println(firsts(x))',
}


# an array of texts as a record field
TEXT_FIELD_DEFS = 'record crew\n  string :: ship\n  string[3] :: names\n  int :: count\nend record\nrecord fleet\n  crew :: first\n  crew[2] :: others\nend record\nsubroutine shout(string[] :: a)\n  println(size(a), join(a, "!"))\nend subroutine\nsubroutine rename(inout crew :: c)\n  @c.names[2] = "renamed"\nend subroutine\nsubroutine blank(inout string[] :: a)\n  @a = "-"\nend subroutine\nfunction make(string :: s) -> crew\n  crew :: c\n  c.ship = s\n  c.names[1] = s + "1"\n  return c\nend function\n'
TEXT_FIELD_HEAD = 'program t\n  crew :: c\n  crew :: d\n  fleet :: f\n  int :: i\n  c.ship = "bark"\n  c.names[1] = "ann"\n  c.names[3] = "cy"\n'
TEXT_FIELD_CASES = {
    'print': '  println(c)\n  println(c.names, c.names[1], len(c.names[3]))',
    'copy is a copy': '  d = c\n  d.names[1] = "zed"\n  println(c.names, d.names)',
    'constructor': '  d = crew("sloop", ["a", "b", "c"], 2)\n  println(d)',
    'constructor wrong size': '  println("before")\n  d = crew("sloop", ["a", "b"], 2)\n  println(d)',
    'whole assign': '  c.names = ["x", "y", "z"]\n  println(c)\n  c.names = "q"\n  println(c.names)',
    'whole assign wrong size': '  println("before")\n  c.names = ["x", "y"]',
    'join size': '  println(join(c.names, ","), size(c.names))',
    'section': '  println(c.names[1:2], c.names[::2])\n  c.names[2:3] = ["p", "q"]\n  println(c.names)',
    'in param': '  call shout(c.names)',
    'inout record': '  call rename(@c)\n  println(c.names)',
    'inout field': '  call blank(@c.names)\n  println(c.names)',
    'inout section': '  call blank(@c.names[1:2])\n  println(c.names)',
    'nested': '  f.first = c\n  f.others[2].names[3] = "deep"\n  println(f)\n  f.first.names[2] = "mid"\n  println(f.first.names, c.names)',
    'returned': '  d = make("brig")\n  println(d, make("cog").names[1])',
    'loop': '  do i = 1, size(c.names)\n    println(i, c.names[i] + "!")\n  end do',
    'compare': '  println(c.names == "ann", c.names /= "")',
    'out of range': '  println("before")\n  println(c.names[4])',
    'out of range store': '  println("before")\n  c.names[0] = "z"',
    'array of records': '  crew[2] :: cs\n  cs[1] = c\n  cs[2].names[2] = "two"\n  println(cs)\n  cs[1].names[1] = "one"\n  println(cs[1].names, c.names)',
    'reassign in loop': '  do i = 1, 1000\n    c.names[2] = text(i)\n    d = c\n  end do\n  println(c.names, d.names)',
    'findloc': '  println(findloc(c.names, "cy"), maxloc(c.names))',
}


# texts inside where
WHERE_TEXT_HEAD = 'program t\n  string[4] :: s = ["a", "bb", "c", "dd"]\n  string[4] :: u = ["w", "x", "y", "z"]\n  int[4] :: n = [1, 2, 3, 4]\n  allocatable string[] :: al\n'
WHERE_TEXT_CASES = {
    'array value': '  where n > 2 then\n    s = u\n  end where\n  println(s)',
    'elsewhere': '  where n > 2 then\n    s = "big"\n  elsewhere\n    s = u\n  end where\n  println(s)',
    'concat': '  where n /= 2 then\n    s = s + "!"\n  end where\n  println(s)',
    'text mask': '  where s == "c" then\n    u = s + u\n  end where\n  println(u)',
    'len mask': '  where n > 1 then\n    where n < 4 then\n      s = "mid"\n    elsewhere\n      s = "top"\n    end where\n  end where\n  println(s)',
    'section': '  where n[2:3] > 0 then\n    s[1:2] = u[3:4]\n  end where\n  println(s)',
    'allocatable': '  al = ["p", "q", "r", "s"]\n  where n > 3 then\n    al = "end"\n  end where\n  println(al)',
    'shape mismatch': '  println("before")\n  where n > 1 then\n    s[1:2] = "no"\n  end where',
    'value shape mismatch': '  println("before")\n  where n > 1 then\n    s = u[1:3]\n  end where',
    'loop': '  int :: i\n  do i = 1, 500\n    where n > 2 then\n      s = u + "x"\n    elsewhere\n      s = s + ""\n    end where\n  end do\n  println(s)',
    'self swap': '  where n > 0 then\n    s = s[4:1:-1]\n  end where\n  println(s)',
}


FIELD_DEFAULT_DEFS = 'module shapes\n  public const real :: big = 4.0\n  public interface figure\n    function area(self) -> real\n  end interface\n  public record circle is figure\n    real :: r = 1\n    string :: label = "c"\n    function area(self) -> real\n      return self.r\n    end function\n  end record\n  public record square is figure\n    real :: side\n    int? :: count = 3\n    function area(self) -> real\n      return self.side * self.side\n    end function\n  end record\n  public record point\n  real :: x = 1.0\n  real :: y\n  string? :: name = null\n  end record\n  public record path\n  point[2] :: pts = [point(x = 1.0), point(y = 2)]\n  string[3] :: names = ["a", "b" + "c", repeat("d", 2)]\n  point :: start = point(big, -1.0, "s")\n  point? :: finish = point(name = "f")\n  point? :: none = null\n  int :: n = 7\n  end record\n  public record scene\n  figure[2] :: items = [circle(), square(2.0)]\n  figure :: one = square(big)\n  path :: route\n  end record\nend module\n'
FIELD_DEFAULT_CASES = {'print': 'path :: q\n  scene :: s\n  println(q)\n  println(s)', 'copy': 'path :: a\n  path :: b\n  b = a\n  b.names[1] = "z"\n  b.pts[1].x = 9.0\n  println(a)\n  println(b)', 'array': 'path[3] :: qs\n  qs[2].n = 0\n  println(qs[3].pts[2], qs[1].names)', 'iface': 'scene :: s\n  println(s.items[1].area(), s.items[2].area(), s.one.area(), s.route.start)', 'iface replace': 'scene :: s\n  s.items[1] = square(3.0)\n  println(s.items[1].area())', 'loop': 'path :: q\n  int :: i\n  do i = 1, 3\n    q = path()\n    q.names[2] = "x"\n  end do\n  println(q)', 'select': 'scene :: s\n  select type s.items[2] as sq\n    case square\n      println(sq.count ?? 0)\n    case default\n      println("other")\n  end select', 'constructor': 'path :: q\n  q = path(n = 1)\n  println(q)'}
OUT_DEFAULT_DEFS = 'interface figure\n  function area(self) -> real\nend interface\nrecord square is figure\n  real :: side\n  function area(self) -> real\n    return self.side * self.side\n  end function\nend record\nrecord point\n  real :: x = 1.0\nend record\nrecord box\n  point? :: finish = point(5.0)\n  figure :: one = square(3.0)\n  int? :: limit = 10\n  string? :: tag = "t"\n  int :: n = 0\nend record\nsubroutine make(out box :: b)\n  @b.n = 2\nend subroutine\nsubroutine make2(out box :: b)\n  @b.n = 3\n  @b.limit = null\n  @b.finish = null\nend subroutine\n'
IFACE_ARRAY_HEAD = 'interface figure\n  function area(self) -> real\nend interface\nrecord circle is figure\n  real :: r\n  string :: label = "c"\n  function area(self) -> real\n    return 3.0 * self.r ** 2\n  end function\nend record\nrecord square is figure\n  real :: side\n  function area(self) -> real\n    return self.side * self.side\n  end function\nend record\nfunction noisy(real :: v) -> real\n  println("noisy", v)\n  return v\nend function\nprogram p\n  figure[2] :: ss\n  figure[2] :: tt\n  figure :: one\n  circle :: c\n  one = square(9.0)\n  c = circle(4.0)\n'
IFACE_ARRAY_CASES = {'self swap': 'ss = [circle(1.0), circle(2.0)]\n  ss = [ss[2], ss[1]]\n  println(ss)', 'unassigned item': 'ss = [tt[2], c]\n  println(ss)', 'two circles': 'ss = [circle(1.0), circle(3.0)]\n  println(ss[2].area(), ss)', 'mixed': 'ss = [circle(1.0), square(2.0)]\n  println(ss)', 'vars': 'ss = [one, c]\n  println(ss)', 'too many': 'ss = [circle(1.0), circle(3.0), circle(2.0)]', 'too few': 'ss = [circle(1.0)]', 'order': 'ss = [circle(noisy(1.0)), square(noisy(2.0)), circle(noisy(3.0))]', 'copy': 'tt[1] = circle(2.0)\n  tt[2] = square(4.0)\n  ss = tt\n  tt[1] = c\n  println(ss, tt)', 'copy unassigned': 'tt[1] = circle(2.0)\n  ss = tt\n  println(ss[1].area())\n  println(ss[2].area())', 'replace': 'ss = [circle(1.0), circle(3.0)]\n  ss = [square(1.0), c]\n  ss = [ss[2], ss[1]]\n  println(ss)', 'loop': 'integer :: i\n  do i = 1, 3\n    ss = [circle(real(i)), square(2.0)]\n  end do\n  println(ss)', 'copy bad shape unassigned': 'figure[3] :: uu\n  uu[1] = c\n  ss = uu', 'fill': 'ss = circle(5.0)\n  println(ss)', 'fill var': 'ss = one\n  one = c\n  println(ss, one)', 'fill unassigned': 'figure :: z\n  ss = z\n  println(ss)', 'fill self': 'ss = circle(1.0)\n  ss[2] = square(2.0)\n  ss = ss[2]\n  println(ss)'}


class FieldDefaultTests(unittest.TestCase):
    def test_defaults_of_record_interface_and_text_fields(self):
        # Worked out once by the interpreter and written into the record's C default, field by field.
        for name, body in FIELD_DEFAULT_CASES.items():
            with self.subTest(name):
                same_as_interpreter(self, FIELD_DEFAULT_DEFS + "program p\n  use shapes: figure, circle, square, point, path, scene\n  "
                                    + body + "\nend program\n")
        for fields in ('string[2] :: names = "a"', "pt[2] :: ps = pt(3)", "pt? :: at = pt(1)", "pt :: at = pt(x = 2)"):
            with self.subTest(fields):
                same_as_interpreter(self, f"record pt\n  int :: x = 0\nend record\nrecord crew\n  {fields}\nend record\n"
                                    "program p\n  crew :: c\n  println(c)\nend program\n")

    def test_an_out_record_keeps_the_defaults_of_its_optional_and_interface_fields(self):
        for body in ("  b.limit = 1\n  b.tag = null\n  call make(@b)\n  println(b)", "  call make2(@b)\n  println(b, b.one.area())"):
            with self.subTest(body):
                same_as_interpreter(self, OUT_DEFAULT_DEFS + "program p\n  box :: b\n" + body + "\nend program\n")

    def test_literals_and_copies_stored_into_an_array_of_interface_values(self):
        for name, body in IFACE_ARRAY_CASES.items():
            with self.subTest(name):
                src = IFACE_ARRAY_HEAD + "  " + body + "\nend program\n"
                if name == "loop":
                    src = src.replace("  integer :: i\n", "").replace("program p\n", "program p\n  int :: i\n")
                same_as_interpreter(self, src)
        same_as_interpreter(self, IFACE_ARRAY_HEAD.replace("program p\n", "subroutine put(inout figure[] :: xs)\n  @xs = [circle(1.0), "
                                                           "square(2.0)]\nend subroutine\nprogram p\n") + "  call put(@ss)\n  println(ss)\nend program\n")


class RecordArrayFieldTests(unittest.TestCase):
    def test_sections_of_an_array_field(self):
        for name, body in FIELD_SECTION_CASES.items():
            with self.subTest(name):
                src = FIELD_SECTION_DEFS + FIELD_SECTION_HEAD + body + "\nend program\n"
                if name in ("reals into ints", "inout int section into real"):      # stopped before running in both
                    with tempfile.TemporaryDirectory() as tmp:
                        path = os.path.join(tmp, "p.bor")
                        open(path, "w").write(src)
                        self.assertTrue(rejected_alike(self, path, boreas("emit-c", path)))
                else:
                    same_as_interpreter(self, src)

    def test_an_array_of_texts_as_a_field(self):
        for name, body in TEXT_FIELD_CASES.items():
            with self.subTest(name):
                same_as_interpreter(self, TEXT_FIELD_DEFS + TEXT_FIELD_HEAD + body + "\nend program\n")

    def test_texts_inside_where(self):
        for name, body in WHERE_TEXT_CASES.items():
            with self.subTest(name):
                same_as_interpreter(self, WHERE_TEXT_HEAD + body + "\nend program\n")


# an optional value where a plain one is needed: present, or the interpreter's message (each case run both ways)
OPTIONAL_PLACE_DEFS = 'function noisy(int :: v) -> int\n  println("noisy", v)\n  return v\nend function\nfunction pick(int[] :: a, int? :: k) -> int\n  if present(k) then\n    return a[k]\n  end if\n  return -1\nend function\n'
OPTIONAL_PLACE_CASES = {
    'element': '  println(a[k])',
    'element store': '  a[k] = 99\n  println(a)',
    'section': '  println(a[1:k], a[k:], a[::k])',
    'section store': '  a[k:3] = 0\n  println(a)',
    'subscript order': '  println(a[noisy(1)], a[k])',
    'function': '  println(pick(a, k), pick(a))',
    'section bound order': '  println(a[noisy(1):k])',
    'two subscripts': '  int[2, 2] :: m\n  println(m[noisy(1), k], m[k, 1])',
    'maths': '  println(sqrt(x), abs(k), floor(x), nint(x), exp(x), sin(x))',
    'text functions': '  println(len(s), upper(s), trim(s), lower(s), index(s, "b"))',
    'left right fixed': '  println(left(s, 6), right(k, 4), fixed(x, 2))',
    'tf': '  println(tf(b))',
    'bits': '  println(popcnt(k), leadz(k))',
    'if': '  if b then\n    println("yes")\n  else\n    println("no")\n  end if',
    'else if': '  if false then\n    println(0)\n  else if b then\n    println("yes")\n  end if',
    'do while': '  j = 0\n  do while b\n    j = j + 1\n    if j > 2 then\n      b = false\n    end if\n  end do\n  println(j)',
    'do bounds': '  do j = 1, k\n    println(j)\n  end do\n  do j = k, 1, -1\n    println(j)\n  end do',
    'do bound order': '  do j = noisy(1), k\n    println(j)\n  end do',
    'select': '  select case k\n    case 2\n      println("two")\n    case default\n      println("other")\n  end select',
    'and or': '  println(b and true, b or false, true and b)',
    'text plus': '  println(s + "!", "<" + s)',
    'text of': '  println(text(k), text(x), text(s), text(b))',
    'min max': '  println(min(k, 3), max(x, 1, k))',
    'else if lines': '  if false then\n    println(0)\n  else if a[k] > 10 then\n    println("yes")\n  end if',
    'loop reads': '  real :: total = 0.0\n  do j = 1, 1000\n    total = total + sqrt(x) + a[k]\n  end do\n  println(total)',
}


# complex? values
OPTIONAL_COMPLEX_DEFS = 'function half(complex? :: z) -> complex?\n  if present(z) then\n    return z / 2\n  end if\n  return null\nend function\nsubroutine show(complex? :: z)\n  println("show", z, present(z))\nend subroutine\nrecord wave\n  complex? :: amp\nend record\n'
OPTIONAL_COMPLEX_HEAD = 'program t\n  complex? :: z\n  complex? :: w = cmplx(1.0, -2.0)\n  complex :: p = cmplx(3.0, 4.0)\n'
OPTIONAL_COMPLEX_CASES = {
    'declare and print': '  println(z, w, present(z), present(w))',
    'assign': '  z = p\n  println(z)\n  z = null\n  println(z)\n  z = 2\n  println(z)\n  z = 1.5\n  println(z)',
    'coalesce': '  println(z ?? p, w ?? p)',
    'compare': '  println(z == null, w == null, w == cmplx(1.0, -2.0), w /= p, z == p)',
    'arguments': '  call show(w)\n  call show(z)\n  call show()\n  println(half(w), half(z), half(p))',
    'arithmetic': '  println(w + 1, w * p, -w, w ** 2)',
    'arithmetic absent': '  println("before")\n  println(z + 1)',
    'functions': '  println(abs(w), real(w), aimag(w), conjg(w))',
    'abs absent': '  println("before")\n  println(abs(z))',
    'store into plain': '  p = w\n  println(p)',
    'store absent into plain': '  println("before")\n  p = z',
    'field': '  wave :: q\n  println(q)\n  q.amp = w\n  println(q, q.amp ?? p)',
    'loop': '  int :: i\n  do i = 1, 100\n    z = cmplx(1.0 * i, 0.0)\n    w = z ?? w\n  end do\n  println(z, w)',
}


def optional_place_head(present):
    vals = 'k = 2\n  x = 2.25\n  s = "Abc "\n  b = true\n  c = 65\n' if present else ''
    return ("program t\n  int[4] :: a = [10, 20, 30, 40]\n  int? :: k\n  int? :: c\n  real? :: x\n  string? :: s\n  logical? :: b\n  int :: j\n"
            + "  " + vals + '  println("start")\n')


# an error in an `else if` condition: an operator's names the `if`, a subscript's or a function's its own line
ELSE_IF_CONDITIONS = ("a[i] > 0", "10 / z > 0", "sqrt(-1.0 * i) > 0.0", "f(i) > 0", "b", "-i > 0 and a[1] > 0")


OPTIONAL_ARG_VALUES = {"i": ("int?", "2"), "r": ("real?", "1.5"), "s": ("string?", '"ab"'), "b": ("logical?", "true"),
                       "p": ("string?", '"*"'), "j": ("int32?", "3")}
OPTIONAL_ARG_CALLS = [("atan2", "rr"), ("mod", "ii"), ("modulo", "rr"), ("sign", "ji"), ("left", "sip"), ("right", "ii"), ("fixed", "rii"),
                      ("btest", "ii"), ("ibits", "iii"), ("index", "ssb"), ("repeat", "si"), ("replace", "sss"), ("bessel_jn", "ir"),
                      ("cmplx", "rr")]
OPTIONAL_ARG_ORDER = ["mod(k, noisy(3))", "mod(noisy(3), k)", 'left(word("ab"), k)', "left(t, noisy(3))", "atan2(x, 1)",
                      "fixed(x * 2.0, k)", "mod(mod(k, 5), 3)", 'repeat(t + "x", k)', "achar(k + 63)", "achar(k)", "iachar(t)",
                      "cmplx(x)", "bessel_j0(x)"]
OPTIONAL_KEY_DEFS = ('function noisy(int :: v) -> int\n  println("noisy", v)\n  return v\nend function\n'
                     'function word(string :: w) -> string\n  println("word", w)\n  return w\nend function\n'
                     "subroutine bump(inout int :: v)\n  @v = v + 1\nend subroutine\n"
                     "record box\n  map[string, int] :: m\n  set[string] :: s\nend record\n")
OPTIONAL_KEY_CASES = ["println(m[t])", "println(mi[k])", "m[t] = noisy(9)\n  println(m)", 'mi[k] = word("x")\n  println(mi)',
                      "println(has(m, t), has(mi, k))", "println(bx.m[t])", "bx.m[t] = noisy(3)\n  println(bx.m)",
                      "println(m[t] + noisy(1))", 'm[t] = m2["q"]\n  println(m)', 'm[word("a")] = noisy(1)\n  println(m)',
                      'bx.m[word("a")] = noisy(1)\n  println(bx.m)', 'm["a"] = 1\n  m[word("a")] = m["a"] + noisy(2)\n  println(m)',
                      "println(get(m, t), has(s, t), has(bx.s, t))", "call add(@s, t)\n  println(s)", "call remove(@m, t)\n  println(m)",
                      "call add(@bx.s, t)\n  println(bx)", "call bump(@m[t])\n  println(m)", "call bump(@bx.m[t])\n  println(bx)",
                      "println(g[t][noisy(1)], g[t][1:2])", "g[t][noisy(2)] = noisy(8)\n  println(g)"]
OPTIONAL_SLICE_CASES = ["println(w[k:k + 1])", "println(w[k:], w[1:k], w[k])", "println(w[noisy(1):k])", "println(w[k:noisy(3)])",
                        "println(w[k:9])", 'w[k] = "J"\n  println(w)', 'w[k:3] = word("EL")\n  println(w)', "println(g[k:k])",
                        "println(w[j:j])", 'w[noisy(2):noisy(3)] = word("EL")\n  println(w)']
OPTIONAL_FIELD_DEFAULTS = ('record counter\n  int? :: limit = 10\n  real? :: rate = -2.5\n  string? :: tag = "hi"\n  logical? :: on = true\n'
                           "  int32? :: small = 7\n  int? :: none = null\n  string? :: nothing = null\n  real? :: half = 1 / 2.0\n"
                           "  int :: n = 0\nend record\n")


class OptionalPlaceTests(unittest.TestCase):
    def test_an_optional_value_where_a_plain_one_is_needed(self):
        for name, body in OPTIONAL_PLACE_CASES.items():
            for present in (True, False):
                with self.subTest(name, present=present):
                    same_as_interpreter(self, OPTIONAL_PLACE_DEFS + optional_place_head(present) + body + "\nend program\n")

    def test_optional_fields_and_subscripts_of_fields(self):
        defs = "record rr\n  int[3] :: v\n  int? :: n\n  real? :: x\n  string? :: s\nend record\n"
        for body in ("println(r.v[k])", "r.v[k] = 4\n  println(r.v[k:3], r)", "println(a[r.n], a[k] + a[r.n])",
                     "println(len(r.s), sqrt(r.x))"):
            for given in ("  k = 2\n  r.n = 3\n  r.x = 4.0\n  r.s = \"ab\"\n", ""):
                with self.subTest(body, given=bool(given)):
                    same_as_interpreter(self, defs + "program t\n  int[4] :: a = [10, 20, 30, 40]\n  int? :: k\n  rr :: r\n"
                                        + given + "  " + body + "\nend program\n")

    def test_complex_optional_values(self):
        for name, body in OPTIONAL_COMPLEX_CASES.items():
            with self.subTest(name):
                same_as_interpreter(self, OPTIONAL_COMPLEX_DEFS + OPTIONAL_COMPLEX_HEAD + body + "\nend program\n")

    def test_an_optional_value_as_any_argument_of_a_built_in_function(self):
        # Every argument is worked out first, then the interpreter's checks in its order (left() checks the width first).
        for name, sig in OPTIONAL_ARG_CALLS:
            n = len(sig)
            for nulls in [()] + [(i,) for i in range(n)] + [tuple(range(n))]:
                decls = "".join(f"  {OPTIONAL_ARG_VALUES[c][0]} :: a{i} = {'null' if i in nulls else OPTIONAL_ARG_VALUES[c][1]}\n"
                                for i, c in enumerate(sig))
                with self.subTest(name, sig=sig, nulls=nulls):
                    same_as_interpreter(self, f"program t\n{decls}  println({name}({', '.join(f'a{i}' for i in range(n))}))\nend program\n")
        for call in OPTIONAL_ARG_ORDER:
            for present in (True, False):
                with self.subTest(call, present=present):
                    k, x, t = ("2", "1.5", '"ab"') if present else ("null", "null", "null")
                    same_as_interpreter(self, OPTIONAL_KEY_DEFS + f"program t\n  int? :: k = {k}\n  real? :: x = {x}\n  string? :: t = {t}\n"
                                        f"  println({call})\nend program\n")

    def test_an_optional_key_of_a_map(self):
        for body in OPTIONAL_KEY_CASES:
            for present in (True, False):
                with self.subTest(body, present=present):
                    t, k = ('"q"', "2") if present else ("null", "null")
                    same_as_interpreter(self, OPTIONAL_KEY_DEFS + f"program t\n  string? :: t = {t}\n  int? :: k = {k}\n"
                                        "  map[string, int] :: m\n  map[string, int] :: m2\n  map[int, string] :: mi\n  box :: bx\n"
                                        "  set[string] :: s\n  map[string, int[]] :: g\n"
                                        f'  m["q"] = 5\n  mi[2] = "two"\n  bx.m["q"] = 1\n  g["q"] = [1, 2]\n  {body}\nend program\n')

    def test_an_optional_end_of_a_slice_of_text(self):
        for body in OPTIONAL_SLICE_CASES:
            for present in (True, False):
                with self.subTest(body, present=present):
                    k, j = ("2", "3") if present else ("null", "null")
                    same_as_interpreter(self, OPTIONAL_KEY_DEFS + 'module mg\n  public string :: g = "world"\nend module\n'
                                        f"program t\n  use mg: g\n  int? :: k = {k}\n  int32? :: j = {j}\n"
                                        f'  string :: w = "hello"\n  {body}\nend program\n')

    def test_defaults_of_optional_fields(self):
        for body in ("println(c)", 'println(c.limit ?? 0, c.tag ?? "-", c.none ?? -1, present(c.nothing), c.half ?? 0.0)',
                     "c = counter(3)\n  println(c)\n  c = counter(limit=null, n=4)\n  println(c)",
                     "c.limit = null\n  c.none = 5\n  println(c)", 'd = c\n  d.tag = "no"\n  println(c.tag ?? "", d.tag ?? "")'):
            with self.subTest(body):
                same_as_interpreter(self, OPTIONAL_FIELD_DEFAULTS + f"program t\n  counter :: c\n  counter :: d\n  {body}\nend program\n")
        arrays = OPTIONAL_FIELD_DEFAULTS + "program t\n  counter[2] :: cs\n  cs[2].limit = 1\n  println(cs[1].limit ?? 0, cs[2].limit ?? 0)\nend program\n"
        same_as_interpreter(self, arrays)                   # (an optional record's default: tests/parity)

    def test_the_line_of_an_error_in_an_else_if_condition(self):
        for cond in ELSE_IF_CONDITIONS:
            with self.subTest(cond):
                same_as_interpreter(self, "function f(int :: v) -> int\n  return 10 / (v - v)\nend function\nprogram t\n"
                                    "  int[2] :: a = [1, 2]\n  int :: i = 9\n  int :: z = 0\n  logical? :: b\n  if false then\n"
                                    f"    println(0)\n  else if {cond} then\n    println(1)\n  end if\nend program\n")


if __name__ == "__main__":
    unittest.main()
