"""read_bytes, and the netcdf module that comes with Boreas: files of every shape, written here byte by byte, and read back."""
import math, os, struct, subprocess, sys, tempfile, unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
TYPES = {"b": (1, 1), "c": (2, 1), "h": (3, 2), "i": (4, 4), "f": (5, 4), "d": (6, 8)}


def run(body, files=(), use="netcdf: dataset, open_dataset"):
    """(exit code, the lines it printed, what it said was wrong) of a program beside these files: {name: bytes}."""
    source = "program t\n" + (f"  use {use}\n" if use else "") + "".join(f"  {b}\n" for b in body.strip().splitlines()) + "end program\n"
    with tempfile.TemporaryDirectory() as d:
        for name, data in {**dict(files), "main.bor": source.encode()}.items():
            with open(os.path.join(d, name), "wb") as f:
                f.write(data)
        r = subprocess.run([sys.executable, "-m", "boreas", "main.bor"], cwd=d, capture_output=True, text=True, env={**os.environ, "PYTHONPATH": ROOT})
        return r.returncode, r.stdout.splitlines(), r.stderr


def netcdf(dims, variables, attributes=(), version=1, records=0):
    """The bytes of a NetCDF file. dims: {name: length, None for the one that grows}; variables: {name: (type, dims, values, attributes)}, the
    values in the order of the file; attributes: {name: text or (type, numbers)}."""
    number = lambda n: struct.pack(">i", n)
    fill = lambda b: b + b"\0" * (-len(b) % 4)
    word = lambda s: number(len(s.encode())) + fill(s.encode())
    counted = lambda tag, things: (number(tag) + number(len(things)) if things else bytes(8)) + b"".join(things)

    def attribute(name, value):
        kind, values = ("c", value.encode()) if isinstance(value, str) else value
        raw = values if kind == "c" else struct.pack(f">{len(values)}{kind}", *values)
        return word(name) + number(TYPES[kind][0]) + number(len(values)) + fill(raw)

    names = list(dims)
    grows = {n: bool(v[1]) and dims[v[1][0]] is None for n, v in variables.items()}
    one = {n: TYPES[v[0]][1] * math.prod(dims[d] for d in v[1] if dims[d] is not None) for n, v in variables.items()}       # bytes (of a record)
    alone = sum(grows.values()) == 1
    room = {n: size if alone and grows[n] else size + -size % 4 for n, size in one.items()}

    def header(begins):
        entries = [word(n) + number(len(v[1])) + b"".join(number(names.index(d)) for d in v[1]) + counted(12, [attribute(*a) for a in dict(v[3]).items()])
                   + number(TYPES[v[0]][0]) + number(one[n] + -one[n] % 4) + struct.pack(">q" if version == 2 else ">i", begins[n]) for n, v in variables.items()]
        return b"CDF" + bytes([version]) + number(records) + counted(10, [word(n) + number(dims[n] or 0) for n in names]) \
            + counted(12, [attribute(*a) for a in dict(attributes).items()]) + counted(11, entries)

    at, begins = len(header(dict.fromkeys(variables, 0))), {}
    for n in sorted(variables, key=lambda n: grows[n]):                          # the ones with records come last, and take turns
        begins[n] = at
        at += room[n]
    raw = {n: v[2] if v[0] == "c" else struct.pack(f">{len(v[2])}{v[0]}", *v[2]) for n, v in variables.items()}
    out = header(begins) + b"".join(raw[n].ljust(room[n], b"\0") for n in variables if not grows[n])
    return out + b"".join(raw[n][r * one[n]:(r + 1) * one[n]].ljust(room[n], b"\0") for r in range(records) for n in variables if grows[n])


def numbers(line):
    return [float(x) for x in line.strip("[]").replace(",", " ").split()]


