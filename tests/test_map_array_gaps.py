"""Maps of arrays: sections of an entry (`m["k"][1, :]`), `get(m, k)` of an array, module constants, entries of one map in one call,
loops. Each program is run compiled and by the interpreter, and the two must agree."""
import os, re, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from test_compile import boreas, same_as_interpreter

VALUES = {"int": ["1", "2", "3", "4", "5", "6"],
          "string": ['"ab"', '"c"', '""', '"dd"', '"eee eee eee eee eee eee eee eee"', '"z"'],
          "real32": ["1.5", "2.5", "3.0", "4.0", "5.5", "6.0"]}

# In the programs T is the kind of the values and L1 to L6 are values of it; `; ` ends a line.
DEFS = """module store
  public const map[string, T[]] :: fixed = {"a": [L1, L2], "b": [L3]}
  public map[string, T[]] :: live
end module
record box
  map[string, T[]] :: m
  map[string, T[,]] :: q
  int :: n = 1
end record
function idx(int :: n) -> int
  print("i", n, "")
  return n
end function
function key(string :: s) -> string
  print("k", s, "")
  return s
end function
function cnt(T[] :: x) -> int
  return size(x)
end function
function same(T[] :: x) -> T[]
  T[size(x)] :: r = x
  return r
end function
subroutine vec(inout T[] :: x)
  @x[1] = L6
end subroutine
subroutine mat(inout T[,] :: x)
  @x[1, 2] = L6
end subroutine
subroutine one(inout T :: x)
  @x = L5
end subroutine
subroutine two(inout T[] :: x, inout T[] :: y)
  @x[1] = L5
  @y[1] = L6
end subroutine
subroutine pair(inout T[] :: x, T[] :: y)
  @x[1] = y[1]
  print(y)
end subroutine
subroutine pel(inout T :: x, T :: y)
  @x = y
end subroutine
subroutine vecel(inout T[] :: x, inout T :: y)
  @x[1] = L5
  @y = L6
end subroutine
subroutine giv(out T :: x)
  @x = L4
end subroutine
program t
  use store: fixed, live
  map[string, T[]] :: m
  map[string, T[,]] :: q
  map[int, T[]] :: im
  box :: b
  box[2] :: bs
  T[3] :: v = [L1, L2, L3]
  T[2, 2] :: g = [L1, L2; L3, L4]
  T :: x
  allocatable T[] :: al
  allocatable T[,] :: am
  int :: i = 2
  string :: k = "a"
  string :: s
  T :: e
  T[3] :: a
  m["a"] = [L1, L2, L3]
  m["b"] = [L4]
  q["a"] = [L1, L2, L3; L4, L5, L6]
  im[1] = [L1, L2]
  b.m["a"] = [L1, L2, L3]
  b.q["a"] = [L1, L2, L3; L4, L5, L6]
MAIN
end program
"""
CASES = {
    'rowr': 'println(q["a"][1, :], q["a"][:, 2], q["a"][:, 2:3])',
    'rowx': 'v = q["a"][2, :]; println(v); al = q["a"][:, 1]; println(al); am = q["a"][1:2, 1:2]; println(am)',
    'roww': 'q["a"][1, :] = L6; q["a"][:, 2] = [L1, L2]; println(q)',
    'rowself': 'q["a"][1, :] = q["a"][2, :]; q["a"][:, 1:2] = q["a"][:, 2:3]; println(q)',
    'rowrev': 'q["a"][1, 3:1:-1] = q["a"][1, :]; println(q)',
    'rowbad': 'println(q["a"][3, :])',
    'rowbad2': 'q["a"][1, 2:4] = L1',
    'rowbad3': 'println(q["z"][1, :])',
    'rowbad4': 'q["a"][1, :] = [L1, L2]',
    'rowrank': 'println(q["a"][1:2])',
    'rowrank2': 'q["a"][1] = L1',
    'sec': 'println(m["a"][2:3], m["a"][3:1:-1], m["a"][:]); m["a"][1:2] = [L5, L6]; m["a"][3:3] = L4; println(m)',
    'secrev': 'm["a"][3:1:-1] = m["a"]; println(m)',
    'secbad': 'println(m["a"][2:4])',
    'secord': 'println(m[key("a")][idx(1):idx(2)]); m[key("a")][idx(1):idx(2)] = [L5, L6]; println(m)',
    'secarg': 'println(cnt(m["a"][2:3]), size(m["a"][2:3]), size(q["a"][1, :]), size(q["a"], 2)); println(same(q["a"][:, 1]))',
    'secio': 'call vec(@m["a"][2:3]); println(m)',
    'secio2': 'call vec(@q["a"][1, :]); println(q)',
    'secio3': 'call vec(@q["a"][:, 2]); call mat(@q["a"][1:2, 2:3]); println(q)',
    'secio4': 'call mat(@q["a"]); println(q)',
    'secio5': 'call two(@m["a"][1:1], @m["a"][2:3]); println(m)',
    'secio6': 'call two(@m["a"][1:2], @m["b"][:]); println(m)',
    'secio7': 'call vec(@m["z"][1:2])',
    'fsec': 'println(b.m["a"][2:3], b.m["a"][3:1:-1], b.m["a"][:]); b.m["a"][1:2] = [L5, L6]; println(b)',
    'frow': 'println(b.q["a"][1, :], b.q["a"][:, 2:3]); b.q["a"][1, :] = L6; b.q["a"][:, 2] = [L1, L2]; println(b)',
    'frev': 'b.m["a"][3:1:-1] = b.m["a"]; println(b)',
    'fel2': 'println(b.q["a"][2, 3]); b.q["a"][1, 1] = L6; println(b)',
    'fio': 'call vec(@b.m["a"][2:3]); println(b)',
    'fio2': 'call vec(@b.m["a"]); call one(@b.m["a"][2]); call giv(@b.m["a"][3]); println(b)',
    'fio3': 'call vec(@b.q["a"][1, :]); call mat(@b.q["a"]); call one(@b.q["a"][2, 2]); println(b)',
    'fbs': 'bs[2].m["c"] = v; bs[2].m["c"][1] = L6; bs[2].m["c"][2:3] = L5; println(bs[2].m["c"][1:2], bs)',
    'fbad': 'println(b.m["a"][2:4])',
    'fbad2': 'println(b.m["z"][1:2])',
    'fsize': 'println(size(b.m["a"]), size(b.q["a"]), size(b.q["a"], 2), shape(b.q["a"]), size(b.m["a"][1:2]))',
    'getp': 'println(get(m, "a"), get(m, "z")); println(get(q, "a"))',
    'gett': 'print(get(m, k)); println(get(m, "z") ?? v)',
    'getq': 'println(get(m, "z") ?? [L6], get(m, "a") ?? [L6])',
    'getq2': 'v = get(m, "a") ?? v; println(v); al = get(m, "b") ?? v; println(al)',
    'getf': 'println(get(b.m, "a"), get(b.m, "z") ?? v)',
    'getset': 'm["c"] = get(m, "a") ?? v; m["d"] = get(m, "z") ?? v; m["a"] = get(m, "b") ?? v; println(m)',
    'getset2': 'b.m["c"] = get(b.m, "a") ?? v; b.m["d"] = get(m, "z") ?? [L6]; println(b)',
    'getset3': 'q["b"] = get(q, "z") ?? g; q["c"] = get(q, "a") ?? g; println(q)',
    'getelt': 'm["c"] = get(m, "z") ?? m["a"]; println(m)',
    'getcnt': 'println(cnt(get(m, "a") ?? v), size(get(m, "z") ?? v))',
    'getpres': 'println(present(get(m, "a")), present(get(m, "z")), get(m, "z") == null)',
    'getcalc': 'println((get(m, "z") ?? v) == L1)',
    'const': 'println(fixed["a"], fixed["a"][2], fixed, size(fixed), has(fixed, "b"))',
    'const2': 'v[1:2] = fixed["a"]; println(v, fixed["a"][1:1]); m = fixed; println(m); do s in keys(fixed); println(s); end do',
    'const3': 'println(fixed["z"])',
    'const4': 'println(get(fixed, "a") ?? v)',
    'live': '@live["a"] = v; @live["a"][2] = L6; @live["a"][1:1] = L5; println(live, live["a"][2:3])',
    'live2': '@live["a"] = v; call vec(@live["a"]); call one(@live["a"][2]); println(live); println(get(live, "a") ?? v)',
    'lconst': 'const map[string, T[]] :: c = {"a": [L1, L2]}; println(c, c["a"][1:2])',
    'litvar': 'm = {"x": v, "y": [L1], "z": v[1:2], "w": m["a"], "u": same(v)}; println(m)',
    'litget': 'm = {"x": m["b"], "y": get(m, "a") ?? v}; println(m)',
    'litel': 'm = {"x": [m["a"][1], b.m["a"][2]], "y": [x, L1]}; println(m)',
    'litel2': 'v = [b.m["a"][1], L2, b.m["a"][i]]; println(v, [b.m["a"][1], b.q["a"][1, 1]])',
    'litempty': 'm = {"x": [], "y": [L1]}; m["q"] = []; println(m)',
    'litmat2': 'q = {"x": g, "y": [L1, L2; L3, L4]}; println(q, {"x": g})',
    'litp': 'println({"x": v, "y": [L1]}, size({"x": v}))',
    'loopal': 'do k, al in m; println(k, al); end do; println(k, al)',
    'loopmod': 'do s, a in m; m["b"] = [L6]; println(a); end do; println(m)',
    'loopf': 'do s, a in b.m; println(s, a); end do',
    'looplive': '@live["a"] = v; do s, a in live; println(s, a); end do',
    'loopfix': 'do s, a in fixed; println(s, a); end do',
    'loopel': 'do e in m["a"]; println(e); end do; do e in b.m["a"][1:2]; println(e); end do',
    'loopel2': 'do e in get(m, "z") ?? v; println(e); end do',
    'loopset': 'do s, a in m; a[1] = L6; println(a); end do; println(m)',
    'arith': 'println(m["a"] == v, any(m["a"] == L1), m["a"] == b.m["a"], q["a"] == L1)',
    'whole2': 'm["a"] = m["a"][3:1:-1]; m["b"] = m["a"]; q["a"] = transpose(q["a"]); println(m, q)',
    'chain': 'm["c"] = q["a"][1, :]; q["n"] = q["a"][:, 1:1]; b.m["n"] = q["a"][:, 3]; println(m, q, b)',
    'where2': 'where v == L1 then; v = m["a"]; elsewhere; v = b.m["a"]; end where; println(v)',
    'where3': 'where m["a"] == L1 then; v = L6; end where; println(v)',
    'elio': 'call one(@m["a"][2]); call giv(@m["a"][3]); call one(@q["a"][1, 2]); println(m, q)',
    'elget': 'x = q["a"][i, 1]; println(x, im[1][2], im[i - 1][1:1])',
    'eq': 'println(m == {"a": [L1, L2, L3], "b": [L4]}, m /= b.m, b.m == b.m)',
    'boolk': 'if has(m, "a") then; println(m["a"][1]); end if',
    'rem': 'call remove(@m, "a"); println(m, size(m))',
    'printf': 'println(text(m["a"]), text(m["a"][1:2]))',
    'funcs': 'println(minloc(m["a"]), shape(q["a"]), reshape(m["a"], [3, 1]), flatten(q["a"]), lbound(m["a"]), ubound(m["a"]))',
    'pack': 'println(pack(m["a"], m["a"] == L1), merge(m["a"], v, v == L1))',
    'alloc': 'allocate al[2]; al = m["b"]; println(al); al = b.m["a"]; println(al)',
    'in1': 'call pair(@m["a"], m["b"]); println(m); call pair(@m["a"], m[k])',
    'in2': 'call pair(@m["a"][1:2], m["a"][3:3]); println(m); call pair(@m["a"][1:2], m["a"][2:3])',
    'in3': 'call pel(@m["a"][1], m["a"][2]); println(m); call pel(@m["a"][i], m["a"][2])',
    'in4': 'call pel(@q["a"][1, 2], q["a"][2, 2]); println(q); call pel(@q["a"][1, i], q["a"][1, 2])',
    'in5': 'call pair(@b.m["a"], b.m["c"])',
    'in6': 'b.m["c"] = v; call pair(@b.m["a"], b.m["c"]); call pair(@b.m["a"], b.m["c"][2:2]); println(b); call pair(@b.m["a"], b.m["a"][2:2])',
    'in7': 'call pair(@m["a"], im[1]); println(m)',
    'al1': 'call two(@m["a"][1:2], @m["a"][2:3])',
    'al2': 'call two(@m["a"], @m["a"][2:3])',
    'al3': 'call two(@q["a"][1, :], @q["a"][2, :]); println(q); call two(@q["a"][1, :], @q["a"][:, 2])',
    'al4': 'b.m["c"] = v; call two(@b.m["a"], @b.m["c"][2:3]); println(b); call two(@b.m["a"][1:2], @b.m["c"]); println(b); call two(@b.m["a"], @b.m["a"][1:1])',
    'al5': 'call vecel(@m["a"][2:3], @m["a"][1]); println(m); call vecel(@m["a"][1:3:2], @m["a"][3])',
    'al6': 'b.m["c"] = v; call vecel(@b.m["a"], @b.m["c"][1]); println(b)',
    'al7': 'call vecel(@m["a"], @m["b"][1]); println(m)',
    'al8': 'call vecel(@m["b"], @m["a"][7])',
    'chget': 'println(get(m, "z") ?? get(m, "y") ?? v); println(get(m, "z") ?? get(m, "b") ?? v); m["n"] = get(m, "a") ?? get(m, "b") ?? v; println(m)',
    'gett2': 'println(get(m, "a"), 1, get(m, "z"), get(q, "a"))',
    'getcmp': 'println(present(get(b.m, "a")), null == get(m, "a"), null /= get(m, "z"))',
    'getfb': 'println(get(m, "z") ?? same(v), get(m, "z") ?? m["b"], get(m, "z") ?? q["a"][1, :])',
    'getfb2': 'println(get(m, "a") ?? m["zz"], get(m, "z") ?? m["zz"])',
    'wsec': 'where q["a"][1, :] == L1 then; q["a"][1, :] = L6; end where; println(q)',
    'wbad': 'where v == L1 then; v = m["zz"]; end where',
    'wsec2': 'where m["a"][:] == L1 then; m["a"][:] = L5; elsewhere; m["a"][:] = v; end where; println(m)',
    'wf': 'where b.m["a"] == L1 then; v = b.m["a"]; end where; println(v)',
    'lp1': 'im[3] = v; println(im)',
    'lp2': 'call remove(@m, "b"); do s, a in m; println(s, a); end do; do s, a in b.m; println(s, a, size(b.m)); end do',
    'lp3': 'call remove(@m, "b"); allocate al[3]; do s, al in m; println(s, al); end do',
    'lp4': '@live["a"] = v; do s, a in live; println(s, a); end do',
    'lp5': 'do s, a in {"x": v}; println(s, a, v); end do',
    'const5': 'println(fixed["a"][1:1], size(fixed["a"])); im[2] = fixed["b"]; println(im, fixed == m, fixed["b"] == L3)',
    'const6': 'm = fixed; m["a"][1] = L6; println(m, fixed); println(cnt(fixed["a"]))',
    'const7': 'println(get(fixed, "a"), get(fixed, "z"))',
    'num': 'println(sum(m["a"]), sum(q["a"][1, :]), dot_product(m["a"], v), sum(b.m["a"]), m["a"] + 1, m["a"][1:2] * 2, matmul(q["a"], v), sum(q["a"], 1))',
    'numget': 'println(sum(get(m, "z") ?? v))',
    'nummax': 'println(maxval(m["a"]), minval(q["a"][:, 1]), abs(m["a"]), maxval(b.m["a"][1:2]))',
}

