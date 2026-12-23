"""Arrays of complex numbers: pack, merge, where, sums of nothing, products with other kinds, two elements passed to one call; and the
line an error inside `where` or `else if` names. Each program is run compiled and by the interpreter, and the two must agree."""
import os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from test_compile import boreas, rejected_alike, same_as_interpreter

# `; ` ends a line of a program, and `|` separates programs.
DEFS = """module store
  public const complex[2] :: fixed = [cmplx(1.0, 2.0), cmplx(3.0, -1.0)]
  public complex[3] :: live
  public complex[2, 2] :: mg
end module
record box
  complex[3] :: a
  complex[2, 2] :: q
  complex :: z = cmplx(1.0, 0.0)
end record
function same(complex[] :: x) -> complex[]
  complex[size(x)] :: r = x
  return r
end function
function tot(complex[] :: x) -> complex
  return sum(x)
end function
function prod(complex[] :: x) -> complex
  return product(x)
end function
subroutine one(inout complex :: x)
  @x = x + cmplx(1.0, 1.0)
end subroutine
subroutine two(inout complex :: x, inout complex :: y)
  @x = x + y
  @y = cmplx(7.0, 7.0)
end subroutine
subroutine vec(inout complex[] :: x)
  @x[1] = cmplx(9.0, 9.0)
end subroutine
subroutine giv(out complex[] :: x)
  @x = [cmplx(1.0, 1.0), cmplx(2.0, 2.0), cmplx(3.0, 3.0)]
end subroutine
subroutine opt(complex? :: x)
  print(x ?? cmplx(0.0, 5.0))
end subroutine
function dbl(complex :: x) -> complex
  return x * 2.0
end function
program t
  use store: fixed, live, mg
  complex[3] :: v = [cmplx(1.0, 2.0), cmplx(-3.0, 0.5), cmplx(0.0, -1.0)]
  complex[3] :: w = [cmplx(5.0, 0.0), cmplx(6.0, -6.0), cmplx(1.0, 2.0)]
  complex[2, 2] :: m = [cmplx(1.0, 1.0), cmplx(2.0, 0.0); cmplx(0.0, 3.0), cmplx(-1.0, -1.0)]
  complex[2, 2, 2] :: c
  complex[0] :: z0
  complex[2, 0] :: z2
  allocatable complex[] :: al
  allocatable complex[,] :: am
  map[string, complex[]] :: mp
  map[string, complex] :: ms
  box :: b
  box[2] :: bs
  real[3] :: r = [1.5, 2.5, -1.0]
  real[2, 2] :: rm = [1.0, 2.0; 3.0, 4.0]
  real32[3] :: s = [1.5, 2.5, -1.0]
  int[3] :: ia = [1, 2, 3]
  int32[3] :: ib = [1, 2, 3]
  logical[3] :: k = [true, false, true]
  logical[2, 2] :: km = [true, false; false, true]
  complex :: p = cmplx(4.0, -4.0)
  complex? :: pn
  int :: i = 2
  int :: n = 0
  c = p
  al = v
  am = m
  mp["a"] = v
  ms["a"] = p
  b.a = w
  b.q = m
"""
SHOW = """
  print(v, w, p)
  print(m)
  print(r, ia, live)
  print(b.a, b.q, b.z)
  print(mp)
  print(bs[1].z, pn ?? cmplx(0.0, 0.0))
  if allocated(al) then
    print(al)
  end if
  print(c)"""


def program(row):
    lines = "\n".join("  " + x for x in row.split("; ") if x)
    return DEFS + lines + ("" if row.startswith("print") else SHOW) + "\nend program\n"


