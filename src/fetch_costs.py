"""Per-model cost and latency of the voice runs, read from ElevenLabs' conversation history (no credits used).

    python src/fetch_costs.py            # writes results/model_stats.json

For each model's agent, every conversation is fetched. From each one this keeps:
  credits    ElevenLabs credits charged for the call (metadata.cost)
  usd        the call's price in dollars (cost_fiat)
  llm_usd    the LLM part of that price (sum of llm_usage prices)
  latency    per agent turn: time from the caller going silent to the agent's first audio (convai_ttf_audio_since_silence)
  llm_ttfb   per agent turn: the LLM's time to first token (convai_llm_service_ttfb)
Medians are reported, so a few slow calls don't dominate.
"""
import json, statistics
from concurrent.futures import ThreadPoolExecutor
import requests
from grade_rubric import LINEUP

API = "https://api.elevenlabs.io/v1/convai/conversations"
KEY = open(".env", encoding="utf-8").read().split("ELEVENLABS_API_KEY=")[1].split()[0]
H = {"xi-api-key": KEY}


def conversations(agent_id):
    out, cursor = [], None
    while True:
        params = {"agent_id": agent_id, "page_size": 100, **({"cursor": cursor} if cursor else {})}
        j = requests.get(API, headers=H, params=params, timeout=60).json()
        out += j.get("conversations", [])
        if not j.get("has_more"):
            return out
        cursor = j["next_cursor"]


def detail(cid):
    for _ in range(3):
        r = requests.get(f"{API}/{cid}", headers=H, timeout=60)
        if r.ok:
            return r.json()
    return None


def llm_usd(meta):
    usage = (((meta.get("charging") or {}).get("llm_usage") or {}).get("irreversible_generation") or {}).get("model_usage") or {}
    return sum(part.get("price", 0) for m in usage.values() for k, part in m.items()
               if isinstance(part, dict) and k != "output_total_reasoning_portion")


def med(xs):
    xs = [x for x in xs if x is not None]
    return round(statistics.median(xs), 4) if xs else None


def main():
    cache = json.load(open(".eleven_agents.json", encoding="utf-8"))
    stats = {}
    for model in LINEUP:
        aid = next((v for k, v in cache.items() if k.split(":")[0] == model and isinstance(v, str)), None)
        if not aid:
            print("no agent for", model)
            continue
        convs = [c for c in conversations(aid) if c.get("status") == "done"]
        with ThreadPoolExecutor(8) as ex:
            details = [d for d in ex.map(detail, [c["conversation_id"] for c in convs]) if d]
        credits, usd, lusd, lat, ttfb, dur = [], [], [], [], [], []
        for d in details:
            m = d.get("metadata") or {}
            credits.append(m.get("cost"))
            usd.append(m.get("cost_fiat"))
            lusd.append(llm_usd(m))
            dur.append(m.get("call_duration_secs"))
            for t in d.get("transcript", []):
                if t.get("role") != "agent":
                    continue
                mt = ((t.get("conversation_turn_metrics") or {}).get("metrics") or {})
                a = (mt.get("convai_ttf_audio_since_silence") or {}).get("elapsed_time")
                b = (mt.get("convai_llm_service_ttfb") or {}).get("elapsed_time")
                if a is not None and 0 < a < 30:
                    lat.append(a)
                if b is not None and 0 < b < 30:
                    ttfb.append(b)
        stats[model] = {"calls": len(details), "credits": med(credits), "usd": med(usd), "llm_usd": med(lusd),
                        "latency_s": med(lat), "llm_ttfb_s": med(ttfb), "duration_s": med(dur), "turns_measured": len(lat)}
        print(f"{model:28} calls {len(details):3}  credits {stats[model]['credits']}  ${stats[model]['usd']}  "
              f"llm ${stats[model]['llm_usd']}  latency {stats[model]['latency_s']}s  ttfb {stats[model]['llm_ttfb_s']}s")
    json.dump(stats, open("results/model_stats.json", "w", encoding="utf-8"), indent=1)
    print("wrote results/model_stats.json")


if __name__ == "__main__":
    main()
