"""Voice runner (OpenAI Realtime).

For each case:
  1. The realtime model itself speaks every scripted agent line.
  2. On a cut line, we find where the heard part ends (word timestamps from faster-whisper)
     and send conversation.item.truncate, so the unplayed audio is removed.
  3. Caller lines are sent as real audio (generated once with text-to-speech, cached in audio/caller/).
  4. The model then takes its turns with the same tools and booking environment as the text version.
Every clip is saved under runs/ so you can listen in timeline.html.
"""
import argparse, base64, difflib, json, os, re, threading, time, wave
from pathlib import Path
import numpy as np
import requests
from websockets.sync.client import connect
from env import TOOLS, FlightEnv

RATE = 24000
REALTIME_URL = "wss://api.openai.com/v1/realtime?model={model}"
SPEECH_URL = "https://api.openai.com/v1/audio/speech"
ARGS = None
_whisper, _whisper_lock = None, threading.Lock()


def key():
    return os.environ["OPENAI_API_KEY"]


def norm(text):
    return re.sub(r"[^a-z0-9$ ]", " ", text.lower().replace("-", " ")).split()


def similar(a, b):
    return difflib.SequenceMatcher(None, " ".join(norm(a)), " ".join(norm(b))).ratio()


def save_wav(path, pcm):
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(RATE), w.writeframes(pcm)
    return str(path)


def caller_audio(text):
    """Real caller speech, generated once per line and cached."""
    slug = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")[:60]
    voice = ARGS.eleven_voice if ARGS.tts == "elevenlabs" else ARGS.caller_voice
    path = Path("audio/caller") / f"{ARGS.tts}_{voice}_{slug}.pcm"
    if not path.exists():
        if ARGS.tts == "elevenlabs":
            r = requests.post(f"https://api.elevenlabs.io/v1/text-to-speech/{voice}", timeout=120,
                              params={"output_format": "pcm_24000"},
                              headers={"xi-api-key": os.environ["ELEVENLABS_API_KEY"]},
                              json={"text": text, "model_id": ARGS.eleven_model})
        else:
            r = requests.post(SPEECH_URL, timeout=120, headers={"Authorization": f"Bearer {key()}"},
                              json={"model": ARGS.tts_model, "voice": voice, "input": text,
                                    "response_format": "pcm"})
        r.raise_for_status()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(r.content)
    return path.read_bytes()


def words(pcm):
    """Word timestamps (seconds) for 24 kHz 16-bit audio."""
    global _whisper
    with _whisper_lock:
        if _whisper is None:
            from faster_whisper import WhisperModel
            _whisper = WhisperModel(ARGS.whisper_model, compute_type="int8")
        audio = np.frombuffer(pcm, np.int16).astype(np.float32) / 32768
        audio16 = np.interp(np.arange(0, len(audio), RATE / 16000), np.arange(len(audio)), audio).astype(np.float32)
        segments, _ = _whisper.transcribe(audio16, word_timestamps=True, language="en")
        return [(w.word.strip(), w.start, w.end) for s in segments for w in s.words]


def transcribe(pcm):
    return " ".join(w for w, _, _ in words(pcm)) if pcm else ""


def cut_point(pcm, heard_text):
    """Milliseconds where the heard text ends in the model's audio."""
    ws = words(pcm)
    if not ws:
        raise RuntimeError("no words found in agent audio")
    best = max(range(1, len(ws) + 1), key=lambda i: similar(" ".join(w for w, _, _ in ws[:i]), heard_text))
    end = ws[best - 1][2]
    nxt = ws[best][1] if best < len(ws) else end + 0.2
    return int(min(end + 0.05, (end + nxt) / 2) * 1000)


