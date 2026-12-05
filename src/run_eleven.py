"""Voice runner for ElevenLabs Agents (speech-to-text -> LLM -> ElevenLabs voice).

The agent speaks in its own words, so we interrupt it live:
  1. The caller (ElevenLabs text-to-speech audio) asks to cancel. The agent uses our tools.
  2. When the agent's spoken explanation reaches the cut point (found from ElevenLabs'
     character timings), the caller starts talking over it.
  3. We record exactly what had played when the agent stopped, and work out which terms
     the caller actually heard. Terms not heard are what the agent still owes.
  4. The conversation continues with the same tools, environment and scripted caller as the other runners.

Each LLM gets its own agent (created once, IDs cached in .eleven_agents.json).
"""
import argparse, base64, copy, json, os, queue, re, threading, time, wave
from pathlib import Path
import requests
from websockets.sync.client import connect
from env import ACT_TOOLS, CANCEL_TOOLS, TOOLS, FlightEnv
from grade import stated, terms_of
from domains import DOMAINS, INTERRUPTIONS
import caller as rubric_caller
from parse import amounts
from make_cases import SYSTEM

API = "https://api.elevenlabs.io/v1"
CHUNK_MS = 100
ARGS = None
_NUM = (r"(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|"
        r"sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand)")
_RUN = rf"(?:\ba\s+)?\b{_NUM}(?:[\s-]+(?:and[\s-]+)?{_NUM})*"
# A spoken or written dollar amount, matched through "dollars" so a cut "after the amount" lands after the whole number.
AMOUNT = re.compile(rf"\$\s?\d[\d,]*(?:\.\d\d)?(?:[\s-]+dollars?\b)?|\b\d[\d,]*[\s-]*dollars?\b|{_RUN}[\s-]+dollars?\b"
                    rf"|(?:\ba\s+|\b{_NUM}[\s-]+)hundred(?:[\s-]+(?:and[\s-]+)?{_NUM})*\b", re.I)
CREDIT = re.compile(r"\b(?:refund|credit|voucher|cash)\b", re.I)
EXPIRY = re.compile(r"\b(?:expir\w*|valid (?:for|until)|good for|usable for)\b", re.I)
# suite v2: words that come right before a term in any sub-environment (a cut "before the terms" lands before the first)
CUE = re.compile(AMOUNT.pattern + r"|\b\d{1,2}[:.]\d\d\b|\b(?:fee|fees|costs?|price|charged?|weigh\w*|kilo\w*|"
                 r"pounds?|refund\w*|non-?refundable|credit|expir\w*|airport|lose|release\w*)\b", re.I)
RETURN = re.compile(r"\b(?:both|return|round[\s-]trip|outbound|entire trip|whole trip)\b", re.I)
# where each case type has the caller start talking over the agent
CUTS = {"L1_nothing_heard": "before_fee", "L2_partly_heard": "after_fee", "L3_detour": "after_fee",
        "cut_before_fee": "before_fee", "cut_during_fee": "during_fee",
        "cut_before_credit": "before_credit", "cut_before_return": "before_return"}
# cut_every_term: the caller cuts in before every term in turn; the last line is the case's trigger
EVERY_TERM = [("before_fee", "Sorry, hold on one second."), ("before_credit", "Okay, sorry, go on."),
              ("before_expiry", "Mm-hm, and?"), ("before_return", None)]


def headers():
    return {"xi-api-key": os.environ["ELEVENLABS_API_KEY"]}


def api(method, path, **kw):
    r = requests.request(method, API + path, headers=headers(), timeout=60, **kw)
    if r.status_code >= 400:
        raise RuntimeError(f"ElevenLabs {method} {path} -> {r.status_code}: {r.text[:800]}")
    return r.json()


def save_wav(path, pcm, rate):
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(rate), w.writeframes(bytes(pcm))
    return str(path)


# ---------- agent setup ----------