MORE_DEFS = """module store
  public const map[string, T[]] :: fixed = {"a": [L1, L2], "b": [L3]}
  public map[string, T[]] :: live
  public const map[string, set[string]] :: cs = {"a": {"p", "q"}, "b": {"r"}}
end module
record box
  map[string, T[]] :: m
  map[string, T[,]] :: q
  int :: n = 1
end record
record outer
  box :: b
end record
function pick(map[string, T[]] :: m) -> T[]
  return m["a"][1:2]
end function
function id(T :: x) -> T
  return x
end function
subroutine inp(map[string, T[]] :: m, box :: b)
  println(m["a"][1:2], b.m["a"][2:3], get(m, "a"), get(b.m, "z"), b.q["a"][1, :], size(b.m["a"]))
end subroutine
subroutine chg(inout map[string, T[]] :: m, inout box :: b)
  @m["a"][1:2] = L6
  @b.m["a"][2:3] = L5
  @b.q["a"][1, :] = m["a"]
  call vec(@b.m["a"][1:1])
  call vec(@m["b"][:])
end subroutine
subroutine mk(out map[string, T[]] :: m)
  @m["n"] = [L1, L2]
  @m["n"][2:2] = L3
end subroutine
function idx(int :: n) -> int
  print("i", n, "")
  return n
end function
function key(string :: s) -> string
  print("k", s, "")
  return s
end function
function cnt(T[] :: x) -> int
  return size(x)
end function
function same(T[] :: x) -> T[]
  T[size(x)] :: r = x
  return r
end function
subroutine vec(inout T[] :: x)
  @x[1] = L6
end subroutine
subroutine mat(inout T[,] :: x)
  @x[1, 2] = L6
end subroutine
subroutine one(inout T :: x)
  @x = L5
end subroutine
subroutine two(inout T[] :: x, inout T[] :: y)
  @x[1] = L5
  @y[1] = L6
end subroutine
subroutine pair(inout T[] :: x, T[] :: y)
  @x[1] = y[1]
  print(y)
end subroutine
subroutine pel(inout T :: x, T :: y)
  @x = y
end subroutine
subroutine vecel(inout T[] :: x, inout T :: y)
  @x[1] = L5
  @y = L6
end subroutine
subroutine giv(out T :: x)
  @x = L4
end subroutine
subroutine inglob()
  use store: live
  @live["g"] = [L1, L2]
  @live["g"][1:1] = L4
  println(live["g"][1:2], get(live, "g"))
end subroutine
program t
  use store: fixed, live, cs
  map[string, T[]] :: m
  map[string, T[,]] :: q
  map[int, T[]] :: im
  box :: b
  box[2] :: bs
  outer :: o
  map[string, set[string]] :: sm
  T[3] :: v = [L1, L2, L3]
  T[2, 2] :: g = [L1, L2; L3, L4]
  T :: x
  allocatable T[] :: al
  allocatable T[,] :: am
  int :: i = 2
  string :: k = "a"
  string :: s
  T :: e
  T[3] :: a
  m["a"] = [L1, L2, L3]
  m["b"] = [L4]
  q["a"] = [L1, L2, L3; L4, L5, L6]
  im[1] = [L1, L2]
  b.m["a"] = [L1, L2, L3]
  b.q["a"] = [L1, L2, L3; L4, L5, L6]
MAIN
end program
"""
MORE = {
    'set1': 'sm["a"] = {"x", "y"}; println(get(sm, "a"), get(sm, "z"), present(get(sm, "a")), get(sm, "z") == null)',
    'set2': 'println(cs, cs["a"], has(cs["a"], "p")); println(get(cs, "b"))',
    'set3': 'sm = cs; call add(@sm["a"], "new"); println(sm, cs)',
    'par': 'call inp(m, b); call inp(fixed, b)',
    'pario': 'call chg(@m, @b); println(m, b)',
    'parout': 'call mk(@b.m); println(b)',
    'nest': 'o.b.m["a"] = v; o.b.m["a"][2:3] = L6; println(o.b.m["a"][1:2], o, size(o.b.m["a"]), get(o.b.m, "a")); call vec(@o.b.m["a"][2:3]); println(o)',
    'arr': 'bs[idx(1)].m["a"] = v; bs[idx(1)].m[key("a")][idx(1):idx(2)] = L5; println(bs[idx(1)].m[key("a")][idx(2):idx(3)]); call vec(@bs[1].m["a"][2:3]); println(bs)',
    'arr2': 'println(bs[idx(3)].m[key("a")][idx(1):idx(2)])',
    'arr3': 'bs[1].q["a"] = g; bs[1].q["a"][:, 1] = [L5, L6]; println(bs[1].q["a"][1, :], get(bs[1].q, "a"))',
    'ord1': 'println(m[key("z")][idx(1):idx(2)])',
    'ord2': 'm[key("a")][idx(1):idx(9)] = same(v)',
    'ord3': 'm[key("a")][idx(1):idx(2)] = [L1, L2, L3]',
    'ord4': 'println(get(m, key("z")) ?? get(m, key("a")) ?? same(v))',
    'ord5': 'q[key("a")][idx(1), idx(1):idx(4)] = L1',
    'ord6': 'q[key("a")][idx(3), idx(1):idx(4)] = L1',
    'ord7': 'call two(@m[key("a")][idx(1):idx(1)], @m[key("a")][idx(2):idx(3)]); println(m)',
    'ord8': 'println(get(m, key("a")), get(m, key("z")), idx(1))',
    'ord9': 'println(b.q[key("a")][idx(1):idx(2), idx(9)])',
    'optsub': 'int? :: p = 2; println(m["a"][need(p):3], m["a"][need(p)])',
    'optsub2': 'int? :: p = 2; println(m["a"][p:3])',
    'optsub3': 'int? :: p = 2; if present(p) then; println(m["a"][p:3], b.m["a"][p], b.m["a"][p:3]); m["a"][p:3] = L6; println(m); end if',
    'optkey': 'string? :: p = "a"; if present(p) then; println(m[p][1:2], b.m[p][1:2], get(m, p) ?? v); end if',
    'optval': 'T? :: p = L1; if present(p) then; m["a"][1:2] = p; b.m["a"][1:2] = p; println(m, b); end if',
    'rk1': 'println(b.m["a"][1, 2])',
    'rk2': 'println(b.q["a"][1])',
    'rk3': 'b.q["a"][1:2] = L1',
    'st1': 'println(m["a"][1:3:2], m["a"][3:1:-2], m["a"][1:3:0])',
    'st2': 'println(m["a"][:2], m["a"][2:], b.m["a"][::2])',
    'st3': 'println(m["a"][::-1])',
    'st4': 'println(b.m["a"][::-1])',
    'st5': 'println(b.q["a"][:, 3:1:-1], q["a"][2:1:-1, :])',
    'st6': 'println(size(m["a"][3:2]), m["a"][3:2])',
    'self1': 'm["a"][1:2] = m["a"][2:3]; println(m); m["a"][2:3] = m["a"][1:2]; println(m); m["a"][:] = m["a"][2]; println(m)',
    'self2': 'b.q["a"][:, 1:2] = b.q["a"][:, 2:3]; b.q["a"][1, 3:1:-1] = b.q["a"][1, :]; println(b); b.q["a"] = b.q["a"][:, 1:2]; println(b)',
    'self3': 'm["a"] = m["a"][2:3]; b.m["a"] = b.m["a"][3:1:-1]; m["b"] = get(m, "b") ?? v; m["a"] = get(m, "z") ?? m["a"][1:1]; println(m, b)',
    'ret': 'println(pick(m), pick(b.m)); v[1:2] = pick(m); println(v)',
    'getarg': 'println(cnt(get(m, "z") ?? []), cnt(get(b.m, "a") ?? v))',
    'gete': 'println(get(m, "z") ?? [])',
    'many': 'do i = 1, 50; m["a"][1:2] = m["a"][2:3]; b.m["n"] = get(m, "z") ?? v; m = b.m; b.q["a"][1, :] = m["a"]; m["b"] = get(m, "a") ?? get(m, "b") ?? v; print(get(m, "a")); m["k"] = q["a"][1, :]; call vec(@m["k"][1:2]); call pair(@m["a"], m["b"]); end do; println(m, b)',
    'lpy': 'do s, a in o.b.m; println(s, a); end do; o.b.m["r"] = v; do s, a in o.b.m; if s == "r" then; exit; end if; println(a); end do',
    'lpz': 'do s, a in b.m; m[s] = a; b.n = b.n + size(b.m); b.m["w"] = a; end do; println(m, b)',
    'lpc': 'do s, a in b.m; println(cnt(a)); end do',
    'lpfix': 'do s in keys(fixed); println(s, fixed[s]); end do',
    'ingl': 'call inglob(); println(live)',
    'glo': '@live["a"] = v; @live["a"][2:3] = L6; println(live["a"][1:2], size(live["a"]), get(live, "a")); call vec(@live["a"][2:3]); println(live)',
    'rec': 'b = box(m, q, 2); m["a"][1:2] = L6; println(b, m); b = box({"a": v}, {}, 1); println(b.m["a"][2:2])',
    'eq': 'println(m["a"][1:2] == v[1:2], b.m["a"][1] == L1, b.m["a"][1:2] == b.m["a"][2:3])',
    'elt': 'x = b.m["a"][2]; println(x); if b.m["a"][1] == L1 then; println("same"); end if; v = [b.m["a"][3], x, b.q["a"][2, 1]]; println(v)',
    'join': 'println(b.m["a"][1] + b.m["a"][2])',
    'argel': 'println(id(b.m["a"][2]), id(m["a"][2]), id(q["a"][2, 1]))',
    'dup': 'println(cnt(m["a"]), size(m["a"], 1), size(b.m["a"], 1))',
    'bad2': 'v = b.m["a"][1:2]',
    'bad3': 'i = b.m["zz"][1]',
    'litb': 'm = {"x": b.m["a"][1:2], "y": get(b.m, "a") ?? v}; println(m)',
    'outv': 'call giv(@b.q["a"][2, 2]); call giv(@m["a"][1]); println(b, m)',
}


