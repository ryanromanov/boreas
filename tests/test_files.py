"""A program in several files: `use geometry: area` finds geometry.bor beside the program's file."""
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from boreas.lsp import Server

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
GEOMETRY = """module geometry
  public function area(real :: r) -> real
    return 3.0 * r ** 2
  end function

  public function pick(int[] :: v, int :: i) -> int
    return v[i]
  end function
end module
"""
MAIN = """program t
  use geometry: area
  println(area(2.0))
end program
"""
SHAPES = """module shapes
  use geometry: area
  public struct disc
    real :: r = 1.0
  end struct
  public int :: made = 0

  public subroutine make(out disc :: d, real :: r)
    @d.r = r
    @made = made + 1
  end subroutine

  public function size_of(disc :: d) -> real
    return area(d.r)
  end function
end module
"""


class Folder(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name

    def put(self, **files):
        for name, text in files.items():
            with open(os.path.join(self.dir, name + ".bor"), "w") as f:
                f.write(text)

    def boreas(self, *args, cwd=None, text=None):
        return subprocess.run([sys.executable, "-W", "ignore", "-m", "boreas", *args], capture_output=True, text=True, cwd=cwd or self.dir, input=text,
                              env={**os.environ, "PYTHONPATH": ROOT, "BOREAS_CACHE": os.path.join(self.dir, "cache")})

    def prints(self, want, name="main.bor", **files):
        self.put(**files)
        r = self.boreas(name)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, want, ""))

    def fails(self, want, **files):
        """Running and checking both give the message (`want`: as `boreas FILE` shows it)."""
        self.put(**files)
        r = self.boreas("main.bor")
        self.assertEqual((r.returncode, r.stdout, r.stderr), (1, "", f"error: {want}\n"))
        r = self.boreas("check", "main.bor")
        self.assertEqual(r.returncode, 1, r.stdout)
        return r.stdout


class Finding(Folder):
    def test_a_module_in_a_file_of_its_own(self):
        self.prints("12.0\n", main=MAIN, geometry=GEOMETRY)
        self.assertEqual(self.boreas("check", "main.bor").returncode, 0)

    def test_from_another_folder(self):
        self.put(main=MAIN, geometry=GEOMETRY)
        with tempfile.TemporaryDirectory() as elsewhere:
            r = self.boreas(os.path.join(self.dir, "main.bor"), cwd=elsewhere)
            self.assertEqual((r.stdout, r.stderr), ("12.0\n", ""))
            r = self.boreas("build", os.path.join(self.dir, "main.bor"), "-o", "prog", cwd=elsewhere)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(subprocess.run([os.path.join(elsewhere, "prog")], capture_output=True, text=True).stdout, "12.0\n")

    def test_files_that_use_files(self):
        self.prints("12.0 1\n12.0\n", geometry=GEOMETRY, shapes=SHAPES, main="program t\n  use shapes: disc, make, size_of, made\n  use geometry: area\n"
                    "  disc :: d\n  call make(@d, 2.0)\n  println(size_of(d), made)\n  println(area(2.0))\nend program\n")

    def test_a_use_in_a_procedure_or_a_module_of_the_programs_file(self):
        self.prints("12.0\n27.0\n", geometry=GEOMETRY, main="module here\n  use geometry: area\n  public function three() -> real\n    return area(3.0)\n"
                    "  end function\nend module\nfunction f() -> real\n  use geometry: area\n  return area(2.0)\nend function\n"
                    "program t\n  use here: three\n  println(f())\n  println(three())\nend program\n")

    def test_the_programs_own_module_comes_first(self):
        own = GEOMETRY.replace("3.0 *", "100.0 *")
        self.prints("400.0\n", main=own + MAIN, geometry=GEOMETRY)
        self.prints("400.0\n", main=own + MAIN, geometry="this is not Boreas\n")

    def test_names_in_any_case(self):
        self.prints("12.0\n", main=MAIN.replace("use geometry", "USE Geometry"), geometry=GEOMETRY)

    def test_starting_values(self):
        self.prints("7 14\n", a="module a\n  public int :: n = 7\nend module\n", b="module b\n  use a: n\n  public int :: m = n * 2\nend module\n",
                    main="program t\n  use b: m\n  use a: n\n  println(n, m)\nend program\n")

    def test_records_of_one_name_in_two_files(self):
        rec = "module {0}\n  public struct pt\n    int :: {0}x = {1}\n  end struct\n  public function {0}get() -> int\n    pt :: p\n    return p.{0}x\n  end function\nend module\n"
        self.prints("1 2\n", a=rec.format("a", 1), b=rec.format("b", 2), main="program t\n  use a: aget\n  use b: bget\n  println(aget(), bget())\nend program\n")

    def test_a_change_in_another_file_builds_again(self):
        self.prints("12.0\n", main=MAIN, geometry=GEOMETRY)
        self.prints("20.0\n", geometry=GEOMETRY.replace("3.0 *", "5.0 *"))
        built = [f for f in os.listdir(os.path.join(self.dir, "cache")) if f.startswith("main-")]
        self.assertEqual(len(built), 2)
        self.prints("12.0\n", geometry=GEOMETRY)
        self.assertEqual(len([f for f in os.listdir(os.path.join(self.dir, "cache")) if f.startswith("main-")]), 2)


