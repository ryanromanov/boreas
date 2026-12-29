"""The plot module: the SVG files it writes, read back, and what it says about a chart it cannot draw."""
import os, re, subprocess, sys, tempfile, unittest
import xml.etree.ElementTree as ET

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SVG = "{http://www.w3.org/2000/svg}"


def run(body, text=None):
    """(exit code, what it printed, what it said was wrong, the picture or None) of a program with the chart c, saved as a.svg."""
    source = text or "program t\n  use plot: chart\n  chart :: c\n" + "".join(f"  {b}\n" for b in body.strip().splitlines()) + '  call c.save("a.svg")\nend program\n'
    with tempfile.TemporaryDirectory() as d:
        with open(os.path.join(d, "main.bor"), "w") as f:
            f.write(source)
        r = subprocess.run([sys.executable, "-m", "boreas", "main.bor"], cwd=d, capture_output=True, text=True, env={**os.environ, "PYTHONPATH": ROOT})
        files = [n for n in os.listdir(d) if n.endswith(".svg")]
        return r.returncode, r.stdout, r.stderr, ET.parse(os.path.join(d, files[0])).getroot() if files else None


class Drawing(unittest.TestCase):
    def draw(self, body, text=None):
        code, out, err, svg = run(body, text)
        self.assertEqual((code, err), (0, ""), out)
        return svg

    def words(self, svg, anchor=None):
        return [t.text for t in svg.iter(SVG + "text") if anchor in (None, t.get("text-anchor"))]

    def lines(self, svg):
        return [p for p in svg.find(SVG + "svg").iter(SVG + "path")]

    def test_one_line(self):
        svg = self.draw('call @c.line("a", [0.0, 5.0, 10.0], [1.0, 3.0, 2.0])')
        self.assertEqual((svg.get("width"), svg.get("height")), ("720", "420"))
        (line,) = self.lines(svg)
        points = [tuple(map(float, p.split())) for p in re.split("[ML]", line.get("d"))[1:]]
        self.assertEqual(len(points), 3)
        self.assertAlmostEqual(points[1][0], (points[0][0] + points[2][0]) / 2, delta=0.11)      # x = 5 is half-way
        self.assertAlmostEqual(points[2][1], (points[0][1] + points[1][1]) / 2, delta=0.11)      # y = 2 is half-way, and 3 is higher up
        self.assertLess(points[1][1], points[0][1])
        self.assertNotIn("a", self.words(svg))                                                   # one line needs no name beside it

    def test_the_numbers_on_the_axes(self):
        for xs, ys, step, across, up in (
                ("[0.0, 24.0]", "[11.2, 29.0]", "c.x_step = 6.0", "0 6 12 18 24", "10 15 20 25 30"),
                ("[0.0, 1.0]", "[0.0, 0.7]", "", "0.0 0.2 0.4 0.6 0.8 1.0", "0.0 0.2 0.4 0.6 0.8"),
                ("[1000.0, 1010.0]", "[-20.0, 20.0]", "", "1000 1002 1004 1006 1008 1010", "-20 -10 0 10 20"),
                ("[0.0, 0.5]", "[0.0, 1.0]", "c.x_step = 0.25", "0.00 0.25 0.50", "0.0 0.2 0.4 0.6 0.8 1.0"),
                ("[3, 5]", "[2, 2]", "c.x_step = 1.0", "3 4 5", "1.0 1.5 2.0 2.5 3.0"),
                ("[1, 2]", "[1013.2, 1013.2]", "c.x_step = 1.0", "1 2", "1012.0 1012.5 1013.0 1013.5 1014.0 1014.5"),
                ("[2.0e7, 2.0e7 + 4.0]", "[1.0, 2.0]", "c.x_step = 2.0", "20000000 20000002 20000004", "1.0 1.2 1.4 1.6 1.8 2.0"),
                ("[0.0, 2.0e8]", "[0.0, 1.0e-6]", "c.x_step = 1.0e8", None, None)):
            with self.subTest(xs + ys):
                svg = self.draw(f'{step}\ncall @c.line("a", {xs}, {ys})'.strip())
                if up:
                    self.assertEqual(" ".join(self.words(svg, "middle")), across)
                    self.assertEqual(" ".join(self.words(svg, "end")), up)
                for anchor in ("middle", "end"):                  # each number is written with enough digits
                    numbers = [float(w) for w in self.words(svg, anchor)]
                    self.assertGreater(len(numbers), 1)
                    self.assertEqual(numbers, sorted(set(numbers)))

    def test_a_range_of_your_own(self):
        svg = self.draw('c.y_min = 0.0\nc.y_max = 10.0\nc.x_min = 1.0\nc.x_max = 2.0\nc.y_step = 5.0\ncall @c.line("a", [0.0, 3.0], [-50.0, 50.0])')
        self.assertEqual(self.words(svg, "end"), ["0", "5", "10"])
        self.assertEqual([float(w) for w in self.words(svg, "middle")][::len(self.words(svg, "middle")) - 1], [1.0, 2.0])

    def test_missing_values(self):
        svg = self.draw('call @c.line("a", [1, 2, 3, 4, 5, 6], [1.0, 2.0, nan(), 1.5, nan(), 3.0])')
        self.assertEqual(re.sub(r"[\d. ]", "", self.lines(svg)[0].get("d")), "MLMM")
        self.assertEqual(len([c for c in svg.iter(SVG + "circle") if c.get("r") == "4"]), 2)      # the two that stand alone
        self.assertEqual([t.text for t in svg.iter(SVG + "title")], ["a: 1, 1", "a: 2, 2", "a: 4, 1.5", "a: 6, 3"])

    def test_the_names_of_lines(self):
        apart = self.draw('call @c.line("low", [1, 2], [1, 1])\ncall @c.line("high", [1, 2], [1, 9])')
        self.assertEqual(self.words(apart, "start"), ["low", "high"])
        self.assertEqual(len({t.get("x") for t in apart.iter(SVG + "text") if t.get("text-anchor") == "start"}), 1)
        for title, second in (("ends together", "[1, 2], [9, 1]"), ("ends early", "[1.0, 1.5], [1.0, 9.0]"), ("no last point", "[1.0, 2.0], [nan(), nan()]")):
            with self.subTest(title):
                svg = self.draw(f'call @c.line("low", [1, 2], [1, 1])\ncall @c.line("high", {second})')
                keys = [p for p in svg.findall(SVG + "path") if p.get("d").endswith("h16")]
                self.assertEqual((len(keys), self.words(svg, "start")), (2, ["low", "high"]))
                self.assertEqual([p.get("stroke") for p in keys], [p.get("stroke") for p in self.lines(svg)])

    def test_eight_lines(self):
        svg = self.draw("int :: i\ndo i = 1, 8\n  call @c.line(\"Station number \" + text(i), [1, 2], [i, 2 * i])\nend do")
        self.assertEqual(len({p.get("stroke") for p in self.lines(svg)}), 8)
        names = [t for t in svg.iter(SVG + "text") if t.get("text-anchor") == "start"]
        self.assertEqual(len(names), 8)
        self.assertGreater(len({t.get("y") for t in names}), 1)                                  # in more than one row
        self.assertLess(max(float(t.get("x")) for t in names), 720 - 60)

    def test_the_text_is_safe(self):
        svg = self.draw("""c.title = "a < b & 'c' > d"\nc.y_label = "Temperature (&deg;C)"\nc.x_label = '"Hour"'\ncall @c.line("<i>", [1, 2], [1, 2])""")
        self.assertEqual(svg.get("aria-label"), "a < b & 'c' > d")
        for words in ("a < b & 'c' > d", "Temperature (\u00b0C)", '"Hour"'):
            self.assertIn(words, self.words(svg))
        self.assertEqual(next(svg.iter(SVG + "title")).text, "<i>: 1, 1")

    def test_many_points_have_no_notes(self):
        svg = self.draw('real[1001] :: v = [1.0 * i do i = 1, 1001]\ncall @c.line("a", v, v)')
        self.assertEqual(len(list(svg.iter(SVG + "title"))), 0)

    def test_the_example(self):
        with open(os.path.join(ROOT, "examples", "meteogram.bor")) as f:
            svg = self.draw("", text=f.read())
        self.assertEqual(self.words(svg, "start"), ["Temperature", "Dewpoint"])
        self.assertEqual(self.lines(svg)[1].get("d").count("M"), 2)