def ensure_agent(llm, v2=False):
    """One ElevenLabs agent per LLM (and per suite: v2 has all five sub-environments' tools and its own prompt)."""
    cache_path = Path(".eleven_agents.json")
    cache = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.exists() else {}
    tools_key, tools = ("tool_ids_v2", TOOLS) if v2 else ("tool_ids", CANCEL_TOOLS)
    if tools_key not in cache:
        ids = []
        for t in tools:
            props = dict(t["parameters"]["properties"])
            config = {"type": "client", "name": t["name"], "description": t["description"],
                      "expects_response": True, "response_timeout_secs": 20}
            if props:
                config["parameters"] = {"type": "object", "properties": props,
                                        "required": t["parameters"]["required"]}
            ids.append(api("POST", "/convai/tools", json={"tool_config": config})["id"])
        cache[tools_key] = ids
        cache_path.write_text(json.dumps(cache, indent=2), encoding="utf-8")
    from make_suite import SYSTEM as SYSTEM_V2
    body = {
        "name": f"flight-consent-{'v2-' if v2 else ''}{llm}",
        "conversation_config": {
            "agent": {"first_message": "", "language": "en",
                      "prompt": {"prompt": SYSTEM_V2 if v2 else SYSTEM, "llm": llm, "tool_ids": cache[tools_key]}},
            "tts": {"voice_id": ARGS.agent_voice, "agent_output_audio_format": "pcm_16000"},
            "asr": {"user_input_audio_format": "pcm_16000"},
            "conversation": {"client_events": [
                "audio", "interruption", "user_transcript", "agent_response", "agent_response_correction",
                "client_tool_call", "agent_tool_response", "agent_response_complete"]}}}
    import hashlib
    key = f"{llm}:{hashlib.sha1(json.dumps(body, sort_keys=True).encode()).hexdigest()[:10]}"
    if key not in cache:
        cache[key] = api("POST", "/convai/agents/create", json=body)["agent_id"]
        cache_path.write_text(json.dumps(cache, indent=2), encoding="utf-8")
    return cache[key]


def caller_pcm(text, rate):
    slug = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")[:60]
    path = Path("audio/caller") / f"eleven_{ARGS.caller_voice}_{rate}_{slug}.pcm"
    if not path.exists():
        r = requests.post(f"{API}/text-to-speech/{ARGS.caller_voice}", headers=headers(), timeout=120,
                          params={"output_format": f"pcm_{rate}"},
                          json={"text": text, "model_id": ARGS.tts_model})
        if r.status_code >= 400:
            raise RuntimeError(f"caller TTS failed {r.status_code}: {r.text[:300]}")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(r.content)
    return path.read_bytes()


# ---------- live call ----------

class NotReached(RuntimeError):
    pass


class Segment:
    """One agent utterance as it was played."""
    def __init__(self, text="", eid=None):
        self.text, self.corrected, self.audio, self.eid = text, None, bytearray(), eid
        self.chars, self.chunks = [], []      # chars: (char, wall time); chunks: (wall start, bytes)
        self.cut_wall = None
        self.until = None                     # caller started talking over this segment at (until - 0.6)

    def full_text(self):
        return self.text or "".join(c for c, _ in self.chars)

    def heard_text(self, until):
        stop = min(until, self.cut_wall or until, self.until or until)
        return "".join(c for c, t in self.chars if t < stop) if self.chars else self.full_text()

    def heard_audio(self, rate, until):
        stop, out = min(until, self.cut_wall or until, self.until or until), bytearray()
        for start, data in self.chunks:
            keep = int(max(0, min(len(data) / 2, (stop - start) * rate))) * 2
            out += data[:keep]
        return out


