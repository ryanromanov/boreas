"""Maps whose values are arrays of any kind of number, logicals or text: each program is run compiled and by the interpreter,
and the two must agree."""
import os, re, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from boreas.cli import check_errors
from test_compile import boreas, same_as_interpreter

KINDS = {"int8": ("5", "-7"), "int16": ("5", "-7"), "int32": ("5", "-7"), "int": ("5", "-7"), "real32": ("0.1", "-2.5"),
         "real": ("0.1", "-2.5"), "complex": ("cmplx(1.0, 2.0)", "cmplx(0.5, 0.0)"), "logical": ("true", "false"),
         "string": ('"x"', '"yy"')}
DEFS = """record box
  map[string, V[]] :: m
  int :: n = 1
end record
function make(V[] :: x) -> map[string, V[]]
  map[string, V[]] :: r
  r["q"] = x
  return r
end function
function lit() -> map[string, V[]]
  return {"r": [L1, L2]}
end function
function noisy() -> V[]
  V[1] :: r = L1
  println("noisy")
  return r
end function
subroutine one(inout V :: x)
  @x = L2
end subroutine
subroutine giv(out V :: x)
  @x = L2
end subroutine
subroutine arr(inout V[] :: x)
  @x[1] = L2
end subroutine
subroutine fill(inout map[string, V[]] :: m, V[] :: x)
  @m["f"] = x
end subroutine
subroutine show(map[string, V[]] :: m)
  println("in", m, size(m))
end subroutine
program t
  map[string, V[]] :: g
  map[string, V[]] :: h
  V[3] :: v = [L1, L2, L1]
  V[2] :: w
  allocatable V[] :: al
  string :: k
  int :: j
  int :: n = 2
  int8 :: i1
  int32 :: i4
  box :: b
  box[2] :: bs
  g["a"] = v
  g["b"] = [L1, L2]
"""
MATRIX = """program t
  map[int, V[,]] :: q
  V[2, 2] :: z = L1
  V[2, 2] :: y = L2
  int :: j
  q[1] = z
  q[1][2, 1] = L2
  println(q, q[1][1, 2], q[1])
  q = {1: z, 2: [L1, L2; L2, L1]}
  println(q, size(q[2], 1), q == {2: [L1, L2; L2, L1], 1: z})
  println(get(q, 2) ?? z)
  call mat(@q[2])
  do j, z in q
    println(j, z)
  end do
  do j, z in {7: y}
    println(j, z)
  end do
end program
subroutine mat(inout V[,] :: x)
  @x[1, 2] = L1
end subroutine
"""


def fill(text, kind):
    one, two = KINDS[kind]
    return re.sub(r"\bV\b", kind, text.replace("L1", one).replace("L2", two))


def program(kind, *lines):
    return fill(DEFS + "".join(f"  {x}\n" for line in lines for x in line.split("; ")) + "end program\n", kind)