def split(text):
    out, depth, quoted, cur = [], 0, False, ""
    for ch in text:
        quoted ^= ch == '"'
        depth += 0 if quoted else (ch in "[({") - (ch in "])}")
        if ch == ";" and depth == 0 and not quoted:
            out.append(cur.strip())
            cur = ""
        else:
            cur += ch
    return [*out, cur.strip()]


def program(defs, body, kind):
    decls = [x for x in split(body) if re.match(r"(const |(T|int|string)\? )", x)]
    source = defs.replace("MAIN", "\n".join("  " + x for x in split(body) if x not in decls))
    source = source.replace('  m["a"] = [L1, L2, L3]\n', "".join(f"  {d}\n" for d in decls) + '  m["a"] = [L1, L2, L3]\n', 1)
    source = re.sub(r"\bL(\d)\b", lambda m: VALUES[kind][int(m[1]) - 1], source)
    return re.sub(r"\bT\b", kind, source)


def cases(defs, programs, part, of):
    def test(self):
        for n, (name, body) in enumerate(programs.items()):
            if n % of != part:
                continue
            for kind in ("int",) if n % 3 or name[:3] == "num" else ("int", "string"):
                with self.subTest(f"{name} {kind}"):
                    same_as_interpreter(self, program(defs, body, kind))
    return test


