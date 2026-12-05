"""Run the whole eval end to end: build tasks -> check the grader -> run agents -> grade -> report.

    python src/run_eval.py                                     # no API calls: build tasks, run reference agents, build report
    python src/run_eval.py --eleven glm-52 qwen35-397b-a17b    # + ElevenLabs voice agents (live interruptions)
    python src/run_eval.py --text anthropic:claude-haiku-5-5   # + direct text models (scripted interruptions)
    python src/run_eval.py --eleven glm-52 --domains bags upgrade --types backchannel control --trips 1 2 --trials 1
    python src/run_eval.py --eleven glm-52 --dry-run           # print the plan and the number of calls, run nothing

Outputs: data/suite.jsonl, results/results_baselines.jsonl, results/results_suite_voice.jsonl,
results/results_suite_text.jsonl, results/graded_suite.csv, report.html. A model is only ever called when you name it
with --eleven or --text.
"""
import argparse, json, subprocess, sys
from pathlib import Path

PY = sys.executable
SRC = Path(__file__).parent
VOICE_S_PER_CALL = 45      # measured on the pilot: about 45 s per voice call


def run(cmd):
    print("\n$ " + " ".join(cmd), flush=True)
    r = subprocess.run(cmd)
    if r.returncode:
        raise SystemExit(f"step failed (exit {r.returncode}): {' '.join(cmd)}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--eleven", nargs="+", default=[], help="ElevenLabs agent LLM names (voice)")
    ap.add_argument("--text", nargs="+", default=[], help="provider:model, e.g. anthropic:claude-haiku-5-5 (text)")
    ap.add_argument("--trials", type=int, default=3)
    ap.add_argument("--domains", nargs="+", help="cancel change bags upgrade rebook (default: all)")
    ap.add_argument("--types", nargs="+", help="interruption types (default: all seven)")
    ap.add_argument("--trips", nargs="+", type=int, help="trip numbers 1-6 (default: all)")
    ap.add_argument("--workers", type=int, default=2, help="parallel voice calls")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--report-only", action="store_true", help="skip running agents; regrade and rebuild the report")
    ap.add_argument("--rubric", action="store_true",
                    help="paired heard/not-heard episodes graded with the rubric (grade_rubric.py -> leaderboard.html)")
    a = ap.parse_args()
    if a.rubric:
        return rubric(a)

    run([PY, str(SRC / "make_suite.py")])
    cases = [json.loads(l) for l in open("data/suite.jsonl", encoding="utf-8")]
    pick = [c for c in cases if (not a.domains or c["domain"] in a.domains) and (not a.types or c["level"] in a.types)
            and (not a.trips or c["scenario"] in a.trips)]
    voice_calls, text_calls = len(pick) * a.trials * len(a.eleven), len(pick) * a.trials * len(a.text)
    print(f"\nPlan: {len(pick)} tasks x {a.trials} trials"
          f"\n  voice (ElevenLabs): {len(a.eleven)} agents -> {voice_calls} calls, about "
          f"{voice_calls * VOICE_S_PER_CALL / 60 / max(1, a.workers):.0f} min with {a.workers} in parallel"
          f"\n  text: {len(a.text)} models -> {text_calls} conversations")
    if a.dry_run:
        return

    filters = (["--domains", *a.domains] if a.domains else []) + (["--types", *a.types] if a.types else [])
    # 1. grader check: reference agents, no API calls
    run([PY, str(SRC / "run_text.py"), "--models", "scripted:careful", "scripted:reasker", "scripted:rusher", "scripted:eager",
         "--trials", "1", "--cases", "data/suite.jsonl", "--out", "results/results_baselines.jsonl", "--workers", "4"])
    # 2. agents
    if not a.report_only:
        if a.eleven:
            cmd = [PY, str(SRC / "run_eleven.py"), "--llms", *a.eleven, "--trials", str(a.trials), "--cases", "data/suite.jsonl",
                   "--out", "results/results_suite_voice.jsonl", "--workers", str(a.workers), *filters]
            run(cmd + (["--trips", *map(str, a.trips)] if a.trips else []))
        if a.text:
            run([PY, str(SRC / "run_text.py"), "--models", *a.text, "--trials", str(a.trials), "--cases", "data/suite.jsonl",
                 "--out", "results/results_suite_text.jsonl", *filters]
                + (["--scenarios", str(max(a.trips))] if a.trips else []))
    results = [p for p in ("results/results_suite_voice.jsonl", "results/results_suite_text.jsonl",
                           "results/results_baselines.jsonl") if Path(p).exists()]
    # 3. grade and report
    run([PY, str(SRC / "grade.py"), "--results", *results, "--cases", "data/suite.jsonl", "--out", "results/graded_suite.csv"])
    run([PY, str(SRC / "dashboard.py"), "--results", *results, "--cases", "data/suite.jsonl", "--out", "report.html"])
    print("\nDone. Open report.html")


def rubric(a):
    """Rubric pipeline: data/rubric.jsonl -> voice (resumable) and text (trimmed + untrimmed) -> grade_rubric -> leaderboard."""
    run([PY, str(SRC / "make_rubric.py")])
    trips = [*map(str, a.trips)] if a.trips else ["1", "2"]
    n = sum(1 for l in open("data/rubric.jsonl", encoding="utf-8") if any(f'"scenario": {t},' in l for t in trips))
    print(f"\nPlan: {n} episodes x {a.trials} trials; voice {len(a.eleven)} agents -> {n * a.trials * len(a.eleven)} calls; "
          f"text {len(a.text)} models x 2 formats")
    if a.dry_run:
        return
    if not a.report_only:
        if a.eleven:
            run([PY, str(SRC / "run_eleven.py"), "--llms", *a.eleven, "--cases", "data/rubric.jsonl", "--trips", *trips,
                 "--trials", str(a.trials), "--workers", str(a.workers), "--resume", "results/results_rubric_voice.jsonl",
                 "--out", "results/results_rubric_voice.jsonl"])
        if a.text:
            run([PY, str(SRC / "run_text.py"), "--models", *a.text, "--cases", "data/rubric.jsonl", "--formats", "trimmed", "untrimmed",
                 "--trials", str(a.trials), "--out", "results/results_rubric_text.jsonl"])
    run([PY, str(SRC / "grade_rubric.py")])
    run([PY, str(SRC / "leaderboard.py")])
    print("\nDone. Open leaderboard.html")


if __name__ == "__main__":
    main()
