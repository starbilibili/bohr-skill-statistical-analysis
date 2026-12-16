from common import *
from stat_data_inventory import walk, parse


def unit(u):
    return string(u).strip().replace("μ", "u").replace("µ", "u").replace("℃", "degC")


def factor(u, v):
    u, v = unit(u), unit(v)
    if u == v:
        return D(1)
    a, b = RULE["units"][u]
    c, d = RULE["units"][v]
    require(a == c, "incompatible units")
    return D(b) / D(d)


def trace(w, tool):
    return next(x["record"] for x in reversed(readlines(w / "tool_trace.jsonl")) if x["tool"] == tool)


def inventory(w, original=True):
    inv = load(w / "data_inventory.json")
    assets = inv["assets"]
    i = Path(inv["input"])
    if original:
        log = trace(w, "stat_inventory")
        require(
            log["inventory_sha256"] == sig(inv)
            and log["chunks_sha256"] == sig(readlines(w / "rule_chunks.jsonl")),
            "inventory drift",
        )
        require(
            [str(p.relative_to(i)) for p, e in walk(i, inv["exclude"])]
            == [a["relpath"] for a in assets],
            "asset list drift",
        )
    require(load(w / "snapshot_manifest.json") == assets, "manifest drift")
    for a in assets:
        if a.get("snapshot"):
            require(hashfile(w / a["snapshot"]) == a["sha256"], "snapshot drift")
            if original:
                p = i / a["relpath"]
                require(p.stat().st_mode == a["mode"] and hashfile(p) == a["sha256"], "input drift")
    return inv


def sources(w):
    return {x["anchor"]: x["text"] for x in readlines(w / "rule_chunks.jsonl")}


def design(h):
    d = h["design_type"]
    return {"paired": "paired_two", "ols_regression": "regression"}.get(d, d)


def missing_flag(v, m):
    if v in RULE["nd"]:
        return "NOT_DETECTED"
    if v in RULE["below"] or v.startswith("<"):
        return "BELOW_LOD"
    if v in RULE["missing"] or v in map(str, arr(m.get("missing_codes"))):
        return "MISSING_SENTINEL"


def levels(m):
    order = m.get("order_levels") or m.get("levels") or m.get("group_order") or m.get("level")
    if isinstance(order, list):
        return {str(label).strip(): i for i, label in enumerate(order, 1)}
    return obj(order)


NUMBER_UNIT = re.compile(r"([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*(.*)")


def check_ordinal(m, rows, numeric):
    order = levels(m)
    if order:
        require(len(set(order.values())) == len(order), "duplicate ordinal scores")
        if isinstance(m.get("order_levels"), list):
            require(len(order) == len(m["order_levels"]), "duplicate ordinal labels")
    elif not numeric:
        return
    c = m["column"]
    for v in {r[c].strip() for r in rows}:
        if missing_flag(v, m):
            continue
        if order:
            require(v in order, "unknown ordinal level: " + c)
        else:
            match = NUMBER_UNIT.fullmatch(v)
            require(match and (not match[2] or unit(match[2]) in RULE["units"]
                               or unit(match[2]) == unit(m["unit"])), "order_levels required: " + c)


