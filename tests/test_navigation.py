"""Go to definition and hover in `boreas lsp`."""
import os, re, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from boreas.completion import completions, methods
from boreas.files import shipped, shipped_path, shipped_text
from boreas.navigation import definition, hover, markdown
from test_lsp import URI, open_doc, talk

SRC = """struct point
  real :: x
  real :: y
end struct

module shapes
  public const real :: scale = 2.0
end module

function area(real :: side, function(real :: x) -> real :: f) -> real
  real :: total = 0.0
  total = f(side) * side  ! total in a comment
  return total
end function

program demo
  use shapes: scale
  point :: p
  real :: total
  p = point(x = 1.0, y = 2.0)
  total = area(p.x, sqrt) * scale
  println("total", total)
end program
"""
LINES = SRC.split("\n")


def at(row_text, word, nth=0):
    """The (line, character) of the nth `word` on the line whose text is `row_text`."""
    row = LINES.index(row_text)
    col = -1
    for _ in range(nth + 1):
        col = LINES[row].index(word, col + 1)
    return row, col


def target(row_text, word, nth=0):
    """Where definition() goes from that word, as (line, character)."""
    loc = definition(SRC, URI, *at(row_text, word, nth))
    return loc and (loc["range"]["start"]["line"], loc["range"]["start"]["character"])


class DefinitionTests(unittest.TestCase):
    def test_local_shadows_global(self):
        # `total` in the program is the program's own, not area's
        self.assertEqual(target("  println(\"total\", total)", "total", 1), at("  real :: total", "total"))

    def test_local_in_procedure(self):
        self.assertEqual(target("  return total", "total"), at("  real :: total = 0.0", "total"))

    def test_parameters_including_a_procedure_parameter(self):
        line = "  total = f(side) * side  ! total in a comment"
        header = "function area(real :: side, function(real :: x) -> real :: f) -> real"
        self.assertEqual(target(line, "side"), at(header, "side"))
        self.assertEqual(target(line, "f"), at(header, ":: f") and (at(header, ":: f")[0], at(header, ":: f")[1] + 3))

    def test_procedure_record_module_and_import(self):
        line = "  total = area(p.x, sqrt) * scale"
        self.assertEqual(target(line, "area"), at("function area(real :: side, function(real :: x) -> real :: f) -> real", "area"))
        self.assertEqual(target("  p = point(x = 1.0, y = 2.0)", "point"), at("struct point", "point"))
        self.assertEqual(target(line, "scale"), at("  public const real :: scale = 2.0", "scale"))
        self.assertEqual(target("  use shapes: scale", "shapes"), at("module shapes", "shapes"))

    def test_record_field_after_a_dot(self):
        self.assertEqual(target("  total = area(p.x, sqrt) * scale", "x"), at("  real :: x", "x"))

    def test_nothing_for_builtins_comments_strings_and_unknown_names(self):
        self.assertIsNone(target("  total = area(p.x, sqrt) * scale", "sqrt"))
        self.assertIsNone(target("  total = f(side) * side  ! total in a comment", "total", 1))
        self.assertIsNone(target("  println(\"total\", total)", "total"))
        self.assertIsNone(definition("program t\n  x = 1\nend program\n", URI, 1, 2))


