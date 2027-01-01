"""The plot module: the SVG files it writes, read back, and what it says about a chart it cannot draw."""
import math, os, re, subprocess, sys, tempfile, unittest
import xml.etree.ElementTree as ET

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SVG = "{http://www.w3.org/2000/svg}"


def run(body, text=None, kind="chart"):
    """(exit code, what it printed, what it said was wrong, the picture or None) of a program with the chart (or map) c, saved as a.svg."""
    source = text or f"program t\n  use plot: {kind}\n  {kind} :: c\n" + "".join(f"  {b}\n" for b in body.strip().splitlines()) + '  call c.save("a.svg")\nend program\n'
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


def refusals(test, kind, before, cases):
    """Each case is (body, what is said about it). They are one program, as building many takes long; its argument picks the case."""
    source = f"program t\n  use plot: {kind}\n  {kind} :: c\n{before}" + "".join(
        f'if argument(1) == "{k}" then\n{body}\nend if\n' for k, (body, _) in enumerate(cases)) + 'call c.save("a.svg")\nend program\n'
    with tempfile.TemporaryDirectory() as d:
        with open(os.path.join(d, "main.bor"), "w") as f:
            f.write(source)
        for k, (_, why) in enumerate(cases):
            with test.subTest(why):
                r = subprocess.run([sys.executable, "-m", "boreas", "main.bor", str(k)], cwd=d, capture_output=True, text=True, env={**os.environ, "PYTHONPATH": ROOT})
                test.assertEqual((r.returncode, r.stdout, r.stderr, os.listdir(d)), (1, f"plot: {why}\n", "", ["main.bor"]))


def rings(d):
    """The polygons or lines of a path that has only M, L, H, V and Z in it."""
    out = []
    for letter, numbers in re.findall(r"([MLHVZ])([-\d. ]*)", d):
        n = [float(x) for x in numbers.split()]
        if letter == "M":
            out.append([tuple(n)])
        elif letter != "Z":
            x, y = out[-1][-1]
            out[-1].append({"L": tuple(n), "H": (n[0], y), "V": (x, n[0])}[letter])
    return out


def is_in(path, x, y):
    """Is the place in the area of the path (filled by the even-odd rule)?"""
    crossed = 0
    for ring in rings(path.get("d")):
        for (a, b), (c, d) in zip(ring, ring[1:] + ring[:1]):
            crossed += (b > y) != (d > y) and x < a + (y - b) / (d - b) * (c - a)
    return crossed % 2 == 1


def area(path):
    """The area of polygons that do not overlap."""
    return sum(abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(r, r[1:] + r[:1]))) / 2 for r in rings(path.get("d")))


