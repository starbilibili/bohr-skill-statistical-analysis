"""Distribution tails, rank tests and effect estimates. All inference is deterministic."""

from math import exp, log, log1p, sqrt, lgamma, erfc, atanh, tanh, asin, pi, comb, fsum, isfinite
from statistics import mean, median, variance, NormalDist
from itertools import combinations
from collections import Counter
import random

normal_ppf = NormalDist().inv_cdf


def sf(z):
    return erfc(z / sqrt(2)) / 2


def nz(x):
    return x if abs(x) > 1e-290 else 1e-290


def beta_i(x, a, b):
    if x <= 0:
        return 0.0
    if x >= 1:
        return 1.0
    if x > (a + 1) / (a + b + 2):
        return 1 - beta_i(1 - x, b, a)
    c = 1
    d = h = 1 / nz(1 - (a + b) * x / (a + 1))
    for i in range(1, 10001):
        k = a + 2 * i
        for v in (i * (b - i) * x / ((k - 1) * k), -(a + i) * (a + b + i) * x / (k * (k + 1))):
            d = 1 / nz(1 + v * d)
            c = nz(1 + v / c)
            h *= d * c
        if abs(d * c - 1) < 2e-15:
            break
    return h * exp(a * log(x) + b * log1p(-x) + lgamma(a + b) - lgamma(a) - lgamma(b)) / a


def gamma_q(a, x):
    if x <= 0:
        return 1.0
    factor = exp(a * log(x) - x - lgamma(a))
    if x < a + 1:
        t = s = 1 / a
        for i in range(1, 100001):
            t *= x / (a + i)
            s += t
            if t < s * 1e-15:
                break
        return max(0.0, 1 - factor * s)
    b = x + 1 - a
    c = 1e290
    d = h = 1 / b
    for i in range(1, 100001):
        v = i * (a - i)
        b += 2
        d = 1 / nz(v * d + b)
        c = nz(b + v / c)
        h *= d * c
        if abs(d * c - 1) < 1e-15:
            break
    return h * factor


def gamma_p(a, x):
    return 1 - gamma_q(a, x)


def chi2_sf(x, d):
    return gamma_q(d / 2, x / 2)


def f_sf(x, a, b):
    return beta_i(b / (b + a * x), b / 2, a / 2)


def t_sf(x, d):
    p = beta_i(d / (d + x * x), d / 2, 0.5) / 2
    return p if x >= 0 else 1 - p


def quantile(p, tail, *df):
    if not 0 < p < 1:
        raise ValueError("invalid probability")
    lo = 0
    hi = 1
    while tail(hi, *df) > 1 - p:
        hi *= 2
    for _ in range(64):
        x = (hi + lo) / 2
        if tail(x, *df) > 1 - p:
            lo = x
        else:
            hi = x
    return (hi + lo) / 2


def t_ppf(p, d):
    return quantile(p, t_sf, d) if p >= 0.5 else -quantile(1 - p, t_sf, d)


def f_ppf(p, a, b):
    return quantile(p, f_sf, a, b)


def chi2_ppf(p, d):
    return quantile(p, chi2_sf, d)


def pct(v, q):
    z = sorted(v)
    i = (len(z) - 1) * q
    k = int(i)
    return z[k] + (i - k) * (z[min(k + 1, len(z) - 1)] - z[k])


def ci(x, margin):
    return [x - margin, x + margin]


def describe(x):
    n = len(x)
    if not n:
        return {"n": 0}
    m = mean(x)
    s = sqrt(variance(x)) if n > 1 else None
    se = s / sqrt(n) if s != None else None
    a, b = pct(x, 0.25), pct(x, 0.75)
    u = s * sqrt((n - 1) / n) if s else 0
    return dict(
        n=n,
        mean=m,
        sd=s,
        se=se,
        mean_ci_95=ci(m, se * t_ppf(0.975, n - 1)) if n > 1 else None,
        median=median(x),
        q25=a,
        q75=b,
        iqr=b - a,
        min=min(x),
        max=max(x),
        skewness=mean([((v - m) / u) ** 3 for v in x]) if u else None,
        kurtosis=mean([((v - m) / u) ** 4 for v in x]) - 3 if u else None,
    )


def poly(x, *a):
    return sum(c * x**i for i, c in enumerate(a))


