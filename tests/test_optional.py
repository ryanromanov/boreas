import os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from test_fortran import FixtureTests, run_bor, todos
from boreas.cli import check_errors
from boreas.fortran import convert
from boreas.lexer import LangError
from boreas.parser import parse
from boreas.printer import to_source

RECORDS = ("record address\n  string :: city\nend record\n"
           "record person\n  string :: name\n  address? :: home\nend record\n")


def program(body, extra=""):
    return f"{RECORDS}{extra}program t\n{body}\nend program\n"


def out(body, extra=""):
    return run_bor(program(body, extra))


def fails(test, body, message, extra=""):
    with test.assertRaises(LangError) as cm:
        run_bor(program(body, extra))
    test.assertIn(message, str(cm.exception))


class OptionalValueTests(unittest.TestCase):
    def test_an_optional_variable_starts_absent(self):
        self.assertEqual(out("  int? :: n\n  println(n, present(n), n == null)"), ["null false true"])

    def test_assigning_a_value_and_null(self):
        self.assertEqual(out("  int? :: n\n  n = 4\n  println(present(n), n)\n  n = null\n  println(present(n))"),
                         ["true 4", "false"])

    def test_declared_with_a_value(self):
        self.assertEqual(out("  real? :: x = 2\n  println(x)"), ["2.0"])

    def test_need_gives_the_value(self):
        self.assertEqual(out("  int? :: n = 4\n  int :: k = need(n)\n  println(k + need(n))"), ["8"])

    def test_need_of_nothing_stops(self):
        fails(self, "  int? :: n\n  println(need(n))", "line 10: need(): there is no value (null)")

    def test_need_mistakes_are_found_before_running(self):
        for call, message in (("need(null)", "need(): there is no value (null)"), ("need([1, 2])", "need() takes a single value, not an array"),
                              ("need(seen)", "need() takes a single value, not a set"), ("need()", "need() takes 1 argument, got 0")):
            with self.subTest(call):
                self.assertIn(message, [m for _, _, m, _ in check_errors(program(f"  set[int] :: seen\n  println({call})"))])

    def test_a_name_of_the_programs_own_wins_over_need(self):
        self.assertEqual(out("  println(need(3))", "function need(int :: k) -> int\n  return k * 10\nend function\n"), ["30"])
        self.assertEqual(out("  int[2] :: need = 3\n  println(need[1])"), ["3"])

    def test_a_plain_variable_cannot_hold_null(self):
        fails(self, "  int :: n\n  n = null", "cannot assign null to int")

    def test_a_plain_variable_keeps_its_zero_default(self):
        self.assertEqual(out("  int :: n\n  println(n)"), ["0"])

    def test_coalesce(self):
        self.assertEqual(out("  int? :: n\n  println(n ?? 7)\n  n = 2\n  println(n ?? 7)"), ["7", "2"])

    def test_coalesce_chains_and_is_loosest(self):
        self.assertEqual(out("  int? :: a\n  int? :: b\n  println(a ?? b ?? 3 + 1)"), ["4"])

    def test_coalesce_only_evaluates_the_right_side_when_needed(self):
        extra = "function boom() -> int\n  return 1 / 0\nend function\n"
        self.assertEqual(out("  int? :: n\n  n = 1\n  println(n ?? boom())", extra), ["1"])

    def test_comparing_with_null(self):
        self.assertEqual(out("  int? :: n\n  println(n == null, n /= null)\n  n = 0\n  println(n == null, n /= null)"),
                         ["true false", "false true"])

    def test_arithmetic_on_null_is_an_error(self):
        fails(self, "  int? :: n\n  println(n + 1)", "line 10: 'n' may be missing (null)")

    def test_ordering_null_is_an_error(self):
        fails(self, "  int? :: n\n  println(n < 1)", "'n' may be missing (null)")

    def test_condition_on_null_is_an_error(self):
        fails(self, "  logical? :: b\n  if b then\n    println(1)\n  end if", "'b' may be missing (null)")

    def test_negating_null_is_an_error(self):
        fails(self, "  int? :: n\n  println(-n)", "'n' may be missing (null)")

    def test_int_conversions_of_null_are_an_error(self):
        for name in ("int", "int8", "int16", "int32", "int64"):
            with self.subTest(name):
                fails(self, f"  real? :: x\n  println({name}(x))", "'x' may be missing (null)")

    def test_a_null_do_loop_bound_is_an_error(self):
        for loop in ("do i = 1, k", "do i = k, 3", "do i = 1, 3, k"):
            with self.subTest(loop):
                fails(self, f"  int? :: k\n  int :: i\n  {loop}\n    println(i)\n  end do",
                      "'k' may be missing (null)")

    def test_mod_of_null_is_an_error_and_not_a_division_by_zero(self):
        for call, name in (("mod(k, 3)", "k"), ("mod(7, k)", "k"), ("modulo(x, 2.0)", "x")):
            with self.subTest(call):
                fails(self, f"  int? :: k\n  real? :: x\n  println({call})", f"'{name}' may be missing (null)")
        fails(self, "  println(mod(7, 0))", "mod(7, 0): division by zero")

    def test_integer_widens_into_optional_real(self):
        self.assertEqual(out("  real? :: x\n  x = 3\n  println(x)"), ["3.0"])

    def test_wrong_type_into_optional(self):
        fails(self, '  int? :: n\n  n = "a"', "cannot assign string to int")

    def test_arrays_of_optional_values_are_rejected(self):
        with self.assertRaises(LangError):
            parse(program("  int? :: a(3)"))


