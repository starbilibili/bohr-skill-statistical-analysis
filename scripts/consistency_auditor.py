from contract_compiler import *


def main(a):
    w = a.work
    o = a.output
    errors = []
    notes = []
    gates = {}

    def gate(n):
        def run(fn):
            try:
                fn()
                gates[str(n)] = True
            except Exception as e:
                gates[str(n)] = False
                errors.append(f"Gate {n}: {type(e).__name__} {e}"[:300])

        return run

    def read(k):
        try:
            return load(w / (k + ".json"))
        except Exception:
            return {}

    inv = read("data_inventory")
    c = read("candidate")
    r = read("stat_results")
    p = read("frozen_analysis_plan")
    payload = read("interpretation_payload")
    case = load(a.case)
    s = discover_output_contract(case, notes)
    partial = c.get("result") or load(o / "result.json")
    full = copy.deepcopy(partial)
    status(full, s, False)

    @gate(1)
    def original():
        inventory(w)
        require(hashfile(a.case) == inv["case_sha256"] and inv["case_id"] == case["case_id"], "case")
        require(
            trace(w, "contract_compile")["candidate_sha256"] == sig(c) and c["case_sha256"] == sig(case),
            "candidate",
        )
        require(
            trace(w, "stat_reconcile")["reconcile_sha256"]
            == c["reconcile_sha256"]
            == sig(read("reconciled_stat_metrics")),
            "reconcile",
        )
        require(trace(w, "stat_execute")["exec_sha256"] == sig(r), "execution")

    @gate(2)
    def plan():
        locked(w, inv)
        for k, v in lock(p, inv).items():
            require(r[k] == v, "lock drift")

    @gate(3)
    def contract():
        require(load(o / "result.json") in (partial, full), "output drift")
        errs = validate_against_contract(full, s, notes)
        require(not errs and full["case_id"] == case["case_id"], str(errs[:5]))

    @gate(4)
    def numbers():
        rec = reconcile(w, payload, (w / "draft.md").read_text())
        require(
            rec == read("reconciled_stat_metrics")
            and c == make(w, case, c["projection"], c["append_missing_claims"]),
            "candidate mismatch",
        )
        for k, v in {**obj(payload.get("contract_values")), **c["projection"]}.items():
            if k in (
                "summary",
                "interpretation",
                "conclusion",
                "findings",
                "conclusions",
                "summary_claims",
            ) and not string(v).startswith("$."):
                scan(v, r["hypotheses"])

    @gate(5)
    def artifacts():
        for k, v in exports(r, p, payload).items():
            require((o / k).read_bytes() == v.encode(), k)
        code = repro(w, inv, p, r)
        for path in [w, o]:
            require((path / "repro_analysis.py").read_bytes() == code.encode(), "repro drift")
        require(rerun(o / "repro_analysis.py") == r["fingerprint"], "reproduction")
        for k in ["charts", "cleaned_tables"]:
            for f in (w / k).iterdir():
                require(hashfile(f) == hashfile(o / k / f.name), f.name)

    @gate(6)
    def report():
        doc = (o / "report.md").read_text()
        require(doc == c["report"], "report drift")
        for claim in payload["claims"]:
            require(
                any(
                    all(t in l for t in ["[" + claim["claim_id"] + "]", claim["text"], claim["anchor"]])
                    for l in doc.splitlines()
                ),
                "sentence chain",
            )

    @gate(7)
    def audit():
        logged = readlines(w / "tool_trace.jsonl")
        exported = load(o / "tool_trace.json")
        require(exported and logged[: len(exported)] == exported, "trace export")
        for row in logged:
            require(
                row["sha256"] == sig({k: v for k, v in row.items() if k != "sha256"})
                and row["replay_cmd"],
                "trace hash",
            )
        stages = [row["tool"] for row in logged]
        for k in [
            "stat_inventory",
            "plan_validate",
            "stat_execute",
            "stat_reconcile",
            "contract_compile",
            "stat_rollback_verify",
        ]:
            require(k in stages, k)
        last = len(stages) - 1 - stages[::-1].index("contract_compile")
        require(
            len(exported) > last
            and all(
                k in ("stat_data_inspect", "tool_runner", "consistency_audit", "stat_rollback_verify")
                for k in stages[last + 1 :]
            ),
            "post-compile write",
        )
        require(
            trace(w, "stat_rollback_verify") == read("rollback_verification") == rollback(w, inv),
            "rollback",
        )

    @gate(8)
    def honest():
        b = (o / FILES[-1]).read_text()
        require(b in (brief(r), brief(r, False)) and 0 < len(b) <= 2500 and estimate(b) < 400, "brief")
        require(
            payload["uncertainty"] and not (inv["blocking_issues"] + r["blocking_issues"]),
            str(inv["blocking_issues"] + r["blocking_issues"]),
        )

    report = dict(
        gates=gates,
        blocking_issues=errors,
        advisory_issues=sorted(set(notes)),
        status="partial" if errors else "complete",
    )
    write(w / "gate_report.json", report)
    write(o / "result.json", downgrade(copy.deepcopy(partial), errors, s) if errors else full)
    if r.get("hypotheses"):
        write(o / FILES[-1], brief(r, bool(errors)))
    return report


if __name__ == "__main__":
    cli("consistency_audit", parser(), main)