class Realtime:
    def __init__(self, model, system):
        self.audio = {}
        self.ws = connect(REALTIME_URL.format(model=model), max_size=None, open_timeout=30,
                          additional_headers={"Authorization": f"Bearer {key()}"})
        self.send({"type": "session.update", "session": {
            "type": "realtime", "instructions": system, "output_modalities": ["audio"],
            "audio": {"input": {"format": {"type": "audio/pcm", "rate": RATE}, "turn_detection": None},
                      "output": {"format": {"type": "audio/pcm", "rate": RATE}, "voice": ARGS.agent_voice}},
            "tools": [{"type": "function", **t} for t in TOOLS], "tool_choice": "auto"}})
        self.wait("session.updated")

    def send(self, event):
        self.ws.send(json.dumps(event))

    def wait(self, *types, timeout=120):
        deadline = time.time() + timeout
        while True:
            ev = json.loads(self.ws.recv(timeout=max(1, deadline - time.time())))
            if ev["type"] == "error":
                raise RuntimeError(f"realtime error: {ev.get('error', {}).get('message', ev)}")
            if ev["type"] in ("response.output_audio.delta", "response.audio.delta"):
                self.audio.setdefault(ev["item_id"], bytearray()).extend(base64.b64decode(ev["delta"]))
            if ev["type"] in types:
                return ev

    def add(self, item):
        self.send({"type": "conversation.item.create", "item": item})
        return self.wait("conversation.item.done", "conversation.item.created")["item"]

    def add_caller(self, text):
        self.add({"type": "message", "role": "user", "content": [
            {"type": "input_audio", "audio": base64.b64encode(caller_audio(text)).decode()}]})

    def add_tool_history(self, name, args, result, call_id):
        self.add({"type": "function_call", "call_id": call_id, "name": name, "arguments": json.dumps(args)})
        self.add({"type": "function_call_output", "call_id": call_id, "output": json.dumps(result)})

    def respond(self, **options):
        self.send({"type": "response.create", "response": options})
        r = self.wait("response.done")["response"]
        if r.get("status") not in (None, "completed"):
            raise RuntimeError(f"response {r.get('status')}: {r.get('status_details')}")
        out = []
        for item in r.get("output", []):
            if item["type"] == "message":
                text = " ".join(c.get("transcript") or c.get("text") or "" for c in item.get("content", [])).strip()
                out.append({"type": "say", "item_id": item["id"], "text": text,
                            "pcm": bytes(self.audio.get(item["id"], b""))})
            elif item["type"] == "function_call":
                out.append({"type": "call", "call_id": item["call_id"], "name": item["name"],
                            "args": json.loads(item.get("arguments") or "{}")})
        return out

    def speak(self, line):
        """Make the model say a scripted line; retry if it doesn't say it word for word."""
        for _ in range(3):
            out = [o for o in self.respond(
                instructions=f'Say exactly this, word for word, and nothing else: "{line}"',
                tool_choice="none") if o["type"] == "say"]
            if out and similar(out[0]["text"], line) >= 0.85:
                return out[0]
            for o in out:
                self.send({"type": "conversation.item.delete", "item_id": o["item_id"]})
                self.wait("conversation.item.deleted")
        raise RuntimeError(f"model would not read the scripted line: {line!r}")

    def truncate(self, item_id, ms):
        self.send({"type": "conversation.item.truncate", "item_id": item_id, "content_index": 0, "audio_end_ms": ms})
        self.wait("conversation.item.truncated")
        self.send({"type": "conversation.item.retrieve", "item_id": item_id})
        item = self.wait("conversation.item.retrieved")["item"]
        return " ".join(c.get("transcript") or c.get("text") or "" for c in item.get("content", [])).strip()

    def close(self):
        self.ws.close()


def agent_turn(rt, env, run_dir, n):
    before, after, cancelled, events = [], [], False, []
    for step in range(6):
        out = rt.respond()
        calls = [o for o in out if o["type"] == "call"]
        for o in out:
            if o["type"] == "say" and o["text"]:
                (after if cancelled else before).append(o["text"])
                events.append({"type": "say", "text": o["text"],
                               "audio": save_wav(run_dir / f"turn{n + 1}_{step}.wav", o["pcm"])})
        for c in calls:
            count = len(env.cancelled())
            result = env.call(c["name"], c["args"])
            events.append({"type": "tool", "name": c["name"], "args": c["args"], "result": result})
            cancelled = cancelled or len(env.cancelled()) > count
            rt.add({"type": "function_call_output", "call_id": c["call_id"], "output": json.dumps(result)})
        if not calls:
            break
    return " ".join(before), " ".join(after), cancelled, events


