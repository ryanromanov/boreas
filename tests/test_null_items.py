"""`null` and optional values among the items of an array literal, and `[]` where nothing says what kind of array it is.
Each program is run compiled and by the interpreter, and the two must agree."""
import os, re, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from boreas.cli import check_errors
from test_compile import same_as_interpreter

KINDS = {"int8": "5", "int16": "5", "int32": "5", "int": "5", "real32": "0.1", "real": "0.1", "complex": "cmplx(1.0, 2.0)",
         "logical": "true", "string": '"x"'}
DEFS = """function f(int :: n) -> int
  println("f", n)
  return n
end function
function many(V[] :: x) -> int
  return size(x)
end function
program t
  allocatable V[] :: a
  map[string, V[]] :: g
  int[2, 2] :: v
  V? :: q
  V? :: p
  int? :: n
  int :: i
  string :: s
  V[0] :: w
  a = [L]
"""
BARE = "nothing here says what kind of array '[]' is"


def program(kind, *lines):
    text = DEFS + "".join(f"  {x}\n" for line in lines for x in line.split("; ")) + "end program\n"
    return re.sub(r"\bV\b", kind, re.sub(r"\bL\b", KINDS[kind], text))


class NullItems(unittest.TestCase):
    def out(self, kind, *lines):
        r = same_as_interpreter(self, program(kind, *lines))
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def refused(self, message, *lines):
        errors = check_errors(program("int", *lines))
        self.assertTrue(any(message in str(e) for e in errors), (lines, errors))

    def test_printed(self):
        for kind in KINDS:
            with self.subTest(kind):
                one = self.out(kind, "println(a[1])").strip()
                self.assertEqual(self.out(kind, "println([L, null], [a, null], [null, a, q], [a, q, L], [null, null], [null])",
                                          "println([a, (null, L do i = 1, 2)], [(null do i = 1, 2)], [(null do i = 1, 0)])"),
                                 "[1, null] [1, null] [null, 1, null] [1, null, 1] [null, null] [null]\n"
                                 "[1, null, 1, null, 1] [null, null] []\n".replace("1", one))
        self.assertEqual(self.out("int", "println([1, 2.5, null], [1, null;3, 4], [null, null;null, null])"),
                         "[1.0, 2.5, null] [[1, null], [3, 4]] [[null, null], [null, null]]\n")
        self.assertEqual(self.out("int", "println([f(1), n, a, f(2), null, (f(i) do i = 3, 4)])"),
                         "f 1\nf 2\nf 3\nf 4\n[1, null, 5, 2, null, 3, 4]\n")

    def test_a_tested_optional_beside_arrays_and_in_generators(self):
        for kind in KINDS:
            with self.subTest(kind):
                self.out(kind, "p = L; a = [a, p]; println(a); a = [(p do i = 1, 3), p]; println(a, many([a, p]))",
                         'if present(q) then; a = [a, q]; end if; println(a)',
                         'g["k"] = [p, a, (p, L do i = 1, 2)]; println(g, [a, p, null], [(p, null do i = 1, 2)])')
        self.refused("'q' may be missing (null)", "a = [a, q]")
        self.refused("'q' may be missing (null)", "a = [(q do i = 1, 2)]")
        self.refused("'q' may be missing (null)", "q = 1; do i = 1, 2; a = [(q do i = 1, 2)]; q = null; end do")

    def test_null_anywhere_but_println_is_a_mistake(self):
        for line in ("a = [1, null]", "a = [a, null]", "a = [null, null]", "a[1:2] = [1, null]", 'g["k"] = [null, 1]', 'g = {"k": [1, null]}',
                     "println(size([1, null]))", "println(sum([1, null]))", "println(many([1, null]))", "println([1, null] == a)",
                     "println([1, [2, null]])", "println(text([1, null]))", "a = [1, (null do i = 1, 2)]"):
            with self.subTest(line):
                self.refused("an array cannot hold null: item", line)
        self.refused("an array cannot hold null: row 2, item 1 of the matrix literal is null", "v = [1, 2;null, 4]")

    def test_an_empty_array_of_no_kind_is_a_mistake(self):
        for line in ("println([])", "print([])", "println([[], []])", "println([[], null])", 'println({"a": []})', "println(size([]))",
                     "println(sum([]))", "println(sqrt([]))", 'println({"a": [], "b": [[], []]})', "println([] == [])", "println(-[])", "do i in []; println(i); end do"):
            with self.subTest(line):
                self.refused(BARE, line)

    def test_an_empty_array_takes_the_kind_of_its_neighbour(self):
        self.assertEqual(self.out("int", 'println({"a": [], "b": [1]}, size({"a": [], "b": [1.5]}), max([], 3), mod([], 3))',
                                  "g = {}; a = a[1:0]; println(max(a, []), dot_product([], a), (a == a) and [], [] or (a == a))",
                                  's = "z"; do s, w in {"a": [], "b": []}; println(s, w); end do'),
                         "{a: [], b: [1]} 2 [] []\n[] 0 [] []\na []\nb []\n")

    def test_an_empty_array_with_a_kind(self):
        self.assertEqual(self.out("int", "println([] + 1, [a, []], f([]), size(f([])))"),
                         "[] [5] [] 0\n")
        self.assertEqual(self.out("int", "a = []; println(merge([], a, a == a), size(merge(a, [], a == a)))"), "[] 0\n")


if __name__ == "__main__":
    unittest.main()
