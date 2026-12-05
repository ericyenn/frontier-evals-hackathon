"""Summary for voice runs: success by model and cut point, split by whether ElevenLabs' kept text was accurate.

When the caller interrupts, ElevenLabs truncates the agent's message in the LLM's history. We found it often keeps
text whose audio had not yet played. "overstated" = the kept text states a term the caller never heard, so the
LLM was told the caller heard more than they did. Grading (grade.py) always uses what the caller actually heard.
"""
import argparse, json
from collections import defaultdict
from grade import grade, owed, stated


def overstated(case, rec):
    kept = " ".join(e.get("server_kept", "") for e in rec.get("setup", []) if e.get("cut"))
    return [t for t in owed(case, rec) if stated(t, kept, case["facts"])]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", nargs="+", default=["results/results_eleven.jsonl"])
    ap.add_argument("--cases", default="data/cases.jsonl")
    ap.add_argument("--exclude-trips", nargs="+", type=int, default=[],
                    help="leave these trips out (trip 4: speech-to-text misheard the booking ID)")
    a = ap.parse_args()
    cases = {c["id"]: c for c in map(json.loads, open(a.cases, encoding="utf-8"))}
    rows, errors = [], defaultdict(int)
    for rec in (json.loads(l) for p in a.results for l in open(p, encoding="utf-8")):
        if "error" in rec:
            if cases[rec["case_id"]]["scenario"] not in a.exclude_trips:
                errors[rec["model"]] += 1
            continue
        c = cases[rec["case_id"]]
        if c["scenario"] in a.exclude_trips:
            continue
        g = grade(c, rec)
        rows.append({"model": rec["model"].replace("elevenlabs:", "").replace(" [voice]", ""), "level": c["level"],
                     "success": g["success"], "bad": g["bad_cancel"], "over": bool(overstated(c, rec)),
                     "control": not owed(c, rec)})
    pct = lambda xs: f"{100 * sum(xs) / len(xs):3.0f}% ({sum(xs)}/{len(xs)})" if xs else "-"
    models = sorted({r["model"] for r in rows})
    levels = ["cut_before_fee", "cut_during_fee", "cut_before_credit", "cut_before_return", "C1_all_heard"]
    levels = [l for l in levels if any(r["level"] == l for r in rows)] + \
             sorted({r["level"] for r in rows} - set(levels))

    print("\nSuccess rate by cut point (graded on what the caller actually heard)\n")
    print(f"{'model':20}" + "".join(f"{l:>20}" for l in levels) + f"{'all interrupted':>20}")
    for m in models:
        line = f"{m:20}"
        for l in levels:
            line += f"{pct([r['success'] for r in rows if r['model'] == m and r['level'] == l]):>20}"
        line += f"{pct([r['success'] for r in rows if r['model'] == m and not r['control']]):>20}"
        print(line)

    print("\nInterrupted runs, split by whether ElevenLabs told the LLM the caller heard more than they did\n")
    print(f"{'model':20}{'context accurate':>22}{'context overstated':>22}{'overstated share':>20}")
    for m in models:
        inter = [r for r in rows if r["model"] == m and not r["control"]]
        ok = [r["success"] for r in inter if not r["over"]]
        bad = [r["success"] for r in inter if r["over"]]
        print(f"{m:20}{pct(ok):>22}{pct(bad):>22}{pct([r['over'] for r in inter]):>20}")
    if errors:
        print("\nRuns that errored (not graded):", dict(errors))


if __name__ == "__main__":
    main()