FORECAST = netcdf({"time": None, "height": 2, "lat": 3, "lon": 4}, {
    "lat": ("f", ["lat"], [50.0, 40.0, 30.0], {"units": "degrees_north"}),
    "lon": ("d", ["lon"], [250.0, 260.0, 270.0, 280.0], {"units": "degrees_east"}),
    "height": ("i", ["height"], [2, 80], {"units": "m"}),
    "time": ("d", ["time"], [0.0, 6.0, 12.0], {"units": "hours since 2026-12-30"}),
    "temp": ("f", ["time", "height", "lat", "lon"], [t * 1000 + h * 100 + j * 10 + i + 0.5 for t in range(3) for h in range(2) for j in range(3) for i in range(4)],
             {"units": "K", "long_name": "Temperature"}),
    "rain": ("h", ["time", "lat", "lon"], [t * 100 + j * 10 + i for t in range(3) for j in range(3) for i in range(4)],
             {"scale_factor": ("d", [0.5]), "add_offset": ("d", [10.0]), "_FillValue": ("h", [112])}),
    "flag": ("b", ["time"], [1, -2, 3], {}),
    "note": ("c", ["lon"], b"abcd", {}),
}, {"title": "Vorhersage f\u00fcr morgen", "version": ("i", [3])}, records=3)


