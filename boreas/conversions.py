"""For `boreas convert`: Fortran converts a value to a narrower kind without saying so (an `integer(8)` stored in an
`integer`, `n = size(v)`, a `double precision` stored in a `real`), and Boreas wants the conversion written out
(`int32(size(v))`, `real32(d)`). Likewise a value that may be missing (what `read` found, an `optional` argument that is
not tested first) becomes `need(x)`, which stops when there is none. The type checker finds those places; each is wrapped."""
from .parser import Apply
from .tree import rewrite


def add_conversions(unit, rounds=5):
    """Wrap each value the checker reports as a narrowing in its conversion (or in `need`), in place. A unit the interpreter cannot
    link, or the checker cannot follow, is left as it is (running it reports the problem)."""
    from .interp import Interp
    from .typecheck import Checker
    for _ in range(rounds):
        try:
            checker = Checker(unit, Interp(unit, lambda *a: None))
            checker.narrowings = {}
            checker.run()
        except Exception:
            return
        sites = checker.narrowings
        if not sites:
            return
        rewrite(unit, lambda n: Apply(sites[id(n)], [n], getattr(n, "line", 0)) if id(n) in sites else n)