class Mistakes(Folder):
    def test_no_such_file(self):
        out = self.fails("line 2: no module named 'geometry': it is not in this file, and there is no geometry.bor in its folder", main=MAIN)
        self.assertTrue(out.startswith("main.bor:2:1: no module named 'geometry'"), out)

    def test_a_file_name_in_capitals(self):
        self.fails("line 2: no module named 'geometry': its file is called Geometry.bor, but must be called geometry.bor, in small letters",
                   main=MAIN, Geometry=GEOMETRY)

    def test_a_mistake_in_the_other_file_names_it(self):
        bad = GEOMETRY.replace("3.0 * r ** 2", "3.0 * q")
        out = self.fails("geometry.bor, line 3: 'q' is not declared", main=MAIN, geometry=bad)
        self.assertEqual(out, "geometry.bor:3:18: 'q' is not declared\n")
        found = json.loads(self.boreas("check", "main.bor", "--json").stdout)
        self.assertEqual(found["errors"], [{"line": 2, "col": None, "message": "geometry.bor, line 3: 'q' is not declared"}])

    def test_a_mistake_in_its_grammar(self):
        self.fails("geometry.bor, line 3: expected an expression (at '*')", main=MAIN, geometry=GEOMETRY.replace("3.0 * r", "* r"))

    def test_a_message_about_two_lines(self):
        self.fails("geometry.bor, line 4: 'k' already declared on line 3", main=MAIN,
                   geometry=GEOMETRY.replace("    return 3.0", "    int :: k\n    int :: k\n    return 3.0"))

    def test_while_running(self):
        self.put(geometry=GEOMETRY, main="program t\n  use geometry: pick\n  println(1)\n  println(pick([1, 2], 3))\nend program\n")
        r = self.boreas("main.bor")
        self.assertEqual((r.returncode, r.stdout, r.stderr), (1, "1\n", "error: geometry.bor, line 7: index 3 out of bounds 1..2\n"))
        self.put(main="program t\n  use geometry: pick\n  int[2] :: v = 1\n  println(v[pick([3], 1)])\nend program\n")
        self.assertEqual(self.boreas("main.bor").stderr, "error: line 4: index 3 out of bounds 1..2\n")

    def test_a_private_name(self):
        self.fails("line 2: 'area' is private to module 'geometry' (mark it 'public' there to import it)", main=MAIN,
                   geometry=GEOMETRY.replace("public function area", "function area"))

    def test_a_cycle(self):
        self.fails("geometry.bor, line 1: modules use each other in a cycle: geometry -> other -> geometry", main=MAIN,
                   geometry=GEOMETRY.replace("module geometry\n", "module geometry\n  use other: one\n", 1),
                   other="module other\n  use geometry: area\n  public function one() -> int\n    return 1\n  end function\nend module\n")

    def test_what_a_modules_file_may_hold(self):
        rule = "a file that other files use holds one module, 'geometry', and nothing else"
        for text, message in ((MAIN, f"geometry.bor holds a program; {rule}"), ("", f"geometry.bor holds no module; {rule}"),
                              (GEOMETRY + GEOMETRY.replace("module geometry", "module second"), f"geometry.bor holds 2 modules; {rule}"),
                              (GEOMETRY + "function f() -> int\n  return 1\nend function\n", f"'f' in geometry.bor is outside a module; {rule}"),
                              (GEOMETRY.replace("module geometry", "module geo"), "the module in geometry.bor is called 'geo'; a module and its file have the same name"),
                              ("use ieee\n" + GEOMETRY, "`use ieee` in geometry.bor: it is for the whole program, so it belongs in the program's own file")):
            with self.subTest(message):
                self.fails("line 2: " + message, main=MAIN, geometry=text)

    def test_two_modules_of_one_name(self):
        main = GEOMETRY + "program t\n  use shapes: made\n  use geometry: area\n  println(area(2.0), made)\nend program\n"
        self.fails("shapes.bor, line 2: there are two modules 'geometry' in this program, one in geometry.bor and one in main.bor (line 1); "
                   "give one of them another name", main=main, geometry=GEOMETRY, shapes=SHAPES)

    def test_a_module_only_the_program_has(self):
        main = GEOMETRY + "program t\n  use shapes: made\n  println(made)\nend program\n"
        self.fails("shapes.bor, line 2: module 'geometry' is inside main.bor, where other files cannot use it; move it to a file called geometry.bor",
                   main=main, shapes=SHAPES)