def validate(plan, inv, src):
    schema = load(ROOT / "schemas/analysis_plan.schema.json")
    errors = validate_against_contract(plan, schema)
    require(not errors, "analysis_plan schema: " + ", ".join(errors[:4]))
    tables = {t["table_id"]: t for t in inv["tables"]}
    require(set(plan["dedup_policy"]) == set(tables), "dedup table coverage")

    def auth(v):
        return quote_in_text(v.get("quote"), src.get(v.get("anchor"), ""))

    def safe(x):
        if isinstance(x, list):
            for r in x:
                safe(r)
        if isinstance(x, dict):
            for k, v in x.items():
                if k in ("skip_assumptions", "primary_method") and v:
                    raise ValueError(k)
                if (
                    (
                        "imput" in k
                        or re.search(r"fill|replace_missing|missing_as_zero|nd_to_zero", k, re.I)
                    )
                    and v is not None
                    and v is not False
                    and v not in ("none", "complete_case_with_missing_audit")
                ):
                    raise ValueError("imputation")
                safe(v)

    safe(plan)
    require(isinstance(plan["random_seed"], int), "seed")
    maps = plan["column_mappings"]
    cols = {(m["table_id"], m["column"]): m for m in maps}
    require(
        len(cols) == len(maps)
        and set(cols) == {(k, c) for k, t in tables.items() for c in t["columns"]},
        "column coverage",
    )
    for t in tables.values():
        require(
            not set(t["columns"]) & ({"_status", "_row"} | {k + "__flag" for k in t["columns"]}),
            "reserved audit column collision",
        )
    for m in maps:
        require(
            m["scale"] in "continuous count ordinal nominal date id".split() and m["role"], "scale/role"
        )
    require(
        plan["missing_rules"] == [{"state": k, "flag": v} for k, v in RULE["states"].items()]
        or (
            len(plan["missing_rules"]) == 5
            and all(set(r) == {"state", "flag"} for r in plan["missing_rules"])
            and {r["state"]: r["flag"] for r in plan["missing_rules"]} == RULE["states"]
        ),
        "five states required",
    )
    for m in maps:
        for code in arr(m.get("missing_codes")):
            require(
                str(code) != "0"
                and (
                    code not in RULE["elements"]
                    or (auth(m) and code in m["quote"] and re.search("缺失|missing", m["quote"], re.I))
                ),
                "element or zero as missing",
            )
    for u in plan["unit_rules"]:
        require(D(str(u["factor"])) == factor(u["from"], u["to"]), "unit factor")
        if "ppb" in (unit(u["from"]), unit(u["to"])):
            require(auth(u), "ppb conversion requires density basis")
    for k, t in tables.items():
        key = plan["dedup_policy"][k]
        require(isinstance(key, list) and set(key) <= set(t["columns"]), "dedup key")
        if not key:
            require(
                len(set(map(canon, t["rows"]))) == len(t["rows"])
                or plan.get("retain_identical_observations")
                and auth(plan),
                "duplicate risk",
            )
    families = {f["family_id"]: f for f in plan["multiplicity_families"]}
    hs = plan["hypotheses"]
    require(hs and len({h["hypothesis_id"] for h in hs}) == len(hs), "hypothesis ids")
    for h in hs:
        tid = h["table_id"]
        t = tables[tid]
        d = design(h)
        method = h["planned_primary_method"]
        y = h["outcome_col"]
        g = h.get("group_col")
        pair = h.get("pairing_col")
        for c in [y, g, *h.get("predictor_cols", [])]:
            if c and cols[tid, c]["scale"] == "ordinal":
                check_ordinal(cols[tid, c], t["rows"], c != g and d not in ("contingency", "descriptive_only"))
        require(
            re.fullmatch("H[0-9]+", h["hypothesis_id"])
            and method in ROUTE["methods"][d]
            and h["endpoint_tier"] in ("primary", "secondary", "exploratory"),
            "design or method",
        )
        m = cols[tid, y]
        scale = m["scale"]
        if d != "descriptive_only":
            require(unit(m.get("unit")) not in ("UNKNOWN_UNIT", ""), "UNKNOWN_UNIT")
            if d == "contingency":
                require(scale in ("ordinal", "nominal"), "categorical outcome required")
            else:
                require(
                    scale in ("continuous", "count")
                    or (
                        scale == "ordinal"
                        and method
                        in (
                            "kruskal_wallis",
                            "mann_whitney_u",
                            "friedman",
                            "wilcoxon_signed_rank",
                            "one_sample_wilcoxon",
                            "spearman_rho",
                        )
                    ),
                    "scale mismatch",
                )
        if d in ("regression", "correlation"):
            xs = h["predictor_cols"]
            require(
                xs
                and y not in xs
                and all(cols[tid, c]["scale"] in ("continuous", "count", "ordinal") for c in xs)
                and (d == "regression" or len(xs) == 1),
                "predictors",
            )
        grouped = d in ("k_independent", "two_independent", "paired_two", "k_repeated", "contingency")
        if not grouped and d != "descriptive_only":
            require(not g and not pair, "unexpected group or pair")
        if h.get("aggregation_policy"):
            require(
                h["aggregation_policy"] == "mean"
                and pair in t["columns"]
                and grouped
                and d != "contingency",
                "aggregation policy",
            )
        if grouped:
            require(
                g and g != y and cols[tid, g]["scale"] in ("id", "nominal", "ordinal", "date"),
                "group scale",
            )
            groups = {r[g].strip() for r in t["rows"] if not missing_flag(r[g].strip(), cols[tid, g])}
            if h.get("subset_groups"):
                require(auth(h) and set(h["subset_groups"]) <= groups, "subset")
                groups = set(h["subset_groups"])
            k = len(groups)
            require(
                k >= 2
                and (
                    not h.get("expected_groups")
                    or (h["expected_groups"] == k or set(arr(h["expected_groups"])) == groups)
                ),
                "group count",
            )
            if method == "fisher_exact" or (d == "contingency" and h["direction"] != "two_sided"):
                outcomes = {r[y].strip() for r in t["rows"] if not missing_flag(r[y].strip(), m)}
                require(
                    k == len(outcomes) == 2 and method == "fisher_exact",
                    "Fisher requires two binary columns",
                )
            if d in ("two_independent", "paired_two") or method == "fisher_exact":
                require(k == 2, "two groups required")
            if d.startswith("k_"):
                require(k >= 3, "k >= 3")
            if d in ("paired_two", "k_repeated"):
                require(pair in t["columns"], "pair id")
            if h.get("group_order"):
                require(set(h["group_order"]) == groups and len(h["group_order"]) == k, "order")
        if d != "descriptive_only":
            for c in t["columns"]:
                if c == g or not (
                    c == pair
                    or re.search("subject_id|batch_id|patient_id|sample_id", c, re.I)
                    or cols[tid, c]["role"] in ("subject", "pairing")
                ):
                    continue
                seen = {}
                for r in t["rows"]:
                    id_ = r[c].strip()
                    key = (id_, r[g].strip()) if d in ("paired_two", "k_repeated") else id_
                    if not id_:
                        continue
                    if key in seen:
                        prev = seen[key]
                        require(
                            prev.get(g) == r.get(g)
                            and (
                                (prev == r and plan["dedup_policy"][tid])
                                or (
                                    h.get("aggregation_policy") == "mean"
                                    and c == pair
                                    and d != "contingency"
                                )
                            ),
                            "unaggregated repeated subject",
                        )
                    seen[key] = r
        checks = h.get("assumption_checks") or plan["assumption_policy"]
        require(
            checks.get("normality") is True
            and (not d.endswith("independent") or checks.get("homogeneity") is True),
            "skip assumptions",
        )
        require(
            h["routing_policy"] == "auto_route_by_assumptions"
            or (
                h["routing_policy"] == "fixed" and h.get("sensitivity_nonparametric_counterpart") is True
            ),
            "routing",
        )
        require(
            h.get("outlier_sensitivity", "both_with_and_without_outliers")
            == "both_with_and_without_outliers",
            "sensitivity",
        )
        require(
            0 < h.get("alpha", 0.05) < 1
            and (
                h["direction"] == "two_sided"
                or (h["direction"] in ("less", "greater") and auth(h) and not d.startswith("k_"))
            ),
            "direction/alpha",
        )
        f = families[h["multiplicity_family"]]
        adj = h["multiplicity_correction"]
        require(
            adj in ROUTE["corrections"]
            and adj == f["method"]
            and (
                adj != "none_single_primary"
                or (
                    sum(q["multiplicity_family"] == f["family_id"] for q in hs) == 1
                    and not d.startswith("k_")
                )
            ),
            "family",
        )