class HoverTests(unittest.TestCase):
    def text(self, row_text, word, nth=0):
        h = hover(SRC, *at(row_text, word, nth))
        return h and h["contents"]["value"]

    def test_variable_shows_its_declaration(self):
        self.assertEqual(self.text("  return total", "total"), "```boreas\nreal :: total = 0.0\n```")

    def test_parameter_and_procedure_parameter(self):
        line = "  total = f(side) * side  ! total in a comment"
        self.assertEqual(self.text(line, "side"), "```boreas\nreal :: side\n```")
        self.assertEqual(self.text(line, "f"), "```boreas\nfunction(real :: x) -> real :: f\n```")

    def test_procedure_record_and_field(self):
        line = "  total = area(p.x, sqrt) * scale"
        self.assertEqual(self.text(line, "area"),
                         "```boreas\nfunction area(real :: side, function(real :: x) -> real :: f) -> real\n```")
        self.assertEqual(self.text("  point :: p", "point"), "```boreas\nstruct point\n  real :: x\n  real :: y\nend struct\n```")
        self.assertEqual(self.text(line, "x"), "```boreas\nreal :: x\n(field of point)\n```")

    def test_builtin(self):
        self.assertEqual(self.text("  total = area(p.x, sqrt) * scale", "sqrt"), "built-in function `sqrt`")

    def test_range_covers_the_word(self):
        row, col = at("  return total", "total")
        self.assertEqual(hover(SRC, row, col + 2)["range"],
                         {"start": {"line": row, "character": col}, "end": {"line": row, "character": col + 5}})

    def test_utf16_positions(self):
        src = 'program t\n  string :: s = "é😀"; integer :: n\n  n = 1\nend program\n'
        # `n` after a 3-UTF-16-unit string: the declaration's character counts UTF-16 units
        loc = definition(src, URI, 2, 2)
        line = src.split("\n")[1]
        self.assertEqual(loc["range"]["start"]["character"], len(line[:line.index(":: n") + 3].encode("utf-16-le")) // 2)


HELPED = """! Shapes to draw.
!
!     disc :: d

module drawing
  ! Everything that has an area.
  public interface figure
    ! In square metres.
    function area(self) -> real
  end interface

  ! A round one.
  public struct disc is figure
    real :: r = 1.0       ! the radius, in metres
    string :: title = "a ! b"

    function area(self) -> real
      real :: square = self.r ** 2
      return 3.0 * square
    end function

    ! The same disc, `k` times as large,
    ! in a_b * c.
    ! -----
    function scaled(self, &
                    real :: k) -> disc
      return disc(self.r * k, self.title)
    end function
  end struct

  ! Too far above.

  public function unit() -> disc
    return disc(1.0)
  end function
end module

program demo
  use drawing: disc, figure, unit
  disc :: d = disc(r = 2.0)
  figure :: f = d
  ! Now print it.
  real :: size_of = d.area()      ! its area
  println(size_of, d.scaled(2.0).scaled(0.5).r, unit().area())
  if f is disc as round then
    println(round.r)
  end if
  select type f as g
    case disc
      println(g.title)
  end select
end program
"""


class HelpTests(unittest.TestCase):
    """The comments of a declaration are its help."""
    def ask(self, row_text, word, nth=0):
        rows = HELPED.split("\n")
        row = next(i for i, line in enumerate(rows) if line.strip() == row_text)
        col = -1
        for _ in range(nth + 1):
            col = rows[row].index(word, col + 1)
        h = hover(HELPED, row, col)
        return h and h["contents"]["value"]

    def test_a_function_shows_the_comment_above_it(self):
        text = "```boreas\nfunction scaled(self, real :: k) -> disc\n(function of disc)\n```\n\nThe same disc, `k` times as large, in a\\_b \\* c."
        line = "println(size_of, d.scaled(2.0).scaled(0.5).r, unit().area())"
        self.assertEqual(self.ask(line, "scaled"), text)
        self.assertEqual(self.ask(line, "scaled", 1), text)
        self.assertEqual(self.ask("function scaled(self, &", "scaled"), text)

    def test_a_comment_that_is_not_right_above_is_about_something_else(self):
        self.assertEqual(self.ask("return disc(1.0)", "disc").split("\n\n")[-1], "A round one.")
        self.assertEqual(self.ask("use drawing: disc, figure, unit", "unit"), "```boreas\nfunction unit() -> disc\n```")

    def test_a_field_shows_the_comment_beside_it(self):
        text = "```boreas\nreal :: r = 1.0\n(field of disc)\n```\n\nthe radius, in metres"
        self.assertEqual(self.ask("println(size_of, d.scaled(2.0).scaled(0.5).r, unit().area())", "r,"), text)
        self.assertEqual(self.ask("disc :: d = disc(r = 2.0)", "r ="), text)
        self.assertEqual(self.ask("return disc(self.r * k, self.title)", "r *"), text)
        self.assertEqual(self.ask('string :: title = "a ! b"', "title"), '```boreas\nstring :: title = "a ! b"\n(field of disc)\n```')

    def test_a_variable_shows_only_the_comment_beside_it(self):
        self.assertEqual(self.ask("println(size_of, d.scaled(2.0).scaled(0.5).r, unit().area())", "size_of"),
                         "```boreas\nreal :: size_of = d.area()\n```\n\nits area")

    def test_a_struct_shows_its_fields_and_functions(self):
        self.assertEqual(self.ask("disc :: d = disc(r = 2.0)", "disc"), """```boreas
struct disc is figure
  real :: r = 1.0  ! the radius, in metres
  string :: title = "a ! b"

  function area(self) -> real
  function scaled(self, real :: k) -> disc
end struct
```

A round one.""")

    def test_an_interface_and_its_functions(self):
        self.assertEqual(self.ask("figure :: f = d", "figure"),
                         "```boreas\ninterface figure\n  function area(self) -> real\nend interface\n```\n\nEverything that has an area.")

    def test_a_module_shows_the_comment_at_the_top_of_its_file(self):
        self.assertEqual(self.ask("use drawing: disc, figure, unit", "drawing"),
                         "```boreas\nmodule drawing\n```\n\nShapes to draw.\n\n```boreas\ndisc :: d\n```")

    def test_self_and_names_from_a_test(self):
        self.assertIn("disc :: self", self.ask("return disc(self.r * k, self.title)", "self"))
        self.assertIn("disc :: round", self.ask("println(round.r)", "round"))
        self.assertIn("real :: r", self.ask("println(round.r)", "r)"))
        self.assertIn("field of disc", self.ask("println(g.title)", "title"))

    def test_what_a_struct_function_declares_is_no_field(self):
        src = HELPED.replace("  figure :: f = d", "  d.")
        row = src.split("\n").index("  d.")
        self.assertEqual([item["label"] for item in completions(src, row, 4)], ["r", "title"])


class OtherFileTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = os.path.realpath(folder.name)
        self.path = os.path.join(self.folder, "main.bor")

    def ask(self, src, word, what=hover):
        """Hover or definition on the last `word` of the text."""
        row = max(i for i, line in enumerate(src.split("\n")) if word in line)
        args = src, row, src.split("\n")[row].rindex(word), self.path
        return hover(*args) if what is hover else definition(src, Path(self.path).as_uri(), *args[1:])

    def test_what_comes_with_boreas(self):
        src = ("program t\n  use weather: wind_chill\n  use dates: datetime\n  use netcdf: open_dataset\n  datetime :: d = datetime(2026, 1, 1)\n"
               '  println(wind_chill(1.0, 10.0), d.plus_hours(2.0).weekday())\n  println(open_dataset("a.nc").times("time")[1].hours_since(d))\nend program\n')
        text = self.ask(src, "wind_chill")["contents"]["value"]
        self.assertTrue(text.startswith("```boreas\nfunction wind_chill(real :: t, real :: wind) -> real\n```\n\nThe wind chill of"), text)
        self.assertIn("the wind in knots", text)
        self.assertTrue(text.endswith("*From the module `weather`.*"), text)
        self.assertIn("The name of the day", self.ask(src, "weekday")["contents"]["value"])
        self.assertIn("(function of datetime)", self.ask(src, "hours_since")["contents"]["value"])
        found = self.ask(src, "wind_chill", definition)
        self.assertEqual(found["uri"], Path(shipped_path("weather")).as_uri())
        line = shipped_text("weather").split("\n")[found["range"]["start"]["line"]]
        self.assertIn("function wind_chill(", line)

    def test_a_file_beside_the_program(self):
        with open(os.path.join(self.folder, "shop.bor"), "w", encoding="utf-8") as f:
            f.write("module shop\n  use money: tax\n  ! With tax.\n  public function total(real :: price) -> real\n    return price * tax\n  end function\nend module\n")
        src = "program t\n  use shop: total\n  println(total(1.0))\nend program\n"
        self.assertEqual(self.ask(src, "total")["contents"]["value"],
                         "```boreas\nfunction total(real :: price) -> real\n```\n\nWith tax.\n\n*From the module `shop`.*")
        found = self.ask(src, "total", definition)
        self.assertEqual((found["uri"], found["range"]["start"]), (Path(self.folder, "shop.bor").as_uri(), {"line": 3, "character": 18}))

    def test_the_server_reads_the_open_text_of_the_other_file(self):
        uri, other = (Path(self.folder, name).as_uri() for name in ("main.bor", "shop.bor"))
        open(os.path.join(self.folder, "shop.bor"), "w").close()
        src = "program t\n  use shop: total\n  println(total)\nend program\n"
        where = {"textDocument": {"uri": uri}, "position": {"line": 2, "character": 10}}
        replies, _ = talk(open_doc("module shop\n  ! Not saved yet.\n  public const int :: total = 1\nend module\n", other), open_doc(src, uri),
                          {"id": 1, "method": "textDocument/hover", "params": where}, {"id": 2, "method": "textDocument/definition", "params": where})
        by_id = {r["id"]: r["result"] for r in replies if "id" in r}
        self.assertIn("Not saved yet.", by_id[1]["contents"]["value"])
        self.assertEqual(by_id[2]["uri"], other)

    def test_nothing_for_what_is_not_there(self):
        for use in ("use nowhere: total", "use weather: total", "use weather: total, &"):
            self.assertIsNone(self.ask(f"program t\n  {use}\n  println(total)\nend program\n", "total"))
        self.assertIsNone(hover("program t\n  use weather: wind_chill\n  x.\n  y = a.b.\nend program\n", 3, 8))

    def test_everything_public_that_comes_with_boreas_has_help(self):
        for file in sorted(shipped() - {"plot_outlines.bor"}):
            name = file[:-4]
            text = shipped_text(name)
            lines = text.split("\n")
            public = re.findall(r"^  public (?:function|subroutine|struct) (\w+)", text, re.M)
            places = [(i, line.index(n)) for n in public for i, line in enumerate(lines) if re.match(rf"  public \w+ {n}\b", line)]
            places += [(row, lines[row].index(n + "(")) for s, found in methods(lines).items() if s in public for n, row in found]
            self.assertTrue(places, name)
            for row, col in places:
                shown = hover(text, row, col, shipped_path(name))["contents"]["value"]
                self.assertTrue(shown.split("\n```", 1)[1].strip(), lines[row])

    def test_markdown(self):
        self.assertEqual(markdown(["a", "b", "", "c"]), "a b\n\nc")
        self.assertEqual(markdown(["---- a ----"]), "---- a ----")
        self.assertEqual(markdown(["", "--------"]), "")


class ServerTests(unittest.TestCase):
    def test_capabilities_and_requests(self):
        (init,), _ = talk({"id": 1, "method": "initialize", "params": {}})
        caps = init["result"]["capabilities"]
        self.assertTrue(caps["definitionProvider"])
        self.assertTrue(caps["hoverProvider"])
        row, col = at("  return total", "total")
        replies, _ = talk(open_doc(SRC),
                          {"id": 2, "method": "textDocument/definition",
                           "params": {"textDocument": {"uri": URI}, "position": {"line": row, "character": col}}},
                          {"id": 3, "method": "textDocument/hover",
                           "params": {"textDocument": {"uri": URI}, "position": {"line": row, "character": col}}})
        by_id = {r["id"]: r for r in replies if "id" in r}
        self.assertEqual(by_id[2]["result"]["range"]["start"]["line"], LINES.index("  real :: total = 0.0"))
        self.assertIn("real :: total = 0.0", by_id[3]["result"]["contents"]["value"])


if __name__ == "__main__":
    unittest.main()