def shapiro(x):
    # Royston AS R94. Positive half weights, applied to ordered pair differences.
    n = len(x)
    if n < 3 or n > 5000 or max(x) == min(x):
        r = dict(skipped=True, n=n)
        if n > 5000 and max(x) > min(x):
            d = describe(x)
            jb = n * (d["skewness"] ** 2 + d["kurtosis"] ** 2 / 4) / 6
            r.update(jarque_bera=jb, p=chi2_sf(jb, 2))
        return r
    z = sorted(x)
    m = mean(x)
    if n == 3:
        a = [sqrt(0.5)]
    else:
        a = [-normal_ppf((i - 0.375) / (n + 0.25)) for i in range(1, n // 2 + 1)]
        norm = sqrt(2 * sum(v * v for v in a))
        a = [v / norm for v in a]
        r = 1 / sqrt(n)
        b = [a[0] + poly(r, 0, 0.221157, -0.147981, -2.07119, 4.434685, -2.706056)]
        if n > 5:
            b.append(a[1] + poly(r, 0, 0.042981, -0.293762, -1.752461, 5.682633, -3.582633))
        f = sqrt((0.5 - sum(v * v for v in b)) / (0.5 - sum(v * v for v in a[: len(b)])))
        a = b + [v * f for v in a[len(b) :]]
    w = min(
        1.0, fsum(v * (z[-1 - i] - z[i]) for i, v in enumerate(a)) ** 2 / fsum((v - m) ** 2 for v in x)
    )
    y = log(max(1e-30, 1 - w))
    if n == 3:
        p = max(0.0, 6 / pi * (asin(sqrt(w)) - pi / 3))
    elif n <= 11:
        g = -2.273 + 0.459 * n
        p = (
            sf(
                (-log(g - y) - poly(n, 0.5440, -0.39978, 0.025054, -0.0006714))
                / exp(poly(n, 1.3822, -0.77857, 0.062767, -0.0020322))
            )
            if y < g
            else 0.0
        )
    else:
        l = log(n)
        p = sf(
            (y - poly(l, -1.5861, -0.31082, -0.083751, 0.0038915))
            / exp(poly(l, -0.4803, -0.082676, 0.0030302))
        )
    return dict(stat=w, p=min(1.0, p), n=n)


def ranks(x):
    c = Counter(x)
    d = {}
    s = 0
    for v, n in sorted(c.items()):
        d[v] = s + (n + 1) / 2
        s += n
    return [d[v] for v in x], sum(n**3 - n for n in c.values())


def adjust(ps, method):
    out = list(ps)
    m = len(ps)
    order = sorted(range(m), key=ps.__getitem__)
    if method == "fdr_bh":
        v = 1.0
        for i in range(m - 1, -1, -1):
            k = order[i]
            v = out[k] = min(v, ps[k] * m / (i + 1))
    elif method in ("holm", "holm_bonferroni"):
        v = 0
        for i, k in enumerate(order):
            v = out[k] = min(1.0, max(v, ps[k] * (m - i)))
    elif method == "bonferroni":
        out = [min(1.0, p * m) for p in ps]
    return out


def holm_bonferroni(p):
    return adjust(p, "holm")


def fdr_bh(p):
    return adjust(p, "fdr_bh")


def sided(lo, hi, alt):
    return min(1.0, 2 * min(lo, hi)) if alt == "two_sided" else hi if alt == "greater" else lo


def tail_t(v, d, alt):
    return sided(t_sf(-v, d), t_sf(v, d), alt)


def test(name, value, df, p, effect, estimate, interval, **extra):
    return dict(
        statistic=dict(name=name, value=value, df=df),
        p_raw=p,
        effect_size=dict(name=effect, value=estimate),
        ci=dict(ci_level=0.95, ci_low=interval[0], ci_high=interval[1], ci_target=effect),
        **extra
    )


def ttest(x, y=None, pooled=False, alt="two_sided"):
    n = len(x)
    v = variance(x)
    diff = mean(x)
    d = n - 1
    s = sqrt(v)
    se = s / sqrt(n)
    a = 1 / n
    if y is not None:
        m = len(y)
        u = variance(y)
        diff -= mean(y)
        d = n + m - 2
        a += 1 / m
        s = sqrt(((n - 1) * v + (m - 1) * u) / d)
        se = s * sqrt(a) if pooled else sqrt(v / n + u / m)
        if not pooled:
            d = se**4 / ((v / n) ** 2 / (n - 1) + (u / m) ** 2 / (m - 1))
    z = diff / se
    cohen = diff / s
    df = n - 1 if y is None else n + m - 2
    g = cohen * (1 - 3 / (4 * df - 1))
    return test(
        "t",
        z,
        d,
        tail_t(z, d, alt),
        "mean_diff",
        diff,
        ci(diff, se * t_ppf(0.975, d)),
        cohens_d=cohen,
        hedges_g=g,
        hedges_g_ci=ci(g, 1.959964 * sqrt(a + g * g / (2 * df))),
        mean_diff=diff,
    )


def boot(groups, fn, seed=1, paired=False, b=250):
    rng = random.Random(seed)
    vals = []
    for _ in range(b):
        if paired:
            idx = rng.choices(range(len(groups[0])), k=len(groups[0]))
            sample = [[x[i] for i in idx] for x in groups]
        else:
            sample = [rng.choices(x, k=len(x)) for x in groups]
        try:
            vals.append(fn(sample))
        except (ZeroDivisionError, ValueError):
            pass
    return [pct(vals, 0.025), pct(vals, 0.975)] if vals else [None, None]


def uvalue(x, y):
    r, t = ranks(x + y)
    return sum(r[: len(x)]) - len(x) * (len(x) + 1) / 2, t


def wilvalue(x):
    v = [a for a in x if a]
    r, t = ranks(list(map(abs, v)))
    return sum(b for a, b in zip(v, r) if a > 0), t, len(v)


def ranktest(x, y=None, seed=1, alt="two_sided"):
    signed = y is None
    n = len(x)
    if signed:
        u, t, n = wilvalue(x)
        total = n * (n + 1) / 2
        var = n * (n + 1) * (2 * n + 1) / 24 - t / 48
        exact = n <= 40 and not t
        if exact:
            counts = Counter({0: 1})
            for i in range(1, n + 1):
                counts += Counter({s + i: c for s, c in counts.items()})
    else:
        m = len(y)
        N = n + m
        u, t = uvalue(x, y)
        total = n * m
        var = total * (N + 1 - t / N / (N - 1)) / 12
        exact = max(n, m) <= 12 and not t
        if exact:
            dp = [Counter() for _ in range(n + 1)]
            dp[0][0] = 1
            for i in range(1, N + 1):
                for j in range(min(i, n), 0, -1):
                    dp[j].update({k + i - j: v for k, v in dp[j - 1].items()})
            counts = dp[n]
    if exact:
        size = sum(counts.values())
        p = sided(
            sum(c for k, c in counts.items() if k <= u) / size,
            sum(c for k, c in counts.items() if k >= u) / size,
            alt,
        )
    else:
        delta = u - total / 2
        cc = 0 if signed else 0.5
        p = sided(sf((-delta - cc) / sqrt(var)), sf((delta - cc) / sqrt(var)), alt) if var else 1.0

    def rb(g):
        if signed:
            w, _, k = wilvalue(g[0])
            return 4 * w / k / (k + 1) - 1
        return 2 * uvalue(*g)[0] / total - 1

    groups = [x] if signed else [x, y]

    def hl(g):
        if signed:
            return median([(a + b) / 2 for i, a in enumerate(g[0]) for b in g[0][i:]])
        return median([a - b for a in g[0] for b in g[1]])

    if total > 50000:

        def hl(g):
            rng = random.Random(seed)
            return median(
                [
                    (a + b) / 2 if signed else a - b
                    for a, b in zip(rng.choices(g[0], k=8000), rng.choices(g[-1], k=8000))
                ]
            )

    r = rb(groups) if total else 0
    return test(
        "W" if signed else "U",
        min(u, total - u) if signed and alt == "two_sided" else u,
        None,
        p,
        "rank_biserial_r",
        r,
        boot(groups, rb, seed),
        exact=exact,
        rank_biserial_r=r,
        cliffs_delta=None if signed else r,
        hodges_lehmann_median_diff=hl(groups),
        hl_ci=boot(groups, hl, seed, b=150),
        hl_sampled=total > 50000,
    )


def components(g):
    n = sum(map(len, g))
    m = fsum(map(sum, g)) / n
    between = sum(len(x) * (mean(x) - m) ** 2 for x in g)
    within = sum((len(x) - 1) * variance(x) for x in g)
    return between, within, n


def levene(g):
    a, b, n = components([[abs(y - m) for y in x] for x in g for m in [median(x)]])
    if b == 0:
        return dict(stat=None, p=None, skipped=True)
    k = len(g)
    f = a * (n - k) / b / (k - 1)
    return dict(stat=f, p=f_sf(f, k - 1, n - k))


def anova(g, welch=False, seed=1):
    a, b, n = components(g)
    k = len(g)
    d = k - 1
    e = n - k
    mse = b / e
    f = a / d / mse
    if welch:
        w = [len(x) / variance(x) for x in g]
        s = sum(w)
        m = sum(v * mean(x) for v, x in zip(w, g)) / s
        z = sum((1 - v / s) ** 2 / (len(x) - 1) for v, x in zip(w, g)) / (k * k - 1)
        f = sum(v * (mean(x) - m) ** 2 for v, x in zip(w, g)) / d / (1 + 2 * (k - 2) * z)
        e = 1 / (3 * z)

    def eta(xs):
        c, h, _ = components(xs)
        return c / (c + h)

    def omega(xs):
        c, h, _ = components(xs)
        return (c - d * h / (n - k)) / (c + h + h / (n - k))

    return test(
        "F",
        f,
        [d, e],
        f_sf(f, d, e),
        "eta_squared",
        eta(g),
        boot(g, eta, seed),
        eta_squared=eta(g),
        omega_squared=omega(g),
        omega_ci=boot(g, omega, seed),
    )


def kruskal(g, seed=1, repeated=False):
    k = len(g)
    n = len(g[0]) if repeated else sum(map(len, g))

    def stat(xs):
        if repeated:
            rows = [ranks(list(row)) for row in zip(*xs)]
            ties = sum(t for r, t in rows)
            if ties == n * (k**3 - k):
                return 0.0
            return (
                12 * sum(sum(c) ** 2 for c in zip(*(r for r, t in rows))) / n / k / (k + 1)
                - 3 * n * (k + 1)
            ) / (1 - ties / n / (k**3 - k))
        r, t = ranks(sum(xs, []))
        if t == n**3 - n:
            return 0.0
        s = i = 0
        for x in xs:
            s += sum(r[i : i + len(x)]) ** 2 / len(x)
            i += len(x)
        return max(0, (12 * s / n / (n + 1) - 3 * (n + 1)) / (1 - t / (n**3 - n)))

    def effect(xs):
        if not repeated and (n == k or all(v == xs[0][0] for group in xs for v in group)):
            return 0.0
        return stat(xs) / n / (k - 1) if repeated else (stat(xs) - k + 1) / (n - k)

    h = stat(g)
    name = "kendall_w" if repeated else "epsilon_squared"
    return test(
        "chi2" if repeated else "H",
        h,
        k - 1,
        chi2_sf(h, k - 1),
        name,
        effect(g),
        boot(g, effect, seed, repeated),
        **{name: effect(g)}
    )


def fisher_exact(g, alt="two_sided"):
    (a, b), (c, d) = g
    n = sum(map(sum, g))
    m = a + c
    r = a + b

    def weight(i):
        return comb(m, i) * comb(n - m, r - i)

    vals = range(max(0, r + m - n), min(m, r) + 1)
    w = weight(a)
    return sum(
        weight(i)
        for i in vals
        if (weight(i) <= w if alt == "two_sided" else i >= a if alt == "greater" else i <= a)
    ) / comb(n, r)


def categorical(g, seed=1, force=False, alt="two_sided"):
    n = sum(map(sum, g))
    k = len(g)
    m = len(g[0])
    d = (k - 1) * (m - 1)

    def calc(xs):
        e = [a * b / n for a in map(sum, xs) for b in map(sum, zip(*xs))]
        return sum((v - u) ** 2 / u for v, u in zip(sum(xs, []), e)), e

    def v(xs):
        return sqrt(calc(xs)[0] / n / min(k - 1, m - 1))

    x, e = calc(g)
    fisher = d == 1 and (min(e) < 5 or force)

    def resample(index):
        cnt = Counter(index[0])
        return v([[cnt[i * m + j] for j in range(m)] for i in range(k)])

    pop = [i for i, t in enumerate(sum(g, [])) for _ in range(t)]
    kw = dict(
        min_expected_count=min(e),
        fraction_expected_lt5=sum(z < 5 for z in e) / len(e),
        cramers_v=v(g),
        chi2=x,
        chi2_p=chi2_sf(x, d),
    )
    if d == 1:
        a, b, c, h = [z + (0.5 if min(sum(g, [])) == 0 else 0) for z in sum(g, [])]
        odds = a * h / b / c
        kw.update(
            odds_ratio=odds,
            odds_ratio_ci=list(map(exp, ci(log(odds), 1.959964 * sqrt(1 / a + 1 / b + 1 / c + 1 / h)))),
        )
    return test(
        "OR" if fisher else "chi2",
        odds if fisher else x,
        None if fisher else d,
        fisher_exact(g, alt) if fisher else chi2_sf(x, d),
        "cramers_v",
        v(g),
        boot([pop], resample, seed),
        **kw
    )


def correlation(x, y, spearman=False, alt="two_sided"):
    if spearman:
        x, y = ranks(x)[0], ranks(y)[0]
    n = len(x)
    a = mean(x)
    b = mean(y)
    r = max(
        -1.0,
        min(
            1.0,
            fsum((u - a) * (v - b) for u, v in zip(x, y)) / sqrt(variance(x) * variance(y)) / (n - 1),
        ),
    )
    p = tail_t(r * sqrt((n - 2) / max(1e-30, 1 - r * r)), n - 2, alt)
    bounds = (
        list(map(tanh, ci(atanh(r), 1.959964 / sqrt(n - 3))))
        if n > 3 and abs(r) < 1
        else [r, r] if abs(r) == 1 else [-1, 1]
    )
    name = "rho" if spearman else "r"
    return test(name, r, n - 2, p, name, r, bounds, **{name: r})


def ols(xs, y, alt="two_sided", seed=1):
    """Modified Gram-Schmidt on centered columns. Solve R b=Q'y by back substitution."""
    n = len(y)
    k = len(xs)
    d = n - k - 1
    if d <= 0:
        raise ValueError("INSUFFICIENT_N")

    def dot(a, b):
        return fsum(u * v for u, v in zip(a, b))

    def fit(cols, z):
        q = []
        r = []
        mu = list(map(mean, cols))
        my = mean(z)
        for col, m in zip(cols, mu):
            u = [v - m for v in col]
            scale = sqrt(dot(u, u))
            row = []
            for w in q:
                a = dot(w, u)
                row.append(a)
                u = [v - a * t for v, t in zip(u, w)]
            length = sqrt(dot(u, u))
            if length <= scale * 1e-10:
                raise ValueError("RANK_DEFICIENT")
            q.append([v / length for v in u])
            r.append(row + [length])

        def solve(b):
            out = [0.0] * k
            for i in reversed(range(k)):
                out[i] = (b[i] - sum(r[j][i] * out[j] for j in range(i + 1, k))) / r[i][i]
            return out

        beta = solve([dot(w, z) for w in q])
        intercept = my - dot(mu, beta)
        res = [v - intercept - dot(t, beta) for v, t in zip(z, zip(*cols))]
        rss = dot(res, res)
        return 1 - rss / fsum((v - my) ** 2 for v in z), beta, intercept, res, rss, solve, mu

    r2, beta, b0, res, rss, solve, mu = fit(xs, y)
    inv = list(zip(*(solve([int(i == j) for i in range(k)]) for j in range(k))))
    variances = [1 / n + sum(dot(mu, col) ** 2 for col in zip(*inv))] + [dot(a, a) for a in inv]
    coeff = []
    for b, v in zip([b0] + beta, variances):
        se = sqrt(v * rss / d)
        t = b / se if se else None
        coeff.append(
            dict(beta=b, se=se, t=t, p=tail_t(t, d, alt) if se else None, ci=ci(b, t_ppf(0.975, d) * se))
        )
    c = coeff[1]
    rci = boot(xs + [y], lambda g: fit(g[:-1], g[-1])[0], seed, True, 100)
    return test(
        "t",
        c["t"],
        d,
        c["p"],
        "beta",
        c["beta"],
        c["ci"],
        coefficients=coeff,
        r_squared=r2,
        adj_r_squared=1 - (1 - r2) * (n - 1) / d,
        r_squared_ci=rci,
        adj_r_squared_ci=[None if v is None else 1 - (1 - v) * (n - 1) / d for v in rci],
        residuals=res,
    )