class ComplexArrayTests(unittest.TestCase):
    def alike(self, rows):
        for row in rows.replace("\n", "|").split("|"):
            if row.strip():
                with self.subTest(row.strip()):
                    same_as_interpreter(self, program(row.strip()))

    def test_pack_merge_and_moving_elements(self):
        self.alike(r"""
            
            print(pack(v, k)); print(pack(m, km)); print(pack(v, false)); print(pack(v, true)); print(pack(v, abs(v) > 1.0)); print(size(pack(v, k))); print(sum(pack(v, k))); print(sum(pack(v, false)))
            print(product(pack(v, false))); print(pack(b.a, k)); print(pack(mp["a"], k)); print(pack(v + w, k)); print(pack(v[1:2], k[1:2])); print(pack(c, real(c) > 0.0)); print(pack(c, true)); print(dbl(pack(v, k)))
            print(merge(v, w, k)); print(merge(p, w, k)); print(merge(v, p, k)); print(merge(p, p, k)); print(merge(p, p + 1.0, i == 2)); print(merge(m, m * 2.0, km)); print(merge(v, w, true)); print(merge(v, w, i == 1))
            print(merge(b.a, v, k)); print(merge(b.z, p, i == 2)); print(sum(merge(v, w, k))); print(merge(mp["a"], v, k)); print(merge(c, c * 2.0, real(c) > 0.0)); print(merge(p, w[1], false)); print(merge(pn ?? p, p, true)); print(spread(v, 1, 2))
            print(spread(p, 1, 3)); print(spread(v, 2, 2)); print(spread(m, 3, 2)); print(cshift(v, 1)); print(cshift(m, 1)); print(cshift(m, 1, 2)); print(cshift(v, -1)); print(cshift(al, 2))
            print(sum(cmplx(r, r))); print(cmplx(c)); print(findloc(v, p, 0, true)); print(findloc([p, p], p, 0, true)); print(findloc(ia, cmplx(2.0, 0.0))); print(findloc(ib, cmplx(2.0, 0.0))); print(findloc(s, cmplx(2.5, 0.0))); print(findloc(w, i))
            print(findloc(c, p)); print(findloc(c, p, 2)); print(findloc(z0, p))|al = pack(v, k)|al = pack(v, false)|v = merge(v, w, k)
            print(merge(v, w[1:2], k))|v = cshift(v, 1)|c = cmplx(real(c), 1.0)|v = cmplx(v[3:1:-1])|v = conjg(v[3:1:-1])|v = merge(v[3:1:-1], v, k)
            al = cmplx(r, r)|al = merge(al, w, k)|al = cshift(al, 1)|al = spread(p, 1, 5)|am = spread(v, 1, 2)""")

    def test_where(self):
        self.alike(r"""
            where k then; v = w; end where|where k then; v = p; elsewhere; v = w; end where|where k then; v = 0.0; end where
            where k then; v = 0; end where|where real(v) > 0.0 then; v = v * 2.0; elsewhere; v = -v; end where|where km then; m = m * m; end where
            where v == w then; v = p; elsewhere; v = conjg(v); end where|where abs(v) > 1.0 then; v = v / abs(v); end where
            where k then; b.a = v; end where|where k then; mp["a"] = w; end where|where k then; v = r; end where|where k then; v = sqrt(v); end where
            where k then; v[1:3] = w; end where|where real(c) > 0.0 then; c = c * 2.0; end where|where k then; r = real(v); end where
            where k then; r = abs(v); elsewhere; r = aimag(v); end where|where k then; al = w; end where|where k then; v = w ** 2; end where
            where k then; v = cmplx(r, r); end where|where k then; v = cmplx(r); end where|where k then; v = ia; end where
            where k then; v = merge(v, w, k); end where|where k[1:2] then; v[1:2] = w[2:3]; end where|where k then; v = s; end where
            where k then; v = dbl(v); end where|where v /= 0.0 then; v = cmplx(1.0, 0.0) / v; end where|where k then; v = v * w + p; end where
            where k then; v = exp(v); elsewhere; v = v ** 0.5; end where|where k then; r = abs(r); end where
            where abs(r) > 2.0 then; r = max(r, 2.0 * r); end where|where k then; r = min(r, 0.5); elsewhere; r = sum(r); end where
            where k then; ia = mod(ia, 2); end where|where k then; ia = mod(ia, n); end where|where k then; ia = modulo(ia, n); end where
            where k then; r = mod(r, 0.0); end where|where k then; ia = floor(r); end where|where k then; ia = ceiling(r * 1e300 * 1e300); end where
            where k then; ia = nint(r * 1e30); end where|where k then; r = aint(r); elsewhere; r = anint(r); end where
            where k then; r = sign(r, -1.0); end where|where k then; r = dim(r, 1.0); end where|where k then; r = atan2(r, r); end where
            where k then; r = hypot(r, r); end where|where k then; ia = size(r); end where|where k then; r = maxval(r[2:n]); end where
            where k then; r = minval(r); end where|where k then; ia = product(ia * 3000000000000); end where
            where k then; ia = abs(ia - 9223372036854775807 - 2); end where|where k then; v = merge(v, w[1:2], k); end where
            where k then; v = cmplx(r, r[1:2]); end where|where isnan(r) then; r = 0.0; end where|where merge(k, k, k) then; r = 0.0; end where
            where max(r, 0.0) > 1.0 then; r = 0.0; end where|where mod(ia, n) > 1 then; r = 0.0; end where|where k then; r = max(r, r[1:2]); end where
            where k then; ib = abs(ib); end where|where k then; ib = int32(floor(r)); end where
            where k then; r = hypot(r * 1e300, 1e308 * 1e1); end where|where k then; ib = merge(ib, 5, k); end where
            where k then; s = max(s, 0.5); end where|where k then; s = abs(s); end where|where k then; r = sum(ia); end where
            where k then; ia = sum(ia[1:n]); end where|where k then; v = sum(v[2:n]); end where|where k then; v = sum(v); end where
            where k then; where real(v) > 0.0 then; v = conjg(v); end where; end where|where k then; b.a = conjg(b.a); end where
            where aimag(b.a) < 0.0 then; b.a = cmplx(0.0, 1.0); elsewhere; b.a = p; end where|where k then; mp["a"] = conjg(mp["a"]); end where
            where k then; r = abs(v * 1e308 * 1e10); end where|where k then; r = floor(r) * 1.0; end where|where k then; r = abs(b.a); end where
            where k then; ia = size(b.a); end where|where k then; ia = size(mp["a"]); end where|where k then; ia = size(m, 1); end where
            where k then; v = dbl(v); elsewhere; v = same(w); end where|where abs(same(v)) > 1.0 then; v = same(w); end where
            where k then; r = r / n; end where|where k then; ia = ia / n; end where|where k then; where ia / n > 1 then; r = 0.0; end where; end where
            where k then; where [true, false] then; r = 0.0; end where; end where|where ia / n > 1 then; r = 0.0; end where
            where k then; v = v[i + 7]; end where|where k then; r = [1.0, 2.0, 3.0]; end where|where k then; v = tot(v); end where
            where k then; v = pn ?? p; end where|where k then; v = need(pn); end where|where k then; v = pack(w, true); end where
            where k then; v = pack(w, k); end where|where k then; v = cshift(v, 1); end where|where cshift(k, 1) then; v = spread(p, 1, 3); end where
            where k then; v = get(ms, "a") ?? p; end where|where k then; v = ms["zz"]; end where|where k then; v = mp["zz"]; end where
            where k then; v = get(mp, "zz") ?? w; end where|where k then; v = p ** 2 / (p - p); end where
            where k then; r = to_real("1.5") ?? 2.0; end where|where k then; r = len("abc"); end where|where not k then; r = -r; end where
            where k and ia > 1 then; r = -r; end where|where k or 1 / n > 0 then; r = 0.0; end where""")

    def test_sums_and_products_also_of_nothing(self):
        self.alike(r"""
            
            print(sum(z0)); print(product(z0)); print(sum(al)); print(sum(al[2:n])); print(sum(v[2:n])); print(product(v[2:n])); print(sum(v[1:i])); print(tot(v))
            print(tot(z0)); print(tot(v[2:n])); print(prod(v)); print(prod(z0)); print(prod(v[2:n])); print(sum(mp["a"])); print(product(mp["a"])); print(sum(get(mp, "a") ?? w))
            print(sum(get(mp, "b") ?? w)); print(sum(b.a)); print(sum(bs[1].a)); print(sum(same(v))); print(sum(m)); print(sum(m, 1)); print(sum(m, 2)); print(product(m, 1))
            print(sum(c, 3)); print(sum(z2)); print(sum(z2, 1)); print(sum(z2, 2)); print(product(z2, 2)); print(sum(v, 1)); print(sum(z0, 1)); print(sum(am))
            print(sum(am, 1)); print(sum(m[:, 1])); print(sum(m[1, :])); print(sum(m[1:i, 1])); print(sum(al) + 1.0); print(abs(sum(z0))); print(real(sum(z0))); print(aimag(sum(z0)))
            print(sum(al) / 2.0); print(sum(z0) + 1); print(text(sum(z0))); print(sum(z0) == 0.0); print(sqrt(sum(z0))); print([sum(z0), p]); print(-sum(z0)); print(conjg(sum(z0)))
            print(sum(ms["a"] * v)); print(sum(v * w)); print(sum(live)); print(sum(fixed)); print(sum(al * 2.0)); print(sum(conjg(al) * al)); print(sum([p, p])); print(sum(z2) == sum(v))
            print([sum(z0)]); print(sum(z0), product(z0)); print("s " + text(sum(z0)) + text(sum(z2, 2))); print(sum(z0) * 2); print(sum(z0) ** 2); print(2 ** sum(z0)); print(sum(r[2:n]), sum(z0)); print(cmplx(sum(r[2:n])))
            print(dbl(sum(z0))); print(matmul(z2, z0) + 1); print(product(m))|p = sum(al)|p = sum(z0)|v[1] = sum(z0)|call opt(sum(z0))
            call opt(sum(v[2:n]))|deallocate al; allocate al[n]; print(sum(al))|deallocate al; allocate al[2]; print(sum(al))
            deallocate al; print(sum(al))|r[1] = real(sum(v[2:n]))|if (sum(z0) == 0) then; print("zero"); end if|b.z = sum(z0)
            mp["c"] = z0; print(sum(mp["c"]))|ms["c"] = sum(z0)|print(sum(m, 3))""")

    def test_dot_product_and_matmul_with_another_kind(self):
        self.alike(r"""
            
            print(dot_product(v, w)); print(dot_product(al, w)); print(dot_product(al, al)); print(dot_product(z0, z0)); print(dot_product(v[2:n], w[2:n])); print(dot_product(v, r)); print(dot_product(r, v)); print(dot_product(v, ia))
            print(dot_product(ia, v)); print(dot_product(v, s)); print(dot_product(s, v)); print(dot_product(v, ib)); print(dot_product(b.a, v)); print(dot_product(mp["a"], v)); print(dot_product(al, r)); print(dot_product(z0, r[2:n]))
            print(dot_product(m[:, 1], m[1, :])); print(matmul(m, m)); print(matmul(m, v[1:2])); print(matmul(v[1:2], m)); print(matmul(m, rm)); print(matmul(rm, m)); print(matmul(m, r[1:2])); print(matmul(r[1:2], m))
            print(matmul(am, m)); print(matmul(am, am)); print(matmul(m, ia[1:2])); print(matmul(m, s[1:2])); print(matmul(z2, transpose(z2))); print(matmul(transpose(z2), z2)); print(matmul(b.q, m)); print(matmul(am, rm))
            print(matmul(z2, z0)); print(matmul(ib[1:2], m))|print(dot_product(v, w[1:2]))|print(matmul(m, w))|m = matmul(m, m)""")

    def test_two_places_of_one_variable(self):
        self.alike(r"""
            call two(@v[1], @v[2])|call two(@v[1], @v[1])|call two(@v[1], @p)|call two(@m[1, 1], @m[2, 2])|call two(@b.a[1], @b.a[2])
            call two(@live[1], @live[2])|call one(@v[2])|call two(@al[1], @al[3])|call two(@v[i], @v[i + 1])|call two(@b.z, @p)
            call two(@mp["a"][1], @mp["a"][2])|call two(@bs[1].z, @bs[2].z)|call vec(@v)|call vec(@v[2:3])|call vec(@m[:, 2])|call giv(@v)|call vec(@b.a)
            call vec(@al)|call two(@c[1, 1, 1], @c[2, 2, 2])""")

    def test_findloc_and_bounds(self):
        self.alike(r"""
            
            print(findloc(v, p)); print(findloc(w, cmplx(6.0, -6.0))); print(findloc(v, 5.0)); print(findloc(w, 5.0)); print(findloc(w, 5)); print(findloc(m, p)); print(findloc(m, cmplx(2.0, 0.0))); print(findloc(m, cmplx(2.0, 0.0), 1))
            print(findloc(v, v[2])); print(findloc(r, p)); print(lbound(v)); print(ubound(v)); print(ubound(m, 2)); print(ubound(m)); print(lbound(m, 1)); print(size(v))
            print(size(m, 1)); print(shape(m)); print(flatten(m)); print(transpose(m)); print(reshape(v, [1, 3])); print(reshape([p, p, p, p], [2, 2])); print(shape(al))""")

    def test_cmplx_of_arrays(self):
        self.alike(r"""
            
            print(cmplx(r, r)); print(cmplx(r)); print(cmplx(v)); print(cmplx(ia)); print(cmplx(r, 1.0)); print(cmplx(1.0, r)); print(cmplx(rm, rm)); print(cmplx(ia, r))
            print(cmplx(s, s)); print(cmplx(s)); print(cmplx(r, ia)); print(cmplx(rm, 0.0)); print(cmplx(-r, r * 2.0)); print(merge(k, k, k)); print(cmplx(0.1, s)); print(cmplx(s, 0.1))
            print(cmplx(r[2:n])); print(cmplx(z0))|v = cmplx(r, r)|v = cmplx(r)|print(cmplx(r, r[1:2]))""")

    def test_what_takes_no_complex_number(self):
        self.alike(r"""
            
            print(any(v == w)); print(all(v == v)); print(count(v /= w)); print(count(v == p)); print(any(v == 1.0)); print(abs(v)); print(real(v)); print(aimag(v))
            print(conjg(v)); print(sqrt(v)); print(exp(v)); print(log(v)); print(sin(v)); print(tanh(v)); print(real(m)); print(aimag(c))
            print(real64(v)); print(real64(p)); print(text(v)); print(text(m)); print(text(p)); print(text(sum(al))); print("a" + text(p)); print(right(text(p), 20))""")

    def test_an_else_if_names_its_own_line(self):
        self.alike(r"""
            if (n == 1) then; print("a"); else if (1 / n > 0) then; print("b"); end if
            if (n == 1) then; print("a"); else if (product(ia * 3000000000000) > 0) then; print("b"); end if
            if (n == 1) then; print("a"); else if (v[i + 7] == p) then; print("b"); end if
            if (n == 1) then; print("a"); else if (need(pn) == p) then; print("b"); end if
            if (1 / n > 0) then; print("a"); else if (n == 0) then; print("b"); end if
            if (n == 1) then; print("a"); else if (int32(3000000000 * i) > 0) then; print("b"); end if
            if (n == 1) then; print("a"); else if (n == 2) then; print("c"); else if (abs(tot(v)) / n > 0.0) then; print("b"); end if""")

    def test_what_is_printed(self):
        for row, code, shown in (("print(sum(v[2:n]))", 0, "(0.0, 0.0)"), ("print(product(v[2:n]))", 0, "(1.0, 0.0)"), ("print(sum(z2, 2))", 0, "[(0.0, 0.0), (0.0, 0.0)]"),
                                 ("print(pack(v, k))", 0, "[(1.0, 2.0), (0.0, -1.0)]"), ("print(dot_product(r, v))", 0, "(-6.0, 5.25)"),
                                 ("call two(@v[i], @v[2])", 1, "arguments must not alias"),
                                 ("where k then; r = r / n; end where", 1, "line 73: division by zero"),
                                 ("if (n == 1) then; print(1); else if (1 / n > 0) then; print(2); end if", 1, "line 74: integer division by zero")):
            with self.subTest(row):
                done = same_as_interpreter(self, program(row))
                self.assertEqual(done.returncode, code, done.stderr)
                self.assertIn(shown, done.stdout + done.stderr)

    def test_a_mistake_by_type_is_reported_before_running(self):
        for call, message in (("floor(v)", "floor(): needs a real number, got complex"), ("max(p, p)", "max(): needs all numbers or all strings, got complex, complex"),
                              ("merge(p, 1.0, true)", "merge(): both values must have the same type, got complex and real"), ("conjg(2.0)", "conjg(): needs a complex number, got real")):
            with self.subTest(call):
                with tempfile.TemporaryDirectory() as tmp:
                    path = os.path.join(tmp, "p.bor")
                    with open(path, "w") as f:
                        f.write(program(f"print(1); print({call})"))
                    done = boreas("emit-c", path)
                    self.assertTrue(rejected_alike(self, path, done), done.stderr)
                    self.assertIn(message, done.stderr)


if __name__ == "__main__":
    unittest.main()