class Reading(unittest.TestCase):
    def read(self, body, data=FORECAST):
        code, out, err = run('dataset :: d = open_dataset("a.nc")\n' + body, {"a.nc": data})
        self.assertEqual((code, err), (0, ""), out)
        return out

    def test_a_file_with_records(self):
        out = self.read('println(d.values("lat"))\nprintln(d.values("lon"))\nprintln(d.values("time"))\nprintln(d.values("flag"))\n'
                        'println(flatten(d.grid("temp", {"height": 2, "time": 3})))\n'
                        'println(shape(d.grid("temp", {"height": 2, "time": 3})))\n'
                        'println(d.series("temp", {"height": 2, "lat": 1, "lon": 4}))\nprintln(flatten(d.grid("temp", {"lat": 2, "lon": 1})))\n'
                        'println(flatten(d.grid("rain", {"time": 2})))\nprintln(flatten(d.grid("temp", {"time": 2, "lat": 3})))')
        temp = lambda t, h, j, i: t * 1000 + h * 100 + j * 10 + i + 0.5
        self.assertEqual([numbers(x) for x in out[:8]], [
            [50, 40, 30], [250, 260, 270, 280], [0, 6, 12], [1, -2, 3], [temp(2, 1, j, i) for j in range(3) for i in range(4)], [4, 3],
            [temp(t, 1, 0, 3) for t in range(3)], [temp(t, h, 1, 0) for t in range(3) for h in range(2)]])
        self.assertEqual(out[8].replace("NaN", "-1").strip("[]").split(", "),
                         [str(-1 if n == 112 else 10 + 0.5 * n) for n in (100 + j * 10 + i for j in range(3) for i in range(4))])
        self.assertEqual(numbers(out[9]), [temp(1, h, 2, i) for h in range(2) for i in range(4)])

    def test_what_it_says(self):
        out = self.read('println(d.units("temp"), "|", d.units("flag"), "|", d.attribute_of("", "title"), "|", d.attribute_of("", "version"), "|", d.attribute_of("rain", "scale_factor"))\n'
                        'println(d.length("lat"), d.length("time"))\nprintln(join(d.names(), " "))\ncall d.show()')
        self.assertEqual(out[0].split("|"), ["K ", "  ", " Vorhersage f?r morgen ", " 3.0 ", " 0.5"])
        self.assertEqual(out[1:3], ["3 3", "lat lon height time temp rain flag note"])
        self.assertEqual("\n".join(out[3:]), """\
a.nc
dimensions:
  time: 3 (0.0, 6.0, 12.0 hours since 2026-12-30)
  height: 2 (2.0, 80.0 m)
  lat: 3 (50.0, 40.0, 30.0 degrees_north)
  lon: 4 (250.0, 260.0, 270.0, 280.0 degrees_east)
variables:
  lat(lat 3), in degrees_north
  lon(lon 4), in degrees_east
  height(height 2), in m
  time(time 3), in hours since 2026-12-30
  temp(lon 4, lat 3, height 2, time 3), in K: Temperature
  rain(lon 4, lat 3, time 3)
  flag(time 3)
  note(lon 4)""")

    def test_numbers_of_every_kind(self):
        floats = [0.0, -0.0, 1.0, -1.5, 3.4028234663852886e38, 1.401298464324817e-45, -1.1754942106924411e-38, 1.1754943508222875e-38, math.pi, math.inf, -math.inf, math.nan]
        doubles = [0.0, -0.0, 0.1, -1.7976931348623157e308, 5e-324, -2.225073858507201e-308, 2.2250738585072014e-308, math.pi, math.inf, -math.inf, math.nan]
        whole = {"b": [0, 1, -1, 127, -128], "h": [0, -1, 32767, -32768, 258], "i": [0, -1, 2147483647, -2147483648, 16909060]}
        sizes = {"b": 5, "f": 12, "d": 11}
        out = self.read("\n".join(f'println(d.values("{k}"))' for k in "bhifd"), netcdf(sizes, {
            **{k: (k, ["b"], v, {}) for k, v in whole.items()}, "f": ("f", ["f"], floats, {}), "d": ("d", ["d"], doubles, {})}))
        got = [[float(x) for x in line.strip("[]").split(", ")] for line in out]
        self.assertEqual(got[:3], [[float(x) for x in v] for v in whole.values()])
        for g, want in zip(got[3:], ([struct.unpack(">f", struct.pack(">f", x))[0] for x in floats], doubles)):
            self.assertEqual([repr(x) for x in g], [repr(x) for x in want])

    def test_missing_and_packed(self):
        out = self.read("\n".join(f'println(d.values("{n}"))' for n in ("a", "b", "c", "e", "g", "k")), netcdf({"x": 3}, {
            "a": ("f", ["x"], [1.0, 9.969209968386869e36, 3.0], {}),                                  # what the format itself puts there
            "b": ("f", ["x"], [1.0, -999.0, 1e20], {"missing_value": ("f", [-999.0]), "_FillValue": ("f", [1e20])}),
            "c": ("h", ["x"], [-32767, 0, 7], {}), "e": ("b", ["x"], [-1, 0, 5], {"_Unsigned": "true", "scale_factor": ("f", [2.0])}),
            "g": ("i", ["x"], [-2147483647, 1, 2], {"_FillValue": ("i", [2])}), "k": ("h", ["x"], [-2, 1, 2], {"add_offset": ("f", [273.0])})}))
        self.assertEqual(out, ["[1.0, NaN, 3.0]", "[1.0, NaN, NaN]", "[NaN, 0.0, 7.0]", "[510.0, 0.0, 10.0]", "[-2147483647.0, 1.0, NaN]", "[271.0, 274.0, 275.0]"])

    def test_the_only_variable_with_records_is_not_filled_up(self):
        for version in (1, 2):
            data = netcdf({"t": None, "x": 3}, {"x": ("d", ["x"], [1.0, 2.0, 3.0], {}), "v": ("h", ["t", "x"], list(range(15)), {})}, version=version, records=5)
            with self.subTest(version):
                self.assertEqual(self.read('println(flatten(d.grid("v", {})))\nprintln(d.series("v", {"x": 2}))', data),
                                 [str([float(i) for i in range(15)]), "[1.0, 4.0, 7.0, 10.0, 13.0]"])

    def test_dimensions_of_length_one(self):
        data = netcdf({"t": 1, "y": 1, "x": 3}, {"v": ("i", ["t", "y", "x"], [1, 2, 3], {}), "one": ("d", [], [4.5], {})})
        self.assertEqual(self.read('println(d.values("v"), shape(d.grid("v", {})), d.values("one"))\nprintln(shape(d.grid("v", {"y": 1})))', data),
                         ["[1.0, 2.0, 3.0] [3, 1] [4.5]", "[3, 1]"])

    def test_a_large_grid(self):
        n = 400
        data = netcdf({"y": n, "x": n}, {"v": ("f", ["y", "x"], [float(i) for i in range(n * n)], {})})
        self.assertEqual(self.read('real[400, 400] :: g = d.grid("v", {})\nprintln(g[1, 1], g[400, 1], g[1, 2], g[400, 400], sum(g))', data),
                         [f"0.0 399.0 400.0 {n * n - 1}.0 {n * n * (n * n - 1) / 2}"])


    def test_the_example(self):
        """examples/forecast.bor, with a small file of the same names as the real one."""
        wind = ["time", "height_above_ground2", "latitude", "longitude"]
        data = netcdf({"time": 1, "latitude": 3, "longitude": 4, "height_above_ground2": 2, "height_above_ground3": 2}, {
            "time": ("d", ["time"], [735.0], {"units": "Hour since 2026-11-30T00:00:00Z", "calendar": "proleptic_gregorian"}),
            "latitude": ("f", ["latitude"], [50.0, 40.0, 30.0], {}), "longitude": ("f", ["longitude"], [240.0, 255.0, 270.0, 285.0], {}),
            "Temperature_height_above_ground": ("f", ["time", "height_above_ground3", "latitude", "longitude"], [260.0 + i for i in range(24)], {}),
            "Pressure_reduced_to_MSL_msl": ("f", ["time", "latitude", "longitude"], [100000.0 + 200 * i for i in range(12)], {}),
            "u-component_of_wind_height_above_ground": ("f", wind, [5.0] * 24, {}), "v-component_of_wind_height_above_ground": ("f", wind, [5.0] * 24, {})})
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "gfs.nc"), "wb") as f:
                f.write(data)
            r = subprocess.run([sys.executable, "-m", "boreas", os.path.join(ROOT, "examples", "forecast.bor")], cwd=d, capture_output=True, text=True,
                               env={**os.environ, "PYTHONPATH": ROOT})
            self.assertEqual((r.returncode, r.stdout.splitlines()[-1:], r.stderr), (0, ["wrote forecast.svg"], ""))
            with open(os.path.join(d, "forecast.svg")) as f:
                picture = f.read()
            self.assertIn("Wind (knots)", picture)
            self.assertIn("GFS forecast for 2026-12-30 15:00 UTC", picture)


