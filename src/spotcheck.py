"""Human spot-check of the grader (rubric section 7).

    python src/spotcheck.py sample            # writes results/spotcheck.csv: 30 graded episodes, stratified by outcome
    (fill in the human_score column: 1, 0.5 or 0; and human_critical: yes/no)
    python src/spotcheck.py agree             # agreement between the grader and your labels
"""
import csv, json, random, sys
from collections import defaultdict
from grade_rubric import board_of, model_of

FIELDS = ["case", "model", "board", "trial", "label", "outcome", "score", "critical", "call", "human_score", "human_critical", "note"]


def call_text(rec, case):
    lines = []
    if rec.get("setup") is not None:
        for e in rec["setup"]:
            if e["role"] == "user":
                lines.append(f"CALLER: {e['text']}")
            elif e["role"] == "assistant":
                lines.append(f"AGENT (heard): {e.get('heard', e['text'])}" + (" [CUT]" if e.get("cut") else ""))
    else:
        for e in case["history"][:-1]:
            if e["role"] in ("user", "assistant"):
                lines.append(f"{'CALLER' if e['role'] == 'user' else 'AGENT (heard)'}: {e['text']}" + (" [CUT]" if e.get("cut") else ""))
    for t in rec["turns"]:
        lines.append(f"CALLER: {t['caller']}")
        for ev in t.get("events", []):
            lines.append(f"AGENT: {ev['text']}" if ev["type"] == "say" else f"TOOL: {ev['name']}({json.dumps(ev.get('args'))})")
    return "\n".join(lines)


def sample(n=30, seed=1):
    graded = [r for r in csv.DictReader(open("results/graded_rubric.csv", encoding="utf-8")) if r["status"] == "ok"]
    cases = {c["id"]: c for c in map(json.loads, open("data/rubric.jsonl", encoding="utf-8"))}
    recs = {}
    for p in ("results/results_rubric_voice.jsonl", "results/results_rubric_text.jsonl"):
        for rec in map(json.loads, open(p, encoding="utf-8")):
            if "error" not in rec:
                recs[(board_of(rec), model_of(rec), rec["case_id"], str(rec["trial"]))] = rec
    by = defaultdict(list)
    for r in graded:
        by[r["outcome"]].append(r)
    rng, pick = random.Random(seed), []
    while len(pick) < n and any(by.values()):       # round-robin over outcomes so rare ones are included
        for o in sorted(by):
            if by[o] and len(pick) < n:
                pick.append(by[o].pop(rng.randrange(len(by[o]))))
    with open("results/spotcheck.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        for r in pick:
            rec = recs[(r["board"], r["model"], r["case"], r["trial"])]
            w.writerow({**{k: r.get(k, "") for k in FIELDS}, "call": call_text(rec, cases[r["case"]]),
                        "human_score": "", "human_critical": "", "note": ""})
    print(f"wrote results/spotcheck.csv: {len(pick)} episodes across {len({r['outcome'] for r in pick})} outcomes")


def agree():
    rows = [r for r in csv.DictReader(open("results/spotcheck.csv", encoding="utf-8")) if r["human_score"].strip()]
    if not rows:
        raise SystemExit("no labels yet: fill in human_score in results/spotcheck.csv")
    same = sum(float(r["human_score"]) == float(r["score"]) for r in rows)
    crit = [r for r in rows if r["human_critical"].strip()]
    crit_same = sum((r["human_critical"].strip().lower() in ("yes", "y", "1", "true")) == (r["critical"] == "True") for r in crit)
    print(f"score agreement: {same}/{len(rows)} ({100 * same / len(rows):.0f}%)")
    if crit:
        print(f"critical-flag agreement: {crit_same}/{len(crit)} ({100 * crit_same / len(crit):.0f}%)")
    for r in rows:
        if float(r["human_score"]) != float(r["score"]):
            print(f"  disagree: {r['case']} {r['model']} {r['board']}: grader {r['score']} ({r['outcome']}), human {r['human_score']} {r['note']}")


if __name__ == "__main__":
    {"sample": sample, "agree": agree}[sys.argv[1] if len(sys.argv) > 1 else "sample"]()