class NullInArrayLiteralTests(unittest.TestCase):
    def test_an_absent_item_stops_a_literal_that_is_used(self):
        msg = "'k' may be missing (null)"
        fails(self, "  int? :: k\n  println(sum([1, k]))", msg)
        fails(self, "  int? :: k\n  println(size([1, k, 3]))", msg)
        fails(self, "  real? :: x\n  println(norm2([1.0, x]))", "'x' may be missing (null)")
        fails(self, "  int? :: k\n  println(size([1, 2; k, 4]))", msg)

    def test_printed_or_stored_in_a_variable_it_is_as_before(self):
        self.assertEqual(out("  int? :: k\n  println([k, 1])"), ["[null, 1]"])
        fails(self, "  int? :: k\n  int[2] :: a\n  a = [k, 1]", "'k' may be missing (null)")

    def test_an_item_with_a_value_is_fine(self):
        self.assertEqual(out("  int? :: k = 3\n  println(sum([1, k]), size([k, 1]))"), ["4 2"])


class OptionalRecordTests(unittest.TestCase):
    def test_optional_field_starts_absent(self):
        self.assertEqual(out("  person :: p\n  println(present(p.home))"), ["false"])

    def test_set_and_read_an_optional_field(self):
        self.assertEqual(out('  person :: p\n  p.home = address("Pittsburgh")\n  println(present(p.home), need(p.home).city)'),
                         ["true Pittsburgh"])

    def test_reading_through_null_is_an_error(self):
        fails(self, "  person :: p\n  println(p.home.city)", "p.home may be missing (null)")
        fails(self, "  person :: p\n  p.home.city = \"x\"", "'p.home' is null")

    def test_coalesce_a_field(self):
        self.assertEqual(out('  person :: p\n  address :: a\n  a = p.home ?? address("none")\n  println(a.city)'), ["none"])

    def test_construct_with_null(self):
        self.assertEqual(out('  person :: p\n  p = person("Ann", null)\n  println(present(p.home))'), ["false"])

    def test_value_semantics_are_kept(self):
        body = '  person :: p\n  person :: q\n  p.home = address("A")\n  q = p\n  p.home = null\n  println(need(q.home).city)'
        self.assertEqual(out(body), ["A"])

    def test_a_record_cannot_hold_itself_even_optionally(self):
        with self.assertRaises(LangError):
            run_bor("record node\n  int :: v\n  node? :: next\nend record\nprogram t\nend program\n")

    def test_optional_field_with_a_null_default(self):
        self.assertEqual(out("  box :: b\n  println(present(b.n))", "record box\n  int? :: n = null\nend record\n"),
                         ["false"])

    def test_out_record_must_assign_optional_fields(self):
        extra = ("subroutine fill(out person :: p)\n  @p.name = \"x\"\nend subroutine\n")
        fails(self, "  person :: p\n  call fill(@p)", "was not fully assigned", extra)