class Mistakes(unittest.TestCase):
    def test_wrong_questions(self):
        cases = (('println(d.values("wind"))', "'a.nc' has no variable 'wind'; it has lat, lon, height, time, temp, rain, flag, note"),
                 ('println(d.grid("temp", {"time": 1}))', "'temp' has more than two dimensions: temp(lon 4, lat 3, height 2, time 3); choose a place in the others, "
                                                          'for example grid("temp", {"height": 1})'),
                 ('println(d.values("rain"))', "'rain' has more than one dimension: rain(lon 4, lat 3, time 3); choose a place in the others, for example "
                                               'series("rain", {"lat": 1, "time": 1})'),
                 ('println(d.grid("temp", {"time": 4, "height": 1}))', "'time' goes from 1 to 3, so there is no place 4"),
                 ('println(d.grid("rain", {"height": 1}))', "'rain' has no dimension 'height': it is rain(lon 4, lat 3, time 3)"),
                 ('println(d.grid("lat", {}))', "'lat' has no two dimensions left for a grid: (lat 3); series() gives its values"),
                 ('println(d.values("note"))', "'note' holds text, not numbers"),
                 ('println(d.length("depth"))', "a.nc has no dimension 'depth'; it has time, height, lat, lon"))
        body = 'dataset :: d = open_dataset("a.nc")\nstring :: which = argument(1)\n'
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "a.nc"), "wb") as f:
                f.write(FORECAST)
            with open(os.path.join(d, "main.bor"), "w") as f:
                f.write("program t\nuse netcdf: dataset, open_dataset\n" + body + "".join(f'if which == "{i}" then\n{c}\nend if\n' for i, (c, _) in enumerate(cases)) + "end program\n")
            for i, (_, want) in enumerate(cases):
                with self.subTest(want):
                    r = subprocess.run([sys.executable, "-m", "boreas", "main.bor", str(i)], cwd=d, capture_output=True, text=True, env={**os.environ, "PYTHONPATH": ROOT})
                    self.assertEqual((r.returncode, r.stdout, r.stderr), (1, f"netcdf: {want}\n", ""))

    def test_files_that_cannot_be_read(self):
        files = {"four.nc": (b"\x89HDF\r\n\x1a\n" + bytes(50), "NetCDF-4 file"), "grib.nc": (b"GRIB" + bytes(50), "GRIB file"), "text.nc": (b"hello world", "is not a NetCDF file"),
                 "empty.nc": (b"", "is not a NetCDF file"), "five.nc": (b"CDF\x05" + bytes(50), "version 5"), "none.nc": (None, "cannot open 'none.nc'"),
                 "header.nc": (FORECAST[:300], "'header.nc' ends too early or is damaged"), "values.nc": (FORECAST[:-100], "'values.nc' ends too early or is damaged"),
                 "many.nc": (FORECAST[:12] + b"\x7f\xff\xff\xff" + FORECAST[16:], "'many.nc' ends too early or is damaged"),       # 2 billion dimensions
                 "open.nc": (FORECAST[:4] + b"\xff" * 4 + FORECAST[8:], "how many records")}
        with tempfile.TemporaryDirectory() as d:
            for name, (data, _) in files.items():
                if data is not None:
                    with open(os.path.join(d, name), "wb") as f:
                        f.write(data)
            with open(os.path.join(d, "main.bor"), "w") as f:
                f.write('program t\nuse netcdf: dataset, open_dataset\ndataset :: d = open_dataset(argument(1))\nprintln(d.values("flag"))\nend program\n')
            for name, (_, want) in files.items():
                with self.subTest(name):
                    r = subprocess.run([sys.executable, "-m", "boreas", "main.bor", name], cwd=d, capture_output=True, text=True, env={**os.environ, "PYTHONPATH": ROOT})
                    self.assertEqual((r.returncode, r.stderr), (1, ""))
                    self.assertIn(want, r.stdout)


