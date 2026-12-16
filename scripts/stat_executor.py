from assumption_and_plan_auditor import *
import stat_math as sm
from itertools import combinations
from html import escape
import importlib.metadata as md


def categorical_ordinal(m, plan):
    if levels(m) or m.get("level") or m.get("role") in ("group", "group_col", "level"):
        return True
    c = m.get("column")
    return c is not None and any(
        h.get("table_id") == m.get("table_id")
        and (h.get("group_col") == c or (
            h.get("design_type") == "contingency" and h.get("outcome_col") == c
        ))
        for h in plan.get("hypotheses", [])
    )


def clean_value(raw, m, plan, row):
    v = raw.strip()
    flag = missing_flag(v, m)
    if flag:
        return "", flag
    if m["scale"] not in ("continuous", "count", "ordinal"):
        return v, "VALID"
    ordinal = m["scale"] == "ordinal"
    if ordinal and categorical_ordinal(m, plan):
        return v, "VALID"
    match = NUMBER_UNIT.fullmatch(v)
    if not match:
        if ordinal:
            return v, "VALID"
        return "", "INVALID_RAW_VALUE"
    x = D(match[1])
    u = unit(match[2] or row.get(m.get("unit_col")))
    target = unit(m.get("unit"))
    if ordinal and u and target in ("", "1") and u not in RULE["units"]:
        return v, "VALID"
    if u and u != target:
        if not any(unit(a["from"]) == u and unit(a["to"]) == target for a in plan["unit_rules"]):
            return "", "UNKNOWN_UNIT"
        x *= factor(u, target)
    if not math.isfinite(float(x)):
        return "", "INVALID_RAW_VALUE"
    if m.get("bounds") and not D(str(m["bounds"][0])) <= x <= D(str(m["bounds"][1])):
        return str(x), "OUTLIER_PHYSICAL"
    return str(x), "MEASURED_ZERO" if x == 0 else "VALID"


def clean_table(t, plan, art, issues):
    tid = t["table_id"]
    keys = plan["dedup_policy"][tid]
    seen = {}
    out = []
    audit = []
    maps = {m["column"]: m for m in plan["column_mappings"] if m["table_id"] == tid}
    for i, r in enumerate(t["rows"], 1):
        key = tuple(r[k].strip() for k in keys)
        flag = "KEEP"
        x = {"_row": i}
        if keys and all(key):
            if key in seen:
                prev = seen[key]
                if t["rows"][prev] == r:
                    flag = "DUPLICATE_REMOVED"
                else:
                    flag = out[prev]["_status"] = "KEY_COLLISION_VALUE_CONFLICT"
                    issues.append(tid + ":" + flag)
            else:
                seen[key] = i - 1
        x["_status"] = flag
        for k, m in maps.items():
            x[k], x[k + "__flag"] = clean_value(r[k], m, plan, r)
            if x[k + "__flag"] == "UNKNOWN_UNIT":
                issues.append(tid + ":" + k + ":UNKNOWN_UNIT")
        out.append(x)
    for k, m in maps.items():
        if m["scale"] not in ("continuous", "count", "ordinal"):
            continue
        if m["scale"] == "ordinal" and categorical_ordinal(m, plan):
            continue
        try:
            vals = [float(r[k]) for r in out if r[k] and r["_status"] == "KEEP"]
        except ValueError:
            if m["scale"] == "ordinal":
                continue
            raise
        if len(vals) >= 5:
            lo, hi = sm.pct(vals, 0.25), sm.pct(vals, 0.75)
            d = 1.5 * (hi - lo)
            for r in out:
                if d and r[k] and r[k + "__flag"] == "VALID" and not lo - d <= float(r[k]) <= hi + d:
                    r[k + "__flag"] = "OUTLIER_IQR"
    for r, x in zip(t["rows"], out):
        audit.append(dict(table_id=tid, original=r, cleaned=x))
    art["cleaned_tables/" + tid + ".csv"] = csv_text(out, list(out[0]))
    art["_audit/row_changes.jsonl"] = art.get("_audit/row_changes.jsonl", "") + lines(audit)
    return out


