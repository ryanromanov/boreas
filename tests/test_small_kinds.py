"""int8 and int16 compile wherever int32 does, and a tested optional value can be stored in an element or cut up as text:
each program is run compiled and by the interpreter, and the two must agree."""
import os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from boreas.cli import check_errors
from test_compile import same_as_interpreter

ENDS = {"int8": ("127", "-128"), "int16": ("32767", "-32768"), "int32": ("2147483647", "-2147483648")}

EVERYWHERE = """record box
  K? :: v = -5
  K? :: w
  K[3] :: z = 4
  K :: lo = LOW
end record
function twice(K[] :: q) -> K[]
  return q + q
end function
function first(K? :: x) -> int
  if present(x) then
    return x
  end if
  return -1
end function
function pair(K :: n) -> (K, K?)
  return n, null
end function
subroutine bump(inout K[] :: q, out K :: last)
  @q = q + 1
  @last = q[size(q)]
end subroutine
program t
  K :: a = 3
  K :: b = 2
  K[4] :: v = [4, 1, 3, 2]
  K[2, 2] :: m = [4, 3; 1, 2]
  K[4] :: r
  int[4] :: n
  real[4] :: x
  complex[4] :: c
  K? :: o
  K? :: gone
  int? :: k = 5
  box :: p
  box[2] :: ps
  allocatable K[] :: al
  map[int, int] :: mp
  set[int] :: st
  string :: s = "hello"
  println(sum(v), product(v), maxval(v), minval(v), maxloc(v), minloc(v), findloc(v, a), sum(m, 1), maxval(m, 2), sum(v) / 4)
  println(transpose(m), reshape(v, [2, 2]), flatten(m), shape(m), cshift(v, 1), cshift(m, b), pack(v, v > 1), spread(a, 1, b))
  println(merge(a, b, a > b), merge(v, b, v > 1), merge(v, -9, v > 1), merge(7, a, false), merge(v, r, v > 1) + v)
  println(max(v, b), min(v, 2), max(a, 9), min(v, 2.5), sign(a, -b), dim(a, b), dim(v, b), abs(-v), floor(a), sqrt(a), sin(a))
  println(v[a], v[b:a], m[b - 1, :], s[a], s[b:a], repeat("ab", a), right(a, 5), fixed(a, 2), text(a), text(v), cmplx(a, b))
  println([v, a, 9], [(v do i = 1, 2)], [a, null], lbound(v), ubound(v), int(a), twice(v))
  v[a] = 1
  s[a:a] = "X"
  println(v, s)
  where v > 1 then
    v = v * b
    r = 9
    n = v
    x = v
    c = v
  elsewhere
    r = LOW
    n = -1
  end where
  println(v, r, n, x, c)
  println(o, o ?? 7, o ?? -7, o ?? a, present(o), o == null, first(o), text(o))
  o = 5
  println(o, o ?? 7, need(o) + a, first(o), o == a, o /= 5, first(null))
  if present(o) and present(k) then
    println(o + a, max(o, a), v[o - 2], right(o, 4), o * 2 > a)
    v[1] = o
    v[2:3] = o
    r = o
    n[2] = o
    x = o
  end if
  println(v, r, n, x)
  println(p, p.v, p.w ?? 1)
  p.v = 7
  p.z[2] = a
  ps[2] = box(v = a, z = v[1:3])
  println(p, ps, sum(ps[2].z), need(ps[2].v) + ps[1].lo)
  (a, o) = pair(b)
  println(a, o)
  call bump(@v, @b)
  println(v, b)
  allocate al[a]
  al = b
  mp[a] = b
  call add(@st, a)
  println(al, mp, st, gone)
end program
"""

# what stops with a message that names the kind, its width and the number
STOPS = {
    "sum": "v = TOP\n  println(sum(v))", "product": "v = TOP\n  println(product(v))", "sum along": "m = TOP\n  println(sum(m, 2))",
    "sign": "a = LOW\n  println(sign(a, b))", "dim": "a = TOP\n  println(dim(a, -a))", "dim of an array": "v = TOP\n  println(dim(v, -5))",
    "fallback": "println(o ?? 3000000000)", "optional sum": "o = TOP\n  if present(o) then\n    o = o + b\n  end if",
    "wider optional": "if present(k) then\n    o = k\n  end if", "conversion": "o = K(n)", "need": "println(need(o))",
    "in where": "where v > 0 then\n    v = v * K(TOP)\n  end where", "conversion in where": "where v > 0 then\n    v = K(big)\n  end where",
    "field": "p.z = TOP\n  p.z[1] = p.z[1] + b", "element": "v[7] = o ?? 1"}
