"""Two modules may each have a record (or interface) of one name, or one a record and the other a function. Before a program is
compiled, such a type is given a name of its own (`point_2x`); `shown` puts the written name back in what the user sees."""
import re
from dataclasses import fields, replace
from . import parser as P
from .tree import children, walk


class Apart:
    def __init__(self, unit):
        self.unit = unit
        self.written = {}                    # new name -> the name in the source
        self.names = {}                      # id(RecordDef or InterfaceDef) -> its new name
        holders = [unit, *unit.modules.values()]
        kept, others = {name for h in holders for name in h.functions}, []
        for h in holders:
            for d in [*h.records.values(), *h.interfaces.values()]:
                (others.append(d) if d.name in kept else kept.add(d.name))
        if not others:
            return
        text, n = repr(unit), 2
        for d in others:
            while f"_{n}x" in text:          # (nothing in the program may look like a new name)
                n += 1
            self.names[id(d)] = new = f"{d.name}_{n}x"
            self.written[new] = d.name
            n += 1
        # which names mean which types, worked out before anything is changed
        own = {id(h): {d.name: d for d in [*h.records.values(), *h.interfaces.values()]} for h in holders}

        def seen(start, uses):
            out = dict(start)
            for u in uses:
                there = own[id(unit.modules[u.module])]
                out.update({x: there[x] for x in u.names if x in there})
            return out

        work = []                            # (what to change, the types it sees)
        for h in holders:
            view = seen(own[id(h)], h.uses if h is not unit else ())
            for f in h.functions.values():
                work.append((f, seen(view, f.uses)))
            for d in own[id(h)].values():
                work.append((d, view))
            if h is not unit:
                work += [(d, view) for d in h.decls]
        if unit.program is not None:
            work.append((unit.program, seen(own[id(unit)], unit.program.uses)))
        used = [(u, own[id(unit.modules[u.module])]) for u in walk(unit) if isinstance(u, P.Use)]
        for node, view in work:
            new = {name: self.names[id(d)] for name, d in view.items() if id(d) in self.names}
            if new:
                self.change(node, new)
        for u, there in used:
            u.names = [self.names.get(id(there.get(x)), x) for x in u.names]
        for h in holders:
            for d in own[id(h)].values():
                if id(d) in self.names:
                    d.shown, d.name = d.name, self.names[id(d)]
            h.records = {d.name: d for d in h.records.values()}
            h.interfaces = {d.name: d for d in h.interfaces.values()}

    def typ(self, t, new):
        if isinstance(t, str):
            m = re.match(r"\w+", t)
            return new[m.group()] + t[m.end():] if m and m.group() in new else t
        if isinstance(t, (list, tuple)):
            return type(t)(self.typ(x, new) for x in t)
        if isinstance(t, P.ProcType):
            return replace(t, params=tuple((self.typ(p, new), intent) for p, intent in t.params), ret=self.typ(t.ret, new))
        if isinstance(t, (P.MapType, P.SetType, P.ArrayOf, P.ResultList)):
            return replace(t, **{f.name: self.typ(getattr(t, f.name), new) for f in fields(t) if f.name in ("key", "value", "elem", "types")})
        return t

    def change(self, node, new, local=frozenset()):
        """Rename the types mentioned in `node`; `local`: the variables of the procedure (`point(1)` is then an element of one)."""
        if isinstance(node, (P.Function, P.Program)):
            local = {n.name for n in walk(node.body) if isinstance(n, P.Decl)}
            if isinstance(node, P.Function):
                local |= {name for _, name, _ in node.params}
                node.params = [(self.typ(t, new), name, intent) for t, name, intent in node.params]
                node.ret = self.typ(node.ret, new)
        elif isinstance(node, P.Decl):
            node.type = self.typ(node.type, new)
        elif isinstance(node, P.IsType):
            node.type = new.get(node.type, node.type)
        elif isinstance(node, P.Case) and isinstance(node.values, str):
            node.values = new.get(node.values, node.values)
        elif isinstance(node, P.RecordDef):
            node.implements = [(new.get(name, name), line) for name, line in node.implements]
        elif isinstance(node, P.Apply) and node.name not in local:
            node.name = new.get(node.name, node.name)
        for c in children(node):
            self.change(c, new, local)

    def shown(self, text):
        """`text` (a message) with the names the source uses."""
        out = re.sub(r"\w+", lambda m: self.written.get(m.group(), m.group()), text)
        words = set(re.findall(r"\w+", text))
        both = any(w in self.written and any(x != w and self.written.get(x, x) == self.written[w] for x in words) for w in words)
        return out + (" (two types share that name)" if both else "")

    def c_text(self, text):
        """The C text of the program, with the names the source uses in what it prints."""
        def one(m):
            s = m.group()
            return re.sub(r"\w+", lambda w: self.written.get(w.group(), w.group()), s) if s[0] == '"' else s
        return re.sub(r'"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])+\'|//[^\n]*|/\*.*?\*/', one, text, flags=re.S)
