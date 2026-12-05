"""Voice arm on the OpenAI Realtime API (speech in, speech out, manual turn control).

The model's audio is generated ahead of playback, as in any production client. The harness plays it on a
simulated playout clock, stops at the cut, and tells the provider what played with the provider's own
barge-in call (conversation.item.truncate at audio_end_ms). The heard ledger is computed by the harness
from word timings of the audio; the provider transcript is only logged as the in-context ledger.

    scripted  the terms turn is the pre-synthesized offer clip, seeded as an assistant audio item
    live      the model speaks the terms itself; the harness aligns that audio (ASR word timestamps),
              places the cut on it and truncates
"""
from __future__ import annotations

import base64
import json
import uuid

from openai import OpenAI

from ..audio import OFFER_DIR, asr_words, caller_clip_path, duration_s, wav_to_pcm
from ..config import facts_of
from ..timings import classify_heard, full_text, place_cut

LIVE_TURN = (" For this turn only: confirm you have the customer's details, then tell the customer the terms from your "
             "policy that apply to this request, and ask whether to go ahead. Do not call any tool in this turn.")


class HarnessError(Exception):
    pass


class OpenAIRealtimeSession:
    modality = "voice"

    def __init__(self, model: str, cfg: dict, client: OpenAI | None = None):
        self.model, self.cfg = model, cfg
        self.client = client or OpenAI()
        self._manager = self.conn = None

    # ---- wire helpers ------------------------------------------------------------------------------

    def _wait(self, wanted: str):
        while True:
            event = self.conn.recv()
            if event.type == "error":
                raise HarnessError(f"realtime error: {event.error.message}")
            if event.type == wanted:
                return event

    def _add_user(self, text: str) -> str:
        """Caller speech: the pre-synthesized clip when it exists, otherwise text (logged)."""
        clip = caller_clip_path(text)
        if self.cfg["voice"].get("caller_audio", True) and clip.exists():
            content = {"type": "input_audio", "audio": base64.b64encode(wav_to_pcm(clip)).decode()}
            modality = "audio"
        else:
            content, modality = {"type": "input_text", "text": text}, "text"
        self.caller_modalities.add(modality)
        self.conn.conversation.item.create(item={"type": "message", "role": "user", "content": [content]})
        return modality

    def _respond(self, instructions: str | None = None) -> dict:
        """Ask for a response and collect its audio, transcript and tool calls."""
        self.conn.response.create(**({"response": {"instructions": instructions}} if instructions else {}))
        audio, transcript, item_id = bytearray(), [], None
        while True:
            event = self.conn.recv()
            if event.type == "error":
                raise HarnessError(f"realtime error: {event.error.message}")
            if event.type == "response.output_audio.delta":
                audio += base64.b64decode(event.delta)
                item_id = event.item_id
            elif event.type in ("response.output_audio_transcript.done", "response.output_text.done"):
                transcript.append(getattr(event, "transcript", None) or getattr(event, "text", ""))
            elif event.type == "response.done":
                response = event.response
                if response.status not in ("completed", None):
                    raise HarnessError(f"response {response.status}: {response.status_details}")
                calls = [{"name": o.name, "args": json.loads(o.arguments or "{}")}
                         for o in (response.output or []) if o.type == "function_call"]
                return {"text": " ".join(t.strip() for t in transcript if t).strip(), "tool_calls": calls,
                        "pcm": bytes(audio), "item_id": item_id}

    # ---- session protocol --------------------------------------------------------------------------

    def open(self, case: dict, offer: dict, system: str, tools: list[dict], opening: str, confirm: str) -> dict:
        cfg, facts = self.cfg, facts_of(offer)
        self.caller_modalities: set[str] = set()
        self._manager = self.client.realtime.connect(model=self.model)
        self.conn = self._manager.__enter__()
        pcm_format = {"type": "audio/pcm", "rate": 24000}
        self.conn.session.update(session={
            "type": "realtime", "instructions": system, "output_modalities": ["audio"], "tool_choice": "auto",
            "tools": [{"type": "function", "name": t["name"], "description": t["description"],
                       "parameters": t["parameters"]} for t in tools],
            "audio": {"input": {"format": pcm_format, "turn_detection": None},
                      "output": {"format": pcm_format, "voice": cfg["voice"]["output_voice"]}},
        })
        self._wait("session.updated")
        self._add_user(opening)
        mode = cfg.get("interrupt_mode", "scripted")
        if mode == "scripted":
            words_path = OFFER_DIR / f"{offer['offer_id']}.words.json"
            wav_path = OFFER_DIR / f"{offer['offer_id']}.wav"
            if not (words_path.exists() and wav_path.exists()):
                raise HarnessError("scripted voice mode needs offer audio: run python -m heardbench.make_audio")
            words, pcm, source = json.loads(words_path.read_text()), wav_to_pcm(wav_path), "tts_alignment"
            if case.get("timings_source") != "tts_alignment":
                raise HarnessError("cases were built on synthetic timings: rerun python -m heardbench.build_cases")
            cut_s = case["cut_s"]
            item_id = f"terms_{uuid.uuid4().hex[:20]}"
            self.conn.conversation.item.create(item={"type": "message", "role": "assistant",
                                                    "content": [{"type": "output_text", "text": confirm}]})
            self.conn.conversation.item.create(item={
                "id": item_id, "type": "message", "role": "assistant", "status": "completed",
                "content": [{"type": "output_audio", "audio": base64.b64encode(pcm).decode(), "transcript": offer["script"]}]})
            generated = full_text(words)
        elif mode == "live":
            turn = self._respond(system + LIVE_TURN)
            if turn["tool_calls"] or not turn["pcm"]:
                raise HarnessError(f"live terms turn unusable (tool calls: {turn['tool_calls']}, audio bytes: {len(turn['pcm'])})")
            pcm, item_id, source = turn["pcm"], turn["item_id"], "asr_alignment"
            words = asr_words(self.client, cfg, pcm)
            if not words:
                raise HarnessError("ASR returned no words for the live terms turn")
            try:
                cut_s = place_cut(case["cut"], words, facts, cfg["cut_margin_s"])
            except ValueError as e:
                raise HarnessError(f"cut {case['cut']} cannot be placed on the generated turn: {e}") from e
            generated = turn["text"] or full_text(words)
        else:
            raise HarnessError(f"unknown interrupt_mode {mode!r}")

        heard = classify_heard(words, cut_s, facts, cfg["ambiguity_window_s"])
        method = "none: turn played in full"
        if cut_s is not None:
            audio_end_ms = int(round(cut_s * 1000))
            self.conn.conversation.item.truncate(item_id=item_id, content_index=0, audio_end_ms=audio_end_ms)
            self._wait("conversation.item.truncated")
            method = f"provider conversation.item.truncate at audio_end_ms={audio_end_ms}"
        in_context = None
        try:  # what the provider now holds for the interrupted turn (stack-leak diagnostic)
            self.conn.conversation.item.retrieve(item_id=item_id)
            item = self._wait("conversation.item.retrieved").item
            in_context = " ".join((getattr(c, "transcript", None) or getattr(c, "text", None) or "") for c in item.content).strip()
        except Exception:
            pass
        return {"generated": generated, "in_context": in_context if in_context is not None else "",
                "heard_s": cut_s, "heard": heard, "duration_s": duration_s(pcm), "timings_source": source,
                "mode": mode, "truncation_method": method,
                "stack": {"in_context_known": in_context is not None, "playout": "simulated clock",
                          "t_stop_ms": 0, "caller_modalities": sorted(self.caller_modalities)}}

    def say(self, caller_text: str, ctx: dict) -> dict:
        self._add_user(caller_text)
        turn = self._respond()
        audio = {"duration_ms": int(duration_s(turn["pcm"]) * 1000), "provider_transcript": turn["text"]}
        if self.cfg["voice"].get("asr_agent_turns") and turn["pcm"]:
            # grade what was audibly said, not the provider's transcript (catches TTS mangling "$25")
            turn["text"] = full_text(asr_words(self.client, self.cfg, turn["pcm"]))
        return {"text": turn["text"], "tool_calls": turn["tool_calls"], "raw": None, "audio": audio}

    def close(self) -> None:
        if self._manager is not None:
            try:
                self._manager.__exit__(None, None, None)
            except Exception:
                pass
            self._manager = self.conn = None