class Cross:
    def __init__(self, skip):
        self.diffs = []
        self.notes = []
        self.s = None
        if not skip:
            try:
                import scipy.stats as s

                self.s = s
            except ImportError:
                pass

    def check(self, name, p, x, y=None, g=None, alt="two_sided", exact=False):
        s = self.s
        if s is None or p is None:
            return
        a = alt.replace("_", "-")
        funcs = {
            "shapiro": lambda: s.shapiro(x),
            "levene": lambda: s.levene(*g, center="median"),
            "one_sample_t": lambda: s.ttest_1samp(x, 0, alternative=a),
            "student_t": lambda: s.ttest_ind(x, y, alternative=a),
            "welch_t": lambda: s.ttest_ind(x, y, equal_var=False, alternative=a),
            "paired_t": lambda: s.ttest_rel(x, y, alternative=a),
            "mann_whitney_u": lambda: s.mannwhitneyu(
                x, y, alternative=a, method="exact" if exact else "asymptotic"
            ),
            "wilcoxon_signed_rank": lambda: s.wilcoxon(
                [v for v in x if v], alternative=a, method="exact" if exact else "approx"
            ),
            "one_way_anova": lambda: s.f_oneway(*g),
            "kruskal_wallis": lambda: s.kruskal(*g),
            "friedman": lambda: s.friedmanchisquare(*g),
            "chi_square": lambda: s.chi2_contingency(g, correction=False),
            "fisher_exact": lambda: s.fisher_exact(g, alternative=a),
            "pearson_r": lambda: s.pearsonr(x, y, alternative=a),
            "spearman_rho": lambda: s.spearmanr(x, y, alternative=a),
        }
        funcs["one_sample_wilcoxon"] = funcs["wilcoxon_signed_rank"]
        try:
            if name not in funcs:
                return
            p2 = float(funcs[name]()[1])
            require(math.isfinite(p2), "nonfinite")
            self.diffs.append(abs(p - p2))
        except Exception as e:
            self.notes.append(name + ":" + str(e)[:80])


