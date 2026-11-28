"""Candidate-ranking engine. Everything here is deterministic.

The language model nominates and judges; this module decides what is kept:
  - every quote must be found word for word in the transcript, otherwise the candidate is dropped
  - boundaries are snapped to sentence starts and ends, in the silence between words
  - the final 0-100 score blends the judge's nine criteria with measured audio and visual signals
  - overlapping and repetitive candidates are removed
  - candidates under the quality threshold are never promoted to fill the list
"""
from __future__ import annotations

import difflib
import logging
import re
import unicodedata

from ..core import config

log = logging.getLogger("lvi.ranking")

SYNTHETIC_TEXT = "(no speech)"
SOFT_MAX = 90.0   # seconds; a nominated range longer than this is tightened around its quote
_ARABIC_MARKS = re.compile(r"[ؐ-ًؚ-ٰٟۖ-ۭـ]")
_NON_WORD = re.compile(r"[^\w\s]", re.UNICODE)


def normalize(text: str) -> str:
    """Lower-case, strip punctuation and Arabic diacritics, collapse whitespace."""
    text = unicodedata.normalize("NFKC", text or "").lower()
    text = _ARABIC_MARKS.sub("", text)
    text = text.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ى", "ي").replace("ة", "ه")
    text = _NON_WORD.sub(" ", text).replace("_", " ")
    return " ".join(text.split())


def is_rtl(language: str | None, sample: str = "") -> bool:
    if (language or "") in ("ar", "fa", "ur", "he"):
        return True
    letters = [ch for ch in sample if ch.isalpha()]
    if not letters:
        return False
    return sum(1 for ch in letters if "֐" <= ch <= "ࣿ") / len(letters) > 0.5


# ---- units ------------------------------------------------------------------------------------

def build_units(sentences: list[dict], duration: float, gap: float = 8.0, piece: float = 20.0) -> list[dict]:
    """Sentences plus synthetic "(no speech)" units for silent stretches, so purely visual moments
    can be selected too. Units are what the language model refers to by number."""
    units: list[dict] = []

    def silent(a: float, b: float) -> None:
        n = max(1, round((b - a) / piece))
        step = (b - a) / n
        for k in range(n):
            units.append({"start": a + k * step, "end": a + (k + 1) * step, "text": SYNTHETIC_TEXT,
                          "words": [], "synthetic": True})

    cursor = 0.0
    for s in sentences:
        if s["start"] - cursor >= gap:
            silent(cursor, s["start"])
        units.append({"start": s["start"], "end": s["end"], "text": s["text"], "words": s["words"],
                      "synthetic": False})
        cursor = s["end"]
    if duration - cursor >= gap:
        silent(cursor, duration)
    for i, u in enumerate(units):
        u["idx"] = i
    return units


# ---- verification -----------------------------------------------------------------------------

def _find_quote(quote: str, units: list[dict], lo: int, hi: int) -> tuple[int, bool] | None:
    """Locate `quote` in units lo..hi. Returns (unit index, exact). Exact means the normalised quote is a
    substring of the transcript; otherwise at least 70% of it matches one continuous stretch."""
    nq = normalize(quote)
    if len(nq) < 6:
        return None
    lo, hi = max(0, lo), min(len(units) - 1, hi)
    if lo > hi:
        return None
    texts = {i: normalize(units[i]["text"]) for i in range(lo, hi + 1)}
    for i in range(lo, hi + 1):
        if nq in texts[i]:
            return i, True
    for i in range(lo, hi):                       # a quote may run across a sentence break
        if nq in texts[i] + " " + texts[i + 1]:
            return i, True
    need = max(18, int(len(nq) * 0.7))
    if len(nq) >= need:
        for i in range(lo, hi + 1):
            joined = texts[i] + (" " + texts[i + 1] if i < hi else "")
            m = difflib.SequenceMatcher(None, nq, joined, autojunk=False).find_longest_match(0, len(nq), 0, len(joined))
            if m.size >= need:
                return (i if m.b < len(texts[i]) else i + 1), False
    return None


def _shrink(units: list[dict], lo: int, hi: int, anchor: int, limit: float) -> tuple[int, int]:
    """Drop sentences from whichever side is farther from the anchor until the range fits `limit` seconds."""
    while units[hi]["end"] - units[lo]["start"] > limit and hi > lo:
        if anchor - lo >= hi - anchor and lo < anchor:
            lo += 1
        elif hi > anchor:
            hi -= 1
        else:
            lo += 1
    return lo, hi


