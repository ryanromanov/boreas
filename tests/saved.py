"""What each program of the comparison tests prints (tests/expected/<test module>.json). Most answers were saved from the interpreter
Boreas started with; a new one is what the compiled program prints.

`tools/record_outputs.py` writes the files: run it after adding or changing such a test, and read the difference before committing it:
nothing else says that a new answer is right."""
import hashlib, json, math, os, re, subprocess, sys, tempfile

EXPECTED = os.path.join(os.path.dirname(os.path.abspath(__file__)), "expected")
RECORD = os.environ.get("BOREAS_RECORD")          # a directory: save what the programs print there
SAVED_ON = "darwin"                               # the system the answers were saved on
# what the system's own maths library works out: the last digit may differ on another system
LIBM = re.compile(r"\b(a?(sin|cos|tan)h?|atan2|exp|log|log10|log_gamma|gamma|erfc?|bessel_\w+)\b|\*\*")
NUMBER = re.compile(r"(?<![\w.])-?\d+\.\d+(?:[eE][-+]?\d+)?")
_files = {}


def same_output(source, got, want, system=sys.platform):
    """Is `got` what was saved? To the last character, except on another system than the one it was saved on: there the numbers a
    program with functions such as sin prints may differ in their last digits."""
    if got == want or system == SAVED_ON or not LIBM.search(source):
        return got == want
    if NUMBER.sub("#", got) != NUMBER.sub("#", want):
        return False
    close = 1e-6 if re.search(r"\breal32\b", source) else 1e-13
    return all(math.isclose(float(a), float(b), rel_tol=close, abs_tol=close * 1e-2) for a, b in zip(NUMBER.findall(got), NUMBER.findall(want)))


def settled(text):
    """`text` with the temporary directory a test made, different in every run, under one name."""
    for d in {tempfile.gettempdir(), os.path.realpath(tempfile.gettempdir())}:
        text = re.sub(re.escape(d) + r"/tmp\w+", "<tmp>", text)
    return text


def expected(test, source, run, stdin=""):
    """What the program `source` prints and how it ends, as a CompletedProcess. `run()` gives what it printed now (only to record)."""
    module = type(test).__module__
    key = hashlib.sha1((settled(source) + "\0" + stdin).encode()).hexdigest()[:16]
    if RECORD:
        r = run()
        entry = {"test": test.id().split(".", 1)[1], "code": r.returncode, "stdout": settled(r.stdout), "stderr": settled(r.stderr)}
        with open(os.path.join(RECORD, f"{module}.{os.getpid()}"), "a") as f:
            f.write(json.dumps([key, entry]) + "\n")
        return r
    if module not in _files:
        path = os.path.join(EXPECTED, module + ".json")
        _files[module] = json.load(open(path)) if os.path.exists(path) else {}
    entry = _files[module].get(key)
    if entry is None:
        test.fail("nothing is saved for this program: run python3 tools/record_outputs.py " + module)
    here = re.search("|".join(re.escape(d) + r"/tmp\w+" for d in (os.path.realpath(tempfile.gettempdir()), tempfile.gettempdir())), source)
    out, err = (entry[k].replace("<tmp>", here.group() if here else "<tmp>") for k in ("stdout", "stderr"))
    return subprocess.CompletedProcess([], entry["code"], out, err)
