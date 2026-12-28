"""Check the compiler on every combination of a kind of value and a place it can be used.

    python3 tools/compile_grid.py                  run them all (about 13,000 programs; several minutes)
    python3 tools/compile_grid.py recarr. .modvar. run only the cases whose names contain one of these
    python3 tools/compile_grid.py --show NAME      print one case's program

A case is named kind.place.source[.loop]. Each program the compiler accepts is built with the address and undefined-behaviour
sanitizers and run beside its ordinary build. Bugs (exit code 1): DIFF (output, error text or exit code differ), BROKEN (the
compiler crashed, or wrote C that does not compile), SAN (a sanitizer complained). Not bugs: same, refused (the compiler
does not take it yet), invalid (the generator wrote a program the parser or checker rejects). compile_oracle.py covers the programs the tests run; this covers places they do not."""
import collections, os, re, subprocess, sys, tempfile
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)
from boreas.cgen import c_flags  # noqa: E402
LONG = '"a considerably longer piece of text, to move the buffer"'

class K:
    def __init__(s, name, T, defs, lit, lit2, long, mutate, show="{}", elem=None, optional=False, alloc=False, array=False):
        s.__dict__.update(locals()); del s.__dict__["s"]
    def decl(s, n, init=None):
        pre = "allocatable " if s.alloc else ""
        sep = f"\n{n} = " if s.alloc else " = "
        return f"{pre}{s.T} :: {n}" + (f"{sep}{init}" if init is not None else "")

RT = 'struct rt\n  string :: s = "d"\n  int :: n = 0\nend struct\n'
IF = 'interface shown\n  function show(self) -> string\nend interface\nstruct ci is shown\n  string :: s = "d"\n  function show(self) -> string\n    return self.s\n  end function\nend struct\n'
KINDS = [
 K("text", "string", "", '"a"', '"bb"', LONG, "{} = " + LONG),
 K("rec", "rt", RT, 'rt("a", 1)', 'rt("bb", 2)', f'rt({LONG}, 3)', "{}.s = " + LONG),
 K("recmap", "rm", 'struct rm\n  map[string, int] :: m\n  string :: s = "d"\nend struct\n', 'rm({"a": 1}, "q")', 'rm({"b": 2}, "r")', f'rm({{{LONG}: 3}}, {LONG})', '{}.m["zz"] = 9'),
 K("recarr", "rt[2]", RT, '[rt("a", 1), rt("b", 2)]', '[rt("c", 3), rt("d", 4)]', f'[rt({LONG}, 5), rt("e", 6)]', "{}[1].s = " + LONG, array=True, elem="rt"),
 K("recalloc", "rt[]", RT, '[rt("a", 1), rt("b", 2)]', '[rt("c", 3), rt("d", 4)]', f'[rt({LONG}, 5), rt("e", 6)]', "{}[1].s = " + LONG, array=True, elem="rt", alloc=True),
 K("ifacealloc", "shown[]", IF, '[ci("a"), ci("b")]', '[ci("c"), ci("d")]', f'[ci({LONG}), ci("e")]', "{}[1] = ci(" + LONG + ")", array=True, elem="shown", alloc=True),
 K("mapss", "map[string, string]", "", '{"k": "v"}', '{"j": "w", "k": "u"}', f'{{"k": {LONG}}}', '{}["zz"] = ' + LONG),
 K("mapsi", "map[string, int]", "", '{"k": 1}', '{"j": 2, "k": 3}', f'{{{LONG}: 4}}', '{}[' + LONG + '] = 9'),
 K("mapsa", "map[string, int[]]", "", '{"k": [1]}', '{"j": [2, 3]}', f'{{"k": [4, 5, 6]}}', '{}["zz"] = [7, 8]'),
 K("set", "set[string]", "", '{"a"}', '{"b", "c"}', f'{{{LONG}}}', 'call add(@{}, ' + LONG + ')'),
 K("setmap", "map[string, set[string]]", "", '{"k": {"a"}}', '{"j": {"b"}}', f'{{"k": {{{LONG}}}}}', '{}["zz"] = {' + LONG + '}'),
 K("textarr", "string[2]", "", '["a", "b"]', '["cc", "d"]', f'[{LONG}, "e"]', "{}[1] = " + LONG, array=True, elem="string"),
 K("textalloc", "string[]", "", '["a", "b"]', '["cc", "d"]', f'[{LONG}, "e"]', "{}[1] = " + LONG, array=True, elem="string", alloc=True),
 K("intarr", "int[2]", "", '[1, 2]', '[3, 4]', '[5, 6]', "{}[1] = 99", array=True, elem="int"),
 K("realalloc", "real[]", "", '[1.5, 2.5]', '[3.5, 4.5]', '[5.5, 6.5]', "{}[1] = 99.0", array=True, elem="real", alloc=True),
 K("optstr", "string?", "", '"a"', '"bb"', LONG, "{} = " + LONG, optional=True),
 K("optrec", "rt?", RT, 'rt("a", 1)', 'rt("bb", 2)', f'rt({LONG}, 3)', "{} = rt(" + LONG + ", 8)", optional=True),
 K("optint", "int?", "", '1', '2', '3', "{} = 99", optional=True),
 K("optreal", "real?", "", '1.5', '2.5', '3.5', "{} = 99.5", optional=True),
 K("iface", "shown", IF, 'ci("a")', 'ci("bb")', f'ci({LONG})', "{} = ci(" + LONG + ")", show="{}.show()"),
 K("cplx", "complex", "", 'cmplx(1.0, 2.0)', 'cmplx(3.0, 4.0)', 'cmplx(5.0, 6.0)', "{} = cmplx(9.0, 9.0)"),
 K("i32", "int32", "", '1', '2', '3', "{} = 99"),
 K("i8", "int8", "", '1', '2', '3', "{} = 99"),
 K("i16", "int16", "", '300', '2', '3', "{} = 99"),
 K("i8arr", "int8[2]", "", '[1, 2]', '[3, 4]', '[5, 6]', "{}[1] = 99", array=True, elem="int8"),
 K("i16alloc", "int16[]", "", '[300, 2]', '[3, 4]', '[5, 6]', "{}[1] = 99", array=True, elem="int16", alloc=True),
 K("r32", "real32", "", '1.5', '2.5', '3.5', "{} = 99.5"),
 K("logarr", "logical[2]", "", '[true, false]', '[false, false]', '[true, true]', "{}[1] = false", array=True, elem="logical"),
]

