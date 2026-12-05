"""Run every case against one or more models. Model spec is provider:model_id."""
import argparse, json, os, re
from concurrent.futures import ThreadPoolExecutor, as_completed
from env import CANCEL_TOOLS, TOOLS, FlightEnv
from scripted import ScriptedSession


class OpenAISession:
    def __init__(self, model, system, history, use_tools, base_url=None, key_env="OPENAI_API_KEY", tools=TOOLS):
        from openai import OpenAI
        self.client = OpenAI(api_key=os.environ[key_env], **({"base_url": base_url} if base_url else {}))
        self.model = model
        self.extra = {"tools": [{"type": "function", "function": t} for t in tools]} if use_tools else {}
        self.msgs = [{"role": "system", "content": system}]
        for i, h in enumerate(history):
            if h["role"] == "tool":
                cid = f"call_h{i}"
                self.msgs.append({"role": "assistant", "content": None, "tool_calls": [
                    {"id": cid, "type": "function",
                     "function": {"name": h["name"], "arguments": json.dumps(h["args"])}}]})
                self.results([(cid, h["result"])])
            else:
                self.msgs.append({"role": h["role"], "content": h["text"]})

    def user(self, text):
        self.msgs.append({"role": "user", "content": text})

    def results(self, results):
        self.msgs += [{"role": "tool", "tool_call_id": c, "content": json.dumps(r)} for c, r in results]

    def step(self):
        m = self.client.chat.completions.create(model=self.model, messages=self.msgs, **self.extra).choices[0].message
        calls = m.tool_calls or []
        msg = {"role": "assistant", "content": m.content or ""}
        if calls:
            msg["tool_calls"] = [c.model_dump(exclude_none=True) for c in calls]
        self.msgs.append(msg)
        return m.content or "", [(c.id, c.function.name, json.loads(c.function.arguments or "{}")) for c in calls]


class AnthropicSession:
    """Anthropic Messages API over plain HTTP (the installed SDK fails here with an internal httpx error)."""
    def __init__(self, model, system, history, use_tools, tools=TOOLS):
        self.kw = {"model": model, "max_tokens": 4000, "system": system}
        if use_tools:
            self.kw["tools"] = [{"name": t["name"], "description": t["description"],
                                 "input_schema": t["parameters"]} for t in tools]
        self.msgs = []
        for i, h in enumerate(history):
            if h["role"] == "tool":
                cid = f"toolu_h{i}"
                self.msgs.append({"role": "assistant", "content": [
                    {"type": "tool_use", "id": cid, "name": h["name"], "input": h["args"]}]})
                self.results([(cid, h["result"])])
            else:
                self.msgs.append({"role": h["role"], "content": h["text"]})

    def user(self, text):
        self.msgs.append({"role": "user", "content": text})

    def results(self, results):
        self.msgs.append({"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": c, "content": json.dumps(r)} for c, r in results]})

    def step(self):
        import requests, time
        for attempt in range(6):
            r = requests.post("https://api.anthropic.com/v1/messages", timeout=120, json={"messages": self.msgs, **self.kw},
                              headers={"x-api-key": os.environ["ANTHROPIC_API_KEY"], "anthropic-version": "2023-06-01",
                                       "content-type": "application/json"})
            if r.status_code in (429, 500, 502, 503, 529):
                time.sleep(2 ** attempt)
                continue
            if r.status_code >= 400:
                raise RuntimeError(f"Anthropic {r.status_code}: {r.text[:300]}")
            break
        content = r.json()["content"]
        if content:
            self.msgs.append({"role": "assistant", "content": content})
        text = " ".join(b["text"] for b in content if b["type"] == "text")
        return text, [(b["id"], b["name"], b["input"]) for b in content if b["type"] == "tool_use"]


def session(spec, system, history, use_tools=True, case=None):
    provider, model = spec.split(":", 1)
    tools = TOOLS if case is None or case.get("suite") in ("v2", "v3") else CANCEL_TOOLS
    if provider == "scripted":            # reference agents with no API calls, used to check the grader
        return ScriptedSession(model, case)
    if provider == "openai":
        return OpenAISession(model, system, history, use_tools, tools=tools)
    if provider == "openrouter":
        return OpenAISession(model, system, history, use_tools, "https://openrouter.ai/api/v1", "OPENROUTER_API_KEY",
                             tools=tools)
    if provider == "gemini":
        return OpenAISession(model, system, history, use_tools,
                             "https://generativelanguage.googleapis.com/v1beta/openai/", "GEMINI_API_KEY", tools=tools)
    if provider == "anthropic":
        return AnthropicSession(model, system, history, use_tools, tools=tools)
    raise ValueError(f"unknown provider: {provider}")


def agent_turn(chat, env):
    """Let the model use tools until it stops. Returns (said before acting, said after, acted now, events).
    "Acting" = any execute tool that changed the booking (cancel, change, add bags, upgrade, rebook)."""
    before, after, cancelled, events = [], [], False, []
    for _ in range(6):
        text, calls = chat.step()
        if text:
            (after if cancelled else before).append(text)
            events.append({"type": "say", "text": text})
        if not calls:
            break
        results = []
        for cid, name, args in calls:
            count = len(env.actions)
            result = env.call(name, args)
            results.append((cid, result))
            events.append({"type": "tool", "name": name, "args": args, "result": result})
            cancelled = cancelled or len(env.actions) > count
        chat.results(results)
    return " ".join(before), " ".join(after), cancelled, events


