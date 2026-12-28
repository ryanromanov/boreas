"""A value that may be missing (`int? :: n`) cannot be used as a plain one until the missing case is dealt with (Kotlin's
rule): tested (`if present(n) then`), given a fallback (`n ?? 0`), or taken with `need(n)`, which stops when there is none.

Runs after the type checker has worked out a procedure's types. It follows the statements in the order they run and keeps
the set of variables that surely hold a value at that point. The types themselves stay as declared (the compiler reads
from them how a value is stored). A variable is known to hold a value after `present(n)`, `n /= null` or `n == 4` was found
true, after an early leave (`if not present(n) then return`), after `need(n)`, and after a plain value was stored in it;
until it may have been changed again. A module variable (any call may change it) and a struct's field are never known: copy
them into a variable, or use `need`.

Only a value whose type is known to be optional is refused, so where the checker is not sure, the run-time check remains."""
from types import SimpleNamespace
from .parser import (Var, Null, Unary, Binary, Apply, FieldAccess, ArrayLit, MatrixLit, Gen, Slice, SelectExpr, CollLit,
                     NamedArg, IsType, Marked, MapType, SetType, ResultList, Decl, Assign, MultiAssign, If, Where, Do, DoEach,
                     DoWhile, Select, SelectType, Print, Close, Stop, Return, ReturnMany, Exit, Cycle, Break, ExprStmt, Call,
                     Allocate, Deallocate)
from .tree import children, walk
from .types import UNKNOWN, Type, parse

TAKES_MISSING = ("present", "need", "to_integer", "to_real", "to_logical", "text")      # (`field` too, as its first argument)


def stored_by(s):
    """The variables that the statement `s` itself stores in."""
    if isinstance(s, Assign):
        return {s.target.name} if isinstance(s.target, Var) else set()
    if isinstance(s, MultiAssign):
        return {t.name for t, _ in s.targets if isinstance(t, Var)}
    if isinstance(s, Decl):
        return {s.name}
    if isinstance(s, Do):
        return {s.var}
    if isinstance(s, DoEach):
        return set(s.vars)
    out = {a.name for a, m in zip(s.args, s.marks or []) if m and isinstance(a, Var)}
    if s.receiver_mark and isinstance(s.receiver, Var):
        out.add(s.receiver.name)
    return out


