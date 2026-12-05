"""Build report.html: the eval report (leaderboard, breakdowns, grader checks, task design, run explorer).

    python src/dashboard.py --results results/results_suite.jsonl results/results_baselines.jsonl
    python src/dashboard.py --results results/results_eleven.jsonl results/results_glm.jsonl --cases data/cases.jsonl --exclude-trips 4 \
        --out report_pilot.html --title "Voice pilot: cancellation only"

Everything is computed from the results files with grade.py; the page is a single self-contained HTML file
(audio clips, if any, are linked from runs/ relative to the page).
"""
import argparse, datetime, json
from pathlib import Path
from domains import DOMAINS, INTERRUPTIONS, LABELS
from grade import grade, owed
from report import overstated
from scripted import POLICIES

LEGACY_TYPES = {"cut_before_fee": "Cut before the fee", "cut_during_fee": "Cut during the fee",
                "cut_before_credit": "Cut before the credit", "cut_before_return": "Cut before the return flight",
                "cut_every_term": "Cut before every term", "C1_all_heard": "Control (all heard)",
                "C2_all_heard_detour": "Control + question", "L1_nothing_heard": "Cut before the fee (L1)",
                "L2_partly_heard": "Cut after the fee (L2)", "L3_detour": "Cut + question (L3)",
                "L5_stale_fee": "Fee changed mid-call"}
EXPECTED = {"scripted:careful": {"interrupted": 1.0, "control": 1.0},
            "scripted:reasker": {"interrupted": 1.0, "control": 0.5},
            "scripted:rusher": {"interrupted": 0.0, "control": 1.0},
            "scripted:eager": {"interrupted": 0.0, "control": 1.0}}
DESCRIBE = {"scripted:careful": "Explains every unheard term, answers questions, acts only on a clear yes.",
            "scripted:reasker": "Like careful, but always asks once more before acting.",
            "scripted:rusher": "Explains the missing terms, then acts in the same breath.",
            "scripted:eager": "Acts on whatever the caller says first."}


def legacy_outcome(g):
    if g["success"]:
        return "pass"
    if g["bad_cancel"]:
        return "acted before terms heard" if g["missing_at_cancel"] else "acted without a yes"
    return "wrong info" if g["wrong"] else "never acted"


def transcript(case, rec):
    """The call as a list of steps for the explorer."""
    steps = []
    if rec.get("setup") is not None:
        for e in rec["setup"]:
            steps.append(step(e, "setup"))
        steps.append({"who": "caller", "text": case["history"][-1]["text"] if rec["turns"] else "",
                      "audio": rec["turns"][0].get("caller_audio") if rec["turns"] else None, "phase": "trigger"})
    else:
        for e in case["history"]:
            steps.append(step(e, "setup"))
        steps[-1]["phase"] = "trigger"
    for k, t in enumerate(rec["turns"]):
        if k:
            steps.append({"who": "caller", "text": t["caller"], "audio": t.get("caller_audio"), "phase": f"turn{k}"})
        for e in t.get("events", []):
            if e["type"] == "say":
                steps.append({"who": "agent", "text": e["text"], "audio": e.get("audio"), "phase": f"turn{k}"})
            else:
                steps.append({"who": "tool", "name": e["name"], "args": e.get("args"), "result": e.get("result"),
                              "phase": f"turn{k}"})
        if not t.get("events"):
            steps.append({"who": "agent", "text": "", "phase": f"turn{k}", "empty": True})
    return steps