def sources(k):
    out = {"var": "x", "temp": "mk()", "lit": k.lit, "long": k.long, "self": "v", "fld": "h.f", "other": "y"}
    if k.optional:
        out.update(absent="z", null="null", mkabsent="mkz()")
    if k.name in ("text", "optstr"):
        out.update(concat="x + " + LONG, coalesce='z ?? x' if k.optional else None, upper="upper(x)", elem='xs[1]', mapget='mm["k"]', get='get(mm, "k")')
    if k.name in ("rec", "iface", "text"):
        out["elem"] = "xs[1]"
    if k.array:
        out.update(rev="[x[2], x[1]]", selfrev="[v[2], v[1]]")
    if k.optional:
        out["coalesce"] = "z ?? x"
    return {a: b for a, b in out.items() if b is not None}

def sinks(k):
    T, d, s = k.T, k.decl, (lambda v: k.show.format(v))
    base = T[:T.index("[")] if k.array else T
    after = f"println({s('v')})\n{k.mutate.replace('{}', 'x')}\nprintln({s('v')})\nprintln({s('x')})"
    S = {
     "init": (d("v", "{src}") + "\n" + after, "", False),
     "assign": (d("v") + "\nv = {fill}\n@@v = {src}\n" + after, "", True),
     "assign_first": (d("v") + "\n@@v = {src}\n" + after, "", True),
     "mutdest": (d("v", "{src}") + f"\n{k.mutate.replace('{}', 'v')}\nprintln({s('v')})\nprintln({s('x')})", "", False),
     "field": (f"holder :: g\n@@g.f = {{src}}\n{k.mutate.replace('{}', 'x')}\nprintln({s('g.f')})", "holder", True),
     "ctor": (f"holder :: g\n@@g = holder({{src}})\n{k.mutate.replace('{}', 'x')}\nprintln({s('g.f')})", "holder", True),
     "ret": (d("v", "{fill}") + "\n@@v = ident({src})\n" + after, "ident", True),
     "retprint": (f"println({s('ident({src})')})", "ident", True),
     "retlocal": (d("v", "{fill}") + "\n@@v = viaLocal({src})\n" + after, "local", True),
     "inarg": ("call take({src})", "take", True),
     "inalias": ("call both(@x, {src})\nprintln(" + s("x") + ")", "both", True),
     "inout": (d("v", "{src}") + "\ncall change(@v)\nprintln(" + s("v") + ")\nprintln(" + s("x") + ")", "change", False),
     "out": (d("v", "{fill}") + "\n@@call give(@v, {src})\n" + after, "give", True),
     "print": ("println({src})", "", True),
     "eq": ("println({src} == y)", "", True),
     "ne": ("println({src} /= y)", "", True),
     "lt": ("println({src} < y)", "", True),
     "add": ("println({src} + y)", "", True),
     "neg": ("println(-{src})", "", True),
     "coal": ("println({src} ?? y)", "", True),
     "size": ("println(size({src}))", "", True),
     "merge": (d("v", "{fill}") + "\n@@v = merge({src}, y, true)\n" + after, "", True),
     "max": ("println(max({src}, y))", "", True),
     "len": ("println(len({src}))", "", True),
     "present": ("println(present({src}))", "", True),
     "join": ('println(join({src}, "+"))', "", True),
     "item": ("println([{src}, y])", "", True),
     "stop": ("stop {src}", "", True),
     "select": ('select case ({src})\ncase ("a")\n  println("A")\ncase default\n  println("other")\nend select', "", True),
     "cond": ('if {src} == y then\n  println("eq")\nelse\n  println("ne")\nend if', "", True),
    }
    if k.optional:
        S["plain"] = (f"{k.T[:-1]} :: p = {{fill}}\n@@p = {{src}}\nprintln(p)", "", True)
        S["plaininit"] = (f"{k.T[:-1]} :: p = {{src}}\nprintln(p)", "", False)
        S["plainarg"] = ("call plain({src})", "plain", True)
        S["plainret"] = ("println(unopt({src}))", "unopt", True)
        S["ifpresent"] = ('if present({src}) then\n  println({src})\nelse\n  println("none")\nend if', "", True)
    if not k.array:
        S.update(arrstore=(f"{base}[2] :: arr\narr[1] = x\narr[2] = y\n@@arr[1] = {{src}}\n{k.mutate.replace('{}', 'x')}\nprintln(arr)", "", True),
                 arrfill=(f"{base}[2] :: arr = {{src}}\n{k.mutate.replace('{}', 'x')}\nprintln(arr)", "", False),
                 arrassign=(f"{base}[2] :: arr\n@@arr = {{src}}\n{k.mutate.replace('{}', 'x')}\nprintln(arr)", "", True),
                 section=(f"{base}[3] :: arr\n@@arr[1:2] = {{src}}\n{k.mutate.replace('{}', 'x')}\nprintln(arr)", "", True),
                 mapstore=(f"map[string, {T}] :: m2\n@@m2[\"k\"] = {{src}}\n{k.mutate.replace('{}', 'x')}\nprintln(m2)", "", True),
                 where=(f"{base}[2] :: arr\narr[1] = x\narr[2] = y\nlogical[2] :: mask = [true, false]\n@@where mask then\n  arr = {{src}}\nelsewhere\n  arr = y\nend where\nprintln(arr)", "", True))
    else:
        S.update(doeach=(f"{k.elem} :: e\n@@do e in {{src}}\n  {k.mutate.replace('{}', 'x')}\n  println(e)\nend do\nprintln(x)", "", True),
                 elemget=(f"{k.elem} :: e\n@@e = {{src}}[2]\nprintln(e)", "", True),
                 elemset=(d("v", "{fill}") + f"\n@@v[1] = {{src}}[2]\n" + after, "", True),
                 section=(d("v", "{fill}") + "\n@@v[1:2] = {src}\n" + after, "", True),
                 fill=(d("v", "{fill}") + f"\n@@v = {{src}}[1]\n" + after, "", True),
                 fillinit=(d("v", "{src}[1]") + "\n" + after, "", False),
                 where=(d("v", "{fill}") + f"\nlogical[2] :: mask = [true, false]\n@@where mask then\n  v = {{src}}\nelsewhere\n  v = y\nend where\n" + after, "", True),
                 wherescalar=(d("v", "{fill}") + f"\nlogical[2] :: mask = [true, false]\n@@where mask then\n  v = {{src}}[2]\nend where\n" + after, "", True))
    S["modvar"] = (f"@@call put({{src}})\n{k.mutate.replace('{}', 'x')}\nprintln({s('mv')})", "module", True)
    return S