def strip_silence(units: list[dict], lo: int, hi: int, anchor: int) -> tuple[int, int]:
    """Drop "(no speech)" stretches from the edges of a spoken clip, so it opens on its first line and
    ends on its last. Purely visual clips have no spoken anchor and are left alone."""
    if units[anchor]["synthetic"]:
        return lo, hi
    while lo < anchor and units[lo]["synthetic"]:
        lo += 1
    while hi > anchor and units[hi]["synthetic"]:
        hi -= 1
    return lo, hi


def _range_from_seconds(units: list[dict], a: float, b: float) -> tuple[int, int] | None:
    """The sentences between `a` and `b` seconds, for when the model wrote times instead of sentence numbers."""
    idx = [u["idx"] for u in units if a <= (u["start"] + u["end"]) / 2 <= b]
    return (idx[0], idx[-1]) if idx else None


def verify(proposals: list[dict], units: list[dict]) -> tuple[list[dict], dict]:
    """Turn raw nominations into trusted candidates.

    The quote is the anchor of trust: it must exist in the transcript, otherwise the nomination is dropped
    as fabricated. The sentence range is treated as a hint. Small models sometimes write times where
    sentence numbers belong, so a range that does not contain its own quote, or that sprawls far past the
    preferred length, is rebuilt around the quote."""
    kept: list[dict] = []
    stats = {"proposed": len(proposals), "bad_range": 0, "quote_not_found": 0, "repaired": 0}
    n = len(units)

    def dur(a: int, b: int) -> float:
        return units[b]["end"] - units[a]["start"]

    for p in proposals:
        w_lo, w_hi = p.get("window") or (0, n - 1)
        try:
            lo, hi = sorted((int(p["start_sentence"]), int(p["end_sentence"])))
        except (KeyError, TypeError, ValueError):
            lo, hi = -1, -1
        valid = 0 <= lo <= hi < n
        raw_quote = str(p.get("quote") or "").strip().strip('"“”')
        found = (_find_quote(raw_quote, units, lo, hi) if valid else None) or _find_quote(raw_quote, units, w_lo, w_hi)

        if found is None:
            # No quote to trust. Only a purely visual (no speech) stretch may pass without one.
            if valid and all(u["synthetic"] for u in units[lo:hi + 1]) and dur(lo, hi) <= SOFT_MAX:
                anchor, quote = (lo + hi) // 2, ""
            else:
                key = "quote_not_found" if raw_quote else "bad_range"
                stats[key] += 1
                log.info("dropped nomination S%s-S%s: quote not in transcript: %r", lo, hi, raw_quote[:160])
                continue
        else:
            anchor, exact = found
            quote = raw_quote if exact else units[anchor]["text"]
            if not (valid and lo <= anchor <= hi and dur(lo, hi) <= SOFT_MAX):
                alt = _range_from_seconds(units, lo, hi) if lo >= 0 else None
                if alt and alt[0] <= anchor <= alt[1] and dur(*alt) <= SOFT_MAX:
                    new = alt                                           # the numbers were seconds
                elif valid and lo <= anchor <= hi:
                    new = _shrink(units, lo, hi, anchor, config.CLIP_TARGET_MAX)   # right place, far too long
                else:
                    new = (anchor, anchor)                              # rebuild around the quote
                log.info("repaired nomination S%s-S%s -> S%s-S%s around quote at S%s", lo, hi, new[0], new[1], anchor)
                lo, hi = new
                stats["repaired"] += 1
        # Grow short nominations towards the preferred length; the judge may trim them again.
        lo, hi = strip_silence(units, lo, hi, anchor)
        lo, hi = fit(units, lo, hi, anchor, grow_to=config.CLIP_TARGET_MIN)
        try:
            strength = max(0, min(10, int(p.get("strength", 0))))
        except (TypeError, ValueError):
            strength = 0
        category = p.get("category") if p.get("category") in config.CATEGORIES else "other"
        kept.append({"start_unit": lo, "end_unit": hi, "anchor": anchor, "quote": quote,
                     "category": category, "why": str(p.get("why") or "").strip()[:400], "strength": strength})
    return kept, stats


