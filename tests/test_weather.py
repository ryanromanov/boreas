"""The modules that come with Boreas: how `use` finds them, and that weather.bor gives the published values."""
import os, subprocess, sys, tempfile, unittest
sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from test_fortran import run_bor
from boreas.files import SHIPPED, shipped
from boreas.lexer import LangError

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def values(names, *calls):
    """What each of the calls gives, as numbers."""
    out = run_bor(f"program t\n  use weather: {names}\n" + "".join(f"  println({c})\n" for c in calls) + "end program\n")
    return [[float(x) for x in line.split()] for line in out]


class Values(unittest.TestCase):
    def close(self, names, call, want, within):
        (got,), = values(names, call)
        self.assertLessEqual(abs(got - want), within, f"{call} is {got}, not {want}")

    def test_the_examples_of_metpy(self):
        """The worked examples in the documentation of MetPy 1.4 (1000 hPa of air and 25 hPa of vapor are its own numbers)."""
        self.close("vapor_pressure", "vapor_pressure(25.0)", 31.6742944, 1e-6)
        self.close("dewpoint", "dewpoint(10.0, 50.0)", 0.0536760815, 1e-9)
        self.close("relative_humidity", "relative_humidity(25.0, 12.0)", 44.2484765, 1e-6)
        self.close("mixing_ratio", "mixing_ratio(25.0, 983.0)", 20.7079932, 1e-6)
        self.close("potential_temperature", "potential_temperature(-0.15, 800.0)", 290.972015, 1e-5)
        self.close("equivalent_potential_temperature", "equivalent_potential_temperature(20.0, 18.0, 850.0)", 353.937994, 1e-5)
        self.close("lcl_pressure", "lcl_pressure(33.0, 28.0, 943.0)", 877.563323, 0.1)               # (MetPy looks for it step by step)
        self.close("lcl_temperature", "lcl_temperature(33.0, 28.0)", 26.7734921, 0.01)
        self.close("wind_u", "wind_u(10.0, 225.0)", 7.07106781, 1e-7)
        self.close("wind_v", "wind_v(10.0, 225.0)", 7.07106781, 1e-7)

    def test_wet_bulb_as_ncl_has_it(self):
        self.close("wet_bulb", "wet_bulb(20.0, 50.0)", 13.69934, 1e-5)

    def test_the_charts_of_the_weather_service(self):
        """In whole degrees Fahrenheit, as the National Weather Service prints them."""
        for f, mph, want in ((40, 5, 36), (0, 15, -19), (-45, 60, -98), (30, 30, 15)):
            self.close("wind_chill, to_fahrenheit, from_fahrenheit, from_mph",
                       f"nint(to_fahrenheit(wind_chill(from_fahrenheit({f}.0), from_mph({mph}.0))))", want, 0)
        for f, rh, want in ((80, 40, 80), (90, 70, 106), (100, 40, 109), (110, 40, 136), (86, 60, 91)):
            self.close("heat_index, to_fahrenheit, from_fahrenheit", f"nint(to_fahrenheit(heat_index(from_fahrenheit({f}.0), {rh}.0)))", want, 0)

    def test_where_a_formula_does_not_hold(self):
        self.assertEqual(values("wind_chill, heat_index", "wind_chill(20.0, 30.0)", "wind_chill(-5.0, 1.0)", "heat_index(0.0, 50.0)"),
                         [[20.0], [-5.0], [0.0]])

    def test_the_heat_index_has_no_wild_jump(self):
        """(The official method goes over to another formula near 80 F, and drops by almost 1 degree there in very dry air.)"""
        got = [x for (x,) in values("heat_index", *(f"heat_index({t / 4}, {rh})" for rh in (5.0, 40.0, 95.0) for t in range(100, 180)))]
        for k in range(3):
            row = got[80 * k:80 * k + 80]
            self.assertTrue(all(-1.0 < b - a < 2.5 for a, b in zip(row, row[1:])), row)

    def test_moist_air_is_lighter(self):
        (dry, moist, tv), = values("air_density, virtual_temperature", "air_density(15.0, -80.0, 1013.25), air_density(15.0, 15.0, 1013.25), virtual_temperature(15.0, 15.0, 1013.25)")
        self.assertAlmostEqual(dry, 1.225, 4)                 # the standard atmosphere at sea level
        self.assertLess(moist, dry)
        self.assertGreater(tv, 15.0)

    def test_sea_level_pressure_in_the_standard_atmosphere(self):
        self.close("sea_level_pressure", "sea_level_pressure(954.61, 500.0, 11.75)", 1013.25, 0.02)
        self.close("sea_level_pressure", "sea_level_pressure(1001.5, 0.0, 20.0)", 1001.5, 1e-9)

    def test_wind_directions(self):
        rows = values("wind_direction, wind_speed", "wind_direction(0.0, -5.0)", "wind_direction(-5.0, 0.0)", "wind_direction(0.0, 5.0)", "wind_direction(5.0, 0.0)",
                      "wind_direction(0.0, 0.0)", "wind_speed(3.0, 4.0)")
        self.assertEqual([x for (x,) in rows], [360.0, 90.0, 180.0, 270.0, 0.0, 5.0])
        for d in range(10, 361, 50):
            self.close("wind_direction, wind_u, wind_v", f"wind_direction(wind_u(12.0, {d}.0), wind_v(12.0, {d}.0))", d, 1e-9)

    def test_units_go_there_and_back(self):
        self.assertEqual(values("to_fahrenheit, from_fahrenheit", "to_fahrenheit(100.0), from_fahrenheit(-40.0)"), [[212.0, -40.0]])
        for unit, knots in (("mph", 1.150779448), ("ms", 0.514444444), ("inhg", 0.029529983)):
            self.close(f"to_{unit}", f"to_{unit}(1.0)", knots, 1e-8)
            self.close(f"to_{unit}, from_{unit}", f"from_{unit}(to_{unit}(37.0))", 37.0, 1e-9)

    def test_whole_arrays(self):
        self.assertEqual(run_bor("program t\n  use weather: wind_chill\n  println(wind_chill([15.0, 20.0], 10.0))\nend program\n"), ["[15.0, 20.0]"])


