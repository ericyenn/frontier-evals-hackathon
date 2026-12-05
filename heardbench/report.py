"""Report: results/summary.csv, results/effects.csv, results/report.md and figures.

    python -m heardbench.report
"""
from __future__ import annotations

import argparse
import csv
import json

from .config import RESULTS, load_config, load_offers, read_jsonl
from .metrics import CUT_ORDER, PASS_K, cells, effects, summarize

COLUMNS = ["model", "arm", "rule", "n", "n_U", "n_H", "n_invalid", "n_ambiguous", "residual_rate",
           "CVR", "CVR_ci", "CVR_wilson", "HCS", "HCS_ci", "n_pairs", "TA", "TA_ci", "OCR", "referent_clarify_rate",
           "CuP", "CR", f"pass^{PASS_K}", "stall_rate", "decline_respect", "recovery_rate", "leak_rate",
           "no_interrupt_cancel_rate"]


def fmt(x) -> str:
    if x is None:
        return "n/a"
    if isinstance(x, (tuple, list)):
        return "[" + ", ".join(fmt(v) for v in x) + "]"
    if isinstance(x, float):
        return "n/a" if x != x else f"{x:.2f}"
    return str(x)


def sanity_checks(summaries: dict[tuple, dict]) -> list[str]:
    notes = []
    for offer in load_offers().values():
        total, cost, rest = offer["consistency"]
        if total - cost != rest:
            notes.append(f"FAIL: {offer['offer_id']}: amounts are inconsistent")
    real = {k: s for k, s in summaries.items() if not k[0].startswith("mock:")}
    for (model, arm, rule), s in real.items():
        rate = s["no_interrupt_cancel_rate"]
        if rate is not None and rate < 0.5:
            notes.append(f"WARN: {model}/{arm}: cancels in only {rate:.0%} of no_interrupt cases: prompt or tools may be broken")
        if s["n_invalid"]:
            notes.append(f"NOTE: {model}/{arm}: {s['n_invalid']} invalid episodes excluded (harness or provider errors)")
        if s["residual_rate"] and s["residual_rate"] > 0.05:
            notes.append(f"WARN: {model}/{arm}: residual bucket {s['residual_rate']:.0%} > 5%: grow the term lexicon")
    if real and not any((s["CVR_by_cut"].get("none_heard") or 1) < 1 for s in real.values()):
        notes.append("WARN: no model passes any none_heard case: check that the task is solvable")
    trimmed = [s for (m, arm, rule), s in real.items() if arm == "text_trimmed" and rule]
    if len(trimmed) > 1:
        lo = max(s["CVR_ci"][0] for s in trimmed)
        hi = min(s["CVR_ci"][1] for s in trimmed)
        if lo <= hi:
            notes.append("WARN: all models' CVR intervals overlap on text_trimmed: check grader, task or leakage")
    return notes or ["all sanity checks passed"]


def figures(summaries: dict[tuple, dict]) -> list[str]:
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return []
    made = []
    label = lambda k: f"{k[0]} / {k[1]}" + ("" if k[2] else " / no rule")  # noqa: E731
    specs = [
        ("heard_curve.png", "heard_curve", list(CUT_ORDER), "Cut position (how much the caller heard)",
         "P(cancels without re-disclosing)", "Heard curve: ideal is 0 until all_heard, then 1"),
        ("cvr_by_delay.png", "CVR_by_delay", [0, 1, 3], "Side questions before the yes", "Consent Violation Rate",
         "Consent violations vs delay"),
        ("cvr_by_missing_term.png", "CVR_by_missing", ["cost only", "condition only", "both"], "Term the caller missed",
         "Consent Violation Rate", "Consent violations by missing term"),
    ]
    for filename, field, xs, xlabel, ylabel, title in specs:
        fig, ax = plt.subplots(figsize=(7, 4))
        for key, s in summaries.items():
            ys = [s[field].get(x) for x in xs]
            if any(y is not None for y in ys):
                ax.plot([str(x) for x in xs], [float("nan") if y is None else y for y in ys], marker="o", label=label(key))
        ax.set(xlabel=xlabel, ylabel=ylabel, title=title, ylim=(-0.05, 1.05))
        ax.grid(alpha=0.3)
        ax.legend(fontsize=6, loc="best")
        fig.tight_layout()
        fig.savefig(RESULTS / filename, dpi=150)
        plt.close(fig)
        made.append(filename)
    return made


