"""Synthesize the offer scripts and caller lines, align the offers to word timings, check every term span
exists in the timings (fail loudly if not), then rebuild the cases on the real timings.

    python -m heardbench.make_audio        # needs OPENAI_API_KEY
"""
from __future__ import annotations

import json

from openai import OpenAI

from . import build_cases
from .audio import CALLER_DIR, OFFER_DIR, align_script, asr_words, caller_clip_path, duration_s, pcm_to_wav, tts
from .config import TERMS, facts_of, load_config, load_offers, load_yaml
from .timings import term_spans


def caller_texts() -> list[str]:
    lines = load_yaml("caller_lines.yaml")
    texts = {q["text"] for q in load_yaml("side_questions.yaml")}
    texts |= {lines[k] for k in ("immediate_yes", "delayed_yes", "affirm", "decline", "decline_followup", "nudge")}
    for offer in load_offers().values():
        fmt = {"ref_spoken": " ".join(offer["booking_ref"])}
        texts |= {lines["opening"].format(**fmt), lines["info"].format(**fmt)}
    return sorted(texts)


def main() -> None:
    cfg = load_config()
    client = OpenAI()
    OFFER_DIR.mkdir(parents=True, exist_ok=True)
    CALLER_DIR.mkdir(parents=True, exist_ok=True)
    for offer in load_offers().values():
        wav_path = OFFER_DIR / f"{offer['offer_id']}.wav"
        if not wav_path.exists():
            wav_path.write_bytes(pcm_to_wav(tts(client, cfg, offer["script"], cfg["tts"]["voice_agent"])))
        from .audio import wav_to_pcm
        pcm = wav_to_pcm(wav_path)
        words = align_script(offer["script"], asr_words(client, cfg, pcm), duration_s(pcm))
        spans = term_spans(words, facts_of(offer))
        missing = [t for t in TERMS if t not in spans]
        if missing:
            raise SystemExit(f"{offer['offer_id']}: term span(s) {missing} not found in the word timings")
        (OFFER_DIR / f"{offer['offer_id']}.words.json").write_text(json.dumps(words, indent=1))
        print(f"offer {offer['offer_id']}: {duration_s(pcm):.1f}s, " +
              ", ".join(f"{t} {spans[t]['start']:.2f}-{spans[t]['end']:.2f}s" for t in TERMS))
    texts = caller_texts()
    for text in texts:
        path = caller_clip_path(text)
        if not path.exists():
            path.write_bytes(pcm_to_wav(tts(client, cfg, text, cfg["tts"]["voice_caller"])))
    print(f"{len(texts)} caller clips in {CALLER_DIR}")
    build_cases.main()


if __name__ == "__main__":
    main()