STOP_HEAD = """record box
  K[2] :: z
end record
program t
  K :: a = 1
  K :: b = 2
  K[4] :: v = 3
  K[2, 2] :: m
  int[4] :: big = 3000000000
  K? :: o
  int? :: k = 3000000000
  int :: n = 3000000000
  box :: p
  println(a)
  """


MORE = {
    'maps and sets': '''program t
  K :: a = 3
  K :: b = 2
  map[string, int] :: mp
  map[int, real] :: mq
  map[string, real[]] :: ma
  set[int] :: st = {a, b}
  map[int, int] :: lit = {a: b, 7: 1}
  mp["x"] = a
  mq[a] = b
  println(mp, mq, st, lit, has(st, a), has(mq, b), get(mq, a) ?? 0.0, get(lit, b) ?? 0)
  call remove(@st, a)
  call add(@st, b)
  println(st, size(st))
  ma["k"] = [1.0, 2.0, 3.0]
  println(ma["k"][a], ma["k"][b:a])
  ma["k"][a] = b
end program
''',
    'fields and arguments by address': '''record r
  K[3] :: z = [1, 2, 3]
  K :: s = 4
  real[3] :: x = [1.0, 2.0, 3.0]
  map[string, real[]] :: m
end record
subroutine dbl(inout K :: p)
  @p = p * 2
end subroutine
subroutine setv(out K :: p, K :: q)
  @p = q + 1
end subroutine
subroutine arr(inout K[] :: p)
  @p = p + 1
end subroutine
subroutine fill(out r :: p, K :: n)
  @p.s = n
  @p.z = [n, n, 1]
end subroutine
program t
  K :: a = 3
  K :: b = 2
  K[3] :: v = [4, 1, 3]
  r :: p
  p.m["k"] = [1.0, 2.0, 3.0]
  println(p.z[a], p.x[b], p.m["k"][a], p.x[b:a])
  call dbl(@v[1])
  call dbl(@v[b])
  call dbl(@p.z[a])
  call dbl(@p.s)
  call setv(@v[3], v[1])
  call arr(@v[1:2])
  call arr(@p.z)
  println(v, p)
  call fill(@p, a)
  println(p.s, p.z)
end program
''',
    'the same element twice': '''subroutine two(inout K :: p, inout K :: q)
  @p = q
end subroutine
program t
  K :: i = 1
  K[3] :: v = [4, 1, 3]
  call two(@v[1], @v[2])
  println(v)
  call two(@v[1], @v[i])
  println(v)
end program
''',
    'powers and generators': '''program t
  K :: a = 3
  K :: b = 2
  K[4] :: v = [4, 1, 3, 2]
  real32 :: s = 1.5
  complex :: z = cmplx(1.0, 2.0)
  println([(i do i = 1, a)], [(a do i = b, a)], reshape(v, [b, b]))
  println(s ** a, s ** v, z ** a, z ** v, z * a, a / z, z == a)
  println(field("p q r", a), isnan(a), isinf(v), 2.0 ** a, v ** 0.5)
  println(real(a) / 2, real32(v), int32(a), atan2(a, b), hypot(a, b), nint(v), ceiling(a))
end program
''',
    'beside a large int': '''program t
  K :: a = -3
  int :: n = 9223372036854775807
  println(sign(n, a), mod(n, a), modulo(n, a))
  println(sign(-n - 1, a))
  println(dim(n, a))
end program
''',
}


def of(kind, source):
    top, low = ENDS[kind]
    return source.replace("TOP", top).replace("LOW", low).replace("K", kind)


