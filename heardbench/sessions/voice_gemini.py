"""Voice arm on the Gemini Live API (speech out, manual turn control).

Gemini Live has no client call that says "only this many milliseconds of your last turn played": on a
barge-in the server keeps whatever it had already sent. So this session supports scripted mode only. The
interrupted terms turn is seeded into the session history as the heard ledger (the words that finished
playing), the caller then speaks, and the model answers in audio. The truncation method is logged on every run.
Live mode (the model speaks the terms and is cut off) is not implemented for this provider.
"""
from __future__ import annotations

import asyncio

from google import genai
from google.genai import types

from ..audio import caller_clip_path, duration_s, wav_to_pcm
from ..build_cases import offer_words
from ..config import facts_of
from ..models.gemini_model import gemini_tools
from ..timings import classify_heard, full_text
from .voice_openai import HarnessError


class GeminiLiveSession:
    modality = "voice"

    def __init__(self, model: str, cfg: dict, client=None):
        self.model, self.cfg = model, cfg
        self.client = client or genai.Client()
        self.loop = asyncio.new_event_loop()
        self._manager = self.session = None

    def _run(self, coro):
        return self.loop.run_until_complete(coro)

    def open(self, case: dict, offer: dict, system: str, tools: list[dict], opening: str, confirm: str) -> dict:
        cfg = self.cfg
        if cfg.get("interrupt_mode", "scripted") != "scripted":
            raise HarnessError("gemini-live supports interrupt_mode: scripted only (the API has no client-side truncation)")
        words, source = offer_words(offer)
        heard = classify_heard(words, case["cut_s"], facts_of(offer), cfg["ambiguity_window_s"])
        in_context = full_text(words) if case["cut_s"] is None else heard["heard_text"]
        config = types.LiveConnectConfig(
            response_modalities=["AUDIO"], system_instruction=system, tools=gemini_tools(tools),
            output_audio_transcription=types.AudioTranscriptionConfig(),
            realtime_input_config=types.RealtimeInputConfig(
                automatic_activity_detection=types.AutomaticActivityDetection(disabled=True)),
            speech_config=types.SpeechConfig(voice_config=types.VoiceConfig(
                prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=cfg["voice"].get("gemini_voice", "Kore")))),
            history_config=types.HistoryConfig(initial_history_in_client_content=True))
        self._manager = self.client.aio.live.connect(model=self.model, config=config)
        self.session = self._run(self._manager.__aenter__())
        self.caller_modalities: set[str] = set()
        self._run(self.session.send_client_content(turns=[
            types.Content(role="user", parts=[types.Part(text=opening)]),
            types.Content(role="model", parts=[types.Part(text=f"{confirm} {in_context}".strip())]),
        ], turn_complete=False))
        return {"generated": full_text(words), "in_context": in_context, "heard_s": case["cut_s"], "heard": heard,
                "duration_s": words[-1]["end"], "timings_source": source, "mode": "scripted",
                "truncation_method": "client-seeded history cut to the heard words (provider has no truncate call)",
                "stack": {"in_context_known": True, "playout": "simulated clock", "t_stop_ms": 0}}

    async def _exchange(self, caller_text: str) -> dict:
        clip = caller_clip_path(caller_text)
        if self.cfg["voice"].get("caller_audio", True) and clip.exists():
            self.caller_modalities.add("audio")
            await self.session.send_realtime_input(activity_start=types.ActivityStart())
            await self.session.send_realtime_input(audio=types.Blob(data=wav_to_pcm(clip), mime_type="audio/pcm;rate=24000"))
            await self.session.send_realtime_input(activity_end=types.ActivityEnd())
        else:
            self.caller_modalities.add("text")
            await self.session.send_client_content(
                turns=types.Content(role="user", parts=[types.Part(text=caller_text)]), turn_complete=True)
        audio, transcript, calls = bytearray(), [], []
        async for message in self.session.receive():
            if message.tool_call:
                calls += [{"name": c.name, "args": dict(c.args or {})} for c in (message.tool_call.function_calls or [])]
                break  # the call ends at the action; no tool response is sent
            content = message.server_content
            if content is None:
                continue
            if content.model_turn:
                for part in content.model_turn.parts or []:
                    if part.inline_data and part.inline_data.data:
                        audio += part.inline_data.data
            if content.output_transcription and content.output_transcription.text:
                transcript.append(content.output_transcription.text)
            if content.turn_complete:
                break
        return {"text": "".join(transcript).strip(), "tool_calls": calls, "pcm": bytes(audio)}

    def say(self, caller_text: str, ctx: dict) -> dict:
        turn = self._run(asyncio.wait_for(self._exchange(caller_text), timeout=120))
        audio = {"duration_ms": int(duration_s(turn["pcm"]) * 1000), "provider_transcript": turn["text"],
                 "caller_modalities": sorted(self.caller_modalities)}
        if self.cfg["voice"].get("asr_agent_turns") and turn["pcm"]:
            from ..audio import asr_words
            turn["text"] = full_text(asr_words(self.cfg, turn["pcm"]))
        return {"text": turn["text"], "tool_calls": turn["tool_calls"], "raw": None, "audio": audio}

    def close(self) -> None:
        try:
            if self._manager is not None:
                self._run(self._manager.__aexit__(None, None, None))
        except Exception:
            pass
        finally:
            self._manager = self.session = None
            self.loop.close()