def fit(units: list[dict], lo: int, hi: int, anchor: int, grow_to: float | None = None) -> tuple[int, int]:
    """Grow or shrink a sentence range into the allowed clip length, never dropping the anchor.

    Below the hard floor, neighbouring sentences are always added. Between the floor and `grow_to`
    (the preferred length), only sentences that follow on without a pause are added, setup first,
    so a short nomination gains its context instead of becoming a 15-second fragment."""
    n = len(units)
    floor = config.CLIP_MIN + 3
    goal = max(floor, grow_to or floor)

    def dur(a: int, b: int) -> float:
        return units[b]["end"] - units[a]["start"]

    before_next = True
    while dur(lo, hi) < goal and (lo > 0 or hi < n - 1):
        gap_before = units[lo]["start"] - units[lo - 1]["end"] if lo > 0 else 1e9
        gap_after = units[hi + 1]["start"] - units[hi]["end"] if hi < n - 1 else 1e9
        past_floor = dur(lo, hi) >= floor
        if past_floor or not units[anchor]["synthetic"]:
            # A spoken clip is extended with speech, not with silent filler.
            if lo > 0 and units[lo - 1]["synthetic"]:
                gap_before = 1e9
            if hi < n - 1 and units[hi + 1]["synthetic"]:
                gap_after = 1e9
        if past_floor:
            if min(gap_before, gap_after) > 1.2:      # optional growth: continuous speech only
                break
        elif min(gap_before, gap_after) > 6.0 and dur(lo, hi) >= config.CLIP_MIN:
            break
        if gap_before <= 0.8 and gap_after <= 0.8:
            take_before, before_next = before_next, not before_next   # both flow on: alternate, setup first
        else:
            take_before = gap_before < gap_after
        new_lo, new_hi = (lo - 1, hi) if take_before else (lo, hi + 1)
        if past_floor and dur(new_lo, new_hi) > config.CLIP_TARGET_MAX:
            break
        lo, hi = new_lo, new_hi
    return _shrink(units, lo, hi, anchor, config.CLIP_MAX)


def bounds(units: list[dict], lo: int, hi: int, duration: float) -> tuple[float, float]:
    """Exact cut points: just before the first word and just after the last, inside the silence."""
    first = units[lo]["words"][0]["s"] if units[lo]["words"] else units[lo]["start"]
    last = units[hi]["words"][-1]["e"] if units[hi]["words"] else units[hi]["end"]
    prev_end = units[lo - 1]["end"] if lo > 0 else 0.0
    next_start = units[hi + 1]["start"] if hi < len(units) - 1 else duration

    gap = max(0.0, first - prev_end)
    start = prev_end + gap / 2 if gap < 0.2 else max(first - 0.30, prev_end + 0.08)
    gap = max(0.0, next_start - last)
    end = last + gap / 2 if gap < 0.3 else min(last + 0.45, next_start - 0.08)
    return round(max(0.0, start), 3), round(min(duration, end), 3)


def dedupe_ranges(cands: list[dict], units: list[dict], key: str, limit: float = 0.5) -> list[dict]:
    """Drop candidates that cover mostly the same sentences as a stronger one."""
    kept: list[dict] = []
    for c in sorted(cands, key=lambda x: x[key], reverse=True):
        a0, a1 = units[c["start_unit"]]["start"], units[c["end_unit"]]["end"]
        clash = False
        for k in kept:
            b0, b1 = units[k["start_unit"]]["start"], units[k["end_unit"]]["end"]
            inter = max(0.0, min(a1, b1) - max(a0, b0))
            if inter / max(1e-6, min(a1 - a0, b1 - b0)) > limit:
                clash = True
                break
        if not clash:
            kept.append(c)
    return kept


# ---- measurement and scoring ------------------------------------------------------------------

def measure(start: float, end: float, chunks: list[dict], units: list[dict], lo: int, hi: int) -> dict:
    """Measured evidence for a time range: what the vision model saw and what the audio did."""
    total = weighted = 0.0
    peak_z, cuts = -9.0, 0
    seen: list[dict] = []
    for c in chunks:
        overlap = min(end, c["end"]) - max(start, c["start"])
        if overlap <= 0:
            continue
        v, s = c.get("visual") or {}, c.get("signals") or {}
        total += overlap
        weighted += overlap * float(v.get("visual_interest") or 0)
        peak_z = max(peak_z, float(s.get("loudness_peak_z") or 0))
        cuts += int(s.get("cuts") or 0)
        seen.append({"start": c["start"], "end": c["end"], "summary": v.get("summary") or "",
                     "emotion": v.get("emotion") or "none", "events": v.get("events") or [],
                     "interest": int(v.get("visual_interest") or 0),
                     "frame": (c.get("frames") or [{}])[0].get("file")})
    words = sum(len(u["words"]) for u in units[lo:hi + 1])
    length = max(0.1, end - start)
    return {
        "visual_avg": round(weighted / total, 2) if total else 0.0,
        "loudness_peak_z": round(peak_z if peak_z > -9 else 0.0, 2),
        "scene_cuts": cuts,
        "words_per_sec": round(words / length, 2),
        "seen": seen,
    }