class Maps(unittest.TestCase):
    GRID = """real[21] :: x = [1.0 * i do i = 0, 20]
real[11] :: y = [2.0 * i do i = 0, 10]
real[21, 11] :: v
int :: i
int :: j
do j = 1, 11
  do i = 1, 21
    v[i, j] = FORMULA
  end do
end do
"""

    def draw(self, body, formula="x[i]", text=None):
        code, out, err, svg = run(self.GRID.replace("FORMULA", formula) + body, text, "grid_map")
        self.assertEqual((code, err), (0, ""), out)
        return svg

    def frame(self, svg):
        r = next(r for r in svg.iter(SVG + "rect") if r.get("fill") == "none")
        return [float(r.get(k)) for k in ("x", "y", "width", "height")]

    def bands(self, svg):
        return [p for p in svg.iter(SVG + "path") if (p.get("fill") or "").startswith("rgb")]

    def contours(self, svg):
        return [p for p in svg.iter(SVG + "path") if p.get("fill") == "none"]

    def words(self, svg, **having):
        return [t.text for t in svg.iter(SVG + "text") if all(t.get(k.replace("_", "-")) == v for k, v in having.items())]

    def test_the_bands_of_a_slope(self):
        svg = self.draw('c.color_step = 4.0\ncall @c.colors("a", x, y, v)')
        x, y, w, h = self.frame(svg)
        self.assertEqual(len(self.bands(svg)), 5)
        for k, band in enumerate(self.bands(svg)):               # everything from 4k up: a slab of the frame
            self.assertAlmostEqual(area(band) / (w * h), 1 - k / 5, delta=0.002)
        self.assertEqual(self.words(svg, text_anchor="start"), ["0", "4", "8", "12", "16", "20"])
        blocks = [r.get("fill") for r in svg.iter(SVG + "rect") if r.get("width") == "14"]
        self.assertEqual(blocks, [b.get("fill") for b in self.bands(svg)])
        self.assertEqual(len(set(blocks)), 5)

    def test_bands_that_cut_the_cells(self):
        svg = self.draw('c.color_step = 7.0\ncall @c.colors("a", x, y, v)', "x[i] + y[j]")
        x, y, w, h = self.frame(svg)                             # x + y >= level on a square of side 20
        for k, band in enumerate(self.bands(svg)):
            level = 7 * k
            share = 1 - level ** 2 / 800 if level <= 20 else (40 - level) ** 2 / 800
            self.assertAlmostEqual(area(band) / (w * h), share, delta=0.003)

    def test_a_ring(self):
        svg = self.draw('call @c.contours("a", x, y, v, 50.0)', "(x[i] - 10.0) ** 2 + (y[j] - 10.0) ** 2")
        x, y, w, h = self.frame(svg)
        lines = self.contours(svg)
        self.assertEqual(len(lines), 4)                          # 50, 100, 150 and 200 (its corners)
        (ring,) = rings(lines[0].get("d"))
        self.assertEqual(ring[0], ring[-1])
        for px, py in ring:
            far = math.hypot((px - x) / w * 20 - 10, (py - y) / h * 20 - 10)
            self.assertAlmostEqual(far, 50 ** 0.5, delta=0.1)
        self.assertEqual(len(rings(lines[2].get("d"))), 4)       # 150 only shows in the corners: four open lines
        self.assertIn("50", self.words(svg, font_size="10"))

    def test_the_numbers_on_contours(self):
        """Each is there once, in front of a white patch: some programs that show SVG files do not know paint-order, and would hide the number."""
        svg = self.draw('call @c.contours("a", x, y, v, 50.0)', "x[i] ** 2 + y[j] ** 2")
        everything = list(svg.iter())
        numbers = [t for t in everything if t.tag == SVG + "text" and t.get("font-size") == "10"]
        self.assertGreater(len(numbers), 1)
        self.assertEqual(len({(t.get("x"), t.get("y")) for t in numbers}), len(numbers))
        for t in numbers:
            self.assertEqual((t.get("stroke"), t.get("paint-order")), (None, None))
            patch = everything[everything.index(t) - 1]
            x, y, w, h = (float(patch.get(k)) for k in ("x", "y", "width", "height"))
            self.assertEqual((patch.tag, patch.get("fill")), (SVG + "rect", "#ffffff"))
            self.assertAlmostEqual(x + w / 2, float(t.get("x")), delta=0.11)
            self.assertGreater(w, 5.6 * len(t.text))
            self.assertTrue(y < float(t.get("y")) - 8 and float(t.get("y")) < y + h)

    def test_contours_run_along_the_colors(self):
        both = 'c.color_step = 5.0\ncall @c.colors("a", x, y, v)\ncall @c.contours("a", x, y, v, 5.0)'
        svg = self.draw(both, "10.0 * sin(x[i]) * cos(y[j])")    # full of saddles
        corners = {p for band in self.bands(svg) for r in rings(band.get("d")) for p in r}
        lines = [p for line in self.contours(svg) for r in rings(line.get("d")) for p in r]
        self.assertGreater(len(lines), 100)
        self.assertEqual([p for p in lines if p not in corners], [])

    def test_a_missing_value(self):
        svg = self.draw('v[5, 5] = nan()\ncall @c.colors("a", x, y, v)\ncall @c.contours("a", x, y, v, 3.5)')
        x, y, w, h = self.frame(svg)
        self.assertAlmostEqual(area(self.bands(svg)[0]) / (w * h), 1 - 4 / 200, delta=0.002)
        self.assertEqual([len(rings(p.get("d"))) for p in self.contours(svg)], [2, 1, 1, 1, 1])      # 3.5 runs into the hole

    def test_the_same_from_north_to_south(self):
        up = self.draw('call @c.colors("a", x, y, v)', "x[i] + 3.0 * y[j]")
        down = self.draw('call @c.colors("a", x, y[11:1:-1], v[:, 11:1:-1])', "x[i] + 3.0 * y[j]")
        self.assertEqual([p.get("fill") for p in self.bands(up)], [p.get("fill") for p in self.bands(down)])
        for a, b in zip(self.bands(up), self.bands(down)):
            self.assertAlmostEqual(area(a), area(b), delta=1.0)
            self.assertEqual({p for r in rings(a.get("d")) for p in r if len(r) != 4}, {p for r in rings(b.get("d")) for p in r if len(r) != 4})

    def test_below_and_above_a_middle(self):
        svg = self.draw('c.middle = 12.0\nc.color_step = 4.0\ncall @c.colors("a", x, y, v)')
        colors = [tuple(map(int, re.findall(r"\d+", b.get("fill")))) for b in self.bands(svg)]
        self.assertEqual([r > b for r, g, b in colors], [False, False, False, True, True])
        self.assertGreater(colors[2][1], colors[0][1])           # lightest beside the middle
        self.assertGreater(colors[3][1], colors[4][1])

    def test_low_and_high(self):
        svg = self.draw('c.low = 5.0\nc.high = 15.0\nc.color_step = 5.0\ncall @c.colors("a", x, y, v)')
        x, y, w, h = self.frame(svg)
        self.assertEqual([round(area(b) / (w * h), 2) for b in self.bands(svg)], [1.0, 0.5])
        self.assertEqual(self.words(svg, text_anchor="start"), ["5", "10", "15"])

    def test_longitude_and_latitude(self):
        body = 'c.lon_lat = true\ncall @c.colors("a", x + EAST, y + 30.0, v)'
        west, east = (self.draw(body.replace("EAST", e)) for e in ("(-110.0)", "250.0"))
        self.assertEqual(self.words(west), self.words(east))
        self.assertIn("100\u00b0W", self.words(west))
        self.assertIn("35\u00b0N", self.words(west))
        x, y, w, h = self.frame(west)
        self.assertAlmostEqual(w / h, math.cos(math.radians(40)), delta=0.01)
        whole = self.draw('c.lon_lat = true\ncall @c.colors("a", 18.0 * x, 9.0 * y - 90.0, v)')
        self.assertEqual(self.words(whole, text_anchor="middle")[1:], [w.replace("d", "\u00b0") for w in "0d 45dE 90dE 135dE 180d 135dW 90dW 45dW 0d".split()])

    def test_one_value_everywhere(self):
        svg = self.draw('call @c.colors("a", x, y, v)\ncall @c.contours("a", x, y, v)', "7.0")
        self.assertEqual((len(self.contours(svg)), area(self.bands(svg)[0]) > 0), (0, True))

    def barbs(self, winds, low=None):
        """What is drawn for each wind (u, v), these side by side: (staff, barbs, triangles, is it a circle), as points around its
        place. `low`: the lowest latitude, for a map with lon_lat."""
        n = len(winds)
        code, out, err, svg = run(f"""real[{n + 2}] :: x = [1.0 * i do i = 0, {n + 1}]
real[3] :: y = [{low or 0.0}, {low or 0.0} + 1.0, {low or 0.0} + 2.0]
real[{n + 2}, 3] :: u = nan()
real[{n + 2}, 3] :: v = nan()
c.lon_lat = {"false" if low is None else "true"}
c.width = {80 * n + 200}
c.barb_spacing = 10
""" + "".join(f"u[{i}, 2] = {a}\nv[{i}, 2] = {b}\n" for i, (a, b) in enumerate(winds, 2)) + "call @c.barbs(x, y, u, v)\n", None, "grid_map")
        self.assertEqual((code, err), (0, ""), out)
        x, y, w, h = self.frame(svg)
        ink, circles = "", ""
        for p in svg.iter(SVG + "path"):
            if p.get("stroke-width") == "1.2":
                if p.get("fill") == "none":
                    circles = p.get("d")
                elif not ink:
                    ink = p.get("d")
        found = []
        for i in range(1, n + 1):
            px, py = x + w * i / (n + 1), y + h / 2
            staff, barbs, triangles = None, [], []
            for part in re.findall(r"M[^M]+", ink):
                (points,) = rings(part)
                near = [(a - px, b - py) for a, b in points]
                if math.hypot(*near[0]) < 0.2:
                    staff = near
                elif math.hypot(*near[0]) < 45 and abs(near[0][0]) < 0.45 * w / (n + 1):
                    (triangles if part.endswith("Z") else barbs).append(near)
            found.append((staff, barbs, triangles, any(abs(float(a) + 2.7 - px) < 0.2 for a in re.findall(r"M([\d.]+) [\d.]+a", circles))))
        return found

    def test_the_strength_of_the_wind(self):
        speeds = [0, 2, 3, 5, 10, 15, 25, 47, 48, 65, 115]
        for speed, (staff, barbs, triangles, calm) in zip(speeds, self.barbs([(0.0, float(s)) for s in speeds])):
            with self.subTest(speed):
                self.assertEqual((calm, staff is None), (speed < 2.5, speed < 2.5))
                worth = sum(10 if math.dist(*b) > 8 else 5 for b in barbs) + 50 * len(triangles)
                self.assertEqual(worth, 5 * round(speed / 5) if speed > 2.5 else 0)

    def test_where_it_comes_from_and_the_side(self):
        winds = [(20.0, 0.0), (0.0, 20.0), (-20.0, 0.0), (0.0, -20.0)]                 # from the west, south, east and north
        ends = [(-23.4, 0), (0, 23.4), (23.4, 0), (0, -23.4)]
        sides = [(0, -1), (-1, 0), (0, 1), (1, 0)]                                     # the left of the wind, for the north
        for low, sign in ((None, 1), (10.0, 1), (-30.0, -1)):
            for (staff, barbs, _, _), end, side in zip(self.barbs(winds, low), ends, sides):
                with self.subTest(f"{low} {end}"):
                    self.assertLess(math.dist(staff[1], end), 0.2)
                    self.assertEqual(len(barbs), 2)
                    for a, b in barbs:
                        self.assertAlmostEqual((b[0] - a[0]) * side[0] + (b[1] - a[1]) * side[1], 9 * sign, delta=0.2)

    def test_barbs_of_a_fine_grid(self):
        svg = self.draw('c.barb_spacing = 60\ncall @c.barbs(x, y, v, v)', "1.0")                       # calm: circles
        x, y, w, h = self.frame(svg)
        circles = next(p for p in svg.iter(SVG + "path") if p.get("stroke-width") == "1.2" and p.get("fill") == "none")
        places = [(float(a) + 2.7, float(b)) for a, b in re.findall(r"M([\d.]+) ([\d.]+)a", circles.get("d"))]
        for coordinates, start, end in zip(zip(*places), (x, y), (x + w, y + h)):
            steps = sorted(set(coordinates))
            self.assertGreater(len(steps), 4)
            self.assertGreaterEqual(min(b - a for a, b in zip(steps, steps[1:])), 59.8)
            self.assertTrue(start + 25.9 <= steps[0] and steps[-1] <= end - 25.9)
        self.assertIn("Wind (knots)", self.words(svg))

    def test_barbs_stay_inside_the_frame(self):
        for speed in (15.0, 95.0, 145.0):                 # toward the middle, so that all staffs point to the edges
            with self.subTest(speed):
                svg = self.draw(f"""real[21, 11] :: u
c.barb_spacing = 10
do j = 1, 11
  do i = 1, 21
    u[i, j] = {speed} * (10.0 - x[i]) / max(hypot(x[i] - 10.0, y[j] - 10.0), 0.1)
    v[i, j] = {speed} * (10.0 - y[j]) / max(hypot(x[i] - 10.0, y[j] - 10.0), 0.1)
  end do
end do
call @c.barbs(x, y, u, v)""", "0.0")
                x, y, w, h = self.frame(svg)
                light = next(p for p in svg.iter(SVG + "path") if p.get("stroke-width") == "4")
                points = [(float(a), float(b)) for a, b in re.findall(r"[ML]([-\d.]+) ([-\d.]+)", light.get("d"))]
                self.assertGreater(len(points), 200)
                self.assertTrue(all(x + 2 <= a <= x + w - 2 and y + 2 <= b <= y + h - 2 for a, b in points))

    def test_the_example(self):
        with open(os.path.join(ROOT, "examples", "weather_map.bor")) as f:
            svg = self.draw("", text=f.read())
        self.assertIn("996", self.words(svg, font_size="10"))
        self.assertIn("Wind (knots)", self.words(svg))

    def test_what_cannot_be_drawn(self):
        fill = 'call @c.colors("a", x, y, v)'
        refusals(self, "grid_map", self.GRID.replace("FORMULA", "x[i]"), (
                ("", "the map has no grid"),
                ('call @c.colors("a", y, x, v)', "'a' has 11 x values and 21 y values, so its grid must be [11, 21], but it is [21, 11] (transpose(v) has these)"),
                ('call @c.colors("a", x[1:3], y, v)', "'a' has 3 x values and 11 y values, so its grid must be [3, 11], but it is [21, 11]"),
                ('call @c.colors("a", x[1:1], y, v[1:1, :])', "the grid of 'a' needs at least 2 x values and 2 y values"),
                ('call @c.colors("a", abs(x - 5.0), y, v)', "the x values and the y values of 'a' must each go up all the way, or down all the way"),
                ('call @c.barbs(x, y, v, v[1:3, :])', "'v' has 21 x values and 11 y values, so its grid must be [21, 11], but it is [3, 11]"),
                ('call @c.barbs(x, y, v, v)\n' * 2, "a map can have the barbs of one wind"),
                ('c.barb_spacing = 0\ncall @c.barbs(x, y, v, v)', "barb_spacing is 0, but must be at least 10"),
                (f"v = nan()\n{fill}", "'a' has no values"),
                (f"{fill}\n{fill}", "a map shows the colors of one grid; draw 'a' with contours, or in another map"),
                ('call @c.contours("a", x, y, v)\n' * 3, "a map can have the contours of 2 grids; draw 'a' in another map"),
                ('call @c.contours("a", x, y, v, 0.0)', "the contour step of 'a' is 0.0, which does not suit values from 0.0 to 20.0"),
                (f"c.color_step = 0.1\n{fill}", "color_step is 0.1, which does not suit values from 0.0 to 20.0 (up to 24 colors)"),
                (f"c.low = 30.0\n{fill}", "low (30.0) must be less than high (20.0)"),
                (f'c.hue = "pink"\n{fill}', "hue is 'pink', but must be 'blue' or 'orange'"),
                ('c.lon_lat = true\ncall @c.colors("a", x, 5.0 * y, v)', "with lon_lat or background, y is the latitude, but it goes from 0.0 to 100.0"),
                ('c.background = true\ncall @c.colors("a", x, 5.0 * y, v)', "with lon_lat or background, y is the latitude, but it goes from 0.0 to 100.0"),
                (f"c.width = 100\n{fill}", "a map must be at least 200 wide and 150 high")))


