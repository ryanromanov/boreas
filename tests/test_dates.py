"""The dates module, the times of a NetCDF file, and a graph with times on its axis."""
import datetime, os, subprocess, sys, tempfile, unittest
import xml.etree.ElementTree as ET

from test_netcdf import netcdf

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SVG = "{http://www.w3.org/2000/svg}"
USES = "  use dates: datetime\n  use netcdf: dataset, open_dataset\n  use plot: chart\n"


def program(body, uses=USES):
    return f"program t\n{uses}" + "".join(f"  {b}\n" for b in body.strip().splitlines()) + "end program\n"


class Case(unittest.TestCase):
    def boreas(self, files, *arguments):
        """(exit code, its output, what it said was wrong, its pictures) of main.bor beside these files."""
        with tempfile.TemporaryDirectory() as d:
            for name, data in files.items():
                with open(os.path.join(d, name), "wb") as f:
                    f.write(data if isinstance(data, bytes) else data.encode())
            r = subprocess.run([sys.executable, "-m", "boreas", "main.bor", *arguments], cwd=d, capture_output=True, text=True, env={**os.environ, "PYTHONPATH": ROOT})
            return r.returncode, r.stdout, r.stderr, {n: ET.parse(os.path.join(d, n)).getroot() for n in sorted(os.listdir(d)) if n.endswith(".svg")}

    def lines(self, body, files=(), uses=USES):
        code, out, err, _ = self.boreas({**dict(files), "main.bor": program(body, uses)})
        self.assertEqual((code, err), (0, ""), out)
        return out.splitlines()

    def each(self, cases, files=(), before=""):
        """Each case is (body, what it prints before it stops). They are one program, as building many takes long; its argument picks one."""
        body = before + "\nstring :: which = argument(1)\n" + "".join(f'if which == "{i}" then\n{b}\nend if\n' for i, (b, _) in enumerate(cases))
        for i, (_, want) in enumerate(cases):
            with self.subTest(want):
                self.assertEqual(self.boreas({**dict(files), "main.bor": program(body)}, str(i))[:3], (1, want + "\n", ""))