def _duration_fit(length: float) -> float:
    if config.CLIP_TARGET_MIN - 5 <= length <= config.CLIP_TARGET_MAX + 5:
        return 100.0
    if length < config.CLIP_TARGET_MIN - 5:
        return max(55.0, 100.0 - (config.CLIP_TARGET_MIN - 5 - length) * 4.0)
    return max(40.0, 100.0 - (length - config.CLIP_TARGET_MAX - 5) * 0.5)


def score(judge_scores: dict, measured: dict, length: float) -> tuple[int, dict, dict, list[str]]:
    """Final 0-100 estimate. Returns (score, criteria 0-10, signal sub-scores 0-100, counted content criteria)."""
    criteria: dict[str, float] = {}
    for key in config.CRITERIA:
        try:
            criteria[key] = max(0.0, min(10.0, float(judge_scores.get(key, 0))))
        except (TypeError, ValueError):
            criteria[key] = 0.0
    # The judge only read notes about the picture; anchor "visual" to what the vision model scored.
    criteria["visual"] = round(0.5 * criteria["visual"] + 0.5 * float(measured.get("visual_avg") or 0), 1)
    counted = sorted(config.CONTENT_CRITERIA, key=lambda k: criteria[k], reverse=True)[:2]
    weighted = (sum(w * criteria[k] for k, w in config.BASE_WEIGHTS.items())
                + config.CONTENT_WEIGHT * sum(criteria[k] for k in counted) / len(counted)) * 10.0

    wps = float(measured.get("words_per_sec") or 0)
    pace = 50.0 if wps == 0 else max(20.0, 100.0 - abs(wps - 2.8) * 28.0)
    signals = {
        "visual": round(float(measured.get("visual_avg") or 0) * 10.0, 1),
        "audio_energy": round(max(0.0, min(100.0, 50.0 + 18.0 * float(measured.get("loudness_peak_z") or 0))), 1),
        "pace": round(pace, 1),
        "duration_fit": round(_duration_fit(length), 1),
    }
    signal = 0.40 * signals["visual"] + 0.20 * signals["audio_energy"] + 0.20 * pace + 0.20 * signals["duration_fit"]
    final = config.JUDGED_SHARE * weighted + (1.0 - config.JUDGED_SHARE) * signal
    return int(round(max(0.0, min(100.0, final)))), criteria, signals, counted


def tokens(text: str) -> set[str]:
    return {t for t in normalize(text).split() if len(t) > 2}


def dedupe_final(cands: list[dict]) -> list[dict]:
    """Remove overlapping clips and clips that say nearly the same thing (e.g. a teaser repeated later)."""
    kept: list[dict] = []
    for c in sorted(cands, key=lambda x: x["score"], reverse=True):
        ta = tokens(c["transcript"])
        clash = False
        for k in kept:
            inter = max(0.0, min(c["end"], k["end"]) - max(c["start"], k["start"]))
            if inter / max(1e-6, min(c["end"] - c["start"], k["end"] - k["start"])) > 0.3:
                clash = True
                break
            tb = tokens(k["transcript"])
            if ta and tb and len(ta & tb) / len(ta | tb) > 0.6:
                clash = True
                break
        if not clash:
            kept.append(c)
    return kept


def clean_keywords(raw: list, words: list[dict], limit: int = 6) -> list[str]:
    """Keep only keywords that are actually spoken in the clip."""
    spoken = {normalize(w["w"]) for w in words}
    out: list[str] = []
    for k in raw or []:
        for part in str(k).split():
            n = normalize(part)
            if n and len(n) > 2 and n in spoken and n not in out:
                out.append(n)
    return out[:limit]


def clean_hashtags(raw: list, limit: int = 7) -> list[str]:
    out: list[str] = []
    for h in raw or []:
        tag = re.sub(r"[^\w]", "", str(h), flags=re.UNICODE)
        if tag and f"#{tag}".lower() not in [x.lower() for x in out]:
            out.append(f"#{tag}")
    return out[:limit]


def select(cands: list[dict], target: int, min_score: int) -> None:
    """Assign rank and status in place. Weak candidates are labelled, never used as filler."""
    ordered = sorted(cands, key=lambda c: c["score"], reverse=True)
    chosen = 0
    for rank, c in enumerate(ordered, start=1):
        c["rank"] = rank
        # "Needs outside context" takes both of the judge's signals: the yes/no answer and a low score.
        needs_context = not c.get("standalone", True) and c["criteria"].get("standalone", 0) < 6
        if c["score"] < min_score or needs_context:
            c["status"] = "weak"
        elif chosen < target:
            c["status"] = "selected"
            chosen += 1
        else:
            c["status"] = "reserve"
