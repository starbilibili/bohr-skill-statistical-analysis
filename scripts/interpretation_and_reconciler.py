from stat_executor import *

CATEGORIES = "data_cleaning_and_units assumption_diagnostics hypothesis_testing effect_size_and_ci sensitivity_and_multiplicity interpretation_and_boundaries".split()
KEYS = "hypothesis_id statistic p_raw p_adjusted effect_size ci sample_sizes missing_excluded_count duplicate_removed_count outlier_flagged_count".split()


def binding(r):
    return {k: r[k] for k in KEYS}


def sensitivity(r):
    b = r.get("with_outliers_excluded")
    return dict(
        hypothesis_id=r["hypothesis_id"],
        missing_excluded_count=r["missing_excluded_count"],
        retained=binding(r),
        excluded=binding(b) if b else None,
        consistent=r["outlier_sensitivity_consistent"],
    )


def bind(payload, results):
    hs = results["hypotheses"]
    by = {i["hypothesis_id"]: i for i in payload.get("interpretations") or []}
    payload["interpretations"] = [dict(binding(r), **by.get(r["hypothesis_id"], {})) for r in hs]
    payload["sensitivity_comparisons"] = [
        sensitivity(r) for r in hs if r["missing_excluded_count"] or r["outlier_flagged_count"]
    ]
    return payload


def match(a, b):
    if isinstance(b, dict):
        return isinstance(a, dict) and set(a) == set(b) and all(match(a[k], v) for k, v in b.items())
    if isinstance(b, list):
        return isinstance(a, list) and len(a) == len(b) and all(match(u, v) for u, v in zip(a, b))
    if type(b) == float:
        return type(a) in (float, int) and math.isfinite(a) and abs(a - b) <= 1e-4
    return type(a) == type(b) and a == b


NUM = r"[+-]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?"


P_LABELS = set(
    "p p_raw p_adj p_adjusted holm p_adj_holm fdr_bh p_adj_fdr_bh "
    "bonferroni p_adj_bonferroni none_single_primary".split()
)
EXTRA_METRICS = (
    "cohens_d hedges_g rank_biserial_r epsilon_squared eta_squared omega_squared kendall_w "
    "cramers_v cliffs_delta mean_diff pearson_r spearman_rho r_squared adj_r_squared "
    "odds_ratio chi2 beta hodges_lehmann_median_diff"
).split()
ALIASES = (("or", "odds_ratio"), ("d", "cohens_d"), ("r", "pearson_r"), ("rho", "spearman_rho"))


def metric_values(r):
    vals = defaultdict(list)

    def add(names, v):
        for name in names.split():
            vals[name].append(v)

    sizes = r["sample_sizes"]["n_per_group"]
    add("n n_valid 有效 样本 有效样本", r["n_valid"])
    vals["n"].extend(sizes.values())
    add("共 n_raw", r["n_raw"])
    add("missing_excluded_count exclusion 排除", r["missing_excluded_count"])
    for k in ("duplicate_removed_count", "outlier_flagged_count"):
        add(k, r[k])
    add("alpha α", r["alpha"])
    add("p p_raw", r["p_raw"])
    q = r["p_adjusted"]
    add("p_adj p_adjusted " + q.get("method", "").lower(), q["value"])
    for method in ("holm", "fdr_bh", "bonferroni"):
        add(method + " p_adj_" + method, r.get("p_adj_" + method))
    for key in ("statistic", "effect_size"):
        metric = r[key]
        vals[metric["name"].lower()].append(metric["value"])
    df = r["statistic"]["df"]
    if isinstance(df, list):
        for i, v in enumerate(df, 1):
            add("df" + str(i), v)
    else:
        add("df", df)
    for k in EXTRA_METRICS:
        add(k, r.get(k))
    for a, b in ALIASES:
        vals[a] = vals[b] = vals[a] + vals[b]
    if r.get("design_type") != "contingency":
        for k in ("mean", "sd", "median", "iqr"):
            vals[k].extend(v.get(k) for v in r["descriptive_summary"].values())
    return vals


def close_number(s, v):
    if type(v) not in (int, float):
        return False
    q = D(s)
    if type(v) == float and s == f"{v:.5g}":
        return True
    if type(v) == int or q.as_tuple().exponent >= 0 or q.is_zero():
        return q == v
    tolerance = min(0.005, max(1e-4, 0.500001 * 10 ** q.as_tuple().exponent))
    return abs(float(q) - v) <= tolerance