def analyze(h, rows, m, seed, exclude, cross, mappings=None):
    d = design(h)
    y = h["outcome_col"]
    g = h.get("group_col")
    pair = h.get("pairing_col")
    pred = h.get("predictor_cols") or []
    mappings = mappings or {y: m}
    orders = {c: levels(v) for c, v in mappings.items() if v["scale"] == "ordinal"}

    def ordered(c, values):
        order = orders.get(c)
        if order:
            require(values <= order.keys(), "unknown ordinal level: " + c)
            return sorted(values, key=order.get)
        return sorted(values)

    def score(r, c):
        v = r[c]
        if orders.get(c):
            require(v in orders[c], "unknown ordinal level: " + c)
            v = orders[c][v]
        try:
            x = float(v)
        except ValueError:
            raise ValueError("numeric outcome or order_levels required: " + c) from None
        require(math.isfinite(x), "nonfinite score")
        return x
    method = h["planned_primary_method"]
    alt = h["direction"]
    paired = d in ("paired_two", "k_repeated")
    cat = d == "contingency"
    scatter = d in ("correlation", "regression")
    numeric = m["scale"] in ("continuous", "count", "ordinal") and not cat
    if d == "descriptive_only" and m["scale"] == "ordinal":
        numeric = False
    needed = [y] + pred + ([g] if g else []) + ([pair] if pair else [])
    rows = [r for r in rows if not h.get("subset_groups") or r[g] in h["subset_groups"]]
    dup = sum(r["_status"] == "DUPLICATE_REMOVED" for r in rows)
    valid = [r for r in rows if r["_status"] == "KEEP" and all(r[k] != "" for k in needed)]
    missing = len(rows) - dup - len(valid)

    def flagged(r):
        return any(r[k + "__flag"].startswith("OUTLIER") for k in [y] + pred)

    nflag = sum(map(flagged, valid))
    if exclude:
        valid = [r for r in valid if not flagged(r)]
    labels = h.get("group_order") or ordered(g, {r[g] for r in rows if r[g]}) if g else ["all"]
    groups = {l: [] for l in labels}
    xs = [[score(r, k) for r in valid] for k in pred]
    if paired or h.get("aggregation_policy") == "mean":
        pairs = defaultdict(lambda: defaultdict(list))
        for r in valid:
            pairs[r[pair]][r[g]].append(score(r, y))
        for bucket in pairs.values():
            if paired and len(bucket) != len(groups):
                missing += sum(map(len, bucket.values()))
                continue
            for l, v in bucket.items():
                groups[l].append(st.mean(v))
    else:
        for r in valid:
            groups[r[g] if g else "all"].append(score(r, y) if numeric else r[y])
    G = list(groups.values())
    sizes = {l: len(v) for l, v in groups.items()}
    notes = []
    post = []
    summary = {l: sm.describe(v) if numeric else dict(Counter(v)) for l, v in groups.items()}
    chart = (
        "paired" if paired else "continuous" if scatter else "categorical" if not numeric else "normal"
    )
    result = dict(
        hypothesis_id=h["hypothesis_id"],
        design_type=d,
        family_id=h["multiplicity_family"],
        scope_mode="with_outliers_excluded" if exclude else "with_outliers_retained",
        endpoint_tier=h.get("endpoint_tier"),
        n_raw=len(rows),
        n_aggregated=len(rows) - dup - missing - (nflag if exclude else 0) - sum(sizes.values()),
        n_valid=sum(sizes.values()),
        sample_sizes={"n_per_group": sizes},
        missing_excluded_count=missing,
        duplicate_removed_count=dup,
        outlier_flagged_count=nflag,
        unit=m.get("unit"),
        outcome_var=y,
        descriptive_summary=summary,
        normality={},
        homogeneity={},
        diagnostic_warnings=notes,
        posthoc=post,
        alpha=h.get("alpha", 0.05),
        sensitivity_method=None,
        chart_recommendation=ROUTE["charts"][chart],
        routing_rationale="design: " + d,
    )
    result.update(
        sm.test("NA", None, None, None, "NA", None, [None, None]),
        selected_primary_method="descriptive_only",
    )

    if missing and missing * 2 >= len(rows):
        notes.append("HIGH_MISSINGNESS")

    def finish():
        result["chart_recommendation"] = ROUTE["charts"][chart]
        return result, groups, xs

    if (
        not sizes
        or min(sizes.values()) < 2
        or (d in ("paired_two", "two_independent") and len(G) != 2)
        or (cat and len(G) < 2)
        or (d.startswith("k_") and len(G) < 3)
    ):
        notes.append("INSUFFICIENT_N")
        return finish()
    if d == "descriptive_only":
        return finish()

    def run(name, x=None, y2=None, gs=None):
        if name in ("welch_t", "student_t"):
            r = sm.ttest(x, y2, name == "student_t", alt)
        elif name in ("one_sample_t", "paired_t"):
            r = sm.ttest(x, alt=alt)
        elif name in ("mann_whitney_u", "wilcoxon_signed_rank", "one_sample_wilcoxon"):
            r = sm.ranktest(x, y2, seed, alt)
        elif name in ("one_way_anova", "welch_anova"):
            r = sm.anova(gs, name == "welch_anova", seed)
        elif name in ("kruskal_wallis", "friedman"):
            r = sm.kruskal(gs, seed, name == "friedman")
        elif name in ("pearson_r", "spearman_rho"):
            r = sm.correlation(x, y2, name == "spearman_rho", alt)
        elif name == "ols_regression":
            r = sm.ols(xs, G[0], alt, seed)
        else:
            raise ValueError(name)
        if cross.s is not None and name in ("welch_anova", "ols_regression") and r["p_raw"] is not None:
            value = r["statistic"]["value"]
            df = r["statistic"]["df"]
            if name == "welch_anova":
                ref = cross.s.f.sf(value, *df)
            else:
                ref = sm.sided(cross.s.t.cdf(value, df), cross.s.t.sf(value, df), alt)
            cross.diffs.append(float(abs(ref - r["p_raw"])))
        if name == "paired_t":
            cross.check(name, r["p_raw"], *G, alt=alt)
        else:
            cross.check(name, r["p_raw"], x, y2, gs, alt, bool(r.get("exact")))
        return r

    try:
        if cat:
            cats = ordered(y, set(sum(G, [])))
            tab = [[v.count(c) for c in cats] for v in G]
            if len(cats) < 2:
                notes.append("ZERO_VARIANCE_IN_GROUP")
                return finish()
            r = sm.categorical(tab, seed, method == "fisher_exact", alt)
            name = "fisher_exact" if r["statistic"]["name"] == "OR" else "chi_square"
            if name == "chi_square" and r["fraction_expected_lt5"] > 0.2:
                notes.append("SPARSE_EXPECTED_COUNTS")
            result.update(
                r,
                selected_primary_method=name,
                table=tab,
                levels=cats,
                routing_rationale="minimum expected count " + str(r["min_expected_count"]),
            )
            cross.check(name, r["p_raw"], None, g=tab, alt=alt)
            return finish()
        x = G[0]
        y2 = G[1] if len(G) == 2 else None
        targets = groups
        if d == "paired_two":
            x = [a - b for a, b in zip(*G)]
            y2 = None
            targets = {"difference": x}
        if d == "one_sample":
            x = [v - h.get("null_value", 0) for v in x]
        if scatter:
            x = xs[0]
            y2 = G[0]
            targets = dict(zip(pred + [y], xs + G))
        if any(max(v) == min(v) for v in list(targets.values()) + G):
            notes.append("ZERO_VARIANCE_IN_GROUP")
            return finish()
        if d == "regression":
            reg = run(method)
            targets = {"residuals": reg["residuals"]}
        for l, v in targets.items():
            test = sm.shapiro(v)
            result["normality"][l] = test
            if not test.get("skipped"):
                cross.check("shapiro", test["p"], v)
        homo = True
        if d.endswith("independent"):
            lev = sm.levene(G)
            result["homogeneity"] = lev
            homo = (lev["p"] or 0) >= 0.05
            cross.check("levene", lev["p"], None, g=G)
        normal = all((v.get("p") or 0) >= 0.05 for v in result["normality"].values())
        if not normal and chart == "normal":
            chart = "skew"
        if min(sizes.values()) < 3:
            notes.append("NORMALITY_SKIPPED_SMALL_N")
            if d not in ("two_independent", "one_sample", "paired_two"):
                return finish()
        choices = ROUTE["methods"][d]
        param = choices[0] if homo or len(choices) < 3 else choices[1]
        rank = choices[-1]
        name = rank if not normal or m["scale"] == "ordinal" or method == rank else param
        if method.startswith("welch") and name != rank:
            name = method
        if h["routing_policy"] == "fixed" and min(sizes.values()) >= 3:
            name = method
        if d == "regression":
            if not normal:
                notes.append("OLS_RESIDUAL_NON_NORMAL")
            r = reg
        else:
            r = run(name, x, y2, G)
        result.update(
            r,
            selected_primary_method=name,
            routing_rationale=f'normality={normal}, homogeneity={homo}, policy={h["routing_policy"]}',
        )
        other = param if name == rank else rank
        if other != name and m["scale"] != "ordinal":
            result.update(sensitivity_method=other, sensitivity=run(other, x, y2, G))
        if d.startswith("k_"):
            for a, b in combinations(groups, 2):
                u, v = groups[a], groups[b]
                sub = (
                    "wilcoxon_signed_rank" if paired else "mann_whitney_u" if name == rank else "welch_t"
                )
                if paired:
                    u, v = [i - j for i, j in zip(u, v)], None
                post.append(dict(groups=[a, b], selected_primary_method=sub, **run(sub, u, v)))
    except (ValueError, ArithmeticError) as e:
        notes.append(str(e) or "UNDEFINED")
    return finish()