def lock(plan, inv):
    return dict(
        analysis_plan_sha256=sig(plan),
        rules_sha256=hashfile(ROOT / "config/stat_routing_and_assumptions.yaml"),
        cleaning_sha256=sig(RULE),
        inventory_sha256=sig(inv),
        case_id=inv["case_id"],
    )


def locked(w, inv):
    plan = load(w / "frozen_analysis_plan.json")
    l = lock(plan, inv)
    require(
        l == load(w / "analysis_plan_lock.json")
        and l == trace(w, "plan_validate")
        and plan == load(w / "analysis_plan.json"),
        "plan lock drift",
    )
    validate(plan, inv, sources(w))
    return plan


def main(a):
    w = a.work
    inv = inventory(w)
    plan = load(a.plan or w / "analysis_plan.json")
    validate(plan, inv, sources(w))
    l = lock(plan, inv)
    if (w / "analysis_plan_lock.json").exists():
        require(
            l == load(w / "analysis_plan_lock.json") and l == trace(w, "plan_validate"),
            "frozen; new run required",
        )
    for name in ("analysis_plan", "frozen_analysis_plan"):
        write(w / (name + ".json"), plan)
    write(w / "analysis_plan_lock.json", l)
    return l


if __name__ == "__main__":
    cli("plan_validate", parser(), main)
