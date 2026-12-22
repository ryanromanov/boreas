"""An optional value cannot be used as a plain one until the missing case is dealt with (boreas/optionals.py)."""
import os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from boreas.cli import check_errors
from boreas.fortran import convert

BEFORE = """record r
  int :: f
  function g(self, int :: z) -> int
    return z
  end function
end record
record q
  r? :: at
  int? :: o
end record
module bank
  public int? :: total
end module bank
function plain(int :: z) -> int
  return z
end function
function maybe(int? :: z) -> int?
  return z
end function
function two() -> (int? :: u, int :: v)
  return null, 2
end function
subroutine show(int :: z)
  println(z)
end subroutine
subroutine set(out int :: z)
  @z = 1
end subroutine
program t
  use bank: total
  int? :: n
  int? :: m
  string? :: s
  logical? :: b
  r? :: p
  q :: w
  int[3] :: a = [1, 2, 3]
  map[string, int] :: ages
  set[int] :: seen
  int :: k = 1
  int8 :: small
  string :: text1
"""
FIRST = BEFORE.count("\n")


def refused(body):
    """The lines of `body` (from 1) that are refused because of a value that may be missing."""
    errors = check_errors(BEFORE + body + "\nend program t\n")
    other = [m for _, _, m, _ in errors if "may be missing" not in m]
    if other:
        raise AssertionError(f"{body!r}: {other}")
    return sorted({line - FIRST for line, *_ in errors})


