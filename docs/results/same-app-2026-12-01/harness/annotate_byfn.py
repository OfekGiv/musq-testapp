import sys, collections
sys.path.insert(0, sys.argv[0].rsplit('/', 1)[0])
import annotate_attr as A
fn = sys.argv[1]
cases = [c.split(':') for c in sys.argv[2:]]
tot = collections.OrderedDict(); hdr = []
for i, (c, w, b) in enumerate(cases):
    p = A.point(c, w, int(b)); sh = A.shares(p).get(fn, 0.0); a, n = A.annotate(p, fn)
    hdr.append(f"{c}/{w}/b{b} {sh/100*p['cyc_core']:.1f}")
    ch = A.chains(fn, sorted(a))
    for x, (pct, txt) in a.items():
        c0 = ch[x]
        # key = innermost two functions with the innermost's line
        key = (c0[0][0] if c0 else '?') + '  <  ' + (c0[1][0] if len(c0) > 1 else '-')
        tot.setdefault(key, [0.0] * len(cases))[i] += pct / 100 * sh / 100 * p['cyc_core']
print('   '.join(hdr))
for k, v in sorted(tot.items(), key=lambda kv: -max(kv[1])):
    if max(v) >= 0.1:
        print(' '.join(f"{x:6.2f}" for x in v), ' ', k)