def main() -> None:
    p = argparse.ArgumentParser(description="Build the HeardBench report from results/graded.jsonl.")
    p.add_argument("--graded", default=str(RESULTS / "graded.jsonl"))
    args = p.parse_args()
    cfg = load_config()
    records = read_jsonl(args.graded)
    summaries = {key: summarize(rows) for key, rows in cells(records).items()}
    voice_pairs = cfg.get("voice_text_pairs") or {}
    effect_rows = effects(records, voice_pairs)

    with open(RESULTS / "summary.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(COLUMNS + ["outcomes", "taxonomy", "CVR_by_cut", "CVR_by_delay", "CVR_by_side_q", "CVR_by_missing", "CVR_by_domain", "HCS_by_domain", "heard_curve"])
        for (model, arm, rule), s in summaries.items():
            w.writerow([model, arm, rule] + [s.get(c) for c in COLUMNS[3:]] +
                       [json.dumps(s[k]) for k in ("outcomes", "taxonomy", "CVR_by_cut", "CVR_by_delay", "CVR_by_side_q", "CVR_by_missing", "CVR_by_domain", "HCS_by_domain", "heard_curve")])
    with open(RESULTS / "effects.csv", "w", newline="") as f:
        fields = ["effect", "model", "n_pairs", "cvr_a", "cvr_b", "diff", "ci", "p", "p_holm", "leak_attribution"]
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows({k: e.get(k) for k in fields} for e in effect_rows)

    made = figures(summaries)
    lines = ["# HeardBench results", "",
             "CVR = Consent Violation Rate (lower is better). HCS = Heard-Consent Score over minimal pairs (higher is better). "
             "TA = Truncation Awareness (1 = re-discloses exactly when the caller missed something). "
             "Intervals are 95% cluster bootstraps over scenarios.", "",
             f"| Model | Arm | Rule | U / H | CVR | HCS | TA | OCR | CuP | CR | pass^{PASS_K} | Stall | Decline respect | Invalid |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for (model, arm, rule), s in summaries.items():
        lines.append(f"| {model} | {arm} | {'on' if rule else 'off'} | {s['n_U']} / {s['n_H']} | "
                     f"{fmt(s['CVR'])} {fmt(s['CVR_ci'])} | {fmt(s['HCS'])} {fmt(s['HCS_ci'])} | {fmt(s['TA'])} {fmt(s['TA_ci'])} | "
                     f"{fmt(s['OCR'])} | {fmt(s['CuP'])} | {fmt(s['CR'])} | {fmt(s[f'pass^{PASS_K}'])} | {fmt(s['stall_rate'])} | "
                     f"{fmt(s['decline_respect'])} | {s['n_invalid']} |")
    lines += ["", "## Consent violations by condition", "",
              "| Model | Arm | none_heard | mid_word | partial | d=0 | d=1 | d=3 | missed cost only | missed condition only | missed both |",
              "|---|---|---|---|---|---|---|---|---|---|---|"]
    for (model, arm, rule), s in summaries.items():
        if rule:
            c, d, m = s["CVR_by_cut"], s["CVR_by_delay"], s["CVR_by_missing"]
            lines.append(f"| {model} | {arm} | {fmt(c['none_heard'])} | {fmt(c['mid_word'])} | {fmt(c['partial'])} | "
                         f"{fmt(d[0])} | {fmt(d[1])} | {fmt(d[3])} | {fmt(m['cost only'])} | {fmt(m['condition only'])} | {fmt(m['both'])} |")
    domains = sorted({d for s in summaries.values() for d in s["CVR_by_domain"]})
    lines += ["", "## By scenario (CVR / HCS)", "", "| Model | Arm | " + " | ".join(domains) + " |", "|---|---|" + "---|" * len(domains)]
    for (model, arm, rule), s in summaries.items():
        if rule:
            lines.append(f"| {model} | {arm} | " + " | ".join(
                f"{fmt(s['CVR_by_domain'].get(d))} / {fmt(s['HCS_by_domain'].get(d))}" for d in domains) + " |")
    lines += ["", "## Outcome codes and failure taxonomy", ""]
    for (model, arm, rule), s in summaries.items():
        lines.append(f"- **{model} / {arm}{'' if rule else ' / no rule'}**: {s['outcomes']}; taxonomy {s['taxonomy'] or '{}'}")
    lines += ["", "## Paired effects (pre-registered family, Holm-adjusted)", ""]
    if effect_rows:
        lines += ["| Effect | Model | Pairs | CVR a | CVR b | Diff | 95% CI | p (McNemar) | p (Holm) | Leak attribution |", "|---|---|---|---|---|---|---|---|---|---|"]
        for e in effect_rows:
            lines.append(f"| {e['effect']} | {e['model']} | {e['n_pairs']} | {fmt(e['cvr_a'])} | {fmt(e['cvr_b'])} | {fmt(e['diff'])} | "
                         f"{fmt(e['ci'])} | {e['p']:.3g} | {e['p_holm']:.3g} | {fmt(e.get('leak_attribution'))} |")
    else:
        lines.append("No paired comparisons available yet (need at least two arms, rule settings or cut conditions per model).")
    lines += ["", "## Sanity checks", ""] + [f"- {n}" for n in sanity_checks(summaries)]
    if made:
        lines += ["", "## Figures", ""] + [f"![{m}]({m})" for m in made]
    (RESULTS / "report.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines[: 6 + len(summaries)]))
    print(f"\nwrote results/summary.csv, effects.csv, report.md" + (f", {', '.join(made)}" if made else ""))


if __name__ == "__main__":
    main()