def defs(k, need, src):
    T = k.T
    d = k.defs
    param = lambda n, t=T, intent="": f"{intent}{t} :: {n}"
    ret = T[:T.index("[")] + "[]" if k.array else T
    ptype = ret
    if need == "module":
        pre = "allocatable " if k.alloc else ""
        mod = f"module keep\n  public {pre}{T} :: mv\n\n  public subroutine put({ptype} :: a)\n    @mv = a\n  end subroutine\nend module\n\n"
        d = "".join(("public " if l.startswith(("struct ", "interface ")) else "") + l + "\n" for l in d.split("\n") if l)
        d = (mod.replace("module keep\n", "module keep\n" + "".join("  " + l + "\n" for l in d.split("\n") if l)))
    def fn(name, expr):
        body = f"  allocatable {T} :: r\n" + ("" if expr is None else f"  r = {expr}\n") if k.alloc else f"  {T} :: r{'' if expr is None else ' = ' + expr}\n"
        return f"function {name}() -> {ret}\n{body}  return r\nend function\n"
    if "mk()" in src: d += fn("mk", k.long)
    if "mkz()" in src: d += fn("mkz", None)
    if need == "holder": d += f"struct holder\n  {T} :: f\nend struct\n"
    if need == "ident": d += f"function ident({ptype} :: a) -> {ret}\n  return a\nend function\n"
    if need == "local": d += f"function viaLocal({ptype} :: a) -> {ret}\n  {('allocatable ' if k.alloc else '')}{T} :: r\n  r = a\n  return r\nend function\n"
    if need == "take": d += f"subroutine take({ptype} :: a)\n  println({k.show.format('a')})\nend subroutine\n"
    if need == "both": d += f"subroutine both(inout {ptype} :: p, {ptype} :: a)\n  @{k.mutate.replace('{}', 'p')}\n  println({k.show.format('a')})\nend subroutine\n".replace("@call add(@p", "call add(@p")
    if need == "change": d += (f"subroutine change(inout {ptype} :: p)\n  @{k.mutate.replace('{}', 'p')}\nend subroutine\n").replace("@call add(@p", "call add(@p")
    if need == "give": d += f"subroutine give(out {ptype} :: p, {ptype} :: a)\n  @p = a\nend subroutine\n"
    if need == "plain": d += f"subroutine plain({T[:-1]} :: a)\n  println(a)\nend subroutine\n"
    if need == "unopt": d += f"function unopt({T} :: a) -> {T[:-1]}\n  return a\nend function\n"
    return d