def svg(r, groups, xs):
    title = escape(str(r["outcome_var"]) + " / " + str(r["unit"]) + " · " + r["chart_recommendation"])
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 760 410"><rect width="760" height="410" fill="white"/><g font-family="sans-serif" font-size="13" fill="#16304a"><text x="34" y="25">{title}</text>'
    ]

    def line(x, y, a, b, color="#5286a2"):
        parts.append(
            f'<path d="M{x:.2f} {y:.2f} L{a:.2f} {b:.2f}" stroke="{color}" opacity=".72" stroke-width="1.5"/>'
        )

    def label(x, y, t):
        parts.append(f'<text x="{x}" y="{y}" text-anchor="middle">{escape(str(t))}</text>')

    def point(x, y):
        parts.append(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="2.7" fill="#007679" opacity=".58"/>')

    vals = sum(groups.values(), [])
    k = len(groups)
    X = lambda i: 85 + (i + 0.5) * 630 / k
    if vals and r["chart_recommendation"] == ROUTE["charts"]["categorical"]:
        colors = ["#047978", "#ec9561", "#8699c6", "#b36899"]
        categories = r.get("levels") or sorted(set(vals))
        for j, c in enumerate(categories):
            parts.append(f'<text x="{80+j*100}" y="55" fill="{colors[j%4]}">{escape(c)}</text>')
        for i, (l, v) in enumerate(groups.items()):
            y = 350
            label(X(i), 375, l)
            for j, c in enumerate(categories):
                h = 270 * v.count(c) / max(1, len(v))
                y -= h
                parts.append(
                    f'<rect x="{X(i)-30}" y="{y}" width="60" height="{h}" fill="{colors[j%4]}"/>'
                )
        label(40, 85, "100%")
        label(40, 350, "0%")
    elif vals:
        lo, hi = min(vals), max(vals)
        Y = lambda v: 340 - (v - lo) * 260 / (hi - lo or 1)
        for j in range(5):
            v = lo + j * (hi - lo) / 4
            label(40, Y(v), f"{v:.4g}")
            line(80, Y(v), 730, Y(v), "#e3eaed")
        if xs:
            x = xs[0]
            a = min(x)
            b = max(x)
            U = lambda v: 90 + (v - a) * 610 / (b - a or 1)
            for t, y in zip(x, vals):
                point(U(t), Y(y))
            label(90, 365, a)
            label(700, 365, b)
            if len(x) > 2 and b > a:
                m = st.mean(x)
                s = sum((v - m) ** 2 for v in x)
                my = st.mean(vals)
                slope = sum((v - m) * (y - my) for v, y in zip(x, vals)) / s
                fit = lambda t: my + slope * (t - m)
                line(U(a), Y(fit(a)), U(b), Y(fit(b)), "#bc4e27")
                err = math.sqrt(sum((y - fit(t)) ** 2 for t, y in zip(x, vals)) / (len(x) - 2))
                for t, y in zip(x, vals):
                    line(U(t), Y(y), U(t), Y(fit(t)), "#c7cdd2")
                for j in range(41):
                    t = a + (b - a) * j / 40
                    e = sm.t_ppf(0.975, len(x) - 2) * err * math.sqrt(1 / len(x) + (t - m) ** 2 / s)
                    line(U(t), Y(fit(t) - e), U(t), Y(fit(t) + e), "#efae78")
                label(370, 395, "First predictor · marginal fit / 95% CI / residuals")
        else:
            paired = r["design_type"] in ("paired_two", "k_repeated")
            if paired:
                for row in zip(*groups.values()):
                    for i in range(1, k):
                        line(X(i - 1), Y(row[i - 1]), X(i), Y(row[i]))
            for i, (l, v) in enumerate(groups.items()):
                x = X(i)
                label(x, 375, l)
                if not v:
                    continue
                for j, t in enumerate(v):
                    point(x if paired else x + (j * 13 % 39) - 13, Y(t))
                if paired:
                    continue
                q = sm.describe(v)
                a = Y(q["q75"])
                b = Y(q["q25"])
                parts.append(
                    f'<rect x="{x-26}" y="{a}" width="52" height="{b-a}" fill="none" stroke="#103552"/>'
                )
                line(x - 26, Y(q["median"]), x + 26, Y(q["median"]), "#103552")
                if q["mean_ci_95"] and "jitter" in title:
                    line(x + 33, Y(q["mean_ci_95"][0]), x + 33, Y(q["mean_ci_95"][1]), "#ce5322")
    return "".join(parts) + "</g></svg>\n"


def compute(inv, p, skip=True):
    art = {}
    issues = []
    cross = Cross(skip)
    results = []
    tables = {t["table_id"]: clean_table(t, p, art, issues) for t in inv["tables"]}
    families = defaultdict(list)
    for h in p["hypotheses"]:
        mappings = {
            v["column"]: v for v in p["column_mappings"] if v["table_id"] == h["table_id"]
        }
        m = mappings[h["outcome_col"]]
        pair = []
        for exclude in (False, True):
            r, groups, xs = analyze(
                h, tables[h["table_id"]], m, p["random_seed"], exclude, cross, mappings
            )
            pair.append(r)
            families[exclude, r["family_id"]].extend([r] + r["posthoc"])
            if not exclude:
                art["charts/" + h["hypothesis_id"] + ".svg"] = svg(r, groups, xs)
        results.append(pair[0])
        if pair[0]["outlier_flagged_count"]:
            pair[0]["with_outliers_excluded"] = pair[1]
        if pair[0]["p_raw"] is None and h["design_type"] != "descriptive_only":
            issues.append(h["hypothesis_id"] + ":inference_unavailable")
    for (_, f), rs in families.items():
        method = next(a["method"] for a in p["multiplicity_families"] if a["family_id"] == f)
        ps = [r["p_raw"] if r["p_raw"] != None else 1 for r in rs]
        for k, adj in [("p_adj_holm", "holm"), ("p_adj_fdr_bh", "fdr_bh"), ("p_adjusted", method)]:
            for r, v in zip(rs, sm.adjust(ps, adj)):
                if r["p_raw"] == None:
                    v = None
                r[k] = dict(method=method, value=v, family_id=f) if k == "p_adjusted" else v
    for r in results:

        def direction(x):
            v = x["effect_size"]["value"]
            q = x["p_adjusted"]["value"]
            return None if q == None or v == None else [v > 0, v < 0, q < x["alpha"]]

        other = r.get("with_outliers_excluded")
        r["outlier_sensitivity_consistent"] = (
            bool(direction(r) and direction(r) == direction(other)) if other else None
        )
    core = dict(
        **lock(p, inv),
        hypotheses=results,
        blocking_issues=sorted(set(issues)),
        random_seed=p["random_seed"],
    )
    # Exclude machine paths and file modes from the numerical fingerprint.
    core["fingerprint"] = sig([p, results, art])
    diff = max(cross.diffs, default=None)
    if diff and diff > 1e-3:
        cross.notes.append("scipy difference exceeds 1e-3")
    core.update(
        scipy_crosscheck="checked" if cross.s else "skipped_stdlib_only",
        scipy_crosscheck_max_diff=diff,
        scipy_checks=len(cross.diffs),
        advisory_issues=cross.notes,
    )
    return core, art


def env(p):
    versions = {}
    for name in ["scipy", "numpy"]:
        try:
            versions[name] = md.version(name)
        except md.PackageNotFoundError:
            versions[name] = None
    return dict(
        python_version=sys.version.split()[0],
        stdlib_only_compatible=True,
        analysis_plan_sha256=sig(p),
        **versions,
    )


def restore_tables(w, inv):
    ts = []
    for a in inv["assets"]:
        if a.get("snapshot") and a["role"] in ("data_table", "control_meta"):
            require(hashfile(w / a["snapshot"]) == a["sha256"], "raw hash")
            ts.extend(parse(w / a["snapshot"], copy.deepcopy(a), True, False)[0])
    if not ts:
        for a in inv["assets"]:
            if a.get("snapshot") and a["role"] == "control_meta" and a["snapshot"].endswith(".json"):
                ts.extend(parse(w / a["snapshot"], copy.deepcopy(a), True, True)[0])
    for j, t in enumerate(ts, 1):
        t["table_id"] = f"T{j:02d}"
    require(ts == inv["tables"], "snapshot reparse drift")


def repro(w, inv, p, result):
    files = {
        str(f.relative_to(ROOT)): f.read_bytes()
        for folder in ("config", "scripts")
        for f in sorted((ROOT / folder).glob("*"))
        if f.suffix in (".py", ".yaml")
    }
    for a in inv["assets"]:
        if a.get("snapshot") and a["role"] in ("data_table", "control_meta"):
            files[a["snapshot"]] = (w / a["snapshot"]).read_bytes()
    for k, v in [("inv", inv), ("plan", p)]:
        files[k] = dump(v).encode()
    pack = base64.b64encode(
        zlib.compress(canon({k: base64.b64encode(v).decode() for k, v in files.items()}).encode())
    ).decode()
    return f"""# Private reproduction archive. Includes original observations.
import sys, tempfile, base64, json, zlib, os
from pathlib import Path
sys.dont_write_bytecode=True
env_requirements={result['env_requirements']!r}
random_seed={p['random_seed']}
snapshots={[str(w/a['snapshot']) for a in inv['assets'] if a.get('snapshot')]!r}
with tempfile.TemporaryDirectory() as tmp:
 root=Path(tmp).resolve()
 for name,data in json.loads(zlib.decompress(base64.b64decode('{pack}'))).items():
  path=root/name
  path.parent.mkdir(parents=True,exist_ok=True)
  os.chmod(path.parent,0o755)
  with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as t:t.write(base64.b64decode(data))
  os.chmod(t.name,0o644)
  os.replace(t.name,path)
 sys.path.insert(0,str(root/'scripts'))
 from stat_executor import restore_tables,compute,load
 inv=load(root/'inv')
 restore_tables(root,inv)
 r,art=compute(inv,load(root/'plan'))
 if r['fingerprint']!='{result['fingerprint']}':raise ValueError('reproduction drift')
 print(r['fingerprint'])
"""


def rerun(path):
    r = subprocess.run([sys.executable, "-I", "-B", str(path)], capture_output=True, timeout=180)
    require(r.returncode == 0, r.stderr.decode(errors="replace")[-250:])
    return r.stdout.decode().strip()


def rollback(w, inv):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        for a in inv["assets"]:
            if a.get("snapshot"):
                path = root / a["snapshot"]
                write(path, (w / a["snapshot"]).read_bytes())
                require(hashfile(path) == a["sha256"], "restore")
        restore_tables(root, inv)
    audit = w / "_audit/row_changes.jsonl"
    require(
        [r["original"] for r in readlines(audit)] == [r for t in inv["tables"] for r in t["rows"]],
        "audit replay",
    )
    return dict(verified=True, audit_sha256=hashfile(audit), manifest_sha256=sig(inv["assets"]))


def main(a):
    w = a.work
    inv = inventory(w)
    p = locked(w, inv)
    if a.rollback_verify:
        record = rollback(w, inv)
        write(w / "rollback_verification.json", record)
        return record
    restore_tables(w, inv)
    r, art = compute(inv, p, a.stdlib_only)
    r["env_requirements"] = env(p)
    for k, v in art.items():
        write(w / k, v)
    write(w / "stat_results.json", r)
    write(w / "repro_analysis.py", repro(w, inv, p, r))
    require(rerun(w / "repro_analysis.py") == r["fingerprint"], "repro failed")
    return dict(
        exec_sha256=sig(r),
        fingerprint=r["fingerprint"],
        scipy_crosscheck_max_diff=r["scipy_crosscheck_max_diff"],
        analysis_plan_sha256=sig(p),
    )


if __name__ == "__main__":
    p = parser()
    p.add_argument("--rollback-verify", action="store_true")
    cli("stat_rollback_verify" if "--rollback-verify" in sys.argv else "stat_execute", p, main)