class SmallKindTests(unittest.TestCase):
    def runs(self, source, *, stops=False):
        self.assertEqual(check_errors(source), [])                    # (refused before running, it would test nothing)
        done = same_as_interpreter(self, source)
        self.assertEqual(done.returncode != 0, stops, done.stderr)
        return done

    def test_int8_compiles_everywhere(self):
        self.runs(of("int8", EVERYWHERE))

    def test_int16_compiles_everywhere(self):
        self.runs(of("int16", EVERYWHERE))

    def test_int32_compiles_everywhere(self):
        self.runs(of("int32", EVERYWHERE))

    def test_more_places(self):
        for name, source in MORE.items():
            for kind in ("int8", "int16"):
                with self.subTest(name, kind=kind):
                    self.runs(of(kind, source), stops=name in ("the same element twice", "beside a large int"))

    def stop(self, kind):
        for name, body in STOPS.items():
            with self.subTest(kind=kind, name=name):
                self.runs(of(kind, STOP_HEAD + body + "\nend program\n"), stops=True)

    def test_int8_stops_alike(self):
        self.stop("int8")

    def test_int16_stops_alike(self):
        self.stop("int16")

    def test_merge_of_a_literal_that_does_not_fit_is_not_compiled_wrongly(self):
        import subprocess, tempfile
        from test_compile import boreas
        for value in ("300", "-129", "3000000000"):
            with self.subTest(value), tempfile.TemporaryDirectory() as tmp:
                path = os.path.join(tmp, "p.bor")
                with open(path, "w") as f:
                    f.write(f"program t\n  int8 :: a = 1\n  println(merge(a, {value}, false))\nend program\n")
                self.assertNotEqual(boreas("emit-c", path).returncode, 0)
                self.assertIn("both values must have the same type", boreas(path).stderr)

    def test_merge_of_a_number_and_a_literal(self):
        from test_compile import prog, same_as_interpreter
        for body in ("int8 :: a = 1\nprintln(merge(a, 5, false), merge(-5, a, true))",
                     "real32 :: x = 2.5\nprintln(merge(x, -1.5, false), merge(1.5, x, true), merge(-1.5, x, false))"):
            with self.subTest(body):
                same_as_interpreter(self, prog(body))

    def test_merge_of_two_types_is_reported_before_running(self):
        from boreas.cli import check_errors
        decls = "int8 :: a = 1\nint :: b = 1\nint8[2] :: v = 1\nreal32 :: x = 1.0\n"
        for call, message in (("merge(a, b, false)", "both values must have the same type, got int8 and int"),
                              ("merge(v, 300, [true, false])", "both values must have the same type, got int8 and int"),
                              ("merge(x, 1, false)", "both values must have the same type, got real32 and int"),
                              ("merge(true, 1, true)", "both values must have the same type, got logical and int"),
                              ("merge(a, 5, 1)", "the mask must be logical, got int8")):
            with self.subTest(call):
                found = check_errors(f"program t\n{decls}println({call})\nend program\n")
                self.assertEqual([m for _, _, m, _ in found], ["merge(): " + message])


TEXT = """module m
  public string? :: note = "abc"
  public int[3] :: tab = [1, 2, 3]
  public string :: name = "name"
end module
function middle(string? :: s) -> string
  if present(s) then
    return s[2:3] + s[1]
  end if
  return "-"
end function
program t
  use m: tab, name
  string? :: s
  string? :: one = "J"
  string :: w = "hello"
  string[3] :: ws = "q"
  logical[2] :: flags
  real[2, 2] :: grid
  int? :: k = 2
  logical? :: yes = true
  allocatable real[] :: al
  s = "hello"
  if present(s) and s[1] == "h" and present(k) then
    println(s[1:2], s[1], s[3:], s[:2], s[k:k + 1], s[k], iachar(s[1]), s[1:2] + "!")
    s[1] = "J"
    s[2:3] = "uu"
  end if
  println(s, middle("hello"), middle(null))
  w[1] = one
  ws[2:3] = one
  flags[2] = yes
  grid[1, :] = k
  grid[k, 1] = k
  @tab[k] = k
  @tab[3] = k
  @name[1] = one
  allocate al[k]
  al = k
  println(w, ws, flags, grid, tab, name, al)
  ws = one
  println(ws)
  println(LAST)
end program
"""


class TestedOptionalTests(unittest.TestCase):
    def test_a_tested_text_can_be_cut_up_and_a_tested_value_stored_in_an_element(self):
        for last, stops in (("s[5]", None), ("s[6]", "index 6 out of bounds 1..5"), ("s[4:9]", "substring s[4:9] is outside the string"),
                            ("s[1:4:2]", "a substring has no step")):
            with self.subTest(last):
                source = TEXT.replace("LAST", last)
                self.assertEqual(check_errors(source), [])
                done = same_as_interpreter(self, source)
                self.assertIn(stops or "", done.stderr)
                self.assertEqual(done.returncode != 0, stops is not None)

    def test_an_untested_text_is_refused_before_running(self):
        for use in ("println(s[1])", "println(s[1:2])", 's[1] = "x"', "println(len(w) + iachar(s[1]))"):
            with self.subTest(use):
                found = check_errors(f'program t\n  string? :: s\n  string :: w\n  s = field(w, 1)\n  {use}\nend program\n')
                self.assertEqual([m for _, _, m, _ in found], ["'s' may be missing (null): test it first (if present(s) then), or copy it "
                                                               "into a plain string (string :: t = need(s))"])

    def test_a_modules_text_must_be_copied(self):
        found = check_errors('module m\n  public string? :: note\nend module\nprogram t\n  use m: note\n  if present(note) then\n'
                             '    println(note[1])\n  end if\nend program\n')
        self.assertEqual([m for _, _, m, _ in found], ["'note' may be missing (null): copy it into a plain string first (string :: t = need(note))"])


if __name__ == "__main__":
    unittest.main()