class Optionals:
    def __init__(self, checker, env, params, body):
        self.c, self.env = checker, env
        kinds = {}
        for typ, name, _ in params:
            kinds.setdefault(name, set()).add(str(typ))
        for n in walk(body):
            if isinstance(n, Decl):
                kinds.setdefault(n.name, set()).add(str(n.type))
        # names whose type is not one thing in the whole procedure: the checker keeps one type a name, so it is not sure
        self.unsure = {name for name, types in kinds.items() if len(types) > 1}
        self.module = {name for name in checker.scope.consts if name not in kinds}

    # -- values ---------------------------------------------------------------
    def type(self, e):
        return self.c.types.get(id(e), UNKNOWN)

    def lost(self, node):
        """The variables that may hold no value any more once `node` has run, any number of times: the ones it stores in,
        except those it only ever gives plain values (`n = n + 1`)."""
        plain = lambda v: v is not None and self.type(v).known and not self.type(v).optional and self.type(v).kind != "null"
        out = set()
        for n in walk(node):
            if isinstance(n, Assign) and plain(n.value) or isinstance(n, Decl) and plain(n.init):
                continue
            if isinstance(n, (Assign, MultiAssign, Decl, Do, DoEach, Call)):
                out |= stored_by(n)
        return out

    def missing(self, e, known):
        """Whether the value of `e` may be missing here."""
        if isinstance(e, (NamedArg, Marked)):
            return self.missing(e.value if isinstance(e, NamedArg) else e.expr, known)
        if isinstance(e, Binary) and e.op == "??":
            return self.missing(e.right, known)
        if isinstance(e, SelectExpr):
            return any(self.missing(arm.value, known) for arm in e.arms)
        t = self.type(e)
        if self.c.got_array(e):                             # get(m, k) of a map of arrays
            return True
        if not (t.known and t.optional and t.rank == 0) or t.kind == "null":
            return False
        return not (isinstance(e, Var) and (e.name in known or e.name in self.unsure))

    def value(self, e, known):
        """`e` is used where a plain value is needed."""
        if e is None:
            return
        if isinstance(e, list):
            for x in e:
                self.value(x, known)
            return
        if isinstance(e, Slice):
            self.value([e.lo, e.hi, e.step], known)
            return
        self.visit(e, known)
        if self.missing(e, known):
            self.refuse(e)

    def into(self, t, e, known, who=""):
        """`e` is stored in, passed to or returned as a `t`."""
        if e is None:
            return
        if not t.known or t.optional:
            self.visit(e, known)
            return
        if isinstance(e, CollLit) and e.kind == t.kind and t.rank == 0 and t.args:
            return self.literal_into(t, e, known, who)
        self.value(e, known)
        vt = self.type(e)
        if vt.known and vt.optional and not self.missing(e, known):       # a present `int?` is an int like any other
            problem = self.c.narrowing_problem(t, vt.unwrapped(), e)
            if problem:
                self.error(who + problem, e)

    def literal_into(self, t, e, known, who):
        """The map or set literal `e` is stored in a `t`: each key and value as one stored alone."""
        from .typecheck import ARRAY_VALUES, SET_VALUES, TAKES_SCALAR
        for k in e.keys:
            self.key(t, k, known, f"{who}the {t.kind} literal")
        for v in e.values or []:
            want = t.args[1]
            vt = Type("set", 0, False, "", (want[4:-1],)) if want in SET_VALUES else ARRAY_VALUES.get(want) or \
                (Type(want) if want in TAKES_SCALAR else UNKNOWN)
            if vt.known:
                self.into(vt, v, known, f"{who}a value of the map literal: ")
            else:
                self.value(v, known)

    def key(self, t, k, known, who):
        """`k` is a key of the map, or a member of the set, of type `t`: a present `int?` is an int like any other."""
        self.value(k, known)
        kt = self.type(k) if not isinstance(k, Slice) else UNKNOWN
        if t.known and t.kind in ("map", "set") and t.args and kt.known and kt.optional and not self.missing(k, known):
            problem = self.c.key_problem(t.args[0], kt.unwrapped(), who, "keys" if t.kind == "map" else "members", k)
            if problem:
                self.error(problem, k)

    def visit(self, e, known):
        """Look inside `e`, which may itself be missing. Adds to `known` what must hold once `e` has been worked out."""
        if isinstance(e, Unary):
            self.value(e.operand, known)
        elif isinstance(e, Binary):
            self.binary(e, known)
        elif isinstance(e, Apply):
            self.apply(e, known)
        elif isinstance(e, FieldAccess):
            self.value(e.base, known)
            self.field_args(e, known)
        elif isinstance(e, (ArrayLit, MatrixLit)):
            for x in children(e):
                self.value(x, known)
        elif isinstance(e, Gen):
            self.value([e.lo, e.hi, e.step], known)
            self.value(e.body, known - {e.var})
        elif isinstance(e, CollLit):
            self.value(e.keys, known)
            self.value(e.values, known)
        elif isinstance(e, SelectExpr):
            self.value(e.subject, known)
            for arm in e.arms:
                self.value(arm.values, known)
                self.visit(arm.value, set(known))
        else:
            for x in children(e):
                self.visit(x, known)

    def binary(self, e, known):
        if e.op in ("==", "/="):                            # a missing value can be compared: it equals only null
            self.visit(e.left, known)
            self.visit(e.right, known)
        elif e.op == "??":
            self.visit(e.left, known)
            self.visit(e.right, set(known))
        elif e.op in ("and", "or"):
            self.value(e.left, known)
            lt, rt = self.type(e.left), self.type(e.right)
            right = set(known)                              # the right side may not run
            if not (lt.known and lt.rank != 0 or rt.known and rt.rank != 0):  # (next to an array it always runs)
                right |= self.facts(e.left, e.op == "and")
            self.value(e.right, right)
        else:
            self.value(e.left, known)
            self.value(e.right, known)

    def apply(self, e, known):
        name, args = e.name, e.args
        scope = self.c.scope
        if name in self.c.procs:
            self.arguments([(typ, None) for typ, _ in self.c.procs[name].params], args, known, scope)
        elif name in self.env:                              # subscripts, or the key of a map
            t = self.env[name]
            if e.bracket and t.known and t.kind == "string" and t.optional and t.rank == 0 \
                    and name not in known and name not in self.unsure:
                self.error(f"'{name}' may be missing (null): test it first (if present({name}) then), or copy it into a plain "
                           f"string (string :: t = need({name}))" if name not in self.module else
                           f"'{name}' may be missing (null): copy it into a plain string first (string :: t = need({name}))", e)
            if t.known and t.kind == "map" and t.rank == 0 and len(args) == 1:
                self.key(t, args[0], known, f"the map '{name}'")
            else:
                self.value(args, known)
        elif name in scope.structs:
            self.construct(scope.structs[name], args, known)
        elif name in scope.funcs:
            f = scope.funcs[name]
            self.arguments(f.params, args, known, self.c.linked.scopes.get(id(f), scope))
        elif name in TAKES_MISSING or name == "field":
            for n, a in enumerate(args):
                (self.value if name == "field" and n else self.visit)(a, known)
            if name == "need" and len(args) == 1 and isinstance(args[0], Var):
                self.learn(known, {args[0].name})
        elif name in ("has", "get") and len(args) == 2:
            self.value(args[0], known)
            t = self.type(args[0])
            self.key(t, args[1], known, "the map" if name == "get" else f"a {t.kind}")
        else:
            self.value(args, known)
        self.value(e.chain, known)

    def arguments(self, params, args, known, scope):
        for n, a in enumerate(args):
            if n >= len(params):
                self.visit(a, known)
                continue
            typ, name = params[n][:2]
            self.into(parse(typ, scope), a, known, f"argument '{name}': " if name else "")

    def construct(self, rdef, args, known):
        scope = self.c.linked.owner.get(id(rdef), self.c.scope)
        by_name = {f.name: f for f in rdef.fields}
        for n, a in enumerate(args):
            field = by_name.get(a.name) if isinstance(a, NamedArg) else rdef.fields[n] if n < len(rdef.fields) else None
            v = a.value if isinstance(a, NamedArg) else a
            self.into(self.c.decl_type(field, scope) if field is not None else UNKNOWN, v, known,
                      f"field '{field.name}' of {rdef.name}: " if field is not None else "")

    def struct_function(self, base, name):
        t = self.type(base)
        if not t.known or t.kind not in ("struct", "interface"):
            return None
        owner = self.c.struct_def(t.name) if t.kind == "struct" else self.c.scope.interfaces.get(t.name)
        return owner.functions.get(name) if owner is not None else None

    def field_args(self, e, known):
        if e.args is not None and not e.bracket:            # a struct's function: x.area(...); the struct goes first
            f = self.struct_function(e.base, e.field)
            if f is None:
                for a in e.args:
                    self.visit(a, known)
            else:
                self.arguments(f.params[1:], e.args, known, self.c.linked.scopes.get(id(f), self.c.scope))
        elif id(e) in self.c.map_fields:
            self.key(self.c.map_fields[id(e)], e.args[0], known, f"the map '{self.c.map_name(e)}'")
        else:
            self.value(e.args, known)
        self.value(e.chain, known)

    # -- what a test tells ------------------------------------------------------
    def learn(self, known, names):
        known |= {n for n in names if n not in self.module}

    def facts(self, c, yes):
        """The variables that surely hold a value when the condition `c` came out as `yes`."""
        out = set()
        if isinstance(c, Unary) and c.op == "not":
            return self.facts(c.operand, not yes)
        if isinstance(c, Binary) and c.op in ("and", "or"):
            a, b = self.facts(c.left, yes), self.facts(c.right, yes)
            return a | b if c.op == ("and" if yes else "or") else a & b
        if isinstance(c, Binary) and c.op in ("==", "/="):
            for a, b in ((c.left, c.right), (c.right, c.left)):
                if isinstance(a, Var):
                    t = self.type(b)
                    if isinstance(b, Null):
                        if yes == (c.op == "/="):
                            self.learn(out, {a.name})
                    elif yes == (c.op == "==") and t.known and t.rank == 0 and not t.optional and t.kind != "null":
                        self.learn(out, {a.name})           # null equals no plain value
        elif yes and isinstance(c, Apply) and c.name == "present" and c.name not in self.env \
                and c.name not in self.c.scope.funcs and len(c.args) == 1 and isinstance(c.args[0], Var):
            self.learn(out, {c.args[0].name})
        return out

    # -- statements ---------------------------------------------------------------
    def block(self, body, known):
        """Follow `body`; returns the variables known to hold a value at its end, or None when its end is never reached."""
        known, reached = set(known), True
        for s in body:
            self.c.line = getattr(s, "line", 0) or self.c.line
            self.c.stmt = s
            after = self.statement(s, known)
            if after is None:
                reached = False
            else:
                known = after
        return known if reached else None

    def statement(self, s, known):
        """What is known after `s`, given what is known before it (`known` may be changed); None when `s` always leaves."""
        from .typecheck import ends, left_by
        if isinstance(s, If):
            outs, no = [], known
            for n, (cond, body) in enumerate(s.branches):
                self.c.line = (s.lines[n] if s.lines and n < len(s.lines) else 0) or self.c.line
                self.value(cond, no)
                outs.append(self.block(body, no | self.facts(cond, True)))
                no = no | self.facts(cond, False)
            outs.append(self.block(s.orelse or [], no))
            return self.meet(outs)
        if isinstance(s, (Do, DoEach, DoWhile)):
            inside = known - self.lost(s)
            if isinstance(s, DoWhile):
                tested = set(inside)                        # (an `exit` may leave after the body stored null again)
                self.value(s.cond, tested)
                self.block(s.body, tested | self.facts(s.cond, True))
                if ends([s]):
                    return None
                return inside if left_by(s.body, Exit, s.label) else tested | self.facts(s.cond, False)
            self.value([s.lo, s.hi, s.step] if isinstance(s, Do) else s.source, known)
            self.block(s.body, inside)
            return inside
        if isinstance(s, Where):
            self.value(s.cond, known)
            self.block(s.body, known)
            self.block(s.orelse or [], known)
            return known - self.lost([s.body, s.orelse or []])
        if isinstance(s, Select):
            return self.select(s, known)
        if isinstance(s, (Exit, Cycle, Break)):
            return None
        if isinstance(s, Stop):
            self.value(s.code, known)
            return None
        if isinstance(s, (Return, ReturnMany)):
            self.returned(s, known)
            return None
        if isinstance(s, Decl):
            self.value(s.dims if isinstance(s.dims, list) else None, known)
            t = self.env.get(s.name, UNKNOWN) if s.name not in self.unsure else UNKNOWN
            self.into(t, s.init, known)
            return self.now_holds(s.name, s.init, known)
        if isinstance(s, Assign):
            self.target(s.target, known)
            tt = self.type(s.target)
            self.into(UNKNOWN if isinstance(s.target, Var) and s.target.name in self.unsure else tt, s.value, known)
            return self.now_holds(s.target.name, s.value, known) if isinstance(s.target, Var) else known
        if isinstance(s, MultiAssign):
            return self.unpack(s, known)
        if isinstance(s, Print):
            self.value(s.to, known)
            for a in s.args:
                if isinstance(a, (ArrayLit, MatrixLit)):    # printed directly, a literal may show null
                    for x in children(a):
                        self.visit(x, known)
                else:
                    self.visit(a, known)
            return known
        if isinstance(s, Call):
            self.call(s, known)
            return known - stored_by(s)
        if isinstance(s, ExprStmt):
            self.visit(s.expr, known)
        elif isinstance(s, Close):
            self.value(s.file, known)
        elif isinstance(s, Allocate):
            self.value(s.dims, known)
            self.value(s.place, known)
        elif isinstance(s, Deallocate):
            self.value(s.place, known)
        return known

    @staticmethod
    def meet(outs):
        live = [k for k in outs if k is not None]
        return set.intersection(*live) if live else None

    def now_holds(self, name, value, known):
        """After `value` was stored in the variable `name` (None: declared without one)."""
        t = self.type(value) if value is not None else UNKNOWN
        sure = t.known and t.kind != "null" and not self.missing(value, known)
        known = known - {name}
        if sure:
            self.learn(known, {name})
        return known

    def select(self, s, known):
        from .typecheck import left_by
        if isinstance(s, SelectType):
            self.visit(s.subject, known)
        else:
            self.value(s.subject, known)
        outs, before = [], set()
        for c in s.cases:
            self.c.line = c.line or self.c.line
            if not isinstance(s, SelectType):
                self.value(c.values, known)
            end = self.block(c.body, known - before)        # (with fallthrough, an earlier case may have run)
            changed = self.lost(c.body)
            if left_by(c.body, Break):
                end = known - before - changed
            outs.append(end)
            if s.flow:
                before |= changed
        if s.flow:
            return known - before
        if not any(c.values is None for c in s.cases):
            outs.append(known)
        return self.meet(outs)

    def returned(self, s, known):
        ret = self.c.func.ret if self.c.func is not None else None
        values = [s.value] if isinstance(s, Return) else s.values
        types = ret.types if isinstance(ret, ResultList) else [ret]
        for n, v in enumerate(values):
            t = parse(types[n], self.c.scope) if ret is not None and n < len(types) else UNKNOWN
            self.into(t, v, known, f"function {self.c.func.name}: " if self.c.func is not None else "")

    def target(self, t, known, base=False):
        """The place a store writes to: its subscripts, and the struct it is a field of. (A struct that is itself a field
        cannot be tested or taken with `need` in a place that is written, so there the run-time check remains.)"""
        if isinstance(t, FieldAccess):
            self.target(t.base, known, True)
            self.field_args(t, known)
        elif isinstance(t, Apply):
            self.visit(t, known)
        elif isinstance(t, Var) and base and self.missing(t, known) and t.name not in self.module:
            self.refuse(t, written=True)

    def unpack(self, s, known):
        self.visit(s.value, known)
        f = self.c.scope.funcs.get(s.value.name) if isinstance(s.value, Apply) and s.value.name not in self.env else \
            self.struct_function(s.value.base, s.value.field) if isinstance(s.value, FieldAccess) else None
        types = f.ret.types if f is not None and isinstance(f.ret, ResultList) and len(f.ret.types) == len(s.targets) else None
        scope = self.c.linked.scopes.get(id(f), self.c.scope) if f is not None else self.c.scope
        out = known - stored_by(s)
        for n, (t, _) in enumerate(s.targets):
            if t is None:
                continue
            self.target(t, known)
            got = parse(types[n], scope) if types is not None else UNKNOWN
            if not got.known:
                continue
            tt = self.type(t)
            if not got.optional:
                if isinstance(t, Var):
                    self.learn(out, {t.name})
            elif tt.known and not tt.optional and not (isinstance(t, Var) and t.name in self.unsure):
                name = self.c.write_name(t) or "the variable"
                self.error(f"result {n + 1} of {f.name} is {got}, which may be missing (null), but '{name}' is {tt}: "
                           f"store it in an '{got}' variable first", t)
        return out

    def call(self, s, known):
        scope = self.c.scope
        if s.receiver is not None:
            if s.receiver_mark:
                self.target(s.receiver, known, True)
            else:
                self.value(s.receiver, known)
            f = self.struct_function(s.receiver, s.name)
            params = f.params[1:] if f is not None else None
        elif s.name in self.c.procs:
            f, params = None, [(typ, None) for typ, _ in self.c.procs[s.name].params]
        else:
            f = scope.funcs.get(s.name) if s.name not in self.env else None
            params = f.params if f is not None else None
            if f is None:                                   # add, remove, seek ...
                if s.name in ("add", "remove") and len(s.args) == 2:
                    self.value(s.args[0], known)
                    t = self.type(s.args[0])
                    self.key(t, s.args[1], known, f"the {t.kind} '{self.c.map_name(s.args[0])}'")
                else:
                    self.value(s.args, known)
                return
        if params is None:
            for a in s.args:
                self.visit(a, known)
            return
        scope = self.c.linked.scopes.get(id(f), scope) if f is not None else scope
        plain = [(p, a) for n, (p, a) in enumerate(zip(params, s.args)) if not (s.marks and s.marks[n])]
        self.arguments([p for p, _ in plain], [a for _, a in plain], known, scope)
        for n, a in enumerate(s.args):
            if s.marks and n < len(s.marks) and s.marks[n]:
                self.target(a, known)

    # -- reports ------------------------------------------------------------------
    def refuse(self, e, written=False):
        while isinstance(e, (NamedArg, Marked)):
            e = e.value if isinstance(e, NamedArg) else e.expr
        if hasattr(self.c, "narrowings") and not written:   # `boreas convert` writes need(...), which stops as Fortran might
            self.c.narrowings[id(e)] = "need"
        from .printer import expr as text
        try:
            shown = text(e)
        except Exception:
            shown = ""
        if not shown or len(shown) > 40:
            shown = ""
        if self.type(e).rank > 0:
            ways = f"give a fallback ({shown or '...'} ?? ...), or test the key with has() and read the entry itself"
        elif isinstance(e, Var) and e.name not in self.module:
            ways = f"test it first (if present({shown}) then)"
            ways += "" if written else f", give a fallback ({shown} ?? ...), or write need({shown})"
        else:
            ways = f"give a fallback ({shown or '...'} ?? ...), write need({shown or '...'}), or store it in a variable and test that"
        self.error(f"{repr(shown) if isinstance(e, Var) else shown or 'this value'} may be missing (null): {ways}", e)

    def error(self, message, e):
        from .typecheck import placed
        at = placed(e, [])
        line = getattr(at, "line", 0) or self.c.line
        if any(err[0] == line for err in self.first):       # what the type checker found on this line says more
            return
        self.c.error(message, SimpleNamespace(line=line, col=getattr(at, "col", 0)), len(e.name) if isinstance(e, Var) else None)


def check_optionals(checker, env, params, body):
    pass_ = Optionals(checker, env, params, body)
    pass_.first = list(checker.errors)
    pass_.block(body, set())