class MissingValueTests(unittest.TestCase):
    def each(self, cases):
        for body, lines in cases:
            with self.subTest(body):
                self.assertEqual(refused(body), lines)

    def test_every_use_that_needs_a_value_is_refused(self):
        for use in ("k = n", "k = n + 1", "k = -n", "println(n < 1)", "println(not b)", "if b then\nend if", "do while b\nend do", "stop n",
                    "do k = 1, n\nend do", "println(a[n])", "println(a[1:n])", "a[n] = 1", "a = [n, 1, 2]", "println(sum([n, 1]))",
                    "select case (n)\ncase 1\ncase default\nend select", "k = plain(n)", "call show(n)", "println(len(s))", "println(abs(n))",
                    "ages[s] = 1", 'ages["a"] = n', "call add(@seen, n)", "println(has(seen, n))", "println(p.f)", "p.f = 3", "p = r(n)",
                    "println(r(1).g(n))", "println(w.at.f)", "k = w.o", "k = maybe(3)", 'k = to_integer("3")', "k = n ?? m",
                    "println([i do i = 1, n])", "println(field(s, n))", "int :: h = n", "println(a > n)", "(k, n) = two()"):
            with self.subTest(use):
                self.assertEqual(refused(use), [1])

    def test_uses_that_take_a_missing_value_are_not(self):
        for use in ("println(n, present(n), n == null, n == 4, n /= m, [n, 1])", "k = n ?? 1", "k = n ?? m ?? 1", "m = n", "m = maybe(n)", "k = need(n)",
                    "k = need(n ?? m)", "println(to_integer(s), field(s, 1))", "println(need(w.at).f)", "w = q(null, n)", "(n, k) = two()"):
            with self.subTest(use):
                self.assertEqual(refused(use), [])

    def test_a_test_is_remembered_where_it_holds(self):
        self.each([("if present(n) then\nk = n\nend if\nk = n", [4]), ("if not present(n) then\nk = n\nelse\nk = n\nend if", [2]),
                   ("if n /= null then\nk = n\nend if", []), ("if n == null then\nk = 1\nelse if n > 3 then\nk = n\nend if", []),
                   ("if n == 4 then\nk = n\nelse\nk = n\nend if", [4]), ("if n == m then\nk = n\nend if", [2]),
                   ("if present(n) and present(m) then\nk = n + m\nend if", []), ("if present(n) or present(m) then\nk = n\nend if", [2]),
                   ("if not (present(n) and present(m)) then\nstop\nend if\nk = n + m", []), ("k = need(n)\nk = n", [])])

    def test_and_or_remember_their_left_side_except_next_to_an_array(self):
        self.each([("if present(n) and n > 3 then\nend if", []), ("if n == null or n > 3 then\nend if", []), ("if present(n) or n > 3 then\nend if", [1]),
                   ("if n > 3 and present(n) then\nend if", [1]), ("println(present(n) and a > n)", [1])])

    def test_an_early_leave_is_remembered(self):
        self.each([("if not present(n) then\nstop\nend if\nk = n", []), ("if not present(n) then\nprintln(1)\nend if\nk = n", [4]),
                   ("do k = 1, 3\nif not present(n) then\ncycle\nend if\nprintln(n + 1)\nend do", []),
                   ("if not present(n) then\nif k == 1 then\nstop\nelse\nstop 2\nend if\nend if\nk = n", [])])

    def test_storing_changes_what_is_known(self):
        self.each([("n = 4\nk = n", []), ("n = 4\nn = null\nk = n", [3]), ("n = 4\nm = n\nk = m", []), ("n = m\nk = n", [2]),
                   ("(n, m) = two()\nk = m\nk = n", [3])])

    def test_loops(self):
        self.each([("n = 1\ndo while k < 5\nk = n\nn = null\nend do", [3]), ("n = 1\ndo k = 1, 3\nn = n + 1\nend do\nk = n", []),
                   ("s = read_line()\ndo while present(s)\ntext1 = s\ns = read_line()\nend do", []),
                   ("do while not present(n)\nn = maybe(3)\nend do\nk = n", []),
                   ("do while not present(n)\nif k > 3 then\nexit\nend if\nn = maybe(3)\nend do\nk = n", [7]),
                   ("n = 4\ndo while need(n) > 0\nn = null\nexit\nend do\nk = n", [6]), ("do while need(n) > 0\nk = n\nend do\nk = n", []),
                   ("do k = 1, 3\nint? :: h\nprintln(h + 1)\nh = 2\nend do", [3])])

    def test_select(self):
        self.each([("n = 1\nselect case (k)\ncase 1\nn = null\ncase default\nk = n\nend select\nk = n", [8]),
                   ("n = 1\nselect case fallthrough (k)\ncase 1\nn = null\ncase default\nk = n\nend select", [6]),
                   ("n = 1\nselect case (k)\ncase 1\nif k == 1 then\nn = null\nbreak\nend if\nn = 2\ncase default\nend select\nk = n", [11])])

    def test_module_variables_and_fields_are_not_remembered(self):
        self.each([("if present(total) then\nk = total\nend if", [2]), ("k = need(total)", []), ("if present(w.o) then\nk = w.o\nend if", [2]),
                   ("m = w.o\nif present(m) then\nk = m\nend if", [])])

    def test_a_present_value_still_needs_its_conversion(self):
        errors = check_errors(BEFORE + "if present(n) then\nsmall = n\nsmall = int8(n)\nend if\nend program t\n")
        self.assertEqual([(line - FIRST, m) for line, _, m, _ in errors],
                         [(2, "cannot assign int to int8 without a conversion: write int8(n)")])

    def test_the_messages_name_the_ways_out(self):
        for body, message in (("k = n", "'n' may be missing (null): test it first (if present(n) then), give a fallback (n ?? ...), or write need(n)"),
                              ("k = w.o", "w.o may be missing (null): give a fallback (w.o ?? ...), write need(w.o), "
                                          "or store it in a variable and test that"),
                              ("p.f = 3", "'p' may be missing (null): test it first (if present(p) then)")):
            with self.subTest(body):
                self.assertEqual([m for _, _, m, _ in check_errors(BEFORE + body + "\nend program t\n")], [message])


class ConvertedFortranTests(unittest.TestCase):
    def test_an_untested_optional_argument_and_a_variable_called_need(self):
        text, _ = convert("subroutine s(n, m)\n  integer, intent(in) :: n\n  integer, intent(in), optional :: m\n  integer :: need\n"
                          "  need = n + m\n  if (present(m)) need = m\n  print *, need\nend subroutine\n"
                          "program p\n  call s(1, 2)\nend program\n")
        self.assertIn("need_ = n + need(m)", text)
        self.assertEqual(check_errors(text), [])


if __name__ == "__main__":
    unittest.main()