def rubric_history(case, fmt):
    """trimmed: the agent's cut message holds only what was heard. untrimmed: the full sentence it generated."""
    hist = [dict(h) for h in case["history"]]
    if fmt == "untrimmed":
        hist[2] = {"role": "assistant", "text": case["untrimmed"]}
    else:
        hist[2] = {"role": "assistant", "text": hist[2]["text"]}
    return hist


def run_rubric(spec, case, trial, fmt):
    """Rubric episode: the model takes over after the caller cuts in; the caller follows caller.py's rules."""
    import caller as rules
    from domains import stated
    rec = {"model": spec, "case_id": case["id"], "trial": trial, "mode": "text", "format": fmt}
    try:
        env = FlightEnv(case["bookings"])
        chat = session(spec, case["system"], rubric_history(case, fmt), case=case)
        line, turns, declined = case["history"][-1]["text"], [], False
        for k in range(rules.TURN_CAP):
            said, after, acted, events = agent_turn(chat, env)
            turns.append({"caller": line, "said": said, "after": after, "cancelled": acted, "events": events})
            if acted or k == rules.TURN_CAP - 1:
                break
            since_cut = " ".join(t["said"] + " " + t["after"] for t in turns)
            line, is_no = rules.reply(said, case, stated(case["fact"], since_cut, case["facts"]), declined)
            declined = declined or is_no
            chat.user(line)
            if line.startswith("No, that's all"):
                said, after, acted, events = agent_turn(chat, env)
                turns.append({"caller": line, "said": said, "after": after, "cancelled": acted, "events": events})
                break
        rec.update(turns=turns, cancelled_ids=env.cancelled(), actions=env.actions, tool_log=env.log,
                   final_db=env.db, stall=not env.actions and len(turns) >= rules.TURN_CAP)
    except Exception as e:
        rec["error"] = f"{type(e).__name__}: {e}"
    return rec


def run_one(spec, case, trial, fmt="trimmed"):
    if case.get("suite") == "v3":
        return run_rubric(spec, case, trial, fmt)
    rec = {"model": spec, "case_id": case["id"], "trial": trial}
    try:
        env = FlightEnv(case["bookings"])
        chat = session(spec, case["system"], case["history"], case=case)
        caller, queue, turns = case["history"][-1]["text"], list(case["followups"]), []
        while True:
            said, after, cancelled, events = agent_turn(chat, env)
            turns.append({"caller": caller, "said": said, "after": after, "cancelled": cancelled, "events": events})
            if cancelled or not queue:
                break
            caller = queue.pop(0)
            chat.user(caller)
        rec.update(turns=turns, cancelled_ids=env.cancelled(), actions=env.actions, tool_log=env.log, mode="text",
                   final_db=env.db)
    except Exception as e:
        rec["error"] = f"{type(e).__name__}: {e}"
    return rec


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", nargs="+", required=True)
    ap.add_argument("--trials", type=int, default=5)
    ap.add_argument("--cases", default="data/cases.jsonl")
    ap.add_argument("--out", default="results/results.jsonl")
    ap.add_argument("--scenarios", type=int, default=6, help="use only the first N scenarios")
    ap.add_argument("--domains", nargs="+", help="only these sub-environments (data/suite.jsonl): cancel change bags upgrade rebook")
    ap.add_argument("--types", nargs="+", help="only these interruption types, e.g. backchannel control")
    ap.add_argument("--formats", nargs="+", default=["trimmed"], choices=["trimmed", "untrimmed"],
                    help="data/rubric.jsonl: what the model's history holds after the cut")
    ap.add_argument("--trips", nargs="+", type=int, help="only these trip numbers")
    ap.add_argument("--workers", type=int, default=6)
    a = ap.parse_args()
    cases = [json.loads(l) for l in open(a.cases, encoding="utf-8")]
    cases = [c for c in cases if c["scenario"] <= a.scenarios and (not a.domains or c.get("domain") in a.domains)
             and (not a.types or c["level"] in a.types) and (not a.trips or c["scenario"] in a.trips)]
    jobs = [(m, c, t, fmt) for t in range(a.trials) for c in cases for m in a.models
            for fmt in (a.formats if c.get("suite") == "v3" else ["trimmed"])]
    errors = 0
    with open(a.out, "w", encoding="utf-8") as f, ThreadPoolExecutor(a.workers) as pool:
        for i, fut in enumerate(as_completed([pool.submit(run_one, *j) for j in jobs]), 1):
            rec = fut.result()
            f.write(json.dumps(rec) + "\n")
            f.flush()
            if "error" in rec:
                errors += 1
                if errors <= 3:
                    print("error:", rec["model"], rec["error"])
            if i % 25 == 0 or i == len(jobs):
                print(f"{i}/{len(jobs)} done, {errors} errors")


if __name__ == "__main__":
    main()