class Entries(unittest.TestCase):
    pass


for part in range(4):
    setattr(Entries, f"test_entries_{part}", cases(DEFS, CASES, part, 4))
    setattr(Entries, f"test_more_{part}", cases(MORE_DEFS, MORE, part, 4))


class Rules(unittest.TestCase):
    def stops(self, body, message):
        with self.subTest(body):
            import tempfile
            with tempfile.TemporaryDirectory() as d:
                path = os.path.join(d, "x.bor")
                with open(path, "w") as f:
                    f.write(program(DEFS, body, "int"))
                for args in ((path,), ("build", path, "-o", os.path.join(d, "x"))):
                    done = boreas(*args)
                    self.assertEqual((done.returncode, done.stdout), (1, ""))
                    self.assertIn(message, done.stderr)

    def test_an_array_that_may_be_missing_needs_a_fallback(self):
        missing = "may be missing (null): give a fallback (get(m, \"a\") ?? ...), or test the key with has() and read the entry itself"
        for body in ('v = get(m, "a")', 'println(size(get(m, "a")))', 'println(cnt(get(m, "a")))', 'println(get(m, "a") + 1)', 'm["c"] = get(m, "a")'):
            self.stops(body, missing)

    def test_the_sides_of_a_fallback_have_one_rank(self):
        self.stops('println(get(m, "a") ?? [1, 2; 3, 4])', "must have the same number of dimensions: the left side has 1, the right side 2")

    def test_a_fallback_takes_the_kind_of_the_map(self):
        defs = "program t\n  map[string, int8[]] :: m\n  map[string, real32[]] :: r\n  int[2] :: big = 300\n"
        out = same_as_interpreter(self, defs + '  println((get(r, "z") ?? [0.1, 2]) * real32(3.0), get(m, "z") ?? [1, 2])\nend program\n')
        self.assertEqual(out.returncode, 0, out.stderr)
        out = same_as_interpreter(self, defs + '  println(get(m, "z") ?? big)\nend program\n')
        self.assertIn("the fallback of ??: 300 does not fit in int8", out.stderr)

    def test_a_loop_that_changes_what_it_walks_is_refused(self):
        for body in ('do s, a in m; m["b"][1] = 6; end do', 'do s, a in {"x": v, "y": v}; v[1] = 6; println(a); end do',
                     'do s, a in b.m; b.m["a"][1] = 6; end do'):
            with self.subTest(body):
                import tempfile
                with tempfile.TemporaryDirectory() as d:
                    path = os.path.join(d, "x.bor")
                    with open(path, "w") as f:
                        f.write(program(DEFS, body, "int"))
                    self.assertIn("not supported by the compiler yet", boreas("emit-c", path).stderr)

    def test_a_call_inside_an_argument_keeps_what_is_written_back(self):
        out = same_as_interpreter(self, """function idx(int :: n) -> int
  return n
end function
subroutine two(inout int[] :: x, inout int[] :: y)
  @x[1] = 5
  @y[1] = 6
end subroutine
program t
  int[4] :: a = [1, 2, 3, 4]
  call two(@a[1:1], @a[idx(2):3])
  println(a)
end program
""")
        self.assertEqual(out.stdout, "[5, 6, 3, 4]\n")

    def test_get_with_a_fallback_inside_a_procedure(self):
        same_as_interpreter(self, """subroutine s(map[string, int[]] :: m)
  int[2] :: v = [1, 2]
  println(get(m, "a") ?? v)
end subroutine
program t
  map[string, int[]] :: m
  call s(m)
end program
""")

    def test_subscripts_of_an_entry_are_worked_out_once(self):
        out = same_as_interpreter(self, """record box
  map[string, int[]] :: m
end record
function idx(int :: n) -> int
  println("i", n)
  return n
end function
subroutine one(inout int :: x, inout int :: y)
  @x = 9
  @y = 8
end subroutine
program t
  box[2] :: bs
  bs[1].m["a"] = [1, 2]
  call one(@bs[idx(1)].m["a"][1], @bs[idx(1)].m["a"][2])
  println(bs)
end program
""")
        self.assertEqual(out.stdout.count("i 1"), 2)

    def test_a_subscript_that_reads_the_same_map(self):
        for body in ('call two(@m["b"][m["a"][1]:1], @m["a"][m["b"][1] - 3:1])', 'call pel(@m["b"][m["a"][1]], m["a"][1])',
                     'call vecel(@m["b"], @m["a"][m["b"][1] - 2])', 'call vecel(@m["b"][m["a"][1]:1], @m["a"][m["a"][2]])',
                     'call vecel(@b.m["a"], @m["a"][b.m["a"][2]])'):
            with self.subTest(body):
                out = same_as_interpreter(self, program(DEFS, body + "; println(m, b)", "int"))
                self.assertEqual(out.returncode, 0, out.stderr)

    def test_two_entries_of_a_map_field_in_one_call(self):
        out = same_as_interpreter(self, """record box
  map[string, int[]] :: m
end record
subroutine one(inout int[] :: x, inout int :: y)
  @y = 8
end subroutine
program t
  box :: b
  b.m["a"] = [1, 2]
  b.m["b"] = [1, 2]
  call one(@b.m["a"], @b.m["b"][2])
  println(b)
end program
""")
        self.assertEqual(out.returncode, 0, out.stderr)


if __name__ == "__main__":
    unittest.main()
