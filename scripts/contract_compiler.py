from interpretation_and_reconciler import *

DIAG, STATS = [
    s.split(",")
    for s in [
        "hypothesis_id,target_outcome,grouping_or_design,group_or_stratum,n_raw,n_missing_excluded,n_duplicate_removed,n_outlier_flagged,n_valid,unit,normality_test,normality_stat,normality_p,normality_passed,homogeneity_test,homogeneity_stat,homogeneity_p,homogeneity_passed,independence_design_check,zero_variance_flag,selected_primary_method,sensitivity_method,routing_rationale,diagnostic_warnings",
        "hypothesis_id,family_id,scope_mode,design_type,outcome_var,unit,groups_compared,n_per_group,missing_excluded_count,descriptive_summary,primary_method,statistic_name,statistic_value,df,p_raw,p_adj_method,p_adjusted,alpha,effect_size_name,effect_size_value,ci_level,ci_low,ci_high,ci_target,sensitivity_method,sensitivity_stat,sensitivity_p_raw,sensitivity_effect_size,outlier_sensitivity_consistent,scipy_crosscheck_max_diff,chart_recommendation,non_causal_boundary,linked_claims",
    ]
]
FILES = "result.json report.md assumption_diagnostics.csv statistical_results_table.csv tool_trace.json final_reply_brief.md".split()


def exports(r, p, payload):
    diag = []
    stats = []
    for a, h, i in zip(
        r["hypotheses"],
        p["hypotheses"],
        sorted(
            payload["interpretations"],
            key=lambda x: [v["hypothesis_id"] for v in p["hypotheses"]].index(x["hypothesis_id"]),
        ),
    ):
        for row in [a] + ([a["with_outliers_excluded"]] if a.get("with_outliers_excluded") else []):
            hom = row["homogeneity"]
            sizes = row["sample_sizes"]["n_per_group"]
            for label, n in sizes.items():
                tests = row["normality"]
                sw = tests.get(label) if row["design_type"] != "correlation" else None
                if sw is None:
                    # The joint screen passes only when every variable passes.
                    # Report the limiting variable's statistic and p together.
                    sw = min(tests.values(), key=lambda t: t.get("p") or 0, default={})

                def passed(x):
                    return None if x.get("p") is None else x["p"] >= 0.05

                diag.append(
                    dict(
                        zip(
                            DIAG,
                            [
                                a["hypothesis_id"],
                                a["outcome_var"],
                                h.get("group_col") or h["design_type"],
                                row["scope_mode"] + "/" + label,
                                row["n_raw"],
                                row["missing_excluded_count"],
                                row["duplicate_removed_count"],
                                row["outlier_flagged_count"],
                                n,
                                a["unit"],
                                (
                                    "Jarque-Bera"
                                    if "jarque_bera" in sw
                                    else "Shapiro-Wilk" if not sw.get("skipped") and sw else "skipped"
                                ),
                                sw.get("stat", sw.get("jarque_bera")),
                                sw.get("p"),
                                passed(sw),
                                "Brown-Forsythe" if hom else "NA",
                                hom.get("stat"),
                                hom.get("p"),
                                passed(hom),
                                h["design_type"],
                                "ZERO_VARIANCE_IN_GROUP" in row["diagnostic_warnings"],
                                row["selected_primary_method"],
                                row["sensitivity_method"],
                                row["routing_rationale"],
                                row["diagnostic_warnings"],
                            ],
                        )
                    )
                )
            for x in [row] + row["posthoc"]:
                s = x["statistic"]
                q = x["p_adjusted"]
                e = x["effect_size"]
                c = x["ci"]
                z = x.get("sensitivity") or {}
                labels = x.get("groups") or list(sizes)
                stats.append(
                    dict(
                        zip(
                            STATS,
                            [
                                a["hypothesis_id"],
                                a["family_id"],
                                row["scope_mode"] + ("/posthoc" if x != row else ""),
                                a["design_type"],
                                a["outcome_var"],
                                a["unit"],
                                labels,
                                {l: sizes[l] for l in labels},
                                row["missing_excluded_count"],
                                row["descriptive_summary"],
                                x["selected_primary_method"],
                                s["name"],
                                s["value"],
                                s["df"],
                                x["p_raw"],
                                q["method"],
                                q["value"],
                                row["alpha"],
                                e["name"],
                                e["value"],
                                c["ci_level"],
                                c["ci_low"],
                                c["ci_high"],
                                c["ci_target"],
                                x.get("sensitivity_method"),
                                z.get("statistic"),
                                z.get("p_raw"),
                                z.get("effect_size"),
                                a["outlier_sensitivity_consistent"],
                                r["scipy_crosscheck_max_diff"],
                                a["chart_recommendation"],
                                i["non_causal_boundary_note"],
                                [v["claim_id"] for v in payload["claims"]],
                            ],
                        )
                    )
                )
    return {FILES[2]: csv_text(diag, DIAG), FILES[3]: csv_text(stats, STATS)}