class Dates(Case):
    def test_the_same_as_python(self):
        """Every 10007th hour, and every day of the years around the ends of centuries."""
        out = self.lines("datetime :: s = datetime(1, 1, 1)\ndatetime :: t\nint :: i\ndo i = 0, 8758\nt = s.plus_hours(10007.0 * i)\n"
                         "println(t.text(), t.weekday(), nint(t.hours_since(s)))\nend do\n"
                         "s = datetime(1999, 1, 1, 6, 30, 15)\ndo i = 0, 800\nt = s.plus_hours(24.0 * i)\nprintln(t.text(), t.weekday(), nint(t.hours_since(s)))\nend do\n"
                         "s = datetime(2100, 1, 1)\ndo i = 0, 800\nt = s.plus_hours(-24.0 * i)\nprintln(t.text(), t.weekday(), nint(t.hours_since(s)))\nend do", uses="  use dates: datetime\n")
        names = "Monday Tuesday Wednesday Thursday Friday Saturday Sunday".split()
        wanted = [(datetime.datetime(1, 1, 1), 10007 * i) for i in range(8759)] + [(datetime.datetime(1999, 1, 1, 6, 30, 15), 24 * i) for i in range(801)] \
            + [(datetime.datetime(2100, 1, 1), -24 * i) for i in range(801)]
        for line, (start, hours) in zip(out, wanted):
            t = start + datetime.timedelta(hours=hours)
            self.assertEqual(line, f"{t.isoformat(' ')[:19 if t.second else 16]} UTC {names[t.weekday()]} {hours}")
        self.assertEqual(len(out), len(wanted))

    def test_small_steps(self):
        out = self.lines("datetime :: t = datetime(2026, 12, 31, 23, 59, 59)\nprintln(t.plus_hours(1.0 / 3600.0).text())\nprintln(t.plus_hours(0.00001).text())\n"
                         "println(t.plus_hours(0.1).plus_hours(-0.1).text())\nprintln(t.hours_since(datetime(2026, 12, 31, 23)), datetime(2026, 12, 31).hours_since(t) < 0.0)")
        self.assertEqual(out, ["2027-01-01 00:00 UTC", "2026-12-31 23:59:59 UTC", "2026-12-31 23:59:59 UTC", f"{3599 / 3600} true"])

    def test_is_valid(self):
        cases = {"2024, 2, 29": 1, "2026, 2, 29": 0, "1900, 2, 29": 0, "2000, 2, 29": 1, "2026, 4, 31": 0, "2026, 12, 31": 1, "2026, 13, 1": 0, "2026, 0, 1": 0, "2026, 1, 0": 0,
                 "0, 1, 1": 0, "10000, 1, 1": 0, "2026, 1, 1, 24": 0, "2026, 1, 1, 23, 59, 59": 1, "2026, 1, 1, 0, 60": 0, "2026, 1, 1, 0, 0, 60": 0, "2026, 1, 1, -1": 0}
        out = self.lines("".join(f"println(datetime({c}).is_valid())\n" for c in cases))
        self.assertEqual(out, [("false", "true")[v] for v in cases.values()])

    def test_dates_that_do_not_exist(self):
        self.each([("println(datetime(2026, 2, 30).text())", "dates: there is no 2026-02-30 00:00"),
                   ("println(datetime(2026, 2, 30, 7, 0, 5).weekday())", "dates: there is no 2026-02-30 07:00:05"),
                   ("t = datetime(2026, 13, 1).plus_hours(1.0)", "dates: there is no 2026-13-01 00:00"),
                   ("println(t.hours_since(datetime(2026, 1, 1, 24)))", "dates: there is no 2026-01-01 24:00"),
                   ("t = t.plus_hours(nan())", "dates: cannot add NaN hours to 2026-12-30 00:00 UTC"),
                   ("t = datetime(9999, 12, 31).plus_hours(24.0)", "dates: 9999-12-31 00:00 UTC plus 24.0 hours is not in the years 1 to 9999"),
                   ("t = datetime(1, 1, 1).plus_hours(-1.0)", "dates: 0001-01-01 00:00 UTC plus -1.0 hours is not in the years 1 to 9999")],
                  before="datetime :: t = datetime(2026, 12, 30)")


class OwnModules(Case):
    """A program may have a module `dates` of its own, and still use `plot` and `netcdf`, which need the one that comes with Boreas."""
    OWN = "module dates\n  public struct datetime\n    string :: words\n  end struct\nend module\n"
    BODY = 'chart :: c\ncall @c.line("a", [1.0, 2.0], [1.0, 2.0])\ncall c.save("a.svg")\ndatetime :: t = datetime("mine")\nprintln(t)'

    def test_in_its_file(self):
        code, out, err, pictures = self.boreas({"main.bor": self.OWN + program(self.BODY)})
        self.assertEqual((code, out, err, list(pictures)), (0, "datetime(words=mine)\n", "", ["a.svg"]))

    def test_beside_it(self):
        code, out, err, pictures = self.boreas({"main.bor": program(self.BODY), "dates.bor": self.OWN})
        self.assertEqual((code, out, err, list(pictures)), (0, "datetime(words=mine)\n", "", ["a.svg"]))
        code, out, err, _ = self.boreas({"main.bor": program(self.BODY.split("\ndatetime")[0], "  use plot: chart\n"), "dates.bor": self.OWN})      # only plot uses one
        self.assertEqual((code, out, err), (0, "", ""))


def clock(units, values, calendar=None, kind="d"):
    return ("d" if kind == "d" else kind, ["n"], values, {"units": units, **({"calendar": calendar} if calendar else {})})