class Backgrounds(unittest.TestCase):
    LAND = {"Norman": (-97.4, 35.2), "Denver": (-105, 39.7), "Paris": (2.3, 48.9), "Moscow": (37.6, 55.8), "Nairobi": (36.8, -1.3), "Alice Springs": (133.9, -23.7),
            "South Pole": (10, -89), "Yukon": (-134, 63), "Chukotka": (-175, 66.5)}
    WATER = {"Atlantic": (-40, 30), "Pacific": (-150, 10), "Gulf of Mexico": (-90, 25), "Lake Superior": (-87.5, 47.7), "Hudson Bay": (-86, 60), "Caspian Sea": (51, 40),
             "Bering Sea": (-178, 58), "Indian Ocean": (80, -20)}

    def draw(self, west, east, south, north, more=""):
        code, out, err, svg = run(f"""c.background = true
call @c.contours("a", [{west}, {east}], [{south}, {north}], [1.0, 2.0; 3.0, 4.0])
{more}""", None, "grid_map")
        self.assertEqual((code, err), (0, ""), out)
        frame = next(r for r in svg.iter(SVG + "rect") if r.get("fill") == "none")
        x, y, w, h = [float(frame.get(k)) for k in ("x", "y", "width", "height")]
        behind = svg.find(SVG + "svg").findall(SVG + "path")
        return behind, lambda lon, lat: (x + w * (lon - west) / (east - west), y + h * (north - lat) / (north - south))

    def check(self, west, east, south, north):
        behind, place = self.draw(float(west), float(east), float(south), float(north))
        (land, lakes), seen = behind[:2], 0
        for places, dry in ((self.LAND, True), (self.WATER, False)):
            for name, (lon, lat) in places.items():
                lon += 360 if lon < west else 0
                if west < lon < east and south < lat < north:
                    seen += 1
                    with self.subTest(name):
                        self.assertEqual(is_in(land, *place(lon, lat)) and not is_in(lakes, *place(lon, lat)), dry)
        return seen

    def test_land_and_water(self):
        self.assertEqual(self.check(-180, 180, -90, 90), 17)
        self.assertEqual(self.check(0, 360, -90, 90), 17)
        self.assertGreater(self.check(-138, -60, 20, 64), 5)

    def test_the_corners_of_a_map_in_the_middle_of_land(self):
        for west, east, south, north in ((-135.0, -60.0, 18.0, 62.0), (-102.0, -96.0, 34.0, 38.0), (60.0, 100.0, 50.0, 60.0), (15.0, 25.0, -10.0, 10.0)):
            with self.subTest(west):
                (land, *_), place = self.draw(west, east, south, north)
                self.assertTrue(is_in(land, *place(west + 0.5, north - 0.5)))
                if west != -135.0:
                    for lon, lat in ((west + 0.5, south + 0.5), (east - 0.5, south + 0.5), (east - 0.5, north - 0.5)):
                        self.assertTrue(is_in(land, *place(lon, lat)))

    def test_borders(self):
        (_, _, states, countries, _, coasts), place = self.draw(-106.0, -90.0, 28.0, 40.0)
        def near(path, lon, lat):
            x, y = place(lon, lat)
            for line in rings(path.get("d")):
                for (a, b), (c, d) in zip(line, line[1:]):
                    long = (c - a) ** 2 + (d - b) ** 2
                    t = max(0, min(1, ((x - a) * (c - a) + (y - b) * (d - b)) / long)) if long else 0
                    if math.hypot(a + t * (c - a) - x, b + t * (d - b) - y) < 1.5:
                        return True
            return False
        self.assertTrue(near(states, -98.0, 37.0))               # Kansas and Oklahoma
        self.assertTrue(near(states, -100.0, 35.5))              # Oklahoma and Texas
        self.assertFalse(near(states, -98.0, 38.5))
        self.assertTrue(near(countries, -99.5, 27.5 + 0.5) or near(countries, -100.3, 28.3))      # the Rio Grande
        self.assertFalse(near(countries, -98.0, 37.0))
        self.assertTrue(any(near(coasts, -94.7, 29.3 + d / 20) for d in range(-4, 5)))            # Galveston

    def test_the_lines_are_thinner_on_the_map_of_a_larger_area(self):
        looks = []
        for west, east, south, north in ((0.0, 360.0, -90.0, 90.0), (-170.0, -50.0, 10.0, 75.0), (-126.0, -66.0, 24.0, 50.0), (-103.0, -94.0, 33.0, 37.0)):
            (_, _, states, countries, _, coasts), _ = self.draw(west, east, south, north)
            self.assertLess(float(states.get("stroke-width")), float(coasts.get("stroke-width")))
            self.assertLess(float(coasts.get("stroke-width")), 1.6)                                   # that of the contours
            looks.append((float(coasts.get("stroke-width")), coasts.get("stroke")))
        world, continent, country, state = looks
        self.assertTrue(world[0] < continent[0] < country[0] == state[0], looks)
        self.assertEqual([look[1] for look in looks], ["#191919", "#191919", "#707070", "#707070"])

    def test_no_cut_at_180_degrees(self):
        (*_, coasts), place = self.draw(170.0, 200.0, 60.0, 72.0)
        x, _ = place(180.0, 60.0)
        upright = [1 for line in rings(coasts.get("d")) for a, b in zip(line, line[1:]) if abs(a[0] - x) < 0.2 and abs(b[0] - x) < 0.2 and abs(a[1] - b[1]) > 5]
        self.assertEqual(upright, [])

    def test_colors_are_not_hidden(self):
        behind, _ = self.draw(-106.0, -90.0, 28.0, 40.0, 'call @c.colors("b", [-106.0, -90.0], [28.0, 40.0], [1.0, 2.0; 3.0, 4.0])')
        self.assertEqual({p.get("fill") for p in behind}, {"none"})


class Refusing(unittest.TestCase):
    def test_what_cannot_be_drawn(self):
        line = 'call @c.line("a", [1, 2], [1, 2])'
        refusals(self, "chart", "", (
                ('call @c.line("a", [1, 2, 3], [1, 2])', "line 'a' has 3 x values and 2 y values"),
                ("c.width = 300", "the chart has no lines"),
                ('call @c.line("a", [1.0], [nan()])', "the chart has no points"),
                (f"int :: i\ndo i = 1, 9\n  {line}\nend do", "a chart can have 8 lines; draw 'a' in another one"),
                (f"c.width = 100\n{line}", "a chart must be at least 200 wide and 150 high"),
                (f"c.y_min = 5.0\n{line}", "y_min (5.0) must be less than y_max (2.0)"),
                (f"c.x_step = 0.0\n{line}", "x_step is 0.0, which does not suit an axis from 1.0 to 2.0"),
                (f"c.x_step = 0.001\n{line}", "x_step is 0.001, which does not suit an axis from 1.0 to 2.0"),
                (f'c.width = 200\n{line}\ncall @c.line("a name of some length", [1, 2], [1, 9])', "there is no room for the lines: make the chart larger, or its names shorter")))


if __name__ == "__main__":
    unittest.main()