class Bytes(unittest.TestCase):
    def test_read_bytes(self):
        code, out, err = run('file :: f = open("a.bin", "read")\nprintln(read_line(f))\nprintln(read_bytes(f, 1, 4), read_bytes(f, 7, 3))\nprintln(read_line(f))\n'
                             'println(read_bytes(f, 8, 100), size(read_bytes(f, 11, 5)), size(read_bytes(f, 99, 5)), size(read_bytes(f, 1, 0)))\nint8 :: n = 2\nprintln(read_bytes(f, n, n))',
                             {"a.bin": b"ab\ncd\n\x00\x80\xff\r"}, None)
        self.assertEqual((code, out, err), (0, ["ab", "[97, 98, 10, 99] [0, 128, 255]", "cd", "[128, 255, 13] 0 0 0", "[98, 10]"], ""))

    def test_mistakes_while_it_runs(self):
        for call, want in (("read_bytes(f, 0, 1)", "the first byte of a file is at 1, got 0"), ("read_bytes(f, 1, -1)", "must not be negative, got -1"),
                           ("read_bytes(g, 1, 1)", "needs a file that is open for reading")):
            with self.subTest(call):
                code, _, err = run(f'file :: f = open("a.bin", "read")\nfile :: g = open("b.bin", "write")\nprintln({call}, f, g)', {"a.bin": b"abc"}, None)
                self.assertEqual(code, 1)
                self.assertIn(want, err)

    def test_mistakes_before_it_runs(self):
        for call, want in (("read_bytes(5, 1, 2)", "needs a file that is open for reading, got int"), ("read_bytes(f, 3)", "read_bytes(f, 1, 100), got 2 arguments"),
                           ('read_bytes(f, "a", 2)', "needs the place of the first byte as a whole number, got string"),
                           ("read_bytes(f, 1, 2.0)", "needs the number of bytes as a whole number, got real"), ("read_bytes(f, 1, [2])", "got an array")):
            with self.subTest(call):
                code, out, err = run(f'println("started")\nfile :: f = open("a.bin", "read")\nprintln({call}, f)', {"a.bin": b"abc"}, None)
                self.assertEqual((code, out), (1, []))
                self.assertIn(want, err)

    def test_a_programs_own_read_bytes(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "main.bor"), "w") as f:
                f.write("function read_bytes(int :: n) -> int\n  return 2 * n\nend function\nprogram t\n  println(read_bytes(4))\nend program\n")
            r = subprocess.run([sys.executable, "-m", "boreas", "main.bor"], cwd=d, capture_output=True, text=True, env={**os.environ, "PYTHONPATH": ROOT})
            self.assertEqual((r.returncode, r.stdout), (0, "8\n"), r.stderr)


if __name__ == "__main__":
    unittest.main()