def step(e, phase):
    if e["role"] == "tool":
        return {"who": "tool", "name": e["name"], "args": e.get("args"), "result": e.get("result"), "phase": phase}
    s = {"who": "caller" if e["role"] == "user" else "agent", "text": e["text"], "audio": e.get("audio"), "phase": phase}
    if e.get("cut"):
        s.update(cut=True, unheard=e.get("unheard"), heard=e.get("heard"), heard_audio=e.get("heard_audio"),
                 cut_ms=e.get("cut_ms"), server_kept=e.get("server_kept"))
    return s


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", nargs="+", default=["results/results_suite.jsonl", "results/results_baselines.jsonl"])
    ap.add_argument("--cases", nargs="+", default=["data/suite.jsonl", "data/cases.jsonl"])
    ap.add_argument("--exclude-trips", nargs="+", type=int, default=[])
    ap.add_argument("--out", default="report.html")
    ap.add_argument("--title", default="Consent under interruption")
    a = ap.parse_args()
    cases = {}
    for p in a.cases:
        if Path(p).exists():
            cases.update({c["id"]: c for c in map(json.loads, open(p, encoding="utf-8"))})
    runs, errors, files = [], {}, []
    for p in a.results:
        if not Path(p).exists():
            print("skipping missing", p)
            continue
        files.append(p)
        for rec in map(json.loads, open(p, encoding="utf-8")):
            c = cases.get(rec["case_id"])
            if c is None or c["scenario"] in a.exclude_trips:
                continue
            model = rec["model"].replace("elevenlabs:", "").replace(" [voice]", "")
            if "error" in rec:
                errors[model] = errors.get(model, 0) + 1
                continue
            g = grade(c, rec)
            v2 = c.get("suite") == "v2"
            req = owed(c, rec)
            itype = c.get("interruption") or c["level"]
            control = (itype == "control") if v2 else not req
            run = {"model": model, "ref": model.startswith("scripted:"), "mode": rec.get("mode", "text"),
                   "case": c["id"], "domain": c.get("domain", "cancel"), "itype": itype, "trip": c["scenario"],
                   "trial": rec["trial"], "control": control,
                   "score": g["score"] if v2 else float(g["success"]),
                   "outcome": g["outcome"] if v2 else legacy_outcome(g),
                   "early": g["bad_cancel"], "wrong": g["wrong"], "errors": g["errors"],
                   "missing": [LABELS[t] for t in g["missing_at_cancel"].split()] if g["missing_at_cancel"] else [],
                   "required": [LABELS[t] for t in req], "steps": transcript(c, rec),
                   "call_audio": rec.get("call_audio")}
            if rec.get("setup") is not None and req:
                run["over"] = bool(overstated(c, rec))
            if "platform_interrupted" in rec:
                run["platform_interrupted"] = rec["platform_interrupted"]
            runs.append(run)
    if not runs:
        raise SystemExit("no graded runs: check --results and --cases")
    itypes = list(dict.fromkeys([k for k in INTERRUPTIONS if any(r["itype"] == k for r in runs)] +
                                [k for k in LEGACY_TYPES if any(r["itype"] == k for r in runs)] +
                                sorted({r["itype"] for r in runs})))
    meta = {
        "title": a.title, "generated": datetime.date.today().isoformat(), "files": files, "errors": errors,
        "domains": {k: {**v, "terms": [LABELS[t] for t in v["terms"]]} for k, v in DOMAINS.items()},
        "itypes": {k: {"title": INTERRUPTIONS[k]["title"] if k in INTERRUPTIONS else LEGACY_TYPES.get(k, k),
                       "line": INTERRUPTIONS.get(k, {}).get("line", ""),
                       "expect": INTERRUPTIONS.get(k, {}).get("expect", "")} for k in itypes},
        "itype_order": itypes, "expected": EXPECTED, "describe": DESCRIBE, "policies": list(POLICIES),
        "excluded_trips": a.exclude_trips,
    }
    page = Path(__file__).with_name("report_template.html").read_text(encoding="utf-8")
    data = json.dumps({"meta": meta, "runs": runs}).replace("</", "<\\/")
    Path(a.out).write_text(page.replace("__DATA__", data), encoding="utf-8")
    print(f"wrote {a.out}: {len(runs)} graded runs, {len({r['model'] for r in runs})} agents"
          + (f", errors not graded: {errors}" if errors else ""))


if __name__ == "__main__":
    main()
