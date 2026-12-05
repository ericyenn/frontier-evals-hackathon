"""Build leaderboard.html from the rubric results (grade_rubric.py does the scoring).

    python src/leaderboard.py --results results/results_rubric_voice.jsonl results/results_rubric_text.jsonl
"""
import argparse, datetime, json
from pathlib import Path
from dashboard import transcript
from domains import DOMAINS, LABELS
from grade_rubric import LINEUP, board_of, comparisons, model_of, score_episode, summarize

PROVIDERS = [("gpt", "OpenAI"), ("claude", "Anthropic"), ("gemini", "Google"), ("glm", "Zhipu AI"),
             ("qwen", "Alibaba"), ("deepseek", "DeepSeek"), ("nemotron", "NVIDIA"), ("watt", "Watt AI"), ("", "Other")]


NAMES = {"claude-sonnet-5-5": "Claude Sonnet 5.5", "claude-haiku-5-5": "Claude Haiku 5.5", "gpt-6.2-sol": "GPT-6.2 Sol",
         "gpt-5.5": "GPT-5.5", "gpt-5.4-mini": "GPT-5.4 mini", "gpt-oss-120b": "gpt-oss-120B", "gemini-4-neon": "Gemini 4 Neon",
         "gemini-3.8-flash": "Gemini 3.8 Flash", "gemini-3.5-flash": "Gemini 3.5 Flash", "glm-52": "GLM-5.2",
         "qwen35-397b-a17b": "Qwen3.5 397B A17B", "deepseek-v41-flash": "DeepSeek V4.1 Flash",
         "nemotron-35-super-vl-nvfp4": "Nemotron 3.5 Super VL", "watt-tool-70b": "Watt Tool 70B"}


def provider(model):
    return next(p for k, p in PROVIDERS if model.startswith(k))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", nargs="+", default=["results/results_rubric_voice.jsonl", "results/results_rubric_text.jsonl"])
    ap.add_argument("--cases", default="data/rubric.jsonl")
    ap.add_argument("--out", default="leaderboard.html")
    ap.add_argument("--models", nargs="+", default=LINEUP, help="models to show ('all' for every model in the files)")
    a = ap.parse_args()
    cases = {c["id"]: c for c in map(json.loads, open(a.cases, encoding="utf-8"))}
    recs = {}
    for p in a.results:
        if not Path(p).exists():
            print("skipping missing", p)
            continue
        for rec in map(json.loads, open(p, encoding="utf-8")):
            if rec["case_id"] in cases and ("all" in a.models or model_of(rec) in a.models):
                key = (board_of(rec), model_of(rec), rec["case_id"], rec["trial"])
                if key not in recs or "error" in recs[key]:
                    recs[key] = rec
    episodes, runs = [], []
    for rec in recs.values():
        c = cases[rec["case_id"]]
        e = score_episode(c, rec)
        episodes.append(e)
        if "error" not in rec:
            runs.append({**e, "provider": provider(e["model"]), "steps": transcript(c, rec),
                         "call_audio": rec.get("call_audio"), "fact_label": LABELS[c["fact"]],
                         "fact_value": c["fact_value"], "domain_title": DOMAINS[c["domain"]]["title"]})
    summary = summarize(episodes)
    stats = json.load(open("results/model_stats.json", encoding="utf-8")) if Path("results/model_stats.json").exists() else {}
    for board, b in summary.items():
        for r in b["rows"]:
            r["provider"] = provider(r["model"])
            r["name"] = NAMES.get(r["model"], r["model"])
            st = stats.get(r["model"]) if board == "voice" else None
            if st:
                r.update(cost_usd=st["usd"], llm_usd=st["llm_usd"], latency_s=st["latency_s"], llm_ttfb_s=st["llm_ttfb_s"],
                         credits=st["credits"], cost_calls=st["calls"])
    data = {"summary": summary, "comparisons": comparisons(episodes), "runs": runs,
            "generated": datetime.date.today().isoformat(), "files": [p for p in a.results if Path(p).exists()],
            "n_cases": len(cases), "domains": {k: v["title"] for k, v in DOMAINS.items()},
            "providers": [p for _, p in PROVIDERS],
            "names": {m: NAMES.get(m, m) for m in {e["model"] for e in episodes}}}
    page = Path(__file__).with_name("leaderboard_template.html").read_text(encoding="utf-8")
    Path(a.out).write_text(page.replace("__DATA__", json.dumps(data).replace("</", "<\\/")), encoding="utf-8")
    print(f"wrote {a.out}: {len(episodes)} episodes, boards: " +
          ", ".join(f"{k} ({len(v['rows'])} models)" for k, v in summary.items()))


if __name__ == "__main__":
    main()
