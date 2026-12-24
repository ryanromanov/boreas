"""`boreas FILE`: builds the program, runs it, and keeps what it built until something changes (boreas/run.py)."""
import os, signal, subprocess, sys, tempfile, time, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from boreas import run, run_source
from boreas.lexer import LangError

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def program(*lines):
    return "program t\n" + "".join(f"  {x}\n" for x in lines) + "end program\n"


class RunCommandTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cache = os.path.join(self.tmp.name, "cache")
        self.path = os.path.join(self.tmp.name, "p.bor")

    def write(self, *lines):
        with open(self.path, "w") as f:
            f.write(program(*lines))

    def env(self, **more):
        return {**os.environ, "PYTHONPATH": ROOT, "BOREAS_CACHE": self.cache, **more}

    def boreas(self, *args, stdin="", **env):
        r = subprocess.run([sys.executable, "-m", "boreas", *(args or [self.path])], env=self.env(**env), cwd=self.tmp.name,
                           input=stdin, capture_output=True, text=True)
        return r.stdout, r.stderr, r.returncode

    def built(self):
        return sorted(f for f in os.listdir(self.cache) if run.BUILT.match(f))

    def test_arguments_input_and_exit_code(self):
        self.write("string? :: s = read_line()", 'println(argument_count(), argument(1), argument(2), s ?? "none")', "stop 3")
        for args in ([self.path, "--release", "two words"], ["--interpret", self.path, "--release", "two words"]):
            self.assertEqual(self.boreas(*args, stdin="typed\n"), ("2 --release two words typed\n", "", 3))

    def test_a_program_is_built_once_until_it_changes(self):
        self.write("println(1)")
        self.assertEqual(self.boreas()[0], "1\n")
        first = self.built()
        self.assertEqual(len(first), 1)
        os.utime(os.path.join(self.cache, first[0]), (1, 1))
        self.assertEqual(self.boreas(CC="cc")[0], "1\n")
        self.assertEqual(self.built(), first)
        self.assertGreater(os.path.getmtime(os.path.join(self.cache, first[0])), time.time() - 1000)     # (marked as used)
        self.write("println(2)")
        self.assertEqual(self.boreas()[0], "2\n")
        self.assertEqual(len(self.built()), 2)

    def test_the_name_changes_with_the_source_and_the_compiler(self):
        names = {run.built_name(src, "a/my prog.bor", cc) for src in ("x", "y") for cc in (b"one", b"two")}
        self.assertEqual(len(names), 4)
        self.assertTrue(all(n.startswith("my_prog-") and run.BUILT.match(n) for n in names), names)

    def test_programs_not_used_for_a_month_are_deleted_and_nothing_else(self):
        self.write("println(1)")
        os.mkdir(self.cache)
        old, new, other = "old-" + "0" * 32, "new-" + "1" * 32, "notes.txt"
        for name, days in ((old, 31), (new, 29), (other, 400)):
            path = os.path.join(self.cache, name)
            open(path, "w").close()
            os.utime(path, (time.time() - days * 86400,) * 2)
        self.boreas()
        self.assertEqual([os.path.exists(os.path.join(self.cache, n)) for n in (old, new, other)], [False, True, True])

    def test_mistakes_and_failures(self):
        self.write('println("before")', "println(1 / 0)")
        self.assertEqual(self.boreas(), ("before\n", "error: line 3: integer division by zero\n", 1))
        self.write('println("before")', "println(x)")
        self.assertEqual(self.boreas(), ("", "error: line 3: 'x' is not declared\n", 1))
        self.assertEqual(self.boreas("missing.bor"), ("", "error: cannot read missing.bor: No such file or directory\n", 1))

    def test_no_c_compiler(self):
        self.write("println(1)")
        out, err, code = self.boreas(PATH=self.tmp.name, CC="")
        self.assertEqual((out, code), ("", 1))
        self.assertIn("needs a C compiler", err)
        self.assertIn("xcode-select --install", err)
        self.write("println(x)")                              # a mistake in the program comes first
        self.assertIn("'x' is not declared", self.boreas(PATH=self.tmp.name, CC="")[1])

    def test_a_cache_that_cannot_be_written(self):
        self.write("println(argument_count())", "stop 4")
        with open(self.cache, "w") as f:                      # a file where the folder should be
            f.write("mine")
        self.assertEqual(self.boreas(self.path, "a"), ("1\n", "", 4))
        with open(self.cache) as f:
            self.assertEqual(f.read(), "mine")

    def test_text_without_its_newline_and_lines_are_shown_at_once_through_a_pipe(self):
        self.write('println("line")', 'print("Name? ")', "string? :: s = read_line()", 'println("hello", s ?? "")')
        p = subprocess.Popen([sys.executable, "-m", "boreas", self.path], env=self.env(), stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        got = b""
        while len(got) < len(b"line\nName? "):
            got += os.read(p.stdout.fileno(), 100)
        self.assertEqual(got, b"line\nName? ")
        self.assertEqual(p.communicate(b"Bo\n")[0], b"hello Bo\n")

    def test_a_reader_that_leaves_ends_the_program(self):
        self.write("int :: i", "do i = 1, 100000000", "  println(i)", "end do")
        p = subprocess.Popen([sys.executable, "-m", "boreas", self.path], env=self.env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(p.stdout.readline(), b"1\n")
        p.stdout.close()
        self.assertEqual((p.wait(timeout=60), p.stderr.read()), (-signal.SIGPIPE, b""))
        p.stderr.close()


class RunSourceTests(unittest.TestCase):
    def test_lines_arguments_input_code_and_errors(self):
        out = []
        code = run_source(program("string? :: s = read_line()", 'println("a", argument(1))', 'println(s ?? "")', 'print("end")', "stop 2"),
                          out.append, ["name", "arg"], "in\n")
        self.assertEqual((out, code), (["a arg", "in", "end"], 2))
        out = []
        with self.assertRaisesRegex(LangError, "^line 3: integer division by zero$"):
            run_source(program("println(1)", "println(1 / 0)"), out.append)
        self.assertEqual(out, ["1"])


if __name__ == "__main__":
    unittest.main()
