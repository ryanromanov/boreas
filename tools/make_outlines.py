"""Writes boreas/modules/plot_outlines.bor, the coasts and borders that the plot module draws behind a map.

    python3 tools/make_outlines.py FOLDER

FOLDER has these files of Natural Earth (public domain, naturalearthdata.com; as GeoJSON in github.com/nvkelso/natural-earth-vector):
ne_50m_land, ne_50m_lakes, ne_50m_admin_0_boundary_lines_land, ne_50m_admin_1_states_provinces_lines, each .geojson.

The points are thinned (none that is dropped lies further than TOLERANCE from the line) and written as text, in hundredths of a
degree. A line is: the number of its points, its first longitude and latitude (3 characters each, base 86), and then the steps to
the next points: a step is one character when it is small and two otherwise. `outlines` in the module reads this back."""
import json, math, os, sys

TOLERANCE = 0.02
SMALL = 61
LONGEST = 1000                   # hundredths of a degree in one step
SYMBOLS = [chr(c) for c in range(40, 127) if c != 92]
PARTS = (("land", "ne_50m_land", "Coasts, as closed lines."),
         ("lakes", "ne_50m_lakes", "The shores of lakes, as closed lines."),
         ("countries", "ne_50m_admin_0_boundary_lines_land", "Borders between countries."),
         ("states", "ne_50m_admin_1_states_provinces_lines", "Borders between the states or provinces of some large countries."))


def lines_of(path):
    found = []
    with open(path, encoding="utf-8") as f:
        for feature in json.load(f)["features"]:
            kind, c = feature["geometry"]["type"], feature["geometry"]["coordinates"]
            found += [c] if kind == "LineString" else c if kind in ("MultiLineString", "Polygon") else [ring for polygon in c for ring in polygon]
    return [[(p[0], p[1]) for p in line] for line in found]


def thin(p):
    """Douglas and Peucker's method."""
    keep = {0, len(p) - 1}
    work = [(0, len(p) - 1)]
    if p[0] == p[-1]:
        far = max(range(len(p)), key=lambda i: math.dist(p[i], p[0]))
        keep.add(far)
        work = [(0, far), (far, len(p) - 1)]
    while work:
        a, b = work.pop()
        (x1, y1), (x2, y2) = p[a], p[b]
        long = math.hypot(x2 - x1, y2 - y1)
        worst, at = TOLERANCE, None
        for i in range(a + 1, b):
            x, y = p[i]
            off = abs((x2 - x1) * (y1 - y) - (x1 - x) * (y2 - y1)) / long if long else math.hypot(x - x1, y - y1)
            if off > worst:
                worst, at = off, i
        if at is not None:
            keep.add(at)
            work += [(a, at), (at, b)]
    return [p[i] for i in sorted(keep)]


def whole(p):
    """In hundredths of a degree, without repeated points, and with points between those that are too far apart for one step."""
    out = []
    for x, y in p:
        q = (round(x * 100), round(y * 100))
        if out:
            (a, b), n = out[-1], 1
            n = max(math.ceil(abs(q[0] - a) / LONGEST), math.ceil(abs(q[1] - b) / LONGEST))
            out += [(round(a + (q[0] - a) * k / n), round(b + (q[1] - b) * k / n)) for k in range(1, n + 1)]
        else:
            out.append(q)
    return out


def number(n):
    return SYMBOLS[n // 7396] + SYMBOLS[n // 86 % 86] + SYMBOLS[n % 86]


def step(n):
    n = 2 * n if n >= 0 else -2 * n - 1
    if n < SMALL:
        return SYMBOLS[n]
    n -= SMALL
    return SYMBOLS[SMALL + n // 86] + SYMBOLS[n % 86]


def written(lines, closed):
    out = []
    for p in lines:
        p = whole(thin(p))
        if len(p) < (4 if closed else 2):
            continue
        out.append(number(len(p)) + number(p[0][0] + 18000) + number(p[0][1] + 9000)
                   + "".join(step(b[0] - a[0]) + step(b[1] - a[1]) for a, b in zip(p, p[1:])))
    return "".join(out)


def main(folder):
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    out = ["! Coasts and borders for the maps of the plot module. Made by tools/make_outlines.py, which says how they are written: do not edit.",
           "! Made with Natural Earth, which is in the public domain: naturalearthdata.com.", "", "module plot_outlines"]
    for name, file, what in PARTS:
        text = written(lines_of(os.path.join(folder, file + ".geojson")), name in ("land", "lakes"))
        rows = [text[i:i + 2000] for i in range(0, len(text), 2000)]
        out += [f"  ! {what}", f"  public const string[{len(rows)}] :: {name} = [ &"]
        out += [f'    "{row}"{", &" if row is not rows[-1] else "]"}' for row in rows]
        out.append("")
    out += ['''  ! The points of all lines in `rows`, one after another, in degrees; ends: the number of the last point of each line.
  public function outlines(string[] :: rows) -> (real[] :: x, real[] :: y, int[] :: ends)
    allocatable int[] :: c                       ! the characters as 0 to 85
    allocatable real[] :: x
    allocatable real[] :: y
    allocatable int[] :: ends
    int :: n = 0
    int :: lines = 0
    int :: at = 1
    int :: count_of
    string :: row
    int :: px
    int :: py
    int :: s
    int :: i
    int :: k
    do i = 1, size(rows)
      n = n + len(rows[i])
    end do
    allocate c[n]
    allocate x[n]
    allocate y[n]
    allocate ends[n]
    n = 0
    do i = 1, size(rows)
      row = rows[i]
      do k = 1, len(row)
        n = n + 1
        c[n] = iachar(row[k:k]) - 40
        if c[n] > 51 then                        ! the backslash is left out
          c[n] = c[n] - 1
        end if
      end do
    end do
    n = 0
    do while at < size(c)
      count_of = 7396 * c[at] + 86 * c[at + 1] + c[at + 2]
      px = 7396 * c[at + 3] + 86 * c[at + 4] + c[at + 5] - 18000
      py = 7396 * c[at + 6] + 86 * c[at + 7] + c[at + 8] - 9000
      at = at + 9
      n = n + 1
      x[n] = px / 100.0
      y[n] = py / 100.0
      do i = 2, count_of
        do k = 1, 2
          s = c[at]
          at = at + 1
          if s >= 61 then
            s = 61 + 86 * (s - 61) + c[at]
            at = at + 1
          end if
          if mod(s, 2) == 0 then
            s = s / 2
          else
            s = -(s + 1) / 2
          end if
          if k == 1 then
            px = px + s
          else
            py = py + s
          end if
        end do
        n = n + 1
        x[n] = px / 100.0
        y[n] = py / 100.0
      end do
      lines = lines + 1
      ends[lines] = n
    end do
    return x[1:n], y[1:n], ends[1:lines]
  end function
end module''']
    with open(os.path.join(here, "boreas", "modules", "plot_outlines.bor"), "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")


if __name__ == "__main__":
    main(sys.argv[1])