class ArrayValues(unittest.TestCase):
    def runs(self, kind, *lines):
        return same_as_interpreter(self, program(kind, *lines))

    def stops(self, kind, message, *lines):
        r = self.runs(kind, *lines)
        self.assertEqual(r.returncode, 1)
        self.assertIn(message, r.stderr)

    def refused(self, kind, message, *lines):
        errors = check_errors(program(kind, *lines))
        self.assertTrue(any(message in str(e) for e in errors), errors)

    def every(self, *lines):
        for kind in KINDS:
            with self.subTest(kind):
                r = self.runs(kind, *lines)
                self.assertEqual(r.returncode, 0, r.stderr)

    def test_stored_read_and_compared(self):
        self.every('println(g, g["a"], g["a"][2], size(g), size(g["a"]), has(g, "a"), keys(g))',
                   'g["a"][1] = L2; println(g["a"][1:2], g["a"][3:1:-1])',
                   'h = g; println(g == h); h["a"][3] = L2; println(g == h, g /= h, g, h)',
                   'println(g == {"a": [L2, L2, L1], "b": [L1, L2]}, g == {"a": v})',
                   'g["a"] = g["b"]; g["b"][1] = L2; g = g; println(g)',
                   'g["a"] = v[2:3]; g["c"] = v[3:1:-1]; println(g)',
                   'v = g["c"]; println(get(g, "a") ?? v, get(g, "zz") ?? v)',
                   'al = g["b"]; println(al); al = g["c"]; al[1] = L2; println(al, g["c"])')

    def test_parts_changed_in_place(self):
        self.every('g["a"][2:3] = L2; println(g); g["a"][1:2] = g["b"]; g["a"][3:1:-1] = v; println(g)',
                   'g["a"][1:2] = g["a"][2:3]; println(g)',
                   'call one(@g["a"][1]); call giv(@g["a"][3]); call arr(@g["b"]); println(g)',
                   'call arr(@g["a"][2:3]); println(g)', 'call remove(@g, "a"); println(g)')

    def test_fields_arguments_and_results(self):
        self.every('b.m = g; b.m["x"] = v; b.m["x"][2] = L1; println(b, b.m["a"], b.m["a"][1])',
                   'b = box({"y": [L1]}, 3); println(b); b.m = {"y": [L1, L2]}; println(b)',
                   'bs[1].m["k"] = v; bs[1].m["k"][2] = L1; println(bs[1].m["k"], bs)',
                   'println(make(v), lit()); h = lit(); println(h == lit())',
                   'call fill(@g, v); call fill(@b.m, v); println(g, b); call show(g); call show({"i": [L1, L2]})',
                   'g = {"p": v, "q": noisy()}; println(g)')

    def test_loops(self):
        self.every('call remove(@g, "b"); do k, v in g; println(k, v); v[1] = L2; end do; println(g)',
                   'al = v; do k, v in {"a": al, "b": al}; println(k, v); end do', 'println({"a": v}, size({"a": v}))',
                   'do j = 1, 40; h = g; g[text(j)] = v; end do; println(size(g), size(h), g["40"])')
        self.stops("string", "loop variable 'v' takes the value of the map, but array shape mismatch: (3) vs (2)",
                   'do k, v in g; println(k, v); end do')

    def test_matrices(self):
        for kind in KINDS:
            if kind != "string":                              # (a matrix of texts is not compiled)
                with self.subTest(kind):
                    self.assertEqual(same_as_interpreter(self, fill(MATRIX, kind)).returncode, 0)

    def test_numbers_that_do_not_fit(self):
        for kind, bits in (("int8", 8), ("int16", 16), ("int32", 32)):
            with self.subTest(kind):
                tail = f"3000000000 does not fit in {kind} ({bits} bits)"
                self.stops(kind, f"a value of 'g': {tail}", 'g["a"] = [3000000000, 2]')
                self.stops(kind, f"'g': a value of the map literal: {tail}", 'g = {"p": [1, 3000000000], "q": noisy()}')
                self.stops(kind, f"argument 'm': a value of the map literal: {tail}", 'call show({"i": [1, 3000000000]})')
                self.stops(kind, tail, 'g["a"][1:2] = [1, 3000000000]')
                self.stops(kind, tail, 'b = box({"y": [3000000000]}, 3)')
                self.stops(kind, tail, 'b.m["x"] = [3000000000, 1]')
                self.stops(kind, tail, 'bs[2].m = {"k": [3000000000]}')
        self.runs("int8", 'g["a"] = [44, 1, 1]; println(g == {"a": [300, 1, 1], "b": [5, -7]}, {"a": [300, 1, 1], "b": [5, -7]} == g)')
        self.stops("real32", "", 'println(g); g = {"p": [0.1, 1e300], "q": noisy()}; println(g)')

    def test_widening(self):
        for kind, small in (("int", "int8"), ("int32", "int16"), ("real", "real32"), ("real", "int8"), ("real32", "int8"),
                            ("complex", "real32"), ("complex", "int")):
            with self.subTest(kind + small):
                decl = f'{small}[2] :: s = 3'
                source = program(kind, 'g["a"] = s; println(g); h = {"p": s, "q": v}; println(h, h == {"p": s, "q": v})')
                self.assertEqual(same_as_interpreter(self, source.replace("  box :: b\n", f"  box :: b\n  {decl}\n")).returncode, 0)

    def test_nan_and_minus_zero(self):
        for kind in ("real", "real32"):
            self.assertIn("false true", self.runs(kind, 'h["a"] = [nan(), 1.0]; g = {"a": [-0.0]}; println(h == h, g == {"a": [0.0]})').stdout)

    def test_mistakes_stop_before_running(self):
        lost = "without a conversion: write int8("
        self.refused("int8", lost, 'g["a"] = [n, 2]')
        self.refused("int8", lost, 'g = {"p": [1, n]}')
        for kind in KINDS:
            shown = f"expected a 1-dimensional {kind} array, got a"
            self.refused(kind, shown, 'g = {"a": 5}')
            self.refused(kind, shown, 'g["a"] = null')
        self.refused("int8", "a value of the map literal: cannot assign real to int8", 'g = {"p": [1.5, 2.0]}')
        self.refused("string", "cannot assign int to string", 'g["a"] = [1, 2]')

    def test_small_loop_variables_over_a_literal(self):
        self.assertEqual(self.runs("int", 'do i4, i1 in {1: 2, 3: 4}; println(i4, i1); end do', 'do i1 in {1, 2}; println(i1); end do',
                                   'i1 = 3; do i4 in {i1, 2}; println(i4); end do', 'do i4, n in {1: 2}; println(i4, n); end do').returncode, 0)

    def test_a_loop_over_a_literal_that_shares_an_array(self):
        """The interpreter's loop sees `v` change on the way; the compiled one walks copies, so it is refused."""
        loop = 'do k, v in {"a": v, "b": v}; println(k, v); end do'
        for body in (loop, 'al = v; do k, v in {"a": al, "b": al}; al[1] = L2; println(k, v); end do',
                     'al = v; do k, v in {"a": al, "b": al}; call arr(@al); println(k, v); end do'):
            with self.subTest(body), tempfile.TemporaryDirectory() as tmp:
                path = os.path.join(tmp, "p.bor")
                with open(path, "w") as f:
                    f.write(program("int8", body))
                self.assertIn("a literal holding an array that the loop may change", boreas("build", path, "-o", path + ".x").stderr)

    def test_module_variables_declarations_and_out_parameters(self):
        source = """module bank
  public map[int, V[]] :: seen
end module
subroutine fresh(out map[string, V[]] :: m)
  @m["o"] = [L1, L2]
end subroutine
program t
  use bank: seen
  V[3] :: v = [L1, L2, L1]
  map[string, V[]] :: g = {"a": v, "b": [L1]}
  @seen[4] = v
  @seen[4][1] = L2
  println(g, seen, seen[4], v)
  call fresh(@g)
  println(g)
end program
"""
        for kind in KINDS:
            with self.subTest(kind):
                self.assertEqual(same_as_interpreter(self, fill(source, kind)).returncode, 0)

    def test_the_line_of_a_result_that_does_not_fit(self):
        for typ, value in (("real32[]", "[0.1, 1e300]"), ("real32", "1e300"), ("int8[]", "[1, 300]"), ("int8", "300")):
            with self.subTest(typ):
                r = same_as_interpreter(self, f"function f() -> map[string, {typ}]\n  return {{\"r\": {value}}}\nend function\n"
                                              "program t\n  println(\"start\")\n  println(f())\nend program\n")
                self.assertIn("line 6", r.stderr)


if __name__ == "__main__":
    unittest.main()
