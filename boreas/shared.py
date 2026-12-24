"""A module variable passed as `out` or `inout` to a procedure that also uses the variable itself is a mistake: the parameter is
a value of its own until the call ends, so inside the call the two names, which look like one variable, hold different values.

The procedures a call can run are followed from the call: through what they call, the functions of records and interface
values, and the procedures handed over as arguments (each call with the ones it is really given)."""
from .effects import CHANGES, root_of
from .parser import Allocate, Apply, Call, Deallocate, Do, DoEach, FieldAccess, NamedArg, ProcType, Var
from .tree import walk


class SharedUse:
    def __init__(self, checker):
        self.checker, self.linked = checker, checker.linked
        self.scanned = {}                  # id(f) -> ({id(slot): line of its first use}, [(node, functions or a parameter's name, arguments)])
        self.records = [r for u in (checker.unit, *checker.unit.modules.values()) for r in u.records.values()]
        self.fits = {}

    def scope(self, f):
        return self.linked.scopes.get(id(f)) if f is not None else self.linked.program_scope

    def functions_of(self, base, name, scope):
        """The functions `x.name()` can run: a record's own, or those of every record that fits the interface."""
        from .values import conformance
        t = self.checker.types.get(id(base))
        if t is None or not t.known:
            return []
        if t.kind == "record":
            rdefs = [scope.records[t.name]] if t.name in scope.records else [r for r in self.records if r.name == t.name]
        elif t.kind == "interface":
            idef = scope.interfaces.get(t.name)
            if idef is None:
                return []
            if id(idef) not in self.fits:
                self.fits[id(idef)] = [r for r in self.records if not conformance(r, idef)]
            rdefs = self.fits[id(idef)]
        else:
            return []
        return [r.functions[name] for r in rdefs if name in r.functions]

    def scan(self, f, body):
        """What the procedure `f` (None: the program) does itself: the module variables it names, and its calls."""
        if id(f) in self.scanned:
            return self.scanned[id(f)]
        uses, calls, scope = {}, [], self.scope(f)
        if scope is None:
            return uses, calls
        params = {name: typ for typ, name, _ in f.params} if f is not None else {}
        shared = {n: slot for n, slot in scope.consts.items() if slot[3] == "module" and n not in params}
        line = 0
        for n in walk(body):
            line = getattr(n, "line", 0) or line
            names = [n.name] if isinstance(n, (Var, Apply, Allocate, Deallocate)) else [n.var] if isinstance(n, Do) \
                else n.vars if isinstance(n, DoEach) else []
            for x in names:
                if x in shared:
                    uses.setdefault(id(shared[x]), line)
            if isinstance(n, Call) and n.receiver is not None:
                calls.append((n, self.functions_of(n.receiver, n.name, scope), [n.receiver] + list(n.args)))
            elif isinstance(n, FieldAccess) and n.args is not None and not n.bracket:
                calls.append((n, self.functions_of(n.base, n.field, scope), [n.base] + list(n.args)))
            elif isinstance(n, Call) or isinstance(n, Apply) and not n.bracket:
                if isinstance(params.get(n.name), ProcType):
                    calls.append((n, n.name, n.args))
                elif n.name in scope.funcs and n.name not in shared:
                    calls.append((n, [scope.funcs[n.name]], n.args))
        self.scanned[id(f)] = uses, calls
        return uses, calls

    def targets(self, f, given, call):
        """The procedures `call` (made by `f`, whose procedure parameters are `given`) runs, each with the ones handed to it."""
        _, to, args = call
        scope = self.scope(f)
        for g in [given[to]] if isinstance(to, str) and to in given else [] if isinstance(to, str) else to:
            places = {name: k for k, (_, name, _) in enumerate(g.params)}
            handed = {}
            for k, a in enumerate(args):
                if isinstance(a, NamedArg):
                    k, a = places.get(a.name, len(g.params)), a.value
                if k < len(g.params) and isinstance(g.params[k][0], ProcType) and isinstance(a, Var):
                    h = given.get(a.name) or scope.funcs.get(a.name)
                    if h is not None:
                        handed[g.params[k][1]] = h
            yield g, handed

    @staticmethod
    def key(f, given):
        return id(f), tuple(sorted((name, id(g)) for name, g in given.items()))

    def reached(self, f, given):
        """Every (procedure, what it was handed) that running `f` can run, itself first."""
        seen, todo = {self.key(f, given)}, [(f, given)]
        while todo:
            f, given = todo.pop(0)
            yield f, given
            for call in self.scan(f, f.body)[1] if f.body is not None else ():
                for g, handed in self.targets(f, given, call):
                    if self.key(g, handed) not in seen:
                        seen.add(self.key(g, handed))
                        todo.append((g, handed))

    def problems(self):
        """(statement, message) for each call that hands over a module variable the procedure also uses."""
        program = self.checker.unit.program
        starts = [(f, {}) for f in self.checker.all_functions() if f.body is not None and id(f) in self.linked.scopes]
        if program is not None and self.linked.program_scope is not None:
            for call in self.scan(None, program.body)[1]:
                yield from self.look(None, {}, call)
                starts += list(self.targets(None, {}, call))
        done = set()
        for start, given in starts:
            for f, handed in self.reached(start, given):
                if self.key(f, handed) not in done and f.body is not None:
                    done.add(self.key(f, handed))
                    for call in self.scan(f, f.body)[1]:
                        yield from self.look(f, handed, call)

    def too_early(self):
        """(statement, message) for each starting value that runs a function using a module variable that has no value yet."""
        waiting = {id(s.slot): s for s in self.linked.starters}
        for s in self.linked.starters:
            for f, _ in self.reached(s.func, {}):
                for slot, line in self.scan(f, f.body)[0].items() if f.body is not None and f is not s.func else ():
                    if slot in waiting:
                        late = waiting[slot].decl
                        yield s.decl, (f"the starting value of '{s.decl.name}' calls {f.name}, which uses '{late.name}' (line {line}) "
                                       f"before it has its own starting value (line {late.line})")
                        break
            del waiting[id(s.slot)]

    def look(self, f, given, call):
        node, _, args = call
        consts, params = self.scope(f).consts, {name for _, name, _ in f.params} if f is not None else ()
        for g, handed in self.targets(f, given, call):
            for (_, _, intent), a in zip(g.params, args):
                name = root_of(a) if intent in CHANGES else None
                if name is None or name in params or name not in consts or consts[name][3] != "module":
                    continue
                for h, _ in self.reached(g, handed):
                    line = self.scan(h, h.body)[0].get(id(consts[name])) if h.body is not None else None
                    if line is not None:
                        how = "directly" if h is g else f"through {h.name}"
                        yield node, (f"the module variable '{name}' is passed as {intent} to {g.name}, which also uses it {how} "
                                     f"(line {line}): the two would hold different values during the call")
                        break