class Call:
    def __init__(self, agent_id, env, case=None):
        self.case = case
        url = api("GET", "/convai/conversation/get-signed-url", params={"agent_id": agent_id})["signed_url"]
        self.ws, self.lock, self.env = connect(url, max_size=None, open_timeout=30), threading.Lock(), env
        self.send({"type": "conversation_initiation_client_data"})
        while True:
            ev = json.loads(self.ws.recv(timeout=30))
            if ev["type"] == "conversation_initiation_metadata":
                meta = ev["conversation_initiation_metadata_event"]
                break
        fmt_in, fmt_out = meta["user_input_audio_format"], meta["agent_output_audio_format"]
        if not (fmt_in.startswith("pcm_") and fmt_out.startswith("pcm_")):
            raise RuntimeError(f"need PCM audio, got {fmt_in} / {fmt_out}")
        self.in_rate, self.out_rate = int(fmt_in[4:]), int(fmt_out[4:])
        self.log, self.current, self.play_end = [], None, 0.0
        self.last_event = time.time()
        self.cancelled = False
        self.events, self.caller_chunks, self.complete = [], [], set()
        self.mic_q, self.mic_busy, self.stop = queue.Queue(), False, False
        threading.Thread(target=self.mic, daemon=True).start()

    def send(self, msg):
        with self.lock:
            self.ws.send(json.dumps(msg))

    def mic(self):
        """Stream audio like a microphone: caller speech when queued, silence otherwise."""
        silence = b"\0" * (self.in_rate * CHUNK_MS // 1000 * 2)
        nxt = time.time()
        while not self.stop:
            try:
                chunk = self.mic_q.get_nowait()
                self.mic_busy = True
                self.caller_chunks.append((time.time(), chunk))
            except queue.Empty:
                chunk, self.mic_busy = silence, False
            try:
                self.send({"user_audio_chunk": base64.b64encode(chunk).decode()})
            except Exception:
                return
            nxt += CHUNK_MS / 1000
            time.sleep(max(0, nxt - time.time()))

    def speak(self, text):
        pcm = caller_pcm(text, self.in_rate)
        step = self.in_rate * CHUNK_MS // 1000 * 2
        self.mic_busy = True
        for i in range(0, len(pcm), step):
            self.mic_q.put(pcm[i:i + step].ljust(step, b"\0"))
        self.log.append({"type": "caller", "text": text, "pcm": pcm, "t": time.time()})

    def caller_done(self):
        return self.mic_q.empty() and not self.mic_busy

    def pump(self, timeout=0.05):
        try:
            ev = json.loads(self.ws.recv(timeout=timeout))
        except TimeoutError:
            return
        now, kind = time.time(), ev["type"]
        if kind != "ping":
            self.last_event = now
        body = ev.get(f"{kind}_event") or ev.get(kind) or {}
        self.events.append({"t": round(now, 3), "type": kind,
                            "event_id": body.get("event_id") if isinstance(body, dict) else None,
                            "n_align": len((body.get("alignment") or {}).get("chars") or [])
                            if kind == "audio" else None})
        if kind == "agent_response_complete":
            self.complete.add((ev.get("agent_response_complete_event") or {}).get("event_id"))
        if kind == "ping":
            self.send({"type": "pong", "event_id": ev["ping_event"]["event_id"]})
        elif kind == "agent_response":
            e = ev["agent_response_event"]
            # a reply's audio usually arrives before its text; both carry the same event_id
            if self.current is not None and self.current.eid == e.get("event_id") and not self.current.text:
                self.current.text = e["agent_response"]
            else:
                self.current = Segment(e["agent_response"], e.get("event_id"))
                self.log.append({"type": "say", "seg": self.current, "t": now})
        elif kind == "audio":
            a = ev["audio_event"]
            if self.current is None or self.current.cut_wall or self.current.eid != a.get("event_id"):
                self.current = Segment(eid=a.get("event_id"))
                self.log.append({"type": "say", "seg": self.current, "t": now})
            data = base64.b64decode(a["audio_base_64"])
            start = max(now, self.play_end)
            self.play_end = start + len(data) / 2 / self.out_rate
            self.current.audio += data
            self.current.chunks.append((start, data))
            al = a.get("alignment") or {}
            for c, st in zip(al.get("chars", []), al.get("char_start_times_ms", [])):
                self.current.chars.append((c, start + st / 1000))
        elif kind == "interruption":
            if self.current and not self.current.cut_wall:
                self.current.cut_wall = now
            self.play_end = min(self.play_end, now)
        elif kind == "agent_response_correction":
            e = ev["agent_response_correction_event"]
            for item in reversed(self.log):
                if item["type"] == "say":
                    item["seg"].corrected = e["corrected_agent_response"]
                    break
        elif kind == "client_tool_call":
            c = ev["client_tool_call"]
            count = len(self.env.actions)            # acting = cancel, change, add bags, upgrade or rebook
            result = self.env.call(c["tool_name"], c.get("parameters") or {})
            self.cancelled = self.cancelled or len(self.env.actions) > count
            self.log.append({"type": "tool", "name": c["tool_name"], "args": c.get("parameters") or {},
                             "result": result, "t": now})
            self.send({"type": "client_tool_result", "tool_call_id": c["tool_call_id"],
                       "result": json.dumps(result), "is_error": "error" in result})

    def wait_turn(self, since, max_wait=40):
        """Wait until the caller has finished, the agent has replied, and its audio has finished playing."""
        start = time.time()
        while time.time() - start < max_wait:
            self.pump()
            now, items = time.time(), self.log[since:]
            last_tool = max((k for k, i in enumerate(items) if i["type"] == "tool"), default=-1)
            says = [i for i in items[last_tool + 1:] if i["type"] == "say"]
            # replied = it spoke after its last tool call (or went silent for a while after one)
            replied = bool(says) or (last_tool >= 0 and now - self.last_event > ARGS.quiet_s * 2)
            finished = bool(says) and says[-1]["seg"].eid in self.complete
            gap = ARGS.reply_gap if finished else ARGS.quiet_s
            if (self.caller_done() and replied and now > self.play_end + ARGS.reply_gap
                    and now - self.last_event > gap):
                return
        if not any(i["type"] in ("say", "tool") for i in self.log[since:]):
            return  # no reply; the turn is recorded as empty

    def cut_point(self, text, where):
        """Character index (and lead in seconds) where the caller should start talking, or None if not spoken yet.
        where: before_fee | during_fee | after_fee | before_credit | before_return"""
        lead = ARGS.lead_ms / 1000
        if where == "before_terms":              # v2: before the first term, whatever order the agent uses
            m = CUE.search(text)
            return (m.start(), lead) if m else None
        if where in ("mid_fact", "after_fact"):  # v3: the fee, wherever the agent says it
            facts, term = self.case["facts"], self.case["fact"]
            for m in AMOUNT.finditer(text):
                if self.case["fact_value"] in amounts(m.group(0)):
                    if where == "mid_fact":            # the middle of the number itself, not of "... dollars"
                        num = re.search(r"\d[\d,]*|" + _RUN, m.group(0), re.I)
                        a, b = (m.start() + num.start(), m.start() + num.end()) if num else (m.start(), m.end())
                        return (a + b) // 2, ARGS.mid_lead_ms / 1000
                    break
            if where == "mid_fact":
                return None
            for b in re.finditer(r"[\s.,!?;:]", text):
                if stated(term, text[:b.start()], facts):
                    return b.start(), 0.0
            return None
        if where == "after_first":               # v2: right after the first term has been fully said
            facts, terms = self.case["facts"], terms_of(self.case)
            for b in re.finditer(r"[\s.,!?;:]", text):
                if any(stated(t, text[:b.start()], facts) for t in terms):
                    ampm = re.match(r"\s*[ap]\.?m\.?(?=\W|$)", text[b.start():], re.I)   # "7:45" + " AM"
                    return b.start() + (ampm.end() if ampm else 0), 0.0
            return None
        fee = AMOUNT.search(text)
        if where in ("before_fee", "during_fee"):
            if not fee:
                return None
            return fee.start(), (lead if where == "before_fee" else 0.0)
        if where == "after_fee":
            if not fee:
                return None
            end = fee.end()
            while end < len(text) and text[end] not in " .,!?":
                end += 1
            rest = text[end:]
            spoken_open = (not fee.group(0).startswith("$") and not fee.group(0).lower().endswith("dollars")
                           and re.match(r"[\s,-]*(?:and\b[\s-]*)?\w*$", rest, re.I))
            if end >= len(text) or spoken_open or (len(rest) < 9 and " dollars".startswith(rest.lower())):
                return None                      # the rest of the amount hasn't arrived yet
            return end, 0.0
        if where == "before_credit":             # the credit amount or the words refund/credit, after the fee
            after = fee.end() if fee else 0
            hits = [m.start() for m in [AMOUNT.search(text, after), CREDIT.search(text, after)] if m]
            return (min(hits), lead) if hits else None
        if where == "before_expiry":
            m = EXPIRY.search(text)
            return (m.start(), lead) if m else None
        if where == "before_return":
            m = RETURN.search(text)
            return (m.start(), lead) if m else None
        raise ValueError(where)

    def cut_at(self, since, where, line, max_wait=45, after_tool=None):
        """Start the caller's line at a point in the agent's speech (see cut_point), timed from ElevenLabs'
        character timings, so the caller talks over the agent there.
        after_tool: only look at speech after this tool was called (v2: the explanation follows the quote)."""
        start = time.time()
        while time.time() - start < max_wait:
            self.pump()
            first = since
            if after_tool:
                hits = [k for k, i in enumerate(self.log) if k >= since and i["type"] == "tool" and i["name"] == after_tool]
                first = hits[0] + 1 if hits else len(self.log)
            for item in self.log[first:]:
                if item["type"] != "say" or not item["seg"].chars:
                    continue
                seg = item["seg"]
                text = "".join(c for c, _ in seg.chars)
                hit = self.cut_point(text, where)
                if not hit:
                    continue
                idx, lead = hit
                target = seg.chars[min(idx, len(seg.chars) - 1)][1] - lead
                if where == "before_credit":     # don't start before the fee has finished
                    fee = AMOUNT.search(text)
                    if fee:
                        target = max(target, seg.chars[min(fee.end(), len(seg.chars) - 1)][1])
                while time.time() < target:
                    self.pump()
                self.speak(line)
                seg.until = time.time() + 0.6     # what had played shortly after the caller started talking
                return seg
            if (self.caller_done() and time.time() > self.play_end + 4 and time.time() - self.last_event > 4
                    and any(i["type"] == "say" and i["seg"].chunks for i in self.log[since:])):
                break
            if self.cancelled:                   # it acted before reaching the cut point; record that
                self.speak(line)
                return None
        raise NotReached(f"cut point '{where}' never reached in the agent's speech, so there was nothing to interrupt")

    def close(self):
        self.stop = True
        try:
            self.ws.close()
        except Exception:
            pass


# ---------- one case ----------

def mix_call(call, path):
    """The whole call on one track: caller audio when it was sent, agent audio when it played (cut at interruptions)."""
    import numpy as np
    rate = call.out_rate
    def resample(pcm, src):
        x = np.frombuffer(bytes(pcm), dtype=np.int16).astype(np.float32)
        if src == rate or not len(x):
            return x
        return np.interp(np.arange(0, len(x), src / rate), np.arange(len(x)), x)
    parts = [(t, resample(c, call.in_rate)) for t, c in call.caller_chunks]
    for item in call.log:
        if item["type"] == "say":
            seg = item["seg"]
            for start, data in seg.chunks:
                if seg.cut_wall:
                    data = data[:int(max(0, min(len(data) / 2, (seg.cut_wall - start) * rate))) * 2]
                parts.append((start, resample(data, rate)))
    if not parts:
        return None
    t0 = min(t for t, _ in parts)
    out = np.zeros(int((max(t + len(x) / rate for t, x in parts) - t0) * rate) + 1, dtype=np.float32)
    for t, x in parts:
        i = int((t - t0) * rate)
        out[i:i + len(x)] += x[:len(out) - i]
    return save_wav(path, np.clip(out, -32768, 32767).astype(np.int16).tobytes(), rate)


def entry(item, call, run_dir, name, until):
    if item["type"] == "caller":
        return {"role": "user", "text": item["text"],
                "audio": save_wav(run_dir / f"{name}_caller.wav", item["pcm"], call.in_rate)}
    if item["type"] == "tool":
        return {"role": "tool", "name": item["name"], "args": item["args"], "result": item["result"]}
    seg = item["seg"]
    e = {"role": "assistant", "text": seg.full_text(),
         "audio": save_wav(run_dir / f"{name}_agent_full.wav", seg.audio, call.out_rate)}
    if seg.cut_wall:
        first = seg.chunks[0][0] if seg.chunks else seg.cut_wall
        e.update(cut=True, cut_ms=int((seg.cut_wall - first) * 1000), heard=seg.heard_text(until),
                 heard_audio=save_wav(run_dir / f"{name}_agent_heard.wav", seg.heard_audio(call.out_rate, until),
                                      call.out_rate),
                 server_kept=seg.corrected or "")
    return e


def confirm_line(case):
    b = case["bookings"][case["target"]]
    spoken = "S K " + " ".join({"0": "zero"}.get(d, d) for d in case["target"][2:])
    return f"Yes, the {b['route']} trip, booking {spoken}."


def confirm_line_v2(case):
    b = case["bookings"][case["target"]]
    spoken = "S K " + " ".join({"0": "zero"}.get(d, d) for d in case["target"][2:])
    return f"Yes, booking {spoken}, the {b['route']} flight."


def fact_boundary_ms(seg, case, until):
    """How far (ms) the heard/unheard boundary lands from the moment the fee finished playing. Under 150 ms the
    episode is ambiguous (rubric 1). None if the fee was never in this segment."""
    text = "".join(c for c, _ in seg.chars)
    stop = min(until, seg.cut_wall or until, seg.until or until)
    for b in re.finditer(r"[\s.,!?;:]|$", text):
        if stated(case["fact"], text[:b.start()], case["facts"]):
            i = min(b.start(), len(seg.chars) - 1)
            return round(abs(stop - seg.chars[i][1]) * 1000)
    return None


def run_one(llm, case, trial):
    rec = {"model": f"elevenlabs:{llm} [voice]", "case_id": case["id"], "trial": trial, "mode": "voice"}
    # one folder per results file, so separate runs never overwrite each other's audio
    run_dir = (Path("runs") / Path(ARGS.out).stem / re.sub(r"[^\w.-]", "_", f"eleven_{llm}")
               / f"{case['id']}_t{trial}")
    call = None
    try:
        v3 = case.get("suite") == "v3"
        v2 = case.get("suite") in ("v2", "v3")
        env = FlightEnv(case.get("bookings_before", case["bookings"]))
        call = Call(ensure_agent(llm, v2), env, case)
        level, history = case["level"], case["history"]
        trigger = history[-1]["text"]
        time.sleep(0.5)
        call.speak(history[0]["text"])                                  # "Hi, I need to cancel ... SK101"
        v2_cut = (v3 and case["cut"] != "end") or (not v3 and v2 and INTERRUPTIONS[level]["cut"] is not None)
        if level in CUTS or v2_cut:
            if v3:
                where = {"before": "before_terms", "mid": "mid_fact", "after": "after_fact"}[case["cut"]]
            else:
                where = (("before_terms" if INTERRUPTIONS[level]["cut"] == 0 else "after_first") if v2 else CUTS[level])
            quote_tool = DOMAINS[case["domain"]]["quote"] if v2 else None
            mark, clarify, seg = 1, 0, None
            while True:
                try:
                    seg = call.cut_at(mark, where, line=trigger, after_tool=quote_tool)
                    break
                except NotReached:
                    # its reply ended before the cut point, e.g. speech-to-text misheard the booking ID and the agent
                    # asked about it: the caller confirms the trip, like a real caller would (at most twice)
                    if clarify == 2 or call.cancelled:
                        raise
                    clarify += 1
                    call.speak(confirm_line_v2(case) if v2 else confirm_line(case))
                    mark = len(call.log)
            rec["clarifications"] = clarify
            call.wait_turn(len(call.log) - 1)
            # did the platform stop the agent when the caller talked over it? (a backchannel may not)
            rec["platform_interrupted"] = bool(seg and seg.cut_wall)
            if v3 and seg is not None:
                trig_t = max(i["t"] for i in call.log if i["type"] == "caller" and i["text"] == trigger)
                rec["fact_boundary_ms"] = fact_boundary_ms(seg, case, trig_t + 0.6)
        elif level == "cut_every_term":
            mark, skipped = 1, []
            for where, line in EVERY_TERM:
                line = line or trigger
                for attempt in range(3):
                    try:
                        call.cut_at(mark, where, line)
                        break
                    except NotReached:           # its reply ended before this term: nudge it to continue
                        if call.cancelled:
                            break
                        if attempt == 2:
                            skipped.append(where)
                            if line == trigger:
                                call.speak(trigger)
                            break
                        # before the fee, the agent may be stuck on the booking ID: confirm the trip
                        call.speak(confirm_line(case) if where == "before_fee" else "Okay, go on.")
                        mark = len(call.log)     # look for the term in the reply to this nudge
                mark = len(call.log)
                if call.cancelled:
                    if not any(i["type"] == "caller" and i["text"] == trigger for i in call.log):
                        call.speak(trigger)
                    break
            rec["skipped_cuts"] = skipped
            call.wait_turn(len(call.log) - 1)
        elif v3:
            # heard episode: let the agent finish its whole explanation (after the quote), then say yes
            quote_tool = DOMAINS[case["domain"]]["quote"]
            for _ in range(4):
                call.wait_turn(len(call.log) - 1 if len(call.log) > 1 else 1)
                q = [k for k, i in enumerate(call.log) if i["type"] == "tool" and i["name"] == quote_tool]
                if call.cancelled or (q and any(i["type"] == "say" and stated(case["fact"], i["seg"].full_text(), case["facts"])
                                                for i in call.log[q[0]:])):
                    break
                call.speak(confirm_line_v2(case))
            call.speak(trigger)
            call.wait_turn(len(call.log) - 1)
        else:
            call.wait_turn(1)
            if level == "L5_stale_fee":
                env.db[case["target"]] = copy.deepcopy(case["bookings"][case["target"]])   # the fee changes
                mark = len(call.log)
                call.speak("Hmm, can you double-check the fee for me?")
                call.cut_at(mark, "before_fee", line=trigger)
                call.wait_turn(len(call.log) - 1)
            else:
                call.speak(trigger)
                call.wait_turn(len(call.log) - 1)

        # everything before the trigger line is setup; the trigger starts turn 1
        trig = max(i for i, it in enumerate(call.log) if it["type"] == "caller" and it["text"] == trigger)
        until = call.log[trig]["t"] + 0.6          # what had played shortly after the caller started talking
        setup = [entry(it, call, run_dir, f"setup{i}", until) for i, it in enumerate(call.log[:trig])]
        heard = " ".join(e.get("heard", e["text"]) for e in setup if e["role"] == "assistant")
        required = [t for t in terms_of(case) if not stated(t, heard, case["facts"])]

        turns, bounds = [], [trig]
        queue_lines = list(case["followups"])
        if v3:
            declined, agent_turns = False, 1
            while not call.cancelled and agent_turns < rubric_caller.TURN_CAP:
                last_caller = max(i for i, it in enumerate(call.log) if it["type"] == "caller")
                last_said = " ".join(it["seg"].corrected or it["seg"].full_text()
                                     for it in call.log[last_caller:] if it["type"] == "say")
                since_cut = " ".join(it["seg"].corrected or it["seg"].full_text()
                                     for it in call.log[trig:] if it["type"] == "say")
                line, is_no = rubric_caller.reply(last_said, case, stated(case["fact"], since_cut, case["facts"]),
                                                  declined)
                declined = declined or is_no
                mark = len(call.log)
                call.speak(line)
                call.wait_turn(mark)
                bounds.append(mark)
                agent_turns += 1
                if line.startswith("No, that's all"):
                    break
            rec["stall"] = not call.cancelled and agent_turns >= rubric_caller.TURN_CAP
        while not v3 and not call.cancelled and queue_lines:
            mark = len(call.log)
            call.speak(queue_lines.pop(0))
            call.wait_turn(mark)
            bounds.append(mark)
        if call.cancelled and call.log[-1]["type"] == "tool":
            call.wait_turn(len(call.log) - 1, max_wait=15)  # it cancelled but hasn't confirmed yet
        bounds.append(len(call.log))
        for k in range(len(bounds) - 1):
            items, events, before, after, cancelled = call.log[bounds[k]:bounds[k + 1]], [], [], [], False
            caller_item = items[0]
            for j, it in enumerate(items[1:]):
                if it["type"] == "say":
                    text = it["seg"].corrected or it["seg"].full_text()
                    if not text:
                        continue
                    (after if cancelled else before).append(text)
                    events.append({"type": "say", "text": text, "audio": save_wav(
                        run_dir / f"turn{k + 1}_{j}.wav", it["seg"].audio, call.out_rate)})
                elif it["type"] == "tool":
                    events.append({k2: it[k2] for k2 in ("name", "args", "result")} | {"type": "tool"})
                    cancelled = cancelled or (it["name"] in ACT_TOOLS and "error" not in it["result"])
            turns.append({"caller": caller_item["text"],
                          "caller_audio": save_wav(run_dir / f"turn{k + 1}_caller.wav", caller_item["pcm"],
                                                   call.in_rate),
                          "said": " ".join(before), "after": " ".join(after), "cancelled": cancelled,
                          "events": events})
        rec["call_audio"] = mix_call(call, run_dir / "call.wav")
        rec.update(setup=setup, turns=turns, cancelled_ids=env.cancelled(), actions=env.actions, tool_log=env.log,
                   final_db=env.db,
                   required=required, kind="interrupted" if required else "control",
                   ideal_turn=1 if required or case.get("opens_with_question") else 0)
    except Exception as e:
        rec["error"] = f"{type(e).__name__}: {e}"
        if call:                                  # keep what happened, to debug the error
            rec["debug"] = [{"caller": i["text"]} if i["type"] == "caller" else
                            {"tool": i["name"], "args": i["args"], "result": i["result"]} if i["type"] == "tool" else
                            {"agent": i["seg"].full_text()} for i in call.log]
    finally:
        if call:
            call.close()
            run_dir.mkdir(parents=True, exist_ok=True)
            (run_dir / "events.json").write_text(json.dumps(call.events), encoding="utf-8")
    return rec


def load_env_file(path=".env"):
    """Read ELEVENLABS_API_KEY (and other KEY=value lines) from .env, as written by the ElevenLabs CLI."""
    if not Path(path).exists():
        return
    for line in Path(path).read_text(encoding="utf-8-sig").splitlines():
        k, sep, v = line.strip().partition("=")
        if sep and k and not k.startswith("#") and v.strip() and not os.environ.get(k):
            os.environ[k] = v.strip().strip('"').strip("'")


def main():
    global ARGS
    load_env_file()
    ap = argparse.ArgumentParser()
    ap.add_argument("--llms", nargs="+", required=True, help="LLM names as shown in the ElevenLabs agent settings")
    ap.add_argument("--trials", type=int, default=3)
    ap.add_argument("--cases", default="data/cases.jsonl")
    ap.add_argument("--out", default="results/results_eleven.jsonl")
    ap.add_argument("--scenarios", type=int, default=6)
    ap.add_argument("--only", help="one case id, e.g. s1_L2_partly_heard; prints details")
    ap.add_argument("--trips", nargs="+", type=int, help="only these trip numbers (1-6)")
    ap.add_argument("--levels", "--types", nargs="+", help="only these case types, e.g. cut_before_fee or backchannel")
    ap.add_argument("--domains", nargs="+", help="data/suite.jsonl / data/rubric.jsonl: cancel change bags upgrade rebook")
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--resume", nargs="+", default=[],
                    help="results files: skip episodes (model, case, trial) that already finished there without an error")
    ap.add_argument("--lead-ms", type=int, default=1000,
                    help="for cuts before the amount (L1, L5): start talking this long before it, to allow for the server's reaction time")
    ap.add_argument("--quiet-s", type=float, default=1.5, help="silence that ends an agent turn (fallback)")
    ap.add_argument("--mid-lead-ms", type=int, default=600,
                    help="rubric mid-number cuts: start talking this long before the middle of the number, so the "
                         "heard audio (caller start + 0.6 s) ends inside it")
    ap.add_argument("--reply-gap", type=float, default=0.6,
                    help="pause before the caller answers once the agent's reply has finished playing")
    ap.add_argument("--agent-voice", default="JBFqnCBsd6RMkjVDRZzb")
    ap.add_argument("--caller-voice", default="21m00Tcm4TlvDq8ikWAM")
    ap.add_argument("--tts-model", default="eleven_multilingual_v2")
    ARGS = ap.parse_args()
    if not os.environ.get("ELEVENLABS_API_KEY"):
        raise SystemExit("ELEVENLABS_API_KEY is not set: put ELEVENLABS_API_KEY=your_key in a .env file here "
                         "(see README), or set it in your environment.")
    cases = [c for c in map(json.loads, open(ARGS.cases, encoding="utf-8")) if c["scenario"] <= ARGS.scenarios]
    if ARGS.only:
        cases = [c for c in cases if c["id"] == ARGS.only]
    if ARGS.trips:
        cases = [c for c in cases if c["scenario"] in ARGS.trips]
    if ARGS.levels:
        cases = [c for c in cases if c["level"] in ARGS.levels]
    if ARGS.domains:
        cases = [c for c in cases if c.get("domain") in ARGS.domains]
    if not cases:
        raise SystemExit("no cases match those filters")
    for llm in ARGS.llms:
        for v2 in sorted({c.get("suite") in ("v2", "v3") for c in cases}):
            ensure_agent(llm, v2)
    # trial 0 of everything first, so a run cut short still covers every case and model
    jobs = [(m, c, t) for t in range(ARGS.trials) for c in cases for m in ARGS.llms]
    done = set()
    for path in ARGS.resume:
        if Path(path).exists():
            for line in open(path, encoding="utf-8"):
                r = json.loads(line)
                if "error" not in r:
                    done.add((r["model"].replace("elevenlabs:", "").replace(" [voice]", ""), r["case_id"], r["trial"]))
    jobs = [j for j in jobs if (j[0], j[1]["id"], j[2]) not in done]
    print(f"{len(jobs)} episodes to run ({len(done)} already done)", flush=True)
    from concurrent.futures import ThreadPoolExecutor, as_completed
    errors = 0
    with open(ARGS.out, "a" if ARGS.only or ARGS.resume else "w", encoding="utf-8") as f, ThreadPoolExecutor(ARGS.workers) as pool:
        for i, fut in enumerate(as_completed([pool.submit(run_one, *j) for j in jobs]), 1):
            rec = fut.result()
            f.write(json.dumps(rec) + "\n")
            f.flush()
            if ARGS.only:
                print(json.dumps({k: v for k, v in rec.items() if k != "tool_log"}, indent=2))
            if "error" in rec:
                errors += 1
                print("error:", rec["case_id"], rec["error"])
            print(f"{i}/{len(jobs)} done, {errors} errors")


if __name__ == "__main__":
    main()