class Times(Case):
    def test_units(self):
        cases = {"hours since 2026-12-30": "2026-12-30 01:00 UTC|2027-01-01 00:00 UTC", "Hour since 2026-11-30T00:00:00Z": "2026-11-30 01:00 UTC|2026-12-02 00:00 UTC",
                 "days since 1900-1-1 00:00:0.0": "1900-01-02 00:00 UTC|1900-02-18 00:00 UTC", "seconds since 1970-01-01 00:00:00 UTC": "1970-01-01 00:00:01 UTC|1970-01-01 00:00:48 UTC",
                 "minutes since 2026-12-30 06:30": "2026-12-30 06:31 UTC|2026-12-30 07:18 UTC", "hours since 2026-12-30 00:00:00 -6:00": "2026-12-30 07:00 UTC|2027-01-01 06:00 UTC",
                 "hours since 2026-12-30T00:00:00+0530": "2026-12-29 19:30 UTC|2026-12-31 18:30 UTC", "hours since 2026-12-30 00:00:00 +0:00": "2026-12-30 01:00 UTC|2027-01-01 00:00 UTC",
                 "seconds since 2026-12-30 00:00:00.75": "2026-12-30 00:00:02 UTC|2026-12-30 00:00:49 UTC"}
        data = netcdf({"n": 2}, {f"v{i}": clock(u, [1.0, 48.0]) for i, u in enumerate(cases)})
        out = self.lines('dataset :: d = open_dataset("a.nc")\nallocatable datetime[] :: t\n' + "".join(f't = d.times("v{i}")\nprintln(t[1].text() + "|" + t[2].text())\n' for i in range(len(cases))),
                         {"a.nc": data})
        self.assertEqual(dict(zip(cases, out)), cases)

    def test_calendars(self):
        """Files of long records count from the year 1, in the calendar with a leap year in every century before 1582 unless they say otherwise."""
        day = (datetime.date(2026, 12, 30) - datetime.date(1, 1, 1)).days
        data = netcdf({"n": 1}, {"a": clock("days since 1-1-1", [day + 2]), "b": clock("days since 1-1-1", [day + 2], "Gregorian"), "c": clock("days since 1-1-1", [day], "proleptic_gregorian"),
                                 "d": clock("days since 1582-10-4", [1]), "e": clock("days since 1500-3-1", [0], "proleptic_gregorian")})
        out = self.lines('dataset :: d = open_dataset("a.nc")\nallocatable datetime[] :: t\n' + "".join(f't = d.times("{n}")\nprintln(t[1].text())\n' for n in "abcde"), {"a.nc": data})
        self.assertEqual(out, ["2026-12-30 00:00 UTC"] * 3 + ["1582-10-15 00:00 UTC", "1500-03-01 00:00 UTC"])

    def test_no_dates(self):
        since = "hours since 2026-12-30"
        length = "and only days, hours, minutes and seconds always have the same length"
        cases = [(clock("m", [1]), 'its units are "m", not a time since a date'), (clock("months since 1850-01-01", [1]), f'its units are "months since 1850-01-01", {length}'),
                 (clock("days since 1850-01-01", [1], "360_day"), 'it uses the calendar "360_day", whose dates are not the real ones'),
                 (clock("days since 1850-02-30", [1]), 'its units are "days since 1850-02-30", and there is no such date'),
                 (clock("days since the start", [1]), 'its units are "days since the start", with no date that can be read'),
                 (clock("days since 2026-12", [1]), 'its units are "days since 2026-12", with no date that can be read'),
                 (clock(since, [float("nan")]), "value 1 is NaN"), (clock(since, [1e30]), "value 1 is 1e+30"),
                 (clock("days since 1-1-1", [5]), "value 1 is before 15 October 1582, when today's calendar began")]
        data = netcdf({"n": 1}, {f"v{i}": v for i, (v, _) in enumerate(cases)})
        self.each([(f'println(size(d.times("v{i}")))', f'netcdf: no dates for \'v{i}\': {want}; values("v{i}") gives the numbers') for i, (_, want) in enumerate(cases)],
                  {"a.nc": data}, 'dataset :: d = open_dataset("a.nc")')


