"""Audio helpers: PCM/WAV, OpenAI TTS and word-level alignment. All audio is 24 kHz 16-bit mono PCM."""
from __future__ import annotations

import difflib
import hashlib
import io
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


def tts(client, cfg: dict, text: str, voice: str) -> bytes:
    """Synthesize `text` and return raw PCM."""
    response = client.audio.speech.create(model=cfg["tts"]["model"], voice=voice, input=text, response_format="pcm")
    return response.content


def asr_words(client, cfg: dict, pcm: bytes) -> list[dict]:
    """Word timestamps for audio that actually exists: [{"word", "start", "end"}]."""
    result = client.audio.transcriptions.create(
        model=cfg["asr"]["model"], file=("turn.wav", pcm_to_wav(pcm), "audio/wav"),
        response_format="verbose_json", timestamp_granularities=["word"])
    return [{"word": w.word.strip(), "start": float(w.start), "end": float(w.end)} for w in (result.words or [])]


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
