"""Linking: gives every procedure the names it can see (its own module's and the ones it imports), checks structs and interfaces, and
works out the constants, the defaults of struct fields and the starting values that are known before the program runs."""
import math
from dataclasses import replace
from .lexer import LangError
from .hints import name_hint
from .parser import *
from .tree import walk
from .kinds import *
from . import kinds
from .kinds import _F32
from .values import (arity_problem, Array, article_for, base_type, BUILTINS, check_key, coerce, collection_check,
                     collection_equal, COMPARE, conformance, DEFAULTS, describe_array_type, ELEMENTAL, FAST_FLOAT, FAST_INT,
                     _fits, fmt_shape, IEEE_MATH, ieee_math, IfaceType, INTENT, IS_ARRAY, _is_literal, _is_real32, KEEPS_KIND,
                     MapKey, MapValue, NAMED_ARGUMENTS, NARROW_CLASSES, _narrow_int, NULL, PREDEFINED, PURE_BUILTINS, RANK, Struct, Ref, SetValue,
                     single_literal, SINGLE_LITERALS, single_precision, TEXT, text_null, translate_error, TYPE, type_of, VALUE, YIELDING)


def iter_apply(e):
    """Every Apply node inside an expression (None gives nothing)."""
    if isinstance(e, Apply):
        yield e
        for a in e.args:
            yield from iter_apply(a.value if isinstance(a, NamedArg) else a)
    elif isinstance(e, Unary):
        yield from iter_apply(e.operand)
    elif isinstance(e, Binary):
        yield from iter_apply(e.left)
        yield from iter_apply(e.right)
    elif isinstance(e, ArrayLit):
        for x in e.items:
            yield from iter_apply(x)
    elif isinstance(e, MatrixLit):
        for row in e.rows:
            for x in row:
                yield from iter_apply(x)
    elif isinstance(e, CollLit):
        for x in (*e.keys, *e.values):
            yield from iter_apply(x)
    elif isinstance(e, Gen):
        for x in (*e.body, e.lo, e.hi, e.step):
            if x is not None:
                yield from iter_apply(x)


class Scope:
    """What a procedure (or the program) can see besides its own variables:
    procedures and constants, both its own and the ones it imported."""
    def __init__(self, funcs, consts, structs=None, interfaces=None):
        self.funcs, self.consts = funcs, consts
        self.structs = {} if structs is None else structs
        self.interfaces = {} if interfaces is None else interfaces


RUN_TIME_BUILTINS = {"random", "clock", "read_line", "argument", "argument_count", "open", "try_open", "exists", "read_bytes"}


class Starter:
    """A module variable or constant whose value is worked out when the program starts. `func` is the function that gives the value
    (what the checker and the compiler look at); `scope` is what the declaration can see: the module, up to there."""
    def __init__(self, d, scope, env):
        self.decl = d
        self.scope = Scope(scope.funcs, dict(env), scope.structs, scope.interfaces)
        rank = len(d.dims or ())
        ret = d.type + f"[{',' * (rank - 1)}]" if rank else d.type
        self.func = Function(d.name, [], ret, [d, Return(Var(d.name, d.line))], end_line=d.line)
        interface = isinstance(d.type, str) and d.type in scope.interfaces
        blank = Array((1,) * rank, [None]) if rank else None
        self.slot = [IfaceType(d.type, scope.interfaces[d.type]) if interface else d.type, blank, bool(rank), "const" if d.const else None]


