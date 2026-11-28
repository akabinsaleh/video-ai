"""Speech to text with faster-whisper, with word-level timestamps.

Subtitles and every quoted line in the dashboard come from these words. Nothing downstream is allowed to
write dialogue of its own.
"""
from __future__ import annotations

import gc
import importlib.util
import logging
import os
import re
import wave
from pathlib import Path
from typing import Callable

import numpy as np

from ..core import config, gpu, media

log = logging.getLogger("lvi.transcribe")

SENTENCE_END = re.compile(r"[.!?…؟۔。！？]+[\"'”’)\]]*$")
MAX_SENTENCE_WORDS = 45
PAUSE_SPLIT = 1.1  # seconds of silence that always ends a sentence
MIN_FREE_VRAM_MB = 2600  # large-v3-turbo in int8_float16 needs roughly 2 GB

_model = None
_model_key: tuple | None = None
_dll_dirs_added = False


def _add_cuda_dll_dirs() -> None:
    """Make the pip-installed cuBLAS / cuDNN DLLs visible to ctranslate2 on Windows."""
    global _dll_dirs_added
    if _dll_dirs_added or os.name != "nt":
        return
    _dll_dirs_added = True
    for pkg in ("nvidia.cublas", "nvidia.cudnn", "nvidia.cuda_nvrtc"):
        try:
            spec = importlib.util.find_spec(pkg)
        except (ImportError, ValueError):
            spec = None
        for loc in (spec.submodule_search_locations if spec and spec.submodule_search_locations else []):
            bin_dir = Path(loc) / "bin"
            if bin_dir.is_dir():
                os.environ["PATH"] = str(bin_dir) + os.pathsep + os.environ.get("PATH", "")
                try:
                    os.add_dll_directory(str(bin_dir))
                except OSError:
                    pass


@gpu.on_release
def release() -> None:
    global _model, _model_key
    if _model is not None:
        _model = None
        _model_key = None
        gc.collect()


def _load(name: str, device: str):
    global _model, _model_key
    from faster_whisper import WhisperModel

    compute = "int8_float16" if device == "cuda" else "int8"
    key = (name, device, compute)
    if _model is None or _model_key != key:
        release()
        _model = WhisperModel(name, device=device, compute_type=compute,
                              download_root=str(config.MODELS_DIR / "whisper"))
        _model_key = key
    return _model


def extract_audio(source: Path, wav: Path) -> None:
    media.run([config.FFMPEG, "-y", "-loglevel", "error", "-i", str(source), "-vn", "-ac", "1", "-ar", "16000",
               "-c:a", "pcm_s16le", str(wav)])


def _load_wav(wav: Path) -> np.ndarray:
    """The 16 kHz mono WAV as float32 samples. Passing samples to Whisper avoids its PyAV-based file
    decoder, which breaks across PyAV versions; FFmpeg already did the decoding."""
    with wave.open(str(wav), "rb") as wf:
        raw = wf.readframes(wf.getnframes())
    return np.frombuffer(raw, np.int16).astype(np.float32) / 32768.0


def _devices(preference: str) -> list[str]:
    if preference == "cpu":
        return ["cpu"]
    _add_cuda_dll_dirs()
    try:
        import ctranslate2
        has_cuda = ctranslate2.get_cuda_device_count() > 0
    except Exception:  # noqa: BLE001
        has_cuda = False
    if preference == "cuda":
        return ["cuda", "cpu"]
    if not has_cuda:
        return ["cpu"]
    # Auto: only use the GPU when it has room. If a game or another model is holding the VRAM,
    # loading Whisper there would fail or starve that program, so the CPU is used instead.
    v = gpu.vram()
    if v is not None and v["free_mb"] < MIN_FREE_VRAM_MB:
        log.warning("Only %d MiB of VRAM free; transcribing on the CPU", v["free_mb"])
        return ["cpu"]
    return ["cuda", "cpu"]


def transcribe(wav: Path, duration: float, settings: dict,
               on_progress: Callable[[float, str], None]) -> tuple[list[dict], str, str]:
    """Return (words, language, device). Each word is {"w": text, "s": start, "e": end}."""
    name = settings.get("whisper_model") or "large-v3-turbo"
    last_error: Exception | None = None
    audio = _load_wav(wav)
    for device in _devices(settings.get("whisper_device") or "auto"):
        try:
            on_progress(0.0, f"Loading Whisper {name} on {'GPU' if device == 'cuda' else 'CPU'}")
            model = _load(name, device)
            segments, info = model.transcribe(
                audio, word_timestamps=True, vad_filter=True,
                vad_parameters={"min_silence_duration_ms": 500},
                beam_size=5, condition_on_previous_text=False)
            words: list[dict] = []
            for seg in segments:
                for w in seg.words or []:
                    text = w.word.strip()
                    if text:
                        words.append({"w": text, "s": round(float(w.start), 3), "e": round(float(w.end), 3)})
                on_progress(min(0.99, seg.end / duration) if duration else 0.5,
                            f"Transcribing speech ({media.timecode(seg.end)} of {media.timecode(duration)})")
            return _clean(words), info.language or "en", device
        except Exception as exc:  # noqa: BLE001 - GPU runtime problems surface as RuntimeError at decode time
            last_error = exc
            release()
            if device == "cuda":
                log.warning("Whisper on GPU failed (%s); retrying on CPU", exc)
                continue
            raise
    raise RuntimeError(f"Transcription failed: {last_error}")


def _clean(words: list[dict]) -> list[dict]:
    """Fix timestamp glitches: zero-length words and words that overlap the next one."""
    out: list[dict] = []
    for w in words:
        if w["e"] <= w["s"]:
            w["e"] = w["s"] + 0.08
        if out and w["s"] < out[-1]["e"]:
            mid = (out[-1]["e"] + w["s"]) / 2
            if mid > out[-1]["s"]:
                out[-1]["e"] = round(mid, 3)
            w["s"] = round(max(w["s"], out[-1]["e"]), 3)
            if w["e"] <= w["s"]:
                w["e"] = round(w["s"] + 0.08, 3)
        out.append(w)
    return out


def to_sentences(words: list[dict]) -> list[dict]:
    """Group words into sentences using punctuation and pauses. Sentences are the unit for clip boundaries."""
    sentences: list[dict] = []
    current: list[dict] = []

    def flush() -> None:
        if current:
            sentences.append({
                "idx": len(sentences), "start": current[0]["s"], "end": current[-1]["e"],
                "text": " ".join(w["w"] for w in current), "words": list(current),
            })
            current.clear()

    for i, w in enumerate(words):
        current.append(w)
        nxt = words[i + 1] if i + 1 < len(words) else None
        gap = (nxt["s"] - w["e"]) if nxt else 0.0
        ends = bool(SENTENCE_END.search(w["w"]))
        soft = w["w"].endswith((",", ";", ":", "،", "؛")) and len(current) >= MAX_SENTENCE_WORDS * 0.6
        if nxt is None or ends or gap >= PAUSE_SPLIT or soft or len(current) >= MAX_SENTENCE_WORDS:
            flush()
    flush()
    return sentences