class OptionalParameterTests(unittest.TestCase):
    STEP = "function step_or(int? :: step) -> int\n  return step ?? 1\nend function\n"

    def test_trailing_optional_arguments_may_be_left_off(self):
        self.assertEqual(out("  println(step_or(), step_or(3))", self.STEP), ["1 3"])

    def test_explicit_null(self):
        self.assertEqual(out("  println(step_or(null))", self.STEP), ["1"])

    def test_present_on_a_parameter(self):
        extra = ("subroutine show(int :: a, int? :: b)\n  if present(b) then\n    println(a, b)\n  else\n"
                 "    println(a, \"-\")\n  end if\nend subroutine\n")
        self.assertEqual(out("  call show(1)\n  call show(1, 2)", extra), ["1 -", "1 2"])

    def test_required_argument_cannot_be_left_off(self):
        extra = "function f(int :: a, int? :: b) -> int\n  return a\nend function\n"
        fails(self, "  println(f())", "f expects 1 to 2 arguments, got 0", extra)

    def test_too_many_arguments(self):
        fails(self, "  println(step_or(1, 2))", "step_or expects 0 to 1 arguments, got 2", self.STEP)

    def test_optional_in_the_middle_still_needs_a_value(self):
        extra = "function f(int? :: a, int :: b) -> int\n  return b\nend function\n"
        fails(self, "  println(f(1))", "f expects 2 arguments, got 1", extra)

    def test_null_for_a_required_parameter(self):
        extra = "function f(int :: a) -> int\n  return a\nend function\n"
        fails(self, "  int? :: n\n  println(f(n))", "'n' may be missing (null)", extra)
        fails(self, "  println(f(null))", "argument 'a': cannot assign null to int", extra)

    def test_a_value_flows_through_to_a_required_parameter(self):
        extra = "function f(int :: a) -> int\n  return a + 1\nend function\n"
        self.assertEqual(out("  int? :: n\n  n = 4\n  println(f(n))", extra), ["5"])

    def test_optional_out_and_inout_are_rejected(self):
        for mode in ("out", "inout"):
            with self.assertRaises(LangError, msg=mode):
                parse(f"subroutine s({mode} int? :: x)\nend subroutine\nprogram t\nend program\n")


class OptionalReturnTests(unittest.TestCase):
    FIND = ("function find(int :: x) -> int?\n  if x > 3 then\n    return x\n  end if\n"
            "  return null\nend function\n")

    def test_function_may_return_null(self):
        self.assertEqual(out("  println(find(1), find(7))\n  println(find(1) ?? -1)", self.FIND), ["null 7", "-1"])

    def test_null_from_a_plain_function_is_an_error(self):
        extra = "function f() -> int\n  return null\nend function\n"
        fails(self, "  println(f())", "cannot assign null to int", extra)


class OptionalPrintingTests(unittest.TestCase):
    def test_round_trip(self):
        src = ("function f(int :: a, int? :: b) -> int?\n  if present(b) then\n    return b ?? a\n"
               "  end if\n  return null\nend function\n\n"
               "program t\n  int? :: n\n  n = null\n  println(n ?? 1 + 2, (n ?? 1) + 2)\nend program t\n")
        printed = to_source(parse(src))
        self.assertEqual(printed, src)
        self.assertEqual(to_source(parse(printed)), printed)

    def test_right_nested_coalesce_keeps_its_parentheses(self):
        src = "program t\n  int? :: a\n  println(a ?? (a ?? 1))\nend program t\n"
        self.assertEqual(to_source(parse(src)), src)


class ConvertOptionalTests(unittest.TestCase):
    check = FixtureTests.check

    def test_optional_fixture_matches_gfortran(self):
        got = self.check("optional.f90")
        self.assertEqual(got[0], "7")

    def test_optional_dummy_becomes_an_optional_parameter(self):
        text, findings = convert(
            "subroutine s(a, b)\n  integer, intent(in) :: a\n  integer, intent(in), optional :: b\n"
            "  if (present(b)) print *, a + b\nend subroutine\n")
        self.assertEqual(todos(findings), [])
        self.assertIn("subroutine s(int32 :: a, int32? :: b)", text)
        self.assertIn("if present(b) then", text)

    def test_modified_optional_argument_is_a_todo(self):
        text, findings = convert(
            "subroutine s(n)\n  integer, intent(out), optional :: n\n  if (present(n)) n = 3\nend subroutine\n")
        self.assertEqual(len(todos(findings)), 1)
        self.assertIn("optional and modified", todos(findings)[0][2])
        self.assertIn("subroutine s(out int32 :: n)", text)

    def test_optional_array_argument_is_a_todo(self):
        _, findings = convert(
            "subroutine s(a)\n  real, intent(in), optional :: a(:)\n  print *, present(a)\nend subroutine\n")
        self.assertEqual(len(todos(findings)), 1)
        self.assertIn("optional array", todos(findings)[0][2])

    def test_optional_record_argument(self):
        text, findings = convert(
            "module m\n  type pt\n    integer :: x\n  end type\ncontains\n  subroutine s(p)\n"
            "    type(pt), intent(in), optional :: p\n    if (present(p)) print *, p%x\n  end subroutine\nend module\n")
        self.assertEqual(todos(findings), [])
        self.assertIn("pt? :: p", text)


if __name__ == "__main__":
    unittest.main()
