"""Audio helpers: PCM/WAV, speech synthesis (OpenAI or ElevenLabs) and word-level alignment. All audio is 24 kHz 16-bit mono PCM."""
from __future__ import annotations

import base64
import difflib
import functools
import hashlib
import io
import os
import re
import wave
from pathlib import Path

from .config import DATA
from .numbers import normalize

RATE = 24000
CALLER_DIR = DATA / "audio" / "caller"
OFFER_DIR = DATA / "audio" / "offers"


def pcm_to_wav(pcm: bytes) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(pcm)
    return buf.getvalue()


def wav_to_pcm(path: Path) -> bytes:
    with wave.open(str(path), "rb") as w:
        if (w.getnchannels(), w.getsampwidth(), w.getframerate()) != (1, 2, RATE):
            raise ValueError(f"{path}: expected 24 kHz 16-bit mono")
        return w.readframes(w.getnframes())


def duration_s(pcm: bytes) -> float:
    return len(pcm) / (2 * RATE)


def caller_clip_path(text: str) -> Path:
    return CALLER_DIR / f"{hashlib.sha1(text.encode()).hexdigest()[:12]}.wav"


@functools.lru_cache(maxsize=None)
def _client(provider: str):
    if provider == "openai":
        from openai import OpenAI
        return OpenAI()
    if provider == "elevenlabs":
        from elevenlabs.client import ElevenLabs
        return ElevenLabs(api_key=os.environ.get("ELEVENLABS_API_KEY"))
    raise ValueError(f"unknown speech provider {provider!r}")


def words_from_characters(chars: list[str], starts: list[float], ends: list[float]) -> list[dict]:
    """Character-level alignment (ElevenLabs) -> word timings."""
    words, current = [], None
    for ch, t0, t1 in zip(chars, starts, ends):
        if ch.isspace():
            current = None
        elif current is None:
            current = {"word": ch, "start": round(t0, 3), "end": round(t1, 3)}
            words.append(current)
        else:
            current["word"] += ch
            current["end"] = round(t1, 3)
    return words


def tts(cfg: dict, text: str, role: str) -> tuple[bytes, list[dict] | None]:
    """Synthesize `text` in the agent or caller voice. Returns (PCM, word timings if the provider gives them)."""
    provider = cfg["tts"]["provider"]
    opts = cfg["tts"][provider]
    voice = opts[f"voice_{role}"]
    if provider == "openai":
        response = _client("openai").audio.speech.create(model=opts["model"], voice=voice, input=text, response_format="pcm")
        return response.content, None
    if provider == "elevenlabs":
        response = _client("elevenlabs").text_to_speech.convert_with_timestamps(
            voice, text=text, model_id=opts["model"], output_format="pcm_24000")
        al = response.alignment
        words = words_from_characters(al.characters, al.character_start_times_seconds, al.character_end_times_seconds) if al else None
        return base64.b64decode(response.audio_base_64), words
    raise ValueError(f"unknown tts provider {provider!r}")


def asr_words(cfg: dict, pcm: bytes) -> list[dict]:
    """Word timestamps for audio that actually exists: [{"word", "start", "end"}]."""
    provider = cfg["asr"]["provider"]
    model = cfg["asr"][provider]["model"]
    if provider == "openai":
        result = _client("openai").audio.transcriptions.create(
            model=model, file=("turn.wav", pcm_to_wav(pcm), "audio/wav"),
            response_format="verbose_json", timestamp_granularities=["word"])
        return [{"word": w.word.strip(), "start": float(w.start), "end": float(w.end)} for w in (result.words or [])]
    if provider == "elevenlabs":
        result = _client("elevenlabs").speech_to_text.convert(
            model_id=model, file=("turn.wav", pcm_to_wav(pcm), "audio/wav"), timestamps_granularity="word",
            tag_audio_events=False)
        return [{"word": w.text.strip(), "start": float(w.start), "end": float(w.end)}
                for w in (result.words or []) if w.type == "word" and w.text.strip()]
    raise ValueError(f"unknown asr provider {provider!r}")


def _key(word: str) -> str:
    return re.sub(r"[^a-z0-9]", "", normalize(word))


def align_script(script: str, asr: list[dict], total_s: float) -> list[dict]:
    """Put ASR timings onto the script's own words (ASR may write "$100" for "one hundred dollar").

    Matching words take the ASR times; runs of unmatched script words share the gap between the
    surrounding anchors in proportion to their length. Fails loudly if the audio does not match the script.
    """
    words = script.split()
    a, b = [_key(w) for w in words], [_key(w["word"]) for w in asr]
    times: list[tuple[float, float] | None] = [None] * len(words)
    matched = 0
    for block in difflib.SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks():
        for k in range(block.size):
            times[block.a + k] = (asr[block.b + k]["start"], asr[block.b + k]["end"])
            matched += 1
    if matched < 0.5 * len(words):
        raise ValueError(f"alignment failed: only {matched}/{len(words)} script words found in the audio")
    i = 0
    while i < len(words):
        if times[i] is not None:
            i += 1
            continue
        j = i
        while j < len(words) and times[j] is None:
            j += 1
        t0 = times[i - 1][1] if i else 0.0
        t1 = times[j][0] if j < len(words) else total_s
        weights = [len(w) + 1 for w in words[i:j]]
        acc = 0.0
        for k, wt in enumerate(weights):
            start = t0 + (t1 - t0) * acc / sum(weights)
            acc += wt
            times[i + k] = (start, t0 + (t1 - t0) * acc / sum(weights))
        i = j
    return [{"word": w, "start": round(t[0], 3), "end": round(t[1], 3)} for w, t in zip(words, times)]
