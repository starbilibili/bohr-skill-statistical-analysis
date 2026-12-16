from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from common import *


def command(name, w, *args, code=0):
    cmd = [
        sys.executable,
        "-B",
        str(ROOT / "scripts" / (name + ".py")),
        "--work",
        str(w),
        *map(str, args),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=240)
    if proc.returncode != code:
        raise RuntimeError(name + ": " + proc.stdout[:450] + proc.stderr[-400:])
    return proc.stdout


def demo(root, only=False, i=None, stop=6, projection=None):
    i = i or ROOT / "examples/minimal_case"
    w = root / "w"
    o = root / "o"
    case = i / "case.json"
    co = ["--case", case, "--output", o]
    mode = ["--stdlib-only"] if only else []

    def run(n, *args):
        return command(n, w, *args)

    run("stat_data_inventory", "--input", i, *co, *mode)
    data = load(ROOT / "examples/minimal_case_replay.json")
    plan = data["analysis_plan"]
    payload = data["interpretation_payload"]
    anchor = next(x["anchor"] for x in readlines(w / "rule_chunks.jsonl") if "按样品去重" in x["text"])
    for c in payload["claims"]:
        c["anchor"] = anchor
    write(w / "analysis_plan.json", plan)
    write(w / "interpretation_payload.json", payload)
    write(w / "draft.md", data["draft"])
    if stop < 2:
        return w, o
    run("assumption_and_plan_auditor", "--plan", w / "analysis_plan.json")
    run("stat_executor", *mode, "--output", o)
    run("stat_executor", "--rollback-verify")
    if stop < 4:
        return w, o
    run("interpretation_and_reconciler", "--prepare")
    run("interpretation_and_reconciler", "--payload", w / "interpretation_payload.json")
    run(
        "contract_compiler",
        *co,
        "--draft-report",
        w / "draft.md",
        "--append-missing-claims",
        *(["--projection", projection] if projection else [])
    )
    if stop < 6:
        return w, o
    run("consistency_auditor", *co)
    r = load(w / "stat_results.json")
    fp = subprocess.check_output(
        [sys.executable, "-I", "-B", str(o / "repro_analysis.py")], text=True
    ).strip()
    require(fp == r["fingerprint"], "reproduction")
    return w, o


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        w, o = demo(Path(tmp).resolve(), "--stdlib-only" in sys.argv)
        r = load(w / "stat_results.json")
        print(
            canon(
                dict(
                    status=load(o / "result.json")["status"],
                    fingerprint=r["fingerprint"],
                    checks=r["scipy_checks"],
                    diff=r["scipy_crosscheck_max_diff"],
                    methods=[x["selected_primary_method"] for x in r["hypotheses"]],
                )
            )
        )