def verify_stat_numbers(text, rs):
    # Bind each labelled section separately, including multi-hypothesis snippets.
    sections = re.split(r"(?<![A-Za-z0-9_])(H\d+)(?![A-Za-z0-9_])", text)
    if len(sections) > 1:
        verify_stat_numbers(sections[0], rs)
        for hid, section in zip(sections[1::2], sections[2::2]):
            verify_stat_numbers(section, [r for r in rs if r["hypothesis_id"] == hid])
        return
    vals = defaultdict(list)
    for r in rs:
        for name, numbers in metric_values(r).items():
            vals[name].extend(numbers)

    def check(m):
        name, op, number, chain, bound = m.groups()
        name = name.lower()
        require(not re.match(r"\s*[%％]", m.string[m.end():]), "unverified percentage")
        comparison = op in ("<", ">", "<=", ">=")
        if comparison or chain:
            require(name in P_LABELS and not (comparison and chain), "invalid comparison")
            threshold = float(number if comparison else bound)
            require(0 <= threshold <= 1, "invalid probability threshold")
        for value in vals[name]:
            if value is None or (not comparison and not close_number(number, value)):
                continue
            if comparison or chain:
                if not {"<": value < threshold, ">": value > threshold,
                        "<=": value <= threshold, ">=": value >= threshold}[chain or op]:
                    continue
            return " "
        raise ValueError("unverified statistic " + m[0])

    labels = "|".join(map(re.escape, sorted(vals, key=len, reverse=True)))
    prefix = r"(?<![a-z_])(" + labels + r")\s*"
    operator = r"(<=|>=|[<>＝=:：为])"
    numbers = r"\s*(" + NUM + r")(?:\s*(<=|>=|<|>)\s*(" + NUM + r"))?"

    # Check explicit comparisons before removing identifiers and structural numbers.
    if vals:
        text = re.sub(prefix + operator + numbers, check, text, flags=re.I)

    def interval(m):
        level, label, low, high = m.groups()
        label = (label or "").lower()
        if not label and m[0].replace(" ", "") == "[0,14]":
            return " "
        for r in rs:
            c = r["ci"]
            if level and c.get("ci_level") != int(level) / 100:
                continue
            pair = r["statistic"]["df"] if label == "df" else [c["ci_low"], c["ci_high"]]
            if isinstance(pair, list) and len(pair) == 2 and all(
                close_number(s, v) for s, v in zip((low, high), pair)
            ):
                return " "
        raise ValueError("unverified interval or df")

    text = re.sub(
        r"(?:(?:(?<![\d.])(95|99)\s*[%％]\s*)?(CI|置信区间|df)\s*=?\s*)?"
        r"[\[(]\s*(" + NUM + r")\s*[,，]\s*(" + NUM + r")\s*[\])]",
        interval, text, flags=re.I,
    )
    text = re.sub(r"(?i)(?<![\d.])(?:95|99)\s*[%％]\s*(?=CI(?![a-z])|置信区间)", "", text)
    text = re.sub(r"(?<![\d.])0-100%", " ", text)
    require(not re.search(r"\d\s*[%％]", text), "unverified percentage")

    def shape(m):
        require(any(r.get("table") and len(r["table"]) == int(m[1])
                    and len(r["table"][0]) == int(m[2]) for r in rs), "unverified table shape")
        return " "

    text = re.sub(r"(?<![\d.])(\d+)\s*[×xX]\s*(\d+)(?![\d.])", shape, text)

    def group_count(m):
        require(any(len(r["sample_sizes"]["n_per_group"]) == int(m[1]) for r in rs),
                "unverified group count")
        return " "

    text = re.sub(r"(?<![\d.])(\d+)\s*组", group_count, text)
    text = re.sub(RULE["whitelist"], " ", text, flags=re.I)

    if vals:
        text = re.sub(prefix + operator + "?" + numbers, check, text, flags=re.I)
    text = re.sub(
        r"pH\s*0\s*[-–]\s*14|(?<![\d.])(?:-9999?|\b99999)(?![\d.])|(?<![\w=])<0\.05(?!\d)",
        " ", text, flags=re.I,
    )
    require(not re.search(NUM, text), "unverified number: " + text[:100])


verify_numbers = verify_stat_numbers


def scan(v, rs):
    if isinstance(v, dict):
        ids = [r for r in rs if r["hypothesis_id"] == v.get("hypothesis_id")] or rs
        for k, x in v.items():
            if k not in ("quote", "anchor", "sources", "raw_task", "uncertainty") and not k.endswith(
                "_quote"
            ):
                scan(x, ids)
    elif isinstance(v, list):
        for x in v:
            scan(x, rs)
    else:
        require(not overclaim_scan(v), "overclaim")
        verify_numbers(str(v), rs)