class Refusing(unittest.TestCase):
    def test_what_cannot_be_drawn(self):
        line = 'call @c.line("a", [1, 2], [1, 2])'
        for body, why in (
                ('call @c.line("a", [1, 2, 3], [1, 2])', "line 'a' has 3 x values and 2 y values"),
                ("c.width = 300", "the chart has no lines"),
                ('call @c.line("a", [1.0], [nan()])', "the chart has no points"),
                (f"int :: i\ndo i = 1, 9\n  {line}\nend do", "a chart can have 8 lines; draw 'a' in another one"),
                (f"c.width = 100\n{line}", "a chart must be at least 200 wide and 150 high"),
                (f"c.y_min = 5.0\n{line}", "y_min (5.0) must be less than y_max (2.0)"),
                (f"c.x_step = 0.0\n{line}", "x_step is 0.0, which does not suit an axis from 1.0 to 2.0"),
                (f"c.x_step = 0.001\n{line}", "x_step is 0.001, which does not suit an axis from 1.0 to 2.0"),
                (f'c.width = 200\n{line}\ncall @c.line("a name of some length", [1, 2], [1, 9])', "there is no room for the lines: make the chart larger, or its names shorter")):
            with self.subTest(why):
                self.assertEqual(run(body), (1, f"plot: {why}\n", "", None))


if __name__ == "__main__":
    unittest.main()