class CheckingAModule(Folder):
    def test_by_itself(self):
        self.put(geometry=GEOMETRY, shapes=SHAPES)
        for name in ("geometry.bor", "shapes.bor"):
            r = self.boreas("check", name)
            self.assertEqual((r.returncode, r.stdout), (0, ""), name)
        self.put(geometry=GEOMETRY.replace("3.0 *", "q *"))
        self.assertEqual(self.boreas("check", "geometry.bor").stdout, "geometry.bor:3:12: 'q' is not declared\n")
        r = self.boreas("geometry.bor")
        self.assertEqual((r.returncode, r.stderr), (1, "error: no program found: this file holds the module 'geometry', for other files to use\n"))

    def test_under_another_name(self):
        self.put(geo=GEOMETRY)
        self.assertEqual(self.boreas("check", "geo.bor").stdout,
                         "geo.bor:1:1: the module in geo.bor is called 'geometry'; a module and its file have the same name\n")


class CheckingAText(Folder):
    """`boreas check - --path FILE`: the text of an editor, saved or not."""
    def test_finds_the_other_files(self):
        self.put(geometry=GEOMETRY, main="not what is in the editor\n")
        path = os.path.join(self.dir, "main.bor")
        with tempfile.TemporaryDirectory() as elsewhere:
            r = self.boreas("check", "-", "--path", path, cwd=elsewhere, text=MAIN)
            self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""))
            r = self.boreas("check", "-", "--path", path, cwd=elsewhere, text=MAIN.replace("2.0", "q"))
            self.assertEqual((r.returncode, r.stdout), (1, f"{path}:3:16: 'q' is not declared\n"))
            self.put(geometry=GEOMETRY.replace("3.0 *", "q *"))
            r = self.boreas("check", "-", "--path", path, cwd=elsewhere, text=MAIN)
            self.assertEqual((r.returncode, r.stdout), (1, os.path.join(self.dir, "geometry.bor") + ":3:12: 'q' is not declared\n"))

    def test_a_modules_text_and_a_file_not_saved_yet(self):
        r = self.boreas("check", "--path", os.path.join(self.dir, "geometry.bor"), "-", text=GEOMETRY)
        self.assertEqual((r.returncode, r.stdout), (0, ""))
        r = self.boreas("check", "-", "--path", os.path.join(self.dir, "geo.bor"), "--json", text=GEOMETRY)
        self.assertEqual(json.loads(r.stdout)["errors"][0]["message"], "the module in geo.bor is called 'geometry'; a module and its file have the same name")

    def test_without_a_path(self):
        self.put(geometry=GEOMETRY)
        self.assertEqual(self.boreas("check", "-", text=MAIN).stdout, "untitled:2:1: no module named 'geometry'\n")
        self.assertEqual(self.boreas("check", "-", text="program t\r\n  int :: n\r\nend program\r\n").stdout, "untitled:2:10: warning: 'n' is never used\n")
        self.assertEqual(self.boreas("check", "-", text=GEOMETRY).returncode, 0)

    def test_misuse(self):
        self.put(main=MAIN, geometry=GEOMETRY)
        for args, message in ((("main.bor", "--path", "x.bor"), "--path is for a text on standard input"), (("-", "--path"), "--path needs the name"),
                              ((), "usage:"), (("-", "main.bor"), "usage:"), (("--pth", "-"), "usage:")):
            r = self.boreas("check", *args, text=MAIN)
            self.assertEqual((r.returncode, r.stdout), (1, ""), args)
            self.assertIn(message, r.stderr)


class Editor(Folder):
    def test_diagnostics_across_files(self):
        """The text in the editor counts, saved or not, and a change to a module's file is seen in the program that uses it."""
        self.put(main=MAIN, geometry=GEOMETRY)
        out = io.BytesIO()
        server = Server(io.BytesIO(), out)
        uri = {n: "file://" + os.path.join(self.dir, n + ".bor") for n in ("main", "geometry")}

        def send(method, name, text):
            out.seek(0)
            out.truncate()
            doc = {"uri": uri[name], "text": text}
            server.handle({"method": f"textDocument/{method}", "params": {"textDocument": doc, "contentChanges": [{"text": text}]}})
            found = {}
            for part in out.getvalue().decode().split("Content-Length: ")[1:]:
                params = json.loads(part.split("\r\n\r\n", 1)[1])["params"]
                found[params["uri"]] = [(d["range"]["start"]["line"], d["message"]) for d in params["diagnostics"]]
            return found
        self.assertEqual(send("didOpen", "main", MAIN), {uri["main"]: []})
        self.assertEqual(send("didOpen", "geometry", GEOMETRY), {uri["geometry"]: [], uri["main"]: []})
        self.assertEqual(send("didChange", "geometry", GEOMETRY.replace("3.0 *", "q *")),
                         {uri["geometry"]: [(2, "'q' is not declared")], uri["main"]: [(1, "geometry.bor, line 3: 'q' is not declared")]})
        self.assertEqual(send("didClose", "geometry", ""), {uri["geometry"]: [], uri["main"]: []})


if __name__ == "__main__":
    unittest.main()