def reconcile(w, payload, draft):
    inv = inventory(w)
    p = locked(w, inv)
    restore_tables(w, inv)
    r = load(w / "stat_results.json")
    rs = r["hypotheses"]
    require(trace(w, "stat_execute")["exec_sha256"] == sig(r), "execution drift")
    expected, art = compute(inv, p)
    for k, v in expected.items():
        if not k.startswith("scipy") and k != "advisory_issues":
            require(r[k] == v, "recompute " + k)
    for k, v in art.items():
        require((w / k).read_bytes() == v.encode(), "artifact drift " + k)
    inter = payload["interpretations"]
    require(len(inter) == len(rs), "coverage")
    for row in rs:
        i = next((x for x in inter if x["hypothesis_id"] == row["hypothesis_id"]), {})
        require(match(binding(i), binding(row)), "seven_element_binding_guard")
        require(
            string(i.get("practical_significance_note")).strip()
            and re.search(
                r"不能|无法|不代表|未|cannot|not", string(i.get("non_causal_boundary_note")), re.I
            ),
            "practical and causal boundary",
        )
        scan({k: v for k, v in i.items() if k not in KEYS}, [row])
    require(
        match(payload["sensitivity_comparisons"], bind({}, r)["sensitivity_comparisons"]),
        "sensitivity drift",
    )
    claims = payload["claims"]
    require(set(CATEGORIES) <= {c["category"] for c in claims}, "six categories")
    src = sources(w)
    ids = set()
    for c in claims:
        cid = c["claim_id"]
        require(cid not in ids and re.fullmatch("C[0-9]+", cid), "claim ID")
        ids.add(cid)
        require(quote_in_text(c["quote"], src.get(c["anchor"], "")), "invalid evidence")
        require(string(c["text"]).strip() and "\n" not in c["text"], "claim text")
    scan([claims, payload.get("summary_claims"), draft], rs)
    for k, v in obj(payload.get("contract_values")).items():
        if re.search("summary|interpretation|conclusion|finding|结论|总结|解读", k, re.I) and not string(
            v
        ).startswith("$."):
            scan(v, rs)
    require(arr(payload.get("uncertainty")), "uncertainty")
    return dict(
        fingerprint=r["fingerprint"],
        analysis_plan_sha256=sig(p),
        exec_sha256=sig(r),
        payload_sha256=sig(payload),
        draft_sha256=sig(draft),
        verified=[binding(row) for row in rs],
    )


def snippet(r):
    lines_ = ["95% CI 系参数估计置信区间，非个体取值范围。"]
    for x in r["hypotheses"]:

        def fmt(v):
            return str(v) if type(v) == int else f"{v:.5g}" if type(v) == float else "NA"

        s = x["statistic"]
        e = x["effect_size"]
        c = x["ci"]
        q = x["p_adjusted"]
        p = q["value"]
        conclusion = (
            "仅描述" if p is None else "达到校正阈值" if p < x["alpha"] else "未达校正阈值，不能推断等效"
        )
        lines_.append(
            f"{x['hypothesis_id']} {x['selected_primary_method']} {s['name']}={fmt(s['value'])}, df={s['df']}, p={fmt(x['p_raw'])}, {q['method']}={fmt(p)}；{e['name']}={fmt(e['value'])} 95% CI [{fmt(c['ci_low'])}, {fmt(c['ci_high'])}]；{conclusion}。"
        )
    return "\n\n".join(lines_)


def main(a):
    w = a.work
    f = a.payload or w / "interpretation_payload.json"
    payload = load(f)
    r = load(w / "stat_results.json")
    if a.prepare:
        write(f, bind(payload, r))
        return dict(prepared=True)
    rec = reconcile(w, payload, (w / "draft.md").read_text())
    verified = snippet(r)
    verify_numbers(verified, r["hypotheses"])
    write(w / "interpretation_payload.json", payload)
    write(w / "reconciled_stat_metrics.json", rec)
    write(w / "verified_stat_snippet.md", verified)
    return dict(reconcile_sha256=sig(rec))


if __name__ == "__main__":
    p = parser()
    p.add_argument("--prepare", action="store_true")
    cli("prepare" if "--prepare" in sys.argv else "stat_reconcile", p, main)