class Axis(Case):
    def test_times_and_dates(self):
        cases = {"[0.0, 40.0]": "18:00 00:00 06:00 12:00 18:00 00:00 06:00|Dec 30, 2026/Dec 31/Jan 1, 2027", "[0.0, 100.0]": "Dec 31 Jan 1 Jan 2 Jan 3|2026/2027",
                 "[0.0, 3.0]": "15:00 15:30 16:00 16:30 17:00 17:30 18:00|Dec 30, 2026", "[0.0, 0.02]": " ".join(f"15:0{s // 60}:{s % 60:02}" for s in range(0, 80, 10)) + "|Dec 30, 2026",
                 "[2.0, 2.0]": "16:00 16:15 16:30 16:45 17:00 17:15 17:30 17:45 18:00|Dec 30, 2026"}
        body = "chart[5] :: c\n" + "".join(f'c[{i}].x_start = datetime(2026, 12, 30, 15)\ncall @c[{i}].line("a", {x}, [1.0, 2.0])\ncall c[{i}].save("{i}.svg")\n' for i, x in enumerate(cases, 1))
        code, out, err, pictures = self.boreas({"main.bor": program(body)})
        self.assertEqual((code, out, err), (0, "", ""))
        for (x, want), svg in zip(cases.items(), pictures.values()):
            with self.subTest(x):
                rows = {}
                for t in svg.iter(SVG + "text"):
                    if t.get("text-anchor") == "middle":
                        rows.setdefault(float(t.get("y")), []).append(t.text)
                above, below = (rows[y] for y in sorted(rows))
                self.assertEqual(" ".join(above) + "|" + "/".join(below), want)
        self.assertEqual([t.text for t in pictures["1.svg"].iter(SVG + "title")], ["a: 2026-12-30 15:00 UTC, 1", "a: 2027-01-01 07:00 UTC, 2"])

    def test_a_step_of_your_own(self):
        code, out, err, pictures = self.boreas({"main.bor": program(
            'chart :: c\nc.x_start = datetime(2026, 12, 30)\nc.x_step = 12.0\nc.x_max = 36.0\ncall @c.line("a", [0.0, 48.0], [1.0, 2.0])\ncall c.save("a.svg")')})
        self.assertEqual((code, out, err), (0, "", ""))
        self.assertEqual([t.text for t in pictures["a.svg"].iter(SVG + "text") if t.get("text-anchor") == "middle"], ["00:00", "Dec 30, 2026", "12:00", "00:00", "Dec 31", "12:00"])

    TIMES = "allocatable datetime[] :: t\nt = [datetime(2026, 12, 30, 15), datetime(2026, 12, 30, 21), datetime(2026, 12, 31, 3)]\nchart :: c\n"

    def test_line_over_time(self):
        """The same picture as from hours after the first time, also for a second line that begins earlier."""
        code, out, err, pictures = self.boreas({"main.bor": program(
            self.TIMES + 'call @c.line_over_time("a", t, [1.0, 2.0, 3.0])\ncall @c.line_over_time("b", [datetime(2026, 12, 30, 9), t[3]], [2.0, 1.0])\ncall c.save("a.svg")\n'
            'chart :: h\nh.x_start = t[1]\ncall @h.line("a", [0.0, 6.0, 12.0], [1.0, 2.0, 3.0])\ncall @h.line("b", [-6.0, 12.0], [2.0, 1.0])\ncall h.save("b.svg")')})
        self.assertEqual((code, out, err), (0, "", ""))
        self.assertEqual(*(ET.tostring(p) for p in pictures.values()))
        self.assertIn("b: 2026-12-30 09:00 UTC, 2", [t.text for t in pictures["a.svg"].iter(SVG + "title")])

    def test_line_over_time_mistakes(self):
        v = "[1.0, 2.0, 3.0]"
        self.each([('call @c.line_over_time("a", t, [1.0])', "plot: line 'a' has 3 times and 1 y values"),
                   (f'call @c.line("n", {v}, {v})\ncall @c.line_over_time("a", t, {v})', "plot: line 'a' has times, but the x of the lines before it are numbers; set x_start to the time at 0"),
                   (f'call @c.line_over_time("a", t, {v})\nc.x_start = t[2]\ncall c.save("a.svg")', "plot: x_start was changed after line_over_time: set it before the first line"),
                   (f'call @c.line_over_time("a", t, {v})\nc.x_start = null\ncall c.save("a.svg")', "plot: x_start was taken away after line_over_time"),
                   ("t = []\ncall @c.line_over_time(\"a\", t, [])\ncall c.save(\"a.svg\")", "plot: the chart has no points")], before=self.TIMES)


if __name__ == "__main__":
    unittest.main()