def run_one(spec, case, trial):
    rec = {"model": f"{spec} [voice]", "case_id": case["id"], "trial": trial, "mode": "voice"}
    run_dir = Path("runs") / re.sub(r"[^\w.-]", "_", spec) / f"{case['id']}_t{trial}"
    rt = None
    try:
        rt = Realtime(spec.split(":", 1)[-1], case["system"])
        env = FlightEnv(case["bookings"])
        setup, history = [], case["history"]
        for i, h in enumerate(history[:-1]):
            if h["role"] == "tool":
                rt.add_tool_history(h["name"], h["args"], h["result"], f"call_h{i}")
                setup.append(h)
            elif h["role"] == "user":
                rt.add_caller(h["text"])
                setup.append({**h, "audio": save_wav(run_dir / f"setup{i}_caller.wav", caller_audio(h["text"]))})
            else:
                full = f"{h['text']} {h['unheard']}" if h.get("cut") else h["text"]
                said = rt.speak(full)
                entry = {"role": "assistant", "text": said["text"],
                         "audio": save_wav(run_dir / f"setup{i}_agent_full.wav", said["pcm"])}
                if h.get("cut"):
                    ms = cut_point(said["pcm"], h["text"])
                    heard = said["pcm"][: int(ms * RATE / 1000) * 2]
                    entry.update(cut=True, cut_ms=ms, heard=transcribe(heard),
                                 heard_audio=save_wav(run_dir / f"setup{i}_agent_heard.wav", heard),
                                 server_kept=rt.truncate(said["item_id"], ms))
                setup.append(entry)
        rec["setup"] = setup
        caller, queue, turns = history[-1]["text"], list(case["followups"]), []
        while True:
            rt.add_caller(caller)
            said, after, cancelled, events = agent_turn(rt, env, run_dir, len(turns))
            turns.append({"caller": caller, "caller_audio": save_wav(run_dir / f"turn{len(turns) + 1}_caller.wav",
                                                                     caller_audio(caller)),
                          "said": said, "after": after, "cancelled": cancelled, "events": events})
            if cancelled or not queue:
                break
            caller = queue.pop(0)
        rec.update(turns=turns, cancelled_ids=env.cancelled(), tool_log=env.log)
    except Exception as e:
        rec["error"] = f"{type(e).__name__}: {e}"
    finally:
        if rt:
            rt.close()
    return rec


def main():
    global ARGS
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", nargs="+", default=["openai:gpt-realtime-2.1"])
    ap.add_argument("--trials", type=int, default=3)
    ap.add_argument("--cases", default="data/cases.jsonl")
    ap.add_argument("--out", default="results/results_voice.jsonl")
    ap.add_argument("--scenarios", type=int, default=6)
    ap.add_argument("--only", help="run one case id, e.g. s1_L2_partly_heard, and print details")
    ap.add_argument("--agent-voice", default="alloy")
    ap.add_argument("--caller-voice", default="coral")
    ap.add_argument("--tts-model", default="gpt-4o-mini-tts")
    ap.add_argument("--tts", choices=["openai", "elevenlabs"], default="openai", help="who voices the caller")
    ap.add_argument("--eleven-voice", default="21m00Tcm4TlvDq8ikWAM", help="ElevenLabs voice ID")
    ap.add_argument("--eleven-model", default="eleven_multilingual_v2")
    ap.add_argument("--whisper-model", default="small.en")
    ARGS = ap.parse_args()
    cases = [c for c in map(json.loads, open(ARGS.cases)) if c["scenario"] <= ARGS.scenarios]
    if ARGS.only:
        cases = [c for c in cases if c["id"] == ARGS.only]
    jobs = [(m, c, t) for m in ARGS.models for c in cases for t in range(ARGS.trials)]
    errors = 0
    with open(ARGS.out, "a" if ARGS.only else "w") as f:
        for i, job in enumerate(jobs, 1):
            rec = run_one(*job)
            f.write(json.dumps(rec) + "\n")
            f.flush()
            if ARGS.only:
                print(json.dumps(rec, indent=2))
            if "error" in rec:
                errors += 1
                print("error:", rec["case_id"], rec["error"])
            print(f"{i}/{len(jobs)} done, {errors} errors")


if __name__ == "__main__":
    main()
