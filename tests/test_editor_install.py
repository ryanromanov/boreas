"""editors/graupel: install.sh copies the scripts into Graupel's scripts folder; the Check script reports what boreas check
finds."""
import os
import shlex
import subprocess
import sys
import tempfile
import unittest

EDITOR = os.path.join(os.path.dirname(__file__), "..", "editors", "graupel")


class InstallTests(unittest.TestCase):
    def install(self, has_folder):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        scripts = os.path.join(home.name, "Library", "Application Scripts", "com.ryanromanov.Graupel")
        if has_folder:
            os.makedirs(scripts)
        result = subprocess.run(["sh", os.path.join(EDITOR, "install.sh")], capture_output=True, text=True,
                                env={**os.environ, "HOME": home.name}, check=True)
        return os.path.join(scripts, "Boreas"), result.stdout

    def test_copies_every_script(self):
        folder, _ = self.install(True)
        self.assertEqual(sorted(os.listdir(folder)), sorted(os.listdir(os.path.join(EDITOR, "Scripts"))))

    def test_explains_when_the_scripts_folder_is_missing(self):
        folder, output = self.install(False)
        self.assertIn("scripts folder not found", output)
        self.assertFalse(os.path.exists(folder))

    def test_an_old_run_script_is_removed(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        folder = os.path.join(home.name, "Library", "Application Scripts", "com.ryanromanov.Graupel", "Boreas")
        os.makedirs(folder)
        old = os.path.join(folder, "Run.@r.sh")
        open(old, "w").close()
        subprocess.run(["sh", os.path.join(EDITOR, "install.sh")], capture_output=True, text=True,
                       env={**os.environ, "HOME": home.name}, check=True)
        self.assertFalse(os.path.exists(old))
        self.assertNotIn("Run.@r.sh", os.listdir(os.path.join(EDITOR, "Scripts")))


class CheckScriptTests(unittest.TestCase):
    def check(self, src, *args):
        """Run the Check script on src, with ~/.local/bin/boreas running this checkout. It exits 0 even when there are
        errors, since Graupel 1.0.4 and earlier hide what a script printed when it exits with another status."""
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        command = os.path.join(home.name, ".local", "bin", "boreas")
        os.makedirs(os.path.dirname(command))
        root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        with open(command, "w") as f:
            f.write(f'#!/bin/sh\nPYTHONPATH={shlex.quote(root)} exec {shlex.quote(sys.executable)} -m boreas "$@"\n')
        os.chmod(command, 0o755)
        result = subprocess.run(["sh", os.path.join(EDITOR, "Scripts", "Check.^@k.sh"), *args], input=src,
                                capture_output=True, text=True, env={**os.environ, "HOME": home.name})
        self.assertEqual(result.stdout, "")
        return result.returncode, result.stderr

    def test_a_clean_file(self):
        self.assertEqual(self.check("program t\n  int :: x = 1\n  print(x)\nend program\n", "/a b/t.bor"),
                         (0, "/a b/t.bor: no errors\n"))

    def test_warnings_are_shown_when_there_are_no_errors(self):
        self.assertEqual(self.check("program t\n  int :: x = 1\nend program\n", "/a b/t.bor"),
                         (0, "/a b/t.bor:2:10: warning: 'x' is never used\n/a b/t.bor: no errors\n"))

    def test_errors_and_warnings(self):
        self.assertEqual(self.check("program t\n  int :: x = 1\n  print(y)\nend program\n"),
                         (0, "untitled:2:10: warning: 'x' is never used\nuntitled:3:9: 'y' is not declared\n"))

    def test_unsaved_text_finds_a_module_in_another_file(self):
        folder = tempfile.TemporaryDirectory(prefix="a b")
        self.addCleanup(folder.cleanup)
        with open(os.path.join(folder.name, "geometry.bor"), "w") as f:
            f.write("module geometry\n  public const real :: side = 2.0\nend module\n")
        main = os.path.join(folder.name, "main.bor")
        with open(main, "w") as f:
            f.write("this saved text is not read\n")
        self.assertEqual(self.check("program t\n  use geometry: side\n  print(side)\nend program\n", main),
                         (0, f"{main}: no errors\n"))
        self.assertEqual(self.check("program t\n  use geometry: side\n  print(y)\nend program\n", main),
                         (0, f"{main}:3:9: 'y' is not declared\n"))


if __name__ == "__main__":
    unittest.main()
