"""Keys of int8, int16 and int32 maps and sets, and what a map or set literal may hold: a number written out takes the declared kind, any other
wider number is converted by name (`int32(n)`), as where a single value is stored."""
import os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from boreas.cli import check_errors
from test_compile import same_as_interpreter

DEFS = """record box
  map[int32, int] :: m
  set[int32] :: s
end record
record small
  map[string, int8] :: m
end record
record gbox
  map[int32, int[]] :: a
end record
function loud(int :: x) -> int
  println("loud", x)
  return x
end function
function named(int32 :: k) -> map[int32, string]
  return {k: "v", 9: "w"}
end function
function too_far() -> map[int32, int]
  return {3000000000: 1}
end function
function too_big() -> map[string, int8]
  return {"a": 300}
end function
subroutine show(map[int32, int] :: m, set[int32] :: s)
  println(m, s)
end subroutine
subroutine bump(inout int :: x)
  @x = x + 1
end subroutine
"""
VARS = """  map[int32, int] :: q
  set[int32] :: s
  map[string, set[int32]] :: g
  map[string, int8] :: m
  int32 :: j = 3
  int8 :: i = 4
  int :: n = 5
  int? :: o = 6
  int32? :: oj = 7
  box :: b
  box[2] :: bs
  small[2] :: sm
  gbox :: x
"""


def program(body, kind="int32"):
    if kind != "int32":                                  # the same program with narrower keys, and a number that does not fit in them
        text = program(body)
        return text.replace("int32", kind).replace("3000000000", "40000")
    return DEFS + "program t\n" + VARS + "".join(f"  {x}\n" for x in body.strip().split("\n")) + "end program\n"


class MapKeys(unittest.TestCase):
    def same(self, body):
        for kind in ("int32", "int16", "int8"):
            with self.subTest(kind):
                same_as_interpreter(self, program(body, kind))

    def refused(self, body, message):
        for kind in ("int32", "int16", "int8"):
            errors = check_errors(program(body, kind))
            self.assertTrue(any(message.replace("int32", kind) in str(e) for e in errors), f"{kind}: {body}: {errors}")

    def test_int32_keys_work(self):
        self.same("""q[3] = 1
q[j] = q[3] + 1
q[i] = 7
q[int32(n)] = 8
println(q, q[3], keys(q), size(q), has(q, 5), get(q, 6) ?? 0)
call bump(@q[3])
call remove(@q, 4)
println(q, q == {3: 3, 5: 8}, sum(keys(q)))
s = {1, j}
call add(@s, 9)
println(s, has(s, 3))
b.m[3] = 1
b.m[j] = b.m[3] + 1
call add(@b.s, 9)
println(b, box({1: 2, i: 3}, {3}))
println(named(j))
call show({1: 2}, {3, j})
bs[1].m = {1: 1, j: 2}
call add(@bs[2].s, 3)
println(bs[1], bs[2])
g = {"a": {1}, "b": {j}}
call add(@g["a"], 5)
println(g)
if present(oj) then
q[oj] = 1
s = {oj}
end if
println(q, s)
do j, n in q
println(j, n)
end do""")

    def test_a_key_that_does_not_fit_stops_with_the_same_message(self):
        for body in ("q[3000000000] = 1", "println(has(q, 3000000000))", "println(get(q, 3000000000))", "call add(@s, 3000000000)",
                     "call remove(@q, 3000000000)", "call bump(@q[3000000000])", "b.m[3000000000] = 1", "s = {1, 3000000000}",
                     "b = box({3000000000: 1}, {1})", "call show({3000000000: 2}, {3})", "println(q == {3000000000: 1})",
                     "println(too_far())", "println(too_big())", 'g["a"] = {3000000000}',
                     "bs[1].m = {3000000000: 1}", "call add(@bs[1].s, 3000000000)", 'sm[1].m = {"a": 40000}',
                     "x.a[3] = [1]\nx.a[3000000000][1] = 1"):
            with self.subTest(body):
                self.same(body)

    def test_everything_in_a_literal_is_worked_out_before_a_key_is_checked(self):
        for body in ("q = {3000000000: loud(1), 2: loud(2)}", 'g = {"a": {3000000000}, "b": {int32(loud(1))}}'):
            with self.subTest(body):
                self.same(body)

    def test_a_wider_key_is_converted_by_name(self):
        for body in ("q[n] = 1", "println(q[n])", "println(has(q, n))", "println(get(q, n))", "call add(@s, n)", "call remove(@s, n)",
                     "q = {1: 1, n: 2}", "s = {1, n}", "b.m[n] = 1", "println(b.m[n])", "call add(@b.s, n)", "b.m = {n: 1}",
                     "b = box({n: 1}, {1})", "b = box({1: 1}, {n})", "call show({1: 1}, {n})", 'g["a"] = {n}', 'g = {"a": {n}}',
                     "bs[1].m = {n: 1}", "bs[1].s = {n}", "call add(@bs[1].s, n)", "call remove(@bs[1].m, n)", "bs[1].m[n] = 1"):
            with self.subTest(body):
                self.refused(body, "got int: write int32(n)")
        for use in ("q[o] = 1", "println(has(q, o))", "call add(@s, o)", "b.m[o] = 1", "s = {o}", "q = {o: 1}"):
            with self.subTest(use):
                self.refused(f"if present(o) then\n{use}\nend if", "got int: write int32(o)")

    def test_a_wider_value_in_a_literal_is_converted_by_name(self):
        for body in ('m = {"a": n}', 'sm[1].m = {"a": n}', "small :: z = small({\"a\": n})", "map[string, int8] :: k = {\"a\": n}"):
            with self.subTest(body):
                self.refused(body, "cannot assign int to int8 without a conversion: write int8(n)")
        self.refused('if present(o) then\nm = {"a": o}\nend if', "write int8(o)")
        self.refused('real :: r = 0.5\nmap[string, real32] :: k = {"a": r}', "write real32(r)")
        self.same('m = {"a": int8(n), "b": 7, "c": i, "d": 1 + 2}\nprintln(m)')
        self.same('m = {"a": 300}')

    def test_a_wider_array_in_a_map_is_converted_by_name(self):
        head = "map[string, int8[]] :: k\nint[2] :: v = 5\n"
        self.refused(head + 'k["a"] = v', "without a conversion: write int8(v)")
        self.refused(head + 'k = {"a": v}', "without a conversion: write int8(v)")
        self.assertEqual(check_errors(program('map[string, int8[]] :: k\nk["a"] = [1, 2]\nk = {"b": [3]}')), [])

    def test_a_real_or_logical_key_is_refused(self):
        for kind in ("real", "real32", "complex", "logical"):
            errors = check_errors(f"program t\n  map[{kind}, int] :: m\nend program\n")
            self.assertIn(f"must be a whole number or string, not {kind}", str(errors))


if __name__ == "__main__":
    unittest.main()