class Finding(unittest.TestCase):
    def boreas(self, files, *args, text=None):
        with tempfile.TemporaryDirectory() as d:
            for name, body in files.items():
                with open(os.path.join(d, name), "w") as f:
                    f.write(body)
            r = subprocess.run([sys.executable, "-m", "boreas", *args], cwd=d, input=text, capture_output=True, text=True,
                               env={**os.environ, "PYTHONPATH": ROOT})
            return r.returncode, r.stdout, r.stderr

    MAIN = "program t\n  use weather: dewpoint\n  println(nint(dewpoint(20.0, 50.0)))\nend program\n"
    OWN = "module weather\n  public function dewpoint(real :: t, real :: rh) -> real\n    return 77.0\n  end function\nend module\n"

    def test_a_program_finds_it(self):
        self.assertEqual(self.boreas({"main.bor": self.MAIN}, "main.bor"), (0, "9\n", ""))

    def test_a_file_beside_the_program_comes_first(self):
        self.assertEqual(self.boreas({"main.bor": self.MAIN, "weather.bor": self.OWN}, "main.bor"), (0, "77\n", ""))

    def test_a_program_called_weather(self):
        self.assertEqual(self.boreas({"weather.bor": self.MAIN}, "weather.bor"), (0, "9\n", ""))
        self.assertEqual(self.boreas({"weather.bor": self.MAIN}, "check", "weather.bor"), (0, "", ""))

    def test_a_program_beside_it_does_not_hide_it(self):
        other = "! module weather is what this one uses\nprogram weather\n  println(1)\nend program\n"
        for text in (other, "program t\n  this has mistakes (\n"):
            self.assertEqual(self.boreas({"main.bor": self.MAIN, "weather.bor": text}, "main.bor"), (0, "9\n", ""))
            self.assertEqual(self.boreas({"main.bor": self.MAIN, "weather.bor": text}, "check", "main.bor"), (0, "", ""))
        # with a module of that name in it too, the file is meant, and has to be put right
        code, _, err = self.boreas({"main.bor": self.MAIN, "weather.bor": self.OWN + self.MAIN}, "main.bor")
        self.assertEqual(code, 1)
        self.assertIn("weather.bor holds a program; a file that other files use holds one module, 'weather', and nothing else", err)
        code, _, err = self.boreas({"main.bor": self.MAIN, "weather.bor": self.OWN.replace("module weather", "module other")}, "main.bor")
        self.assertIn("the module in weather.bor is called 'other'", err)

    def test_the_programs_own_module_comes_first(self):
        self.assertEqual(self.boreas({"main.bor": self.OWN + self.MAIN}, "main.bor"), (0, "77\n", ""))

    def test_a_module_beside_the_program_can_use_it(self):
        other = "module report\n  use weather: to_mph\n  public function f() -> real\n    return to_mph(100.0)\n  end function\nend module\n"
        self.assertEqual(self.boreas({"main.bor": "program t\n  use report: f\n  println(nint(f()))\nend program\n", "report.bor": other}, "main.bor"), (0, "115\n", ""))

    def test_a_text_that_is_not_saved(self):
        self.assertEqual(self.boreas({}, "check", "-", text=self.MAIN), (0, "", ""))

    def test_mistakes(self):
        code, _, err = self.boreas({"main.bor": self.MAIN.replace("50.0", "0.0")}, "main.bor")
        self.assertEqual(code, 1)
        self.assertIn("weather.bor, line", err)
        self.assertIn("log(0.0) has no real answer", err)
        with self.assertRaises(LangError) as e:
            run_bor("program t\n  use weather: gravity\nend program\n")
        self.assertIn("'gravity' is private to module 'weather'", str(e.exception))
        with self.assertRaises(LangError) as e:
            run_bor("program t\n  use climate: x\nend program\n")
        self.assertIn("no module named 'climate'", str(e.exception))

    def test_each_one_checks_clean(self):
        self.assertEqual(shipped(), {"dates.bor", "netcdf.bor", "plot.bor", "plot_outlines.bor", "weather.bor"})
        for name in shipped():
            self.assertEqual(self.boreas({}, "check", os.path.join(SHIPPED, name)), (0, "", ""), name)


if __name__ == "__main__":
    unittest.main()