class Linker:
    def __init__(self, unit):
        self.unit = unit
        kinds.set_ieee(getattr(unit, "ieee", False))
        self.scopes = {}                  # id(procedure) -> Scope
        self.exports = {}                 # module name -> {name: Function | const slot}
        self.loading = []
        self.owner = {}                   # id(StructDef or InterfaceDef) -> the Scope its types are looked up in
        self.scope = None
        self.starters = []                # the module variables and constants whose value is worked out when the program starts, in order
        self.late = {}                    # id(slot) -> its Starter
        self.link()

    def link(self):
        """Give every procedure its scope: top-level procedures share one namespace,
        a module's procedures see only that module plus what it imports."""
        unit = self.unit
        base = Scope(dict(unit.functions), {}, dict(unit.structs), dict(unit.interfaces))    # what top-level structs can see
        self.owner.update({id(d): base for d in unit.interfaces.values()})
        for r in unit.structs.values():
            self.owner[id(r)] = base
            if r.name in unit.functions or r.name not in YIELDING and (r.name in BUILTINS or r.name in ELEMENTAL):
                raise LangError(f"line {r.line}: the struct '{r.name}' has the same name as a procedure")
        self.name_arguments([fd.init for r in unit.structs.values() for fd in r.fields], base)
        self.check_interfaces(unit.interfaces, unit.structs, unit.functions)
        self.check_structs(unit.structs, base)
        self.check_implements(unit.structs, base)
        self.check_defaults(unit.structs, base)
        for f in unit.functions.values():
            self.scopes[id(f)] = self.import_into(Scope(dict(unit.functions), {}, dict(unit.structs), dict(unit.interfaces)), f.uses)
        for r in unit.structs.values():
            for f in r.functions.values():
                self.scopes[id(f)] = self.import_into(Scope(dict(unit.functions), {}, dict(unit.structs), dict(unit.interfaces)), f.uses)
        prog = unit.program
        self.program_scope = (self.import_into(Scope(dict(unit.functions), {}, dict(unit.structs), dict(unit.interfaces)), prog.uses)
                              if prog else None)
        for f in [*unit.functions.values(), *(f for r in unit.structs.values() for f in r.functions.values())]:
            self.name_arguments(f.body, self.scopes[id(f)], f.params)
        if prog:
            self.name_arguments(prog.body, self.program_scope)
        for name in unit.modules:
            self.load_module(name, 0)
        from .effects import check_effects
        check_effects(self)

    @staticmethod
    def name_arguments(nodes, scope, params=()):
        """`sort(a, descending = true)`: takes the name off the argument, so that from here on it is an ordinary one, and stops at
        one written without its name. A program's own `sort` is left alone."""
        own = {name for typ, name, _ in params if isinstance(typ, ProcType)}
        for e in walk([n for n in nodes if n is not None]):
            want = NAMED_ARGUMENTS.get(e.name) if isinstance(e, Apply) and not e.bracket else None
            if want is None or e.name in scope.funcs or e.name in scope.structs or e.name in own or len(e.args) != 2:
                continue
            a = e.args[1]
            if not isinstance(a, NamedArg):
                raise LangError(f"line {e.line}: the second argument of {e.name}() is written with its name: {e.name}(a, {want} = true)")
            if a.name != want:
                raise LangError(f"line {e.line}: {e.name}() has no argument called '{a.name}'; write {e.name}(a, {want} = true)")
            e.args[1] = a.value

    def check_structs(self, structs, scope):
        """Struct definitions need known field types, literal array sizes, unique field
        names, and cannot contain themselves."""
        for r in structs.values():
            if r.name in DEFAULTS or r.name in ("array", "?"):
                raise LangError(f"line {r.line}: '{r.name}' cannot be the name of a struct")
            seen = set()
            for f in r.fields:
                if f.name in seen:
                    raise LangError(f"line {f.line}: struct '{r.name}' has two fields called '{f.name}'")
                seen.add(f.name)
                if isinstance(f.type, (MapType, SetType)):
                    continue                                       # a collection field: nothing else to check
                iface = base_type(f.type) in scope.interfaces
                if iface and f.type != base_type(f.type):
                    raise LangError(f"line {f.line}: field '{f.name}' of struct '{r.name}': an interface type "
                                    f"('{f.type}') cannot be optional")
                if not iface and base_type(f.type) not in DEFAULTS and base_type(f.type) not in scope.structs:
                    raise LangError(f"line {f.line}: field '{f.name}' of struct '{r.name}' has unknown type '{f.type}'")
                for d in (f.dims or []) if not f.allocatable else []:
                    if not (isinstance(d, Num) and isinstance(d.value, int) and d.value >= 0):
                        raise LangError(f"line {f.line}: an array field of a struct needs a literal size")
                for n in iter_apply(f.init):
                    if n.name in scope.structs:
                        continue
                    if n.name in scope.funcs or n.name not in PURE_BUILTINS:
                        raise LangError(f"line {f.line}: the default of field '{f.name}' calls '{n.name}', "
                                        f"which is neither a struct nor a built-in function "
                                        f"(defaults are constants)")

        def contains(name, path):
            if name in path:
                raise LangError(f"line {structs[name].line}: struct '{name}' contains itself: "
                                + " -> ".join(path[path.index(name):] + (name,)))
            for f in scope.structs[name].fields:
                if base_type(f.type) in scope.structs:
                    contains(base_type(f.type), path + (name,))

        for name in structs:
            contains(name, ())

    def check_interfaces(self, interfaces, structs, funcs):
        """An interface needs a name of its own."""
        for d in interfaces.values():
            if d.name in BUILTINS or d.name in ELEMENTAL:
                raise LangError(f"line {d.line}: '{d.name}' is the name of a built-in function, so it cannot name an interface")
            if d.name in structs or d.name in funcs or d.name in DEFAULTS:
                raise LangError(f"line {d.line}: the interface '{d.name}' has the same name as a struct, a procedure or a type")

    def check_implements(self, structs, scope):
        """`struct circle is shape` must be true: the struct has every function the interface lists."""
        for r in structs.values():
            for name, line in r.implements:
                idef = scope.interfaces.get(name)
                if idef is None:
                    raise LangError(f"line {line}: struct '{r.name}' says it is '{name}', but there is no interface of that name")
                problems = conformance(r, idef)
                if problems:
                    raise LangError(f"line {line}: struct '{r.name}' says it is {name}, but {problems[0]}")

    def check_defaults(self, structs, scope):
        """Build one of each struct now, so a bad default fails when the program loads."""
        saved, self.scope = self.scope, scope
        try:
            for r in structs.values():
                for fd in r.fields:
                    if fd.init is not None and self.waits(fd.init, scope.consts, set()):
                        raise LangError(f"line {fd.line}: the default of field '{fd.name}' is only worked out when the program runs "
                                        f"(defaults are constants): set the field where the struct is made")
                self.new_struct(r)
        finally:
            self.scope = saved

    def import_into(self, scope, uses):
        taken = set(scope.funcs) | set(scope.consts) | set(scope.structs) | set(scope.interfaces)
        for u in uses:
            exports = self.load_module(u.module, u.line)
            mod = self.unit.modules[u.module]
            known = set(mod.functions) | {d.name for d in mod.decls} | set(mod.structs) | set(mod.interfaces)
            for name in u.names:
                if name not in known:
                    raise LangError(f"line {u.line}: module '{u.module}' has no '{name}'")
                if name not in exports:
                    raise LangError(f"line {u.line}: '{name}' is private to module '{u.module}' "
                                    f"(mark it 'public' there to import it)")
                if name in taken:
                    raise LangError(f"line {u.line}: '{name}' is already defined here; "
                                    f"it cannot also be imported from '{u.module}'")
                taken.add(name)
                item = exports[name]
                if isinstance(item, Function):
                    scope.funcs[name] = item
                elif isinstance(item, StructDef):
                    scope.structs[name] = item
                elif isinstance(item, InterfaceDef):
                    scope.interfaces[name] = item
                else:
                    scope.consts[name] = item
        return scope

    def load_module(self, name, line):
        if name in self.exports:
            return self.exports[name]
        mod = self.unit.modules.get(name)
        if mod is None:
            raise LangError(f"line {line}: no module named '{name}'" + self.unit.missing.get(name, ""))
        if name in self.loading:
            raise LangError(f"line {mod.line}: modules use each other in a cycle: "
                            + " -> ".join(self.loading[self.loading.index(name):] + [name]))
        self.loading.append(name)
        scope = Scope(dict(mod.functions), {}, dict(mod.structs), dict(mod.interfaces))
        for d in (*mod.structs.values(), *mod.interfaces.values()):
            self.owner[id(d)] = scope
        self.import_into(scope, mod.uses)
        self.name_arguments([x for d in mod.decls for x in (d.init, *(d.dims or []))], scope)
        self.name_arguments([fd.init for r in mod.structs.values() for fd in r.fields], scope)
        for f in [*mod.functions.values(), *(f for r in mod.structs.values() for f in r.functions.values())]:
            self.name_arguments(f.body, scope, f.params)
        self.check_interfaces(mod.interfaces, mod.structs, mod.functions)
        self.check_structs(mod.structs, scope)
        self.check_implements(mod.structs, scope)
        for f in mod.functions.values():
            self.scopes[id(f)] = scope
        for r in mod.structs.values():
            for f in r.functions.values():
                self.scopes[id(f)] = scope
        saved, self.scope = self.scope, scope          # initializers may call the module's functions
        env = dict(scope.consts)
        for d in mod.decls:
            try:
                if d.name not in env and self.must_wait(d, env):
                    self.starters.append(Starter(d, scope, env))
                    env[d.name] = self.starters[-1].slot
                    self.late[id(env[d.name])] = self.starters[-1]
                    self.scopes[id(self.starters[-1].func)] = self.starters[-1].scope
                else:
                    self.declare(d, env)
            except LangError as e:
                if str(e).startswith("line "):
                    raise
                raise LangError(f"line {d.line}: {e}") from None
            if not d.const:
                env[d.name][INTENT] = "module"            # shared and changeable, but only with `@`
            scope.consts[d.name] = env[d.name]
        self.scope = saved
        self.check_defaults(mod.structs, scope)         # defaults may use the constants above
        self.loading.pop()
        self.exports[name] = {
            **{f.name: f for f in mod.functions.values() if f.public},
            **{r.name: r for r in mod.structs.values() if r.public},
            **{d.name: d for d in mod.interfaces.values() if d.public},
            **{d.name: env[d.name] for d in mod.decls if d.public}}
        return self.exports[name]

    def must_wait(self, d, env):
        """Is the value of the module variable `d` worked out when the program starts, not before? It is when it calls a function
        of the program, or a built-in one whose answer depends on where and when the program runs, or uses a value that waits."""
        return any(self.waits(x, env, set()) for x in ([d.init] + list(d.dims or [])) if x is not None) or \
            d.init is None and isinstance(d.type, str) and self.struct_waits(base_type(d.type), set())

    def waits(self, e, env, seen):
        scope = self.scope
        for n in walk(e):
            if isinstance(n, FieldAccess) and n.args is not None and not n.bracket:       # x.area()
                return True
            if isinstance(n, (Var, Apply)) and n.name in env:
                if id(env[n.name]) in self.late:
                    return True
            elif isinstance(n, (Var, Apply)) and n.name in scope.funcs:
                return True
            elif isinstance(n, Apply) and not n.bracket and (n.name in RUN_TIME_BUILTINS or self.struct_waits(n.name, seen)):
                return True
        return False

    def known_value(self, name, decls, all_decls, scope, local, busy=()):
        """The value of the single constant `name` in a tuple when it is known before the program runs, else None. `decls` are its
        declarations in the procedure (none: a module's), `local` the names the procedure has itself."""
        if name not in local:
            slot = scope.consts.get(name)
            return (slot[1],) if slot is not None and slot[3] == "const" and not slot[2] and id(slot) not in self.late else None
        if name in busy or not decls or any(not d.const or d.dims is not None or d.init is None for d in decls):
            return None
        values = []
        saved, self.scope = self.scope, scope
        try:
            for d in decls:
                env = {n: slot for n, slot in scope.consts.items() if n not in local}
                for n in walk(d.init):
                    if isinstance(n, (Var, Apply)) and n.name in env and env[n.name][3] != "const":
                        return None                                  # (a module variable: it may have changed by then)
                    if isinstance(n, (Var, Apply)) and n.name in local and n.name not in env:
                        known = self.known_value(n.name, [x for x in all_decls if x.name == n.name], all_decls, scope, local, (*busy, name))
                        if known is None:
                            return None
                        env[n.name] = [next(x.type for x in all_decls if x.name == n.name), known[0], False, "const"]
                if self.waits(d.init, env, set()):
                    return None
                self.declare(d, env)
                values.append(env[name][1])
        except LangError:
            return None
        finally:
            self.scope = saved
        return (values[0],) if all(type(v) is type(values[0]) and v == values[0] for v in values) else None

    def struct_waits(self, name, seen):
        """Does a new struct `name` have a default that is worked out when the program runs?"""
        rdef = self.scope.structs.get(name)
        if rdef is None or id(rdef) in seen:
            return False
        seen.add(id(rdef))
        owner = self.owner.get(id(rdef))
        saved, self.scope = self.scope, owner or self.scope
        try:
            return any(fd.init is not None and self.waits(fd.init, self.scope.consts, seen)
                       or fd.init is None and isinstance(fd.type, str) and self.struct_waits(base_type(fd.type), seen) for fd in rdef.fields)
        finally:
            self.scope = saved


    def declare(self, s, env):
        where = f"line {s.line}"
        if s.name in env:
            raise LangError(f"{where}: '{s.name}' already declared")
        if isinstance(s.type, (MapType, SetType)):
            val = self.new_collection(s.type)
            if s.init is not None:
                val = self.collection_copy(s.type, self.eval(s.init, env), f"{where}: '{s.name}'")
            env[s.name] = [s.type, val, False, "const" if s.const else None]
            return
        sub = None
        base = base_type(s.type)
        iface = base in self.scope.interfaces and base not in DEFAULTS
        if iface:
            if s.type != base:
                raise LangError(f"{where}: an interface type ('{s.type}') cannot be optional")
            s = replace(s, type=self.typed(base))              # its values are checked against the interface
        elif base not in DEFAULTS:
            sub = self.scope.structs.get(base)
            if sub is None:
                raise LangError(f"{where}: unknown type '{base}'")
        if s.allocatable:
            env[s.name] = [s.type, None, True, None, len(s.dims)]
            return
        if s.dims is None:
            if s.init is not None:
                val = coerce(s.type, self.stored(s.init, env), where)
            elif s.type.endswith("?"):
                val = NULL                               # an optional variable starts absent
            else:
                val = None if iface else self.new_struct(sub) if sub is not None else DEFAULTS[s.type]
            env[s.name] = [s.type, val, False, "const" if s.const else None]
            return
        shape = [self.eval(d, env) for d in s.dims]
        if not all(isinstance(n, int) and not isinstance(n, bool) and n >= 0 for n in shape):
            raise LangError(f"{where}: array dimensions must be non-negative integers")
        n = math.prod(shape)
        data = [None] * n if iface else [self.new_struct(sub) for _ in range(n)] if sub else [DEFAULTS[s.type]] * n
        if s.init is not None:
            init = self.stored(s.init, env)
            if isinstance(init, Array):
                if init.shape != tuple(shape):
                    raise LangError(f"{where}: initializer has shape {fmt_shape(init.shape)}, "
                                    f"'{s.name}' has shape {fmt_shape(shape)}")
                data = [coerce(s.type, x, where) for x in init.data]
            else:
                data = [coerce(s.type, init, where) for _ in range(n)]      # one copy per element
        env[s.name] = [s.type, Array(shape, data), True, "const" if s.const else None]

    @staticmethod
    def new_collection(typ):
        return MapValue(typ.key, typ.value) if isinstance(typ, MapType) else SetValue(typ.elem)

    @staticmethod
    def collection_copy(typ, v, what):
        """A copy of `v` for a variable of collection type `typ`; it must be a collection of that same type."""
        return collection_check(typ, v, what).copy()

    def typed(self, typ, scope=None):
        """`typ` as a slot type: the name of an interface becomes an IfaceType that can check values."""
        scope = scope or self.scope
        if isinstance(typ, str) and not isinstance(typ, IfaceType):
            idef = scope.interfaces.get(typ)
            if idef is not None:
                return IfaceType(typ, idef)
        return typ

    def new_struct(self, rdef, blank=False):
        """A struct whose fields hold their type's default value (0, 0.0, false, ""). A `blank`
        struct has no values at all: that is what an `out` parameter starts as."""
        owner = self.owner[id(rdef)]
        fields = {}
        for f in rdef.fields:
            if isinstance(f.type, (MapType, SetType)):
                fields[f.name] = [f.type, self.new_collection(f.type), False, None]
                continue
            if f.allocatable:                                 # not allocated yet
                fields[f.name] = [self.typed(f.type, owner), None, True, None]
                continue
            sub = owner.structs.get(base_type(f.type))
            if f.type in owner.interfaces:                    # no default value: it starts unassigned
                kind = self.typed(f.type, owner)
                if f.dims is None:
                    fields[f.name] = [kind, None, False, None]
                else:
                    shape = [d.value for d in f.dims]
                    fields[f.name] = [kind, Array(shape, [None] * math.prod(shape)), True, None]
                continue
            if f.dims is None:
                if f.type.endswith("?"):
                    value = None if blank else NULL      # an optional field starts absent
                else:
                    value = self.new_struct(sub, blank) if sub else (None if blank else DEFAULTS[f.type])
                fields[f.name] = [f.type, value, False, None]
            else:
                shape = [d.value for d in f.dims]
                n = math.prod(shape)
                data = ([self.new_struct(sub, blank) for _ in range(n)] if sub
                        else [None if blank else DEFAULTS[base_type(f.type)]] * n)
                fields[f.name] = [f.type, Array(shape, data), True, None]
        rec = Struct(rdef, fields)
        for f in rdef.fields:
            if f.init is not None:                  # a declared default applies even to a blank struct
                self.apply_default(rec, f, owner)
        return rec

    def apply_default(self, rec, f, owner):
        """Give a field its declared default, evaluated in the scope the struct was defined in."""
        where = f"line {f.line}: the default of field '{f.name}' in struct '{rec.rdef.name}'"
        saved, self.scope = self.scope, owner
        try:
            value = self.eval(f.init, dict(owner.consts))
        except LangError as err:
            raise LangError(f"{where}: {err}")
        finally:
            self.scope = saved
        slot = rec.fields[f.name]
        if slot[IS_ARRAY]:
            arr = slot[VALUE]
            if isinstance(value, Array):
                if value.shape != arr.shape:
                    raise LangError(f"{where} has shape {fmt_shape(value.shape)}, the field has "
                                    f"shape {fmt_shape(arr.shape)}")
                values = value.data
            else:
                values = [value] * len(arr.data)
            slot[VALUE] = Array(arr.shape, [coerce(slot[TYPE], x, where) for x in values])
        else:
            slot[VALUE] = coerce(slot[TYPE], value, where)

    def construct(self, rdef, e, env):
        """`point(1.0, 2.0)` gives every field in order (trailing fields with a default may be left
        out); `point(x = 1.0)` gives only the named ones; positional arguments may come first.
        Fields not given keep their defaults."""
        line = f"line {e.line}"
        pos = [a for a in e.args if not isinstance(a, NamedArg)]
        named = [a for a in e.args if isinstance(a, NamedArg)]
        if len(pos) > len(rdef.fields):
            raise LangError(f"{line}: {rdef.name} has {len(rdef.fields)} field(s), got {len(pos)} value(s)")
        if not named and any(f.init is None and not isinstance(f.type, (MapType, SetType)) for f in rdef.fields[len(pos):]):
            raise LangError(f"{line}: {rdef.name}() needs all {len(rdef.fields)} field(s) "
                            f"({', '.join(f.name for f in rdef.fields)}), or name the ones you give "
                            f"(only trailing fields with a default may be left out)")
        rec = self.new_struct(rdef)
        given = set()
        for f, a in zip(rdef.fields, pos):
            self.set_field(rec, f.name, self.eval(a, env), line)
            given.add(f.name)
        for a in named:
            if a.name not in rec.fields:
                raise LangError(f"{line}: {rdef.name} has no field '{a.name}'")
            if a.name in given:
                raise LangError(f"{line}: field '{a.name}' is given twice")
            given.add(a.name)
            self.set_field(rec, a.name, self.eval(a.value, env), line)
        return rec

    def set_field(self, rec, name, value, where):
        slot = rec.fields[name]
        label = f"{where}: field '{name}' of {rec.rdef.name}"
        if isinstance(slot[TYPE], (MapType, SetType)):
            slot[VALUE] = self.collection_copy(slot[TYPE], value, label)
            return
        if not slot[IS_ARRAY]:
            slot[VALUE] = coerce(slot[TYPE], value, label)
            return
        fd = next(f for f in rec.rdef.fields if f.name == name)
        if fd.allocatable:                                    # it takes an array of any size
            if not isinstance(value, Array):
                raise LangError(f"{label} is an array, so it needs one: [...]")
            if len(value.shape) != len(fd.dims):
                raise LangError(f"{label}: it has {len(fd.dims)} dimension(s) but the value has {len(value.shape)}")
            slot[VALUE] = Array(value.shape, [coerce(slot[TYPE], x, label) for x in value.data])
            return
        arr = slot[VALUE]
        if not isinstance(value, Array) or value.shape != arr.shape:
            got = f"shape {fmt_shape(value.shape)}" if isinstance(value, Array) else type_of(value)
            raise LangError(f"{label} is an array of shape {fmt_shape(arr.shape)}, got {got}")
        slot[VALUE] = Array(arr.shape, [coerce(slot[TYPE], x, label) for x in value.data])

    def allocatable(self, name, env, line):
        """The slot of a local allocatable array, for allocate / deallocate / allocated."""
        slot = self.lookup(name, env, line)
        if len(slot) <= RANK:
            raise LangError(f"line {line}: '{name}' is not an allocatable array")
        return slot


    def not_allocated(self, name, line=None):
        where = f"line {line}: " if line else ""
        return LangError(f"{where}'{name}' is not allocated; use 'allocate {name}[...]' first")

    def show(self, v):
        if isinstance(v, bool): return "true" if v else "false"
        if isinstance(v, complex): return f"({v.real}, {v.imag})"
        if type(v) is Real32: return shortest32(v)
        if type(v) is float and (v != v or v in (kinds.INF, -kinds.INF)): return ieee_text(v)
        if isinstance(v, Struct):
            missing = v.first_unassigned()
            if missing:
                raise LangError(f"cannot print a {v.rdef.name}: its field '{missing}' has no value yet")
            return getattr(v.rdef, "shown", v.rdef.name) + "(" + ", ".join(f"{n}={'not allocated' if s[VALUE] is None and s[IS_ARRAY] else self.show(s[VALUE])}" for n, s in v.fields.items()) + ")"
        if isinstance(v, MapValue):
            return "{" + ", ".join(f"{self.show(k)}: {self.show(x)}" for k, x in v.data.items()) + "}"
        if isinstance(v, SetValue):
            return "{" + ", ".join(self.show(k) for k in v.data) + "}"
        if isinstance(v, Array):
            def rec(prefix):                       # first dimension is outermost
                d = len(prefix)
                if d == v.rank:
                    return self.show(v.data[v.section(prefix)[0][0]])
                return "[" + ", ".join(rec(prefix + (i,)) for i in range(1, v.shape[d] + 1)) + "]"
            return rec(())
        return str(v)

    def truth(self, v):
        if not isinstance(v, bool):
            raise LangError(f"condition must be logical, got {type_of(v)}")
        return v

    def lookup(self, name, env, line=None):
        if name not in env and name in PREDEFINED:         # a name the language provides, until a program declares its own
            return PREDEFINED[name]
        if name not in env:
            more = name_hint(name, [*env, *self.scope.funcs, *BUILTINS])
            raise LangError(f"line {line}: '{name}' is not declared{more}" if line else f"'{name}' is not declared{more}")
        return env[name]

    def collection_literal(self, e, env):
        """`{...}`: the items as they are written; the declared type is applied where it is stored."""
        keys = [self.eval(k, env) for k in e.keys]
        for k in keys:
            if isinstance(k, (Array, Struct, MapValue, SetValue)) or k is NULL:
                raise LangError(f"line {e.line}: a {'key' if e.kind == 'map' else 'member'} must be a single "
                                f"integer or string, not {article_for(type_of(k))}")
        if len(set(keys)) != len(keys):
            dup = next(k for i, k in enumerate(keys) if k in keys[:i])
            raise LangError(f"line {e.line}: {show_value(dup)} appears twice in this literal")
        t = self.static_type(e)                               # known for one that stands alone: println({"a": 1, "b": 2.5})
        t = t if t is not None and t.kind in ("map", "set") and t.args else None
        if e.kind == "set":
            return SetValue(t.args[0] if t is not None else None, dict.fromkeys(keys), True)
        values = [self.eval(x, env) for x in e.values]
        if t is not None:
            for x in values:
                if x is NULL:
                    raise LangError(f"line {e.line}: cannot assign null to {t.args[1]} (declare it '{t.args[1]}?' to allow null)")
            kind = t.args[1].partition("[")[0]
            if kind in NUMERIC:
                values = [Array(x.shape, [self.as_kind(kind, y, True) for y in x.data]) if isinstance(x, Array) else
                          self.as_kind(kind, x, True) for x in values]
        return MapValue(t.args[0] if t is not None else None, None, dict(zip(keys, values)), True)

    def array_literal(self, e, env, null_ok=False):
        """`[a, b, c]`. An array never holds null, so an item with no value (an optional one, or `null`) stops here, except
        when the literal is printed or stored (`null_ok`): the store then names the type it cannot hold null."""
        flags = []
        items = self.unify_literal(self.literal_values(e.items, env, flags), flags, e)
        if not null_ok:
            for i, v in enumerate(items, 1):
                if v is NULL:
                    raise LangError(f"an array cannot hold null: item {i} of the array literal has no value "
                                    f"(check with present() or use ??)")
        return Array((len(items),), items)

    def stored(self, e, env):
        """The value of `e` where it is printed, or stored in an array variable: an array literal written there may hold null
        until then (the store names the type that cannot hold it; printing shows null)."""
        if type(e) is ArrayLit:
            return self.array_literal(e, env, True)
        return self.matrix_literal(e, env, True) if type(e) is MatrixLit else self.eval(e, env)

    def literal_values(self, items, env, flags=None):
        """The values of an array literal's items: a one-dimensional array or a generator is spliced in. `flags`,
        when given, gets one entry per value: is it a literal written in the source (not spliced in)?"""
        out = []
        for x in items:
            if isinstance(x, Gen):
                got = self.generate(x, env, flags)
                out.extend(got)
                continue
            v = self.eval(x, env)
            if isinstance(v, Array):
                if v.rank != 1:
                    raise LangError("array literals hold scalars and one-dimensional arrays; "
                                    "use reshape() to build a matrix")
                out.extend(v.data)
                if flags is not None:
                    flags.extend([False] * len(v.data))
            else:
                out.append(v)
                if flags is not None:
                    flags.append(_is_literal(x))
        return out

    def real_if_real(self, e, result):
        """The sum or product of nothing (or a matrix product with no inner dimension) is whole-number zero or one here,
        because an empty array does not know its elements' type; when the program says the answer is a real or an int8, it is."""
        empty = (type(result) is int) or (isinstance(result, Array) and result.data and all(type(x) is int for x in result.data))
        if not empty:
            return result
        t = self.static_type(e)
        if t is None or t.kind not in ("real", "real32", "complex", "int8", "int16", "int32"):
            return result
        make = float if t.kind == "real" else complex if t.kind == "complex" else Real32 if t.kind == "real32" else INT_CLASS[t.kind]
        if any(x not in (0, 1) for x in (result.data if isinstance(result, Array) else [result])):
            return result
        if isinstance(result, Array):
            return Array(result.shape, [make(x) for x in result.data])
        return make(result)

    def static_type(self, node):
        """The type the checker worked out for `node`, or None (the checker is run the first time this is asked)."""
        if getattr(self, "_types", None) is None:
            try:
                from .typecheck import infer
                self._types = infer(self.unit, self).types
            except Exception:
                self._types = {}
        t = self._types.get(id(node))
        return t if t is not None and t.known else None

    def fallback(self, e, value):
        """The right side of `x ?? y` once x is null: a number takes the kind of x's type (`real32? ?? 0.5` is a real32)."""
        t = self.static_type(e.left)
        if t is not None and t.rank == 0 and t.kind in NUMERIC and type_of(value) in NUMERIC and type_of(value) != t.kind:
            return coerce(t.kind, value, "the fallback of ??")
        if t is not None and t.rank > 0 and t.kind in NUMERIC and type(value) is Array and any(type_of(x) != t.kind for x in value.data):
            return Array(value.shape, [coerce(t.kind, x, "the fallback of ??") for x in value.data])     # (get(m, k) ?? [1, 2])
        return value

    def unify_literal(self, values, flags, e=None):
        """The values of an array or matrix literal as one kind: the kind the checker gave it, from what is written (a
        number literal takes the kind of the other items, and with only literals the widest: [1, 2.5] is [1.0, 2.5]), so
        it does not depend on which values are there when it runs (an empty generator, say). When the checker gave none:
        a literal next to an int32 or a real32 takes that kind, and numbers of different kinds are all the widest."""
        t = self.static_type(e) if e is not None and values else None
        if t is not None and t.kind in NUMERIC and not t.optional:
            return [self.as_kind(t.kind, v, lit) for v, lit in zip(values, flags)]
        if not values or any(type_of(v) not in NUMERIC for v in values):
            return values
        narrow = [type(v) for v in values if type(v) in NARROW_CLASSES]
        if narrow:
            cls = max(narrow, key=NARROW_CLASSES.index)
            values = [cls(v) if type(v) is int and lit and _fits(cls, v) else v for v, lit in zip(values, flags)]
        if any(type(v) is Real32 for v in values):
            values = [SINGLE_LITERALS.get(v) or single_literal(v) if type(v) is float and lit else v
                      for v, lit in zip(values, flags)]
        kinds_seen = {type_of(v) for v in values}
        if len(kinds_seen) > 1:
            kind = None
            for k in kinds_seen:
                kind = k if kind is None else result_kind(kind, k)
            values = [tag(kind, v, "an array literal") if type_of(v) != kind else v for v in values]
        return values

    def matrix_literal(self, e, env, null_ok=False):
        """`[1, 2, 3; 4, 5, 6]`: the rows in reading order, stored by columns like every matrix. An item with no value stops
        it as in `array_literal`, naming its row and place in the row."""
        flat = []
        for n, row in enumerate(e.rows, 1):
            for m, x in enumerate(row, 1):
                v = self.eval(x, env)
                if isinstance(v, Array):
                    raise LangError(f"line {e.line}: a matrix literal holds single values, but row {n}, "
                                    f"item {m} is an array; use reshape() or build the rows separately")
                flat.append(v)
        flat = self.unify_literal(flat, [_is_literal(x) for row in e.rows for x in row], e)
        rows, cols = len(e.rows), len(e.rows[0])
        if not null_ok:
            for i, v in enumerate(flat):
                if v is NULL:
                    raise LangError(f"an array cannot hold null: row {i // cols + 1}, item {i % cols + 1} of the matrix literal "
                                    f"has no value (check with present() or use ??)")
        return Array((rows, cols), [flat[i * cols + j] for j in range(cols) for i in range(rows)])

    def generate(self, g, env, flags=None):
        """`(value do i = lo, hi, step)`: i exists only here, and hides any variable of the same name."""
        lo, hi = self.eval(g.lo, env), self.eval(g.hi, env)
        step = self.eval(g.step, env) if g.step is not None else 1
        for what, v in (("start", lo), ("end", hi), ("step", step)):
            if not isinstance(v, int) or isinstance(v, bool):
                raise LangError(f"line {g.line}: the {what} of a generator must be an integer, got {type_of(v)}")
        if step == 0:
            raise LangError(f"line {g.line}: generator step cannot be zero")
        inner = dict(env)
        out = []
        for i in range(lo, hi + 1 if step > 0 else hi - 1, step):
            inner[g.var] = ["int", i, False, None]
            out.extend(self.literal_values(g.body, inner, flags))
        return out

    # -- subscripts and references
    def subscripts(self, arr, args, env, line, name):
        if len(args) != arr.rank:
            raise LangError(f"line {line}: '{name}' has {arr.rank} dimension(s) but {len(args)} subscript(s) were given")
        subs = []
        for d, (a, n) in enumerate(zip(args, arr.shape), 1):
            where = f" in dimension {d}" if arr.rank > 1 else ""
            if isinstance(a, Slice):
                step = 1 if a.step is None else self.eval(a.step, env)
                self.require_int(step, line)
                if step == 0:
                    raise LangError(f"line {line}: the step of a section cannot be zero")
                if step < 0 and (a.lo is None or a.hi is None):
                    raise LangError(f"line {line}: a section with a negative step needs both ends: "
                                    f"write {name}[{n}:1:{step}] to run backwards")
                lo = self.eval(a.lo, env) if a.lo else 1
                hi = self.eval(a.hi, env) if a.hi else n
                self.require_int(lo, line); self.require_int(hi, line)
                if (lo <= hi if step > 0 else lo >= hi) and (not 1 <= lo <= n or not 1 <= hi <= n):
                    text = f"{lo}:{hi}" if a.step is None else f"{lo}:{hi}:{step}"
                    raise LangError(f"line {line}: slice {text} out of bounds 1..{n}{where}")
                subs.append((lo, hi) if step == 1 else (lo, hi, step))
            else:
                i = self.eval(a, env)
                self.require_int(i, line)
                if not 1 <= i <= n:
                    raise LangError(f"line {line}: index {i} out of bounds 1..{n}{where}")
                subs.append(i)
        return tuple(subs)

    def require_int(self, v, line):
        if not isinstance(v, int) or isinstance(v, bool):
            raise LangError(f"line {line}: array index must be integer")

    def resolve(self, t, env, line):
        """Turn a variable, array element, array section or struct field into a reference."""
        if isinstance(t, FieldAccess):
            return self.resolve_field(t, env, line)
        if not isinstance(t, (Var, Apply)):
            raise LangError(f"line {line}: this must be a variable or array element")
        slot = self.lookup(t.name, env, line)
        if slot[IS_ARRAY] and slot[VALUE] is None:
            raise self.not_allocated(t.name, line)
        if isinstance(t, Var):
            return Ref(slot, None, t.name)
        if isinstance(slot[TYPE], (MapType, SetType)):
            return self.collection_ref(slot, t.name, t.bracket, t.args, env, line, chain=t.chain)
        if t.chain is not None:
            raise self.no_chain(t.name, line)
        if not t.bracket and (slot[IS_ARRAY] or slot[TYPE] in TEXT):
            raise LangError(f"line {line}: index with brackets: write {t.name}[...], not {t.name}(...)")
        if not slot[IS_ARRAY]:
            if slot[TYPE] in TEXT:
                return Ref(slot, self.substring_bounds(slot, t.args, env, line, t.name), t.name)
            raise LangError(f"line {line}: '{t.name}' is not an array")
        return Ref(slot, self.subscripts(slot[VALUE], t.args, env, line, t.name), t.name)

    def collection_ref(self, slot, name, bracket, args, env, line, parent=None, field=None, chain=None):
        """`age["ann"]` or `r.ages["ann"]`: a reference to one entry of a map. With `chain` (`m[key][i]`) it is a
        reference to part of an entry that is an array: an ordinary array reference onto the stored array, so
        reading, writing, passing as inout and the aliasing check all work as they do for any array."""
        if not isinstance(slot[TYPE], MapType):
            raise LangError(f"line {line}: '{name}' is a set, which has no entries to index; "
                            f"test a member with has({name}, x)")
        if not bracket or len(args) != 1 or isinstance(args[0], Slice):
            raise LangError(f"line {line}: '{name}' is a map: look up one key with {name}[key]")
        key = check_key(slot[TYPE].key, self.eval(args[0], env), f"line {line}: the map '{name}'")
        entry = MapKey(key, line)
        if chain is not None:
            return self.entry_part(slot, name, entry, chain, env, line, parent, field)
        if parent is None:
            return Ref(slot, entry, name)
        return Ref(slot, entry, name, parent.root, parent.rsubs, parent.fpath + (field,))

    @staticmethod
    def no_chain(name, line):
        return LangError(f"line {line}: '{name}' is not a map, so it takes one subscript list: "
                         f"write {name}[i, j] for a matrix")

    def entry_part(self, slot, name, entry, chain, env, line, parent, field):
        """`m[key][i]`: a reference into the array stored under `key`."""
        valtype = slot[TYPE].value
        if not isinstance(valtype, ArrayOf):
            what = ("a set, so test a member with has(m[key], x)" if isinstance(valtype, SetType)
                    else f"one {valtype}, not an array, so it takes no second subscript")
            raise LangError(f"line {line}: an entry of '{name}' is {what}")
        arr = self.read(Ref(slot, entry, name))                  # a missing key is the usual missing-key error
        if len(chain) != arr.rank:
            raise LangError(f"line {line}: this entry of '{name}' is {describe_array_type(str(valtype))}, "
                            f"so it takes {arr.rank} subscript{'s' if arr.rank != 1 else ''}, got {len(chain)}")
        part = [valtype.elem, arr, True, None]                   # a view of the stored array (changed in place)
        subs = self.subscripts(arr, chain, env, line, name)
        shown = f"{name}[{show_value(entry.key)}]"
        if parent is None:
            return Ref(part, subs, shown, slot, entry)
        return Ref(part, subs, shown, parent.root, parent.rsubs, parent.fpath + (field, ("key", entry.key)))

    def substring_bounds(self, slot, args, env, line, name):
        """The (lo, hi) of s[lo:hi], 1-based and inclusive, either end optional, as a one-entry subscript list."""
        text = slot[VALUE]
        if text is None:
            raise LangError(f"line {line}: '{name}' is used before it is assigned")
        if text is NULL:
            raise LangError(f"line {line}: {text_null(name)}")
        if len(args) == 1 and not isinstance(args[0], Slice):          # s[i]: one character
            i = self.eval(args[0], env)
            if type_of(i) not in INT_RANGE:
                raise LangError(f"line {line}: the index of '{name}' must be an integer")
            if not 1 <= i <= len(text):
                raise LangError(f"line {line}: index {i} out of bounds 1..{len(text)}")
            return [(int(i), int(i))]
        if len(args) != 1:
            raise LangError(f"line {line}: '{name}' is a string; take one character with {name}[i] or part of it with {name}[lo:hi]")
        if args[0].step is not None:
            raise LangError(f"line {line}: a substring has no step; write {name}[lo:hi]")
        lo = 1 if args[0].lo is None else self.eval(args[0].lo, env)
        hi = len(text) if args[0].hi is None else self.eval(args[0].hi, env)
        if type_of(lo) not in INT_RANGE or type_of(hi) not in INT_RANGE:
            raise LangError(f"line {line}: substring bounds of '{name}' must be integers")
        if lo < 1 or hi > len(text) or lo > hi + 1:
            raise LangError(f"line {line}: substring {name}[{lo}:{hi}] is outside the string "
                            f"(length {len(text)})")
        return [(int(lo), int(hi))]

    def is_reference(self, e, env):
        """Does this expression name storage (a variable, array element or field)?"""
        if isinstance(e, FieldAccess):
            return (e.args is None or e.bracket) and self.is_reference(e.base, env)       # (x.area() is a call, not storage)
        return isinstance(e, Var) or (isinstance(e, Apply) and e.name in env)

    def struct_of(self, base, env, line, temp_ok=False):
        """The Struct that `base` names, with the variable it lives in: (struct, ref to it)."""
        if self.is_reference(base, env):
            ref = self.resolve(base, env, line)
            value = self.read(ref)
            if isinstance(value, Array):
                raise LangError(f"line {line}: '{ref[2]}' is an array; pick one element before using a field")
            if value is NULL:
                raise LangError(f"line {line}: '{ref[2]}' is null, so it has no fields (check with present())")
            if not isinstance(value, Struct):
                raise LangError(f"line {line}: '{ref[2]}' is not a struct")
            return value, ref
        if not temp_ok:
            raise LangError(f"line {line}: cannot assign to a field of a computed value")
        value = self.eval(base, env)
        if not isinstance(value, Struct):
            raise LangError(f"line {line}: this value is not a struct")
        return value, Ref([value.rdef.name, value, False, "const"], None, value.rdef.name)

    def resolve_field(self, t, env, line, temp_ok=False):
        it = self.iface_of(t.base, env)
        if it is not None:
            raise LangError(f"line {line}: '{t.field}' is not available through {it}: "
                            f"a value of an interface type has only the functions it lists")
        rec, ref = self.struct_of(t.base, env, line, temp_ok)
        slot = rec.fields.get(t.field)
        if slot is None:
            what = "field or function" if t.args is not None and not t.bracket else "field"
            raise LangError(f"line {line}: {rec.rdef.name} '{ref[2]}' has no {what} '{t.field}'")
        name = f"{ref[2]}.{t.field}"
        fpath = ref.fpath + (t.field,)
        if t.args is None:
            return Ref(slot, None, name, ref.root, ref.rsubs, fpath)
        if isinstance(slot[TYPE], (MapType, SetType)):
            return self.collection_ref(slot, name, t.bracket, t.args, env, line, ref, t.field, t.chain)
        if t.chain is not None:
            raise self.no_chain(name, line)
        if not slot[IS_ARRAY]:
            raise LangError(f"line {line}: field '{name}' is not an array")
        if not t.bracket:
            raise LangError(f"line {line}: index with brackets: write {t.field}[...], not {t.field}(...)")
        return Ref(slot, self.subscripts(slot[VALUE], t.args, env, line, name), name, ref.root, ref.rsubs, fpath)

    def read(self, ref):
        slot, subs, name = ref
        if subs is None:
            return slot[VALUE]
        if isinstance(subs, MapKey):
            if subs.key not in slot[VALUE].data:
                raise LangError(f"line {subs.line}: the map '{name}' has no key {show_value(subs.key)} "
                                f"(test with has({name}, key), or use get({name}, key) ?? default)")
            return slot[VALUE].data[subs.key]
        if not slot[IS_ARRAY]:                  # a substring
            return slot[VALUE][subs[0][0] - 1:subs[0][1]]
        positions, shape = slot[VALUE].section(subs)
        data = slot[VALUE].data
        if not shape:                       # every subscript was a scalar
            return data[positions[0]]
        return Array(shape, [data[p] for p in positions])


    # -- expressions
    def settled(self, e, left, env):
        """`false and x`, `true or x`: `left`, without working out `x`. An array `x` still gives an array, so it is worked out;
        its type says which it is. Constants and field defaults are worked out before the types are known (they have no
        side effects): there, and where the type is unknown, `x` is tried and an error in it does not count."""
        t = (getattr(self, "_types", None) or {}).get(id(e.right))
        if t is not None and t.known and t.rank == 0:
            return left
        if t is not None and t.known:
            return self.binary(e.op, left, self.eval(e.right, env))
        try:
            right = self.eval(e.right, env)
        except LangError:
            return left
        return self.binary(e.op, left, right) if isinstance(right, Array) else left

    def eval(self, e, env):
        k = type(e)
        if k in (Num, Str, Bool): return e.value
        if k is Var:
            slot = self.lookup(e.name, env)
            v = slot[VALUE]
            if v is None and slot[IS_ARRAY]:
                raise self.not_allocated(e.name)
            if v is None:
                raise LangError(f"'{e.name}' is used before it is assigned")
            return v
        if k is ArrayLit:
            return self.array_literal(e, env)
        if k is MatrixLit:
            return self.matrix_literal(e, env)
        if k is Marked:
            raise LangError(f"line {e.line}: '@' marks an argument of a call statement, as in call swap(@x, @y)")
        if k is CollLit:
            return self.collection_literal(e, env)
        if k is FieldAccess:
            return self.field_value(e, env)
        if k is NamedArg:
            raise LangError("named arguments are only for building structs")
        if k is Unary:
            v = self.eval(e.operand, env)
            if v is NULL:
                raise LangError(f"'{e.op}' cannot be used with null; check with present() or use ??")
            if isinstance(v, Struct):
                raise LangError(f"structs cannot be used with '{e.op}'; use their fields")
            if isinstance(v, (MapValue, SetValue)):
                raise LangError(f"a {type_of(v)} cannot be used with '{e.op}'")
            f = (lambda x: not self.truth(x)) if e.op == "not" else self.negate if e.op == "-" else (lambda x: x)
            return Array(v.shape, [f(x) for x in v.data]) if isinstance(v, Array) else f(v)
        if k is Binary:
            if e.op == "??":                          # the right side is only evaluated when needed
                left = self.eval(e.left, env)
                if left is not NULL:
                    return left
                return self.fallback(e, self.eval(e.right, env))
            left = self.eval(e.left, env)
            if type(left) is bool and (e.op == "and" and not left or e.op == "or" and left):
                return self.settled(e, left, env)
            right = self.eval(e.right, env)
            if type(left) is not type(right):
                left, right = self.adapt_literals(e, left, right)
                if e.op in ("==", "/=") and (left is NULL and type(right) is Array and type(e.left) is not Null
                                             or right is NULL and type(left) is Array and type(e.right) is not Null):
                    items = right if left is NULL else left     # v == k, where k has no value: no element equals it
                    return Array(items.shape, [e.op == "/="] * len(items.data))
            return self.binary(e.op, left, right)
        if k is Null: return NULL
        if k is Apply: return self.apply(e, env)
        if k is SelectExpr: return self.select_expr(e, env)
        raise LangError(f"cannot evaluate {k.__name__}")

    def adapt_literals(self, e, left, right):
        """A real literal next to a real32 value is a real32 (as in Fortran, where `x * 2.0` is single
        precision when x is), instead of promoting the whole expression to a double. In the same way a whole-number
        literal next to an int32 is an int32, so `i + 1` and `seed *% 1103515245` stay 32 bits wide."""
        if type(right) is float and _is_literal(e.right) and _is_real32(left):
            right = SINGLE_LITERALS.get(right) or single_literal(right)
        elif type(left) is float and _is_literal(e.left) and _is_real32(right):
            left = SINGLE_LITERALS.get(left) or single_literal(left)
        elif type(right) is int and _is_literal(e.right) and _narrow_int(left) and _fits(_narrow_int(left), right):
            right = _narrow_int(left)(right)      # a whole-number literal next to an int32 is an int32 (int8, int16 too)
        elif type(left) is int and _is_literal(e.left) and _narrow_int(right) and _fits(_narrow_int(right), left):
            left = _narrow_int(right)(left)
        return left, right

    def negate(self, x):
        t = type(x)
        if t is float or t is complex:
            return -x
        if t is bool:
            raise LangError("'-' needs a number, got logical")
        if t is str:
            raise LangError("'-' needs a number, got string")
        return tag(TYPE_NAMES[t], -x, f"negating {x}")


    def iface_of(self, base, env):
        """The interface an expression was declared with: a variable, an element, a parameter, or a call of a
        function that returns one. None for anything else (a plain struct, a field)."""
        if isinstance(base, Var) or (isinstance(base, Apply) and base.bracket):
            slot = env.get(base.name)
            typ = slot[TYPE] if slot is not None else None
        elif isinstance(base, FieldAccess) and (base.args is None or base.bracket) and self.plain_path(base.base, env):
            owner = self.eval(base.base, env)
            slot = owner.fields.get(base.field) if isinstance(owner, Struct) else None
            typ = slot[TYPE] if slot is not None else None
        else:
            typ = None
        return typ if isinstance(typ, IfaceType) else None

    def plain_path(self, e, env):
        """Is `e` a variable, an element or a field path whose value can be looked at twice without side effects?"""
        if isinstance(e, Var):
            return e.name in env
        if isinstance(e, Apply):
            return e.bracket and e.name in env and all(self.plain_index(a, env) for a in e.args)
        if isinstance(e, FieldAccess):
            return (e.args is None or e.bracket and all(self.plain_index(a, env) for a in e.args)) \
                and self.plain_path(e.base, env)
        return False

    def plain_index(self, e, env):
        if isinstance(e, (Num, Str, Bool)):
            return True
        if isinstance(e, Var):
            return e.name in env
        if isinstance(e, Unary):
            return self.plain_index(e.operand, env)
        if isinstance(e, Binary):
            return self.plain_index(e.left, env) and self.plain_index(e.right, env)
        return False


    shape_arg = None                                  # the argument of size(), shape() and the like being worked out

    def field_value(self, e, env):
        ref = self.resolve_field(e, env, e.line, temp_ok=True)
        v = self.read(ref)
        if v is None:
            if ref[0][IS_ARRAY]:
                raise self.not_allocated(ref[2], e.line)
            raise LangError(f"line {e.line}: field '{ref[2]}' is used before it is assigned")
        if type(v) is Array and e is not self.shape_arg:
            self.whole_array(v, ref, e.line)
        return v

    def whole_array(self, v, ref, line):
        """Every element of the array field `ref` (or the part `v` of it) must have a value: those of an `out` struct start with
        none. (An element of an interface type is looked at where it is used.)"""
        if ref[0][TYPE] in DEFAULTS and any(x is None for x in v.data):
            raise LangError(f"line {line}: field '{ref[2]}' is used before it is assigned")

    # -- select case


    def case_value(self, e, env, line):
        """A case value is a literal, a signed number or a `const` name."""
        if isinstance(e, Var):
            slot = self.lookup(e.name, env, line)
            if slot[INTENT] != "const" or slot[IS_ARRAY]:
                raise LangError(f"line {line}: case value '{e.name}' is not a scalar const")
            return slot[VALUE]
        v = literal_value(e)
        if v is NOT_LITERAL:
            raise LangError(f"line {line}: a case value must be a literal or the name of a const")
        return v

    def select_index(self, subject, groups, env, line):
        """Which group of case values (a list, or None for default) matches the subject: its index,
        the default's index when nothing matches, or None. The values are evaluated now, checked
        against the subject's type, and must not overlap."""
        v = self.eval(subject, env)
        typ = type_of(v)
        if typ not in INT_RANGE and typ not in ("string", "logical"):
            raise LangError(f"line {line}: select case needs an integer, string or logical value, got {typ}")
        if typ in INT_RANGE:
            typ = "int"                               # any integer width matches the integer case values
        entries, default = [], None                   # entries: (lo, hi, is_point, group)
        for n, values in enumerate(groups):
            if values is None:
                default = n
                continue
            for item in values:
                point = not isinstance(item, Slice)
                lo = self.case_value(item if point else item.lo, env, line) if point or item.lo is not None else None
                hi = lo if point else self.case_value(item.hi, env, line) if item.hi is not None else None
                for x in (lo, hi):
                    if x is not None and typ != ("int" if type_of(x) in INT_RANGE else type_of(x)):
                        raise LangError(f"line {line}: case value {show_value(x)} is {type_of(x)}, "
                                        f"but the select value is {typ}")
                if not point and typ == "logical":
                    raise LangError(f"line {line}: a logical case value cannot be a range")
                if lo is not None and hi is not None and lo > hi:
                    raise LangError(f"line {line}: the range {show_range(lo, hi, False)} is empty")
                entries.append((lo, hi, point, n))
        check_overlap([e[:3] for e in entries], line)
        for lo, hi, _, n in entries:
            if (lo is None or lo <= v) and (hi is None or v <= hi):
                return n
        return default

    def as_kind(self, kind, v, literal):
        """The number `v` of an array literal or a select expression as the `kind` the checker gave it (a real literal made
        a real32 is the single nearest to what is written)."""
        if v is NULL or type_of(v) == kind or type_of(v) not in NUMERIC:
            return v
        if kind == "real32" and type(v) is float and literal:
            return SINGLE_LITERALS.get(v) or single_literal(v)
        return tag(kind, v, "an array literal")

    def select_expr(self, e, env):
        n = self.select_index(e.subject, [a.values for a in e.arms], env, e.line)
        v = self.eval(e.arms[n].value, env)
        t = self.static_type(e)
        if t is not None and t.kind in NUMERIC and isinstance(v, Array):
            return Array(v.shape, [self.as_kind(t.kind, x, True) for x in v.data])
        if t is not None:                                      # the kind of what is written
            return self.as_kind(t.kind, v, _is_literal(e.arms[n].value)) if t.kind in NUMERIC else v
        t, kinds = type_of(v), arm_types(e.arms)      # kinds: arms whose type is known without evaluating
        if kinds - {t}:
            if kinds <= {"int", "real"} and t in ("int", "real"):
                return float(v)                       # integer arms widen to real next to a real arm
            raise LangError(f"line {e.line}: the arms of a select expression have different types "
                            f"({' and '.join(sorted(kinds | {t}))})")
        return v

    def common_shape(self, values):
        shapes = {v.shape for v in values if isinstance(v, Array)}
        if len(shapes) > 1:
            a, b = sorted(shapes)[:2]
            raise LangError(f"array shape mismatch: {fmt_shape(a)} vs {fmt_shape(b)}")
        return shapes.pop()

    def binary(self, op, a, b):
        ta = type(a)
        if ta is type(b):                              # the common case: two plain integers or two doubles
            if ta is int:
                f = FAST_INT.get(op)
                if f is not None:
                    r = f(a, b)
                    if type(r) is int and not LO64 <= r <= HI64:
                        raise LangError(f"integer overflow: {a} {op} {b} does not fit in 64 bits "
                                        f"(use {op}% to wrap)")
                    return r
            elif ta is Int32:                          # two int32 values: check each result against 32 bits
                f = FAST_INT.get(op)
                if f is not None:
                    r = f(a, b)
                    if type(r) is not int:
                        return r                       # a comparison
                    if not LO32 <= r <= HI32:
                        raise LangError(f"{a} {op} {b}: {r} does not fit in int32 (32 bits)")
                    return Int32(r)
            elif ta is float:
                f = FAST_FLOAT.get(op)
                if f is not None:
                    try:
                        r = f(a, b)
                    except ZeroDivisionError:
                        if kinds.IEEE:
                            return ieee_div(a, b)
                        raise LangError("division by zero")
                    if type(r) is float and r - r != 0 and not kinds.IEEE and a - a == 0 and b - b == 0:
                        raise LangError(f"{a} {op} {b} is too large for a real (use 'use ieee' to get Infinity)")
                    return r
            elif ta is Real32:                         # two single-precision values: round each result
                f = FAST_FLOAT.get(op)
                if f is not None:
                    try:
                        r = f(a, b)
                    except ZeroDivisionError:
                        if kinds.IEEE:
                            return Real32(ieee_div(a, b))
                        raise LangError("division by zero")
                    if type(r) is not float:
                        return r                       # a comparison
                    try:
                        r32 = _F32.unpack(_F32.pack(r))[0]
                        if r32 - r32 == 0 or kinds.IEEE or r - r != 0:
                            return Real32(r32)
                    except OverflowError:
                        pass
                    # too large for a real32: the general path reports it
        if a is NULL or b is NULL:
            if op in ("==", "/="):
                return (a is b) == (op == "==")
            raise LangError(f"operator {op!r} cannot be used with null; check with present() or use ??")
        for x in (a, b):
            if isinstance(x, (MapValue, SetValue)):
                if op in ("==", "/="):
                    return collection_equal(a, b) == (op == "==")
                hint = "; maps and sets can be compared with == and /=, not ordered" \
                    if op in ("<", "<=", ">", ">=") else ""
                raise LangError(f"a {type_of(x)} cannot be used with '{op}'{hint}")
        # whole-array operations: scalars broadcast, arrays must have the same shape
        if isinstance(a, Array) or isinstance(b, Array):
            shape = self.common_shape([a, b])
            n = math.prod(shape)
            ad = a.data if isinstance(a, Array) else [a] * n
            bd = b.data if isinstance(b, Array) else [b] * n
            return Array(shape, [self.binary(op, x, y) for x, y in zip(ad, bd)])
        if isinstance(a, Struct) or isinstance(b, Struct):
            raise LangError(f"structs cannot be used with '{op}'; use their fields")
        if op in ("and", "or"):
            self.truth(a); self.truth(b)
            return (a and b) if op == "and" else (a or b)
        if op in ("<", "<=", ">", ">=") and (isinstance(a, complex) or isinstance(b, complex)):
            raise LangError(f"complex numbers cannot be ordered with '{op}'; compare abs() or the parts")
        if op in ("==", "/=", "<", "<=", ">", ">="):
            if (isinstance(a, str), isinstance(a, bool)) != (isinstance(b, str), isinstance(b, bool)):
                raise LangError(f"cannot compare {type_of(a)} with {type_of(b)} using '{op}'")
            if isinstance(a, bool) and op not in ("==", "/="):
                raise LangError(f"logicals can be compared with == and /=, not '{op}'")
            try:
                return COMPARE[op](a, b)
            except TypeError:
                raise LangError(f"cannot compare {type_of(a)} with {type_of(b)} using '{op}'")
        if isinstance(a, str) and op == "+" and isinstance(b, str):
            return a + b
        ka, kb = type_of(a), type_of(b)
        for k in (ka, kb):
            if k not in NUMERIC:
                raise LangError(f"operator {op!r} needs numbers, got {k}")
        kind = result_kind(ka, kb)
        if op[-1] == "%" and len(op) == 2:                 # +% -% *% wrap around instead of failing
            if kind not in INT_RANGE:
                raise LangError(f"operator {op!r} works on integers, got {ka} and {kb}")
            return wrap(kind, raw_arith(op[0], a, b))
        if op == "**" and kind == "real32":                 # gfortran: multiply for a whole exponent, else powf
            try:
                return Real32(single_pow(Real32(float(a)), b if isinstance(b, int) else Real32(float(b))))
            except ZeroDivisionError:
                if kinds.IEEE:
                    return Real32(kinds.INF)
                raise LangError("division by zero")
            except (ValueError, OverflowError) as err:
                if kinds.IEEE:
                    return Real32(float("nan") if isinstance(err, ValueError) else kinds.INF)
                raise LangError(f"{a} ** {b} is {'not a real number' if isinstance(err, ValueError) else 'too large'}")
        r = raw_arith(op, a, b)
        if kinds.too_large(op, a, b, r):
            raise LangError(f"{a} {op} {b} is too large for a real (use 'use ieee' to get Infinity)")
        if kind in INT_RANGE and not isinstance(r, int):    # an integer power of an integer stays an integer
            raise LangError(f"operator {op!r} on {ka} and {kb} did not give an integer")
        return tag(kind, r, f"{a} {op} {b}")

    def apply(self, e, env):
        if e.name == "present" and e.name not in env and "present" not in self.scope.funcs:
            if len(e.args) != 1 or isinstance(e.args[0], (NamedArg, Slice)):
                raise LangError(f"line {e.line}: present() takes one value")
            return self.eval(e.args[0], env) is not NULL
        if e.name == "allocated" and e.name not in env and "allocated" not in self.scope.funcs:
            if len(e.args) != 1 or not isinstance(e.args[0], Var):
                raise LangError(f"line {e.line}: allocated() needs the name of an allocatable array")
            return self.allocatable(e.args[0].name, env, e.line)[VALUE] is not None
        if e.bracket:
            if e.name in env and (env[e.name][IS_ARRAY] or env[e.name][TYPE] in TEXT
                                  or isinstance(env[e.name][TYPE], (MapType, SetType))):
                v = self.read(self.resolve(e, env, e.line))
                if v is None and isinstance(env[e.name][TYPE], IfaceType):
                    raise LangError(f"line {e.line}: an element of '{e.name}' is used before it is assigned")
                return v
            if e.name in env:
                raise LangError(f"line {e.line}: '{e.name}' is not an array")
            raise LangError(f"line {e.line}: '{e.name}' is not an array; call a function with parentheses: {e.name}(...)")
        if e.name in env:  # indexing or slicing
            if isinstance(env[e.name][TYPE], (MapType, SetType)):
                return self.read(self.resolve(e, env, e.line))
            if not env[e.name][IS_ARRAY] and env[e.name][TYPE] in TEXT:
                return self.read(self.resolve(e, env, e.line))
            if not env[e.name][IS_ARRAY]:
                raise LangError(f"line {e.line}: '{e.name}' is not an array")
            return self.read(self.resolve(e, env, e.line))
        rdef = self.scope.structs.get(e.name)
        if rdef is not None:
            return self.construct(rdef, e, env)
        if any(isinstance(a, NamedArg) for a in e.args):
            raise LangError(f"line {e.line}: named arguments are only for building structs")
        if e.args and e.name in ("size", "shape", "lbound", "ubound"):
            self.shape_arg = e.args[0]                # only its shape is looked at, so its elements need no values yet
        args = [self.eval(a, env) for a in e.args]
        if e.name in BUILTINS or e.name in ELEMENTAL:
            narrow = [_narrow_int(a) for a in args if _narrow_int(a)]
            if narrow:                                # as in a binary operation: a literal next to an int32 is an int32
                cls = max(narrow, key=NARROW_CLASSES.index)
                args = [cls(a) if type(a) is int and _is_literal(n) and _fits(cls, a) else a
                        for a, n in zip(args, e.args)]
            if any(_is_real32(a) for a in args):      # ... and a real literal next to a real32 is a real32
                args = [SINGLE_LITERALS.get(a) or single_literal(a) if type(a) is float and _is_literal(n) else a
                        for a, n in zip(args, e.args)]
            at = {"maxloc": 1, "minloc": 1, "findloc": 2}.get(e.name, 9)
            if len(args) > at and args[at] == 0 and type(e.args[at]) is not Num and isinstance(args[0], Array) and args[0].rank > 2:
                raise LangError(f"line {e.line}: {e.name}(): dimension must be 1..{args[0].rank}")    # (0, the whole array, gives another shape: written out only)
            result = self.call_builtin(e.name, args, e.line)
            if e.name in ("sum", "product", "dot_product", "matmul"):
                result = self.real_if_real(e, result)
            return result
        raise LangError(f"line {e.line}: unknown function or array '{e.name}'"
                        + name_hint(e.name, [*env, *self.scope.funcs, *self.scope.structs, *BUILTINS, *ELEMENTAL]))


    def call_builtin(self, name, args, line):
        try:
            problem = arity_problem(name, len(args))
            if problem:
                raise LangError(f"line {line}: {problem}")
            if name == "text":                   # any value as `print` shows it
                if len(args) != 1:
                    raise TypeError("needs one value")
                return args[0] if isinstance(args[0], str) else self.show(args[0])
            if name in ELEMENTAL:
                if name not in ("merge", "max", "min"):
                    for a in args:
                        bad = next((x for x in (a.data if isinstance(a, Array) else [a]) if isinstance(x, (bool, str))), None)
                        if bad is not None:
                            raise TypeError(f"needs numbers, got {type_of(bad)}")
                f = single_precision(name, ELEMENTAL[name])
                if kinds.IEEE and name in IEEE_MATH:
                    raw = f

                    def f(*xs):
                        try:
                            return raw(*xs)
                        except (ValueError, ZeroDivisionError, OverflowError) as err:
                            return ieee_math(name, xs, err)
                if not any(isinstance(a, Array) for a in args):
                    result = f(*args)
                else:
                    shape = self.common_shape(args)
                    n = math.prod(shape)
                    cols = [a.data if isinstance(a, Array) else [a] * n for a in args]
                    result = Array(shape, [f(*xs) for xs in zip(*cols)])
            else:
                result = BUILTINS[name](*args)
            return self.keep_kind(name, result, args) if name in KEEPS_KIND else result
        except LangError:
            raise
        except (ValueError, TypeError, ZeroDivisionError, OverflowError) as err:
            raise LangError(f"line {line}: {translate_error(name, args, err)}")

    def keep_kind(self, name, result, args):
        """A function of fixed-width numbers gives a result of the same width (`sqrt` of a real32 is a
        real32), and a plain integer result must still fit in 32 bits."""
        ints, single = widest_tag(args)

        def fix(x):
            t = type(x)
            if t is int:
                if abs(x) >= TOO_BIG and name in ("product", "dot_product", "matmul"):
                    raise LangError(f"{name}(): the result does not fit in {ints} ({INT_BITS[ints]} bits)" if ints is not None else
                                    f"{name}(): integer overflow (the result does not fit in 64 bits)")
                if ints is not None:
                    return make_int(ints, x, f"{name}()")
                if not LO64 <= x <= HI64:
                    raise LangError(f"{name}(): integer overflow ({x} does not fit in 64 bits)")
            elif t is float and single:
                return Real32(round32(x))
            return x

        if isinstance(result, Array):
            return Array(result.shape, [fix(x) for x in result.data])
        return fix(result)