def projection(v):
    if not v:
        return {}
    return obj(json.loads(v) if str(v).lstrip().startswith("{") else load(Path(v)))


def brief(r, partial=True):
    h = next((x for x in r["hypotheses"] if x.get("endpoint_tier") == "primary"), r["hypotheses"][0])
    s = snippet({"hypotheses": [h]}).split("\n\n")[1]
    return (
        ("partial" if partial else "complete")
        + " · "
        + s[:145]
        + "\n异常敏感性 "
        + {None: "无异常标记", True: "一致", False: "不一致或无法估计"}[
            h["outlier_sensitivity_consistent"]
        ]
        + "。不能证明因果。详见\n"
        + "\n".join("/app/output/" + f for f in FILES)
        + "\n"
    )


def make(w, case, extra, append=True):
    inv = load(w / "data_inventory.json")
    p = load(w / "frozen_analysis_plan.json")
    r = load(w / "stat_results.json")
    payload = load(w / "interpretation_payload.json")
    draft = (w / "draft.md").read_text()
    notes = []
    s = discover_output_contract(case, notes)
    root = resolve_spec(s, s)
    props = obj(root.get("properties"))
    hs = r["hypotheses"]
    claims = payload["claims"]
    summary = snippet(r)
    report = ["# 统计分析与结果解读", draft, "## 1 数据、字典和清洗"]
    for t in inv["tables"]:
        report.append(
            f"{t['table_id']} · {t['asset_id']} / {t['name']} · {len(t['rows'])} 行 · {canon(t['variables'])} · {t['faults']}"
        )
    report.extend(
        [
            "缺失按终点排除，零值保留。异常标记采用物理界限和全表四分位距。键冲突隔离。",
            canon({k: v for k, v in p.items() if k != "hypotheses"}),
            "## 2 研究设计和前提",
        ]
    )
    for h, x in zip(p["hypotheses"], hs):
        report.extend(
            [
                canon(h),
                x["routing_rationale"],
                canon([x["normality"], x["homogeneity"], x["diagnostic_warnings"]]),
            ]
        )
    report += ["## 3 分布与有效样本"]
    for x in hs:
        report.append(
            f"{x['hypothesis_id']} {x['unit']} · {canon(x['descriptive_summary'])} · 排除 {x['missing_excluded_count']}，去重 {x['duplicate_removed_count']}，异常 {x['outlier_flagged_count']}"
        )
    report += [
        "## 4 检验、效应和多重校正",
        summary,
        "组间方向按样本量表顺序取前减后。区间为逐项区间，多重校正只作用于检验。",
    ]
    for x in hs:
        report.extend([canon(binding(x)), canon(x["posthoc"]), canon(x.get("coefficients"))])
    report += [
        "## 5 保留与剔除、稳健性复核",
        canon(payload["sensitivity_comparisons"]),
        f"SciPy {r['scipy_crosscheck']} · max Δp {r['scipy_crosscheck_max_diff']}",
    ]
    for x in hs:
        report.append(canon([x["hypothesis_id"], x["sensitivity_method"], x.get("sensitivity")]))
    report += [
        "## 6 图表与边界",
        "原始点展示离散，偏态采用中位数和四分位距，配对连线，分类用比例。统计显著不代表实际重要。",
    ]
    for x in hs:
        report.append(f"![{x['chart_recommendation']}](charts/{x['hypothesis_id']}.svg)")
    report.extend(
        " · ".join(
            [
                v["hypothesis_id"],
                v.get("interpretation") or "",
                v["practical_significance_note"],
                v["non_causal_boundary_note"],
            ]
        )
        for v in payload["interpretations"]
    )
    uncertainty = (
        payload["uncertainty"]
        + inv["advisory_issues"]
        + r["advisory_issues"]
        + inv["blocking_issues"]
        + r["blocking_issues"]
        + notes
    )
    report += [
        canon(uncertainty),
        "## 7 复算、回滚与证据",
        "运行 python3 -B repro_analysis.py。指纹 " + r["fingerprint"],
        canon(r["env_requirements"]),
        canon(load(w / "rollback_verification.json")),
        "~~~mermaid\nflowchart LR\nRaw --> Clean --> Design --> Diagnostics --> Test --> Adjustment --> Interpretation\n~~~",
    ]
    for c in claims:
        if not append and any(
            all(z in l for z in [c["claim_id"], c["text"], c["anchor"]]) for l in draft.splitlines()
        ):
            continue
        report.append(f"[{c['claim_id']}] {c['text']} [{c['anchor']}]")
    report = "\n\n".join(compact(l) for v in report for l in v.splitlines()) + "\n"
    base = dict(
        case_id=inv["case_id"],
        summary=summary,
        analysis_plan=p,
        stat_results=r,
        interpretations=payload["interpretations"],
        sensitivity_comparisons=payload["sensitivity_comparisons"],
        unresolved_exceptions=payload.get("unresolved_exceptions") or [],
        claims=claims,
        sources=inv["assets"],
        uncertainty=uncertainty,
        change_records=["cleaned_tables/ · flags, duplicate and conflict status", r["fingerprint"]],
        artifacts=FILES + ["repro_analysis.py", "charts/", "cleaned_tables/"],
    )
    summary_schema = resolve_spec(props.get("summary"), s)
    t = summary_schema.get("type")
    if not t:
        t = next(
            (
                resolve_spec(v, s).get("type")
                for v in (summary_schema.get("anyOf") or summary_schema.get("oneOf") or [])
                if resolve_spec(v, s).get("type") in ("array", "string", "object")
            ),
            None,
        )
    if isinstance(t, list):
        t = next((v for v in t if v != "null"), None)
    if t == "object":
        base["summary"] = {"text": summary}
    if t == "array":
        base["summary"] = summary.split("\n\n")
    for k, v in {**obj(payload.get("contract_values")), **extra}.items():
        if k not in base or k == "summary":
            if isinstance(v, str) and v.startswith("$."):
                path = v[2:].split(".")
                v = base
                for field in path:
                    v = v[int(field)] if isinstance(v, list) else v[field]
            base[k] = v
    result = {
        k: v
        for k, v in base.items()
        if root.get("additionalProperties") is not False or k in props or k == "case_id"
    }
    status(result, s, True)
    return dict(
        result=result,
        report=report,
        append_missing_claims=append,
        projection=extra,
        brief=brief(r),
        case_sha256=sig(case),
        reconcile_sha256=sig(load(w / "reconciled_stat_metrics.json")),
        advisory_issues=notes,
    )


def main(a):
    w = a.work
    o = a.output
    if a.draft_report:
        require(a.draft_report.read_text() == (w / "draft.md").read_text(), "draft drift")
    candidate = make(w, load(a.case), projection(a.projection), a.append_missing_claims)
    write(w / "candidate.json", candidate)
    write(o / "result.json", candidate["result"])
    write(o / "report.md", candidate["report"])
    write(o / FILES[-1], candidate["brief"])
    r = load(w / "stat_results.json")
    p = load(w / "frozen_analysis_plan.json")
    for k, v in exports(r, p, load(w / "interpretation_payload.json")).items():
        write(o / k, v)
    for path in (
        [w / "repro_analysis.py"]
        + [w / f"charts/{h['hypothesis_id']}.svg" for h in p["hypotheses"]]
        + [w / f"cleaned_tables/{t}.csv" for t in p["dedup_policy"]]
    ):
        write(o / path.relative_to(w), path.read_bytes())
    write(o / "tool_trace.json", readlines(w / "tool_trace.jsonl"))
    return dict(candidate_sha256=sig(candidate))


if __name__ == "__main__":
    p = parser()
    p.add_argument("--append-missing-claims", action="store_true")
    p.add_argument("--projection")
    cli("contract_compile", p, main)