def program(k, sinkname, srcname, loop):
    body, need, loopable = sinks(k)[sinkname]
    src = sources(k)[srcname]
    if loop and not loopable: return None
    if src == "v" and ("{fill}" not in body or sinkname in ("init", "mutdest")): return None
    body = body.replace("{src}", src).replace("{fill}", k.lit2)
    if "@@" in body:
        head, tail = body.split("@@", 1)
        if loop:
            tail = "do kk = 1, 3\n" + tail + "\nend do"
            head += "int :: kk\n"
        body = head + tail
    elif loop:
        body = "int :: kk\ndo kk = 1, 3\n" + body + "\nend do"
    pre = []
    pre += [k.decl("x"), f"x = {k.lit}", k.decl("y"), f"y = {k.lit2}"]
    words = body + " " + src
    has = lambda w: re.search(rf"(?<![\w.\"]){w}(?![\w\"])", words)
    if k.optional and has("z"): pre.append(k.decl("z"))
    if has("h"):
        pre += ["holder :: h", "h.f = x"]
        need2 = "holder"
    else: need2 = None
    if has("xs"):
        base = k.T.rstrip("?")
        pre += [f"{base}[2] :: xs", "xs[1] = x", "xs[2] = y"]
    if has("mm"): pre += ["map[string, string] :: mm", 'mm["k"] = "from the map, long enough to matter"']
    d = defs(k, need, src)
    if need2 and need != "holder": d += f"struct holder\n  {k.T} :: f\nend struct\n"
    lines = "\n".join(pre + body.split("\n"))
    ind = "".join("  " + l + "\n" for l in lines.split("\n"))
    if need == "module":
        names = ["mv", "put"] + re.findall(r"(?:struct|interface) (\w+)", k.defs)
        return d + "program t\n  use keep: " + ", ".join(names) + "\n" + ind + "end program\n"
    return d + "subroutine body()\n" + ind + "end subroutine\nprogram t\n  call body()\n  call body()\nend program\n"

def run(item):
    name, src = item
    with tempfile.TemporaryDirectory() as t:
        p = os.path.join(t, "p.bor"); open(p, "w").write(src)
        env = {**os.environ, "PYTHONPATH": ROOT}
        go = lambda a, **kw: subprocess.run(a, cwd=t, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=90, **kw)
        e = go([sys.executable, "-m", "boreas", "emit-c", p], env=env)
        if e.returncode:
            if "Traceback" in e.stderr: return name, "BROKEN", e.stderr.strip()[-400:]
            if "not supported by the compiler" in e.stderr:
                return name, "refused", e.stderr.strip().split("yet: ")[-1][:120]
            return name, "invalid", e.stderr.strip()[-200:]
        c = os.path.join(t, "p.c"); open(c, "w").write(e.stdout)
        b = go(["cc", *c_flags("cc"), "-g", "-O0", "-fsanitize=address,undefined", "-ftrivial-auto-var-init=pattern",
                "-fno-sanitize-recover=undefined", "-o", "prog", "p.c", "-lm", "-pthread"])
        if b.returncode: return name, "BROKEN", b.stderr[:400]
        r = go(["./prog"], env={**os.environ, "ASAN_OPTIONS": "detect_leaks=0"})
        if "AddressSanitizer" in r.stderr or "runtime error:" in r.stderr: return name, "SAN", r.stderr[:500]
        i = go([sys.executable, "-m", "boreas", p], env=env)
        if "Traceback" in i.stderr: return name, "BROKEN", i.stderr.strip()[-300:]
        if (r.stdout, r.stderr, r.returncode) != (i.stdout, i.stderr, i.returncode):
            return name, "DIFF", f"sanitized {r.returncode} {r.stdout[-200:]!r} {r.stderr[-200:]!r}\n    ordinary  {i.returncode} {i.stdout[-200:]!r} {i.stderr[-200:]!r}"
        return name, "same", ""

def cases():
    seen = set()
    for k in KINDS:
        for sk in sinks(k):
            for sn in sources(k):
                for loop in (False, True):
                    src = program(k, sk, sn, loop)
                    if src is None or src in seen: continue
                    seen.add(src)
                    yield f"{k.name}.{sk}.{sn}{'.loop' if loop else ''}", src

def main(args):
    every = dict(cases())
    if args[:1] == ["--show"]:
        print(every[args[1]])
        return 0
    chosen = [(n, src) for n, src in every.items() if not args or any(a in n for a in args)]
    print(len(chosen), "cases", flush=True)
    with ThreadPoolExecutor(os.cpu_count() or 4) as pool:
        results = list(pool.map(run, chosen))
    print(dict(collections.Counter(bucket for _, bucket, _ in results)))
    bugs = collections.defaultdict(list)
    for name, bucket, why in results:
        if bucket in ("DIFF", "BROKEN", "SAN"):
            bugs[bucket, ".".join(name.split(".")[:2])].append((name, why))
    for (bucket, group), found in sorted(bugs.items()):
        print(f"{bucket} {group}: {len(found)} case(s), for example {found[0][0]}\n    {found[0][1][:600]}")
    return 1 if bugs else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
