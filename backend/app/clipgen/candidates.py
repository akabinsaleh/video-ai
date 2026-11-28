"""The two language-model passes of clip selection.

propose(): reads the ENTIRE timeline (transcript sentences interleaved with what the vision model saw),
           section by section, and nominates standalone moments. It refers to sentences by number, so it
           cannot produce a timestamp that does not exist.
judge():   re-reads each surviving candidate in full with surrounding context, may move its boundaries
           to a better hook or ending, scores it on nine criteria, and writes the posting metadata.

Neither pass is trusted blindly. ranking.py verifies every quote against the transcript and computes the
final score.
"""
from __future__ import annotations

import copy
import logging
import math
from typing import Callable

from ..core import config, media, ollama

log = logging.getLogger("lvi.candidates")

LANG_NAMES = {"en": "English", "ar": "Arabic", "fr": "French", "es": "Spanish", "de": "German", "tr": "Turkish",
              "ur": "Urdu", "fa": "Persian", "hi": "Hindi", "id": "Indonesian", "pt": "Portuguese", "it": "Italian",
              "ru": "Russian", "ja": "Japanese", "ko": "Korean", "zh": "Chinese", "nl": "Dutch"}

PROPOSE_SCHEMA = {
    "type": "object",
    "properties": {
        "section_summary": {"type": "string"},
        "moments": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "start_sentence": {"type": "integer"},
                    "end_sentence": {"type": "integer"},
                    "category": {"type": "string", "enum": config.CATEGORIES},
                    "quote": {"type": "string"},
                    "why": {"type": "string"},
                    "strength": {"type": "integer"},
                },
                "required": ["start_sentence", "end_sentence", "category", "quote", "why", "strength"],
            },
        },
    },
    "required": ["section_summary", "moments"],
}

PROPOSE_SYSTEM = """You find moments in a long video that would work as standalone short clips.
You are shown one section of the video's timeline:
- Transcript sentences. Each starts with its sentence number, for example "S12: ...".
- Marker lines such as "--- time 02:30 ---". They show the time in the video and come every 30 seconds.
- VISUAL notes written by a vision model that looked at frames from that part of the video.

Rules:
- Use only what is in the timeline. Never invent dialogue, events or context.
- A moment must make sense to someone who has not seen the rest of the video. It needs its own setup, a payoff, and a natural ending.
- start_sentence and end_sentence are sentence numbers (the number after S). They are never times or seconds.
- start_sentence is the sentence that sets the moment up, including context a new viewer needs. end_sentence is the sentence that completes the thought, punchline, answer or reaction.
- Ideal length is 30-60 seconds, which is the distance between two or three time markers. Choose the tightest range that still makes sense. Go up to 180 seconds only for one continuous story that cannot be shortened.
- quote is the single most compelling line, copied word for word from one sentence inside the moment.
- why names the specific thing said or seen that makes it work. Mention the VISUAL notes when they matter.
- strength is 0-10. Ordinary talk is 3-5. Use 8 or more only for moments that are clearly outstanding.
- Good moments: a complete story, a joke that lands, an unexpected event, a strong emotional reaction, a heated disagreement, a clear and useful explanation, a visually striking event.
- If this section has no strong standalone moment, return an empty moments list. Never pad.
- section_summary is one sentence about what this section covers."""

JUDGE_SCHEMA = {
    "type": "object",
    "properties": {
        "start_sentence": {"type": "integer"},
        "end_sentence": {"type": "integer"},
        "standalone": {"type": "boolean"},
        "category": {"type": "string", "enum": config.CATEGORIES},
        "scores": {
            "type": "object",
            "properties": {k: {"type": "integer"} for k in config.CRITERIA},
            "required": list(config.CRITERIA),
        },
        "reason": {"type": "string"},
        "visual_evidence": {"type": "string"},
        "title": {"type": "string"},
        "description": {"type": "string"},
        "hashtags": {"type": "array", "items": {"type": "string"}},
        "keywords": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["start_sentence", "end_sentence", "standalone", "category", "scores", "reason",
                 "visual_evidence", "title", "description", "hashtags", "keywords"],
}

JUDGE_SYSTEM = """You are the final judge in a video clipping pipeline.
You are given one candidate clip: its transcript as numbered sentences ("S12: ..."), a few CONTEXT sentences before and after it that are not part of the clip, marker lines that show the time in the video every 30 seconds, and VISUAL notes from a vision model.

Rules:
- Judge only from the material given. Never invent dialogue, events or claims.
- You may move the boundaries. start_sentence and end_sentence are sentence numbers (the number after S), never times. Choose them from the sentences shown (clip or context) so the clip opens on a strong first line with the setup a new viewer needs, and ends on a completed thought. Do not end mid-idea. Ideal length is 30-60 seconds, allowed range 15-180 seconds. If the clip is already well cut, return its current first and last sentence numbers.
- standalone is true only if a viewer who has not seen the rest of the video would follow it.
- scores are integers 0-10. Be strict: 5 is average, 8 or more is rare.
    hook          how strongly the first line makes someone keep watching
    entertainment how enjoyable it is to watch
    standalone    how well it works with no outside context
    emotion       emotional impact
    information   how interesting or useful the information is
    humor         how funny it is (0 if not meant to be funny)
    surprise      how unexpected it is
    visual        visual quality and interest, judged from the VISUAL notes
    shareability  how likely someone is to send it to a friend
- reason: one or two sentences naming the specific thing said or seen that makes this clip work.
- visual_evidence: what the VISUAL notes show that supports this clip, or "none".
- keywords: 3 to 6 single words copied exactly from the clip transcript that carry its meaning.
- title, description and hashtags are for posting the clip. Write them in LANGUAGE. They must describe what really happens in the clip. No clickbait about things that are not in it. title is at most 70 characters. description is one or two sentences. hashtags: 4 to 7, each starting with #."""


MARKER_EVERY = 30.0   # seconds between time markers in the timeline


def timeline_lines(units: list[dict], chunks: list[dict], lo: int, hi: int, mark_context: set[int] | None = None) -> str:
    """Render sentences lo..hi with the VISUAL note of each section placed where that section begins.

    Sentence lines carry only their number ("S12: ..."). Time is shown on separate marker lines. When
    each sentence line also had a timestamp, the model sometimes answered with seconds instead of
    sentence numbers."""
    lines: list[str] = []
    shown: set[int] = set()
    marker = -1
    for u in units[lo:hi + 1]:
        slot = int(u["start"] // MARKER_EVERY)
        if slot != marker:
            marker = slot
            lines.append(f"--- time {media.timecode(slot * MARKER_EVERY)} ---")
        for c in chunks:
            if c["idx"] in shown or c["end"] <= u["start"] or c["start"] > u["end"]:
                continue
            shown.add(c["idx"])
            lines.append("   " + visual_note(c))
        tag = "CONTEXT " if mark_context and u["idx"] in mark_context else ""
        lines.append(f"{tag}S{u['idx']}: {u['text']}")
    return "\n".join(lines)


def _bounded(schema: dict, lo: int, hi: int) -> dict:
    """Copy of a schema whose sentence-number fields can only take values lo..hi. Ollama enforces this
    while generating, so the model cannot return a sentence number that was not shown to it."""
    schema = copy.deepcopy(schema)
    target = schema["properties"]["moments"]["items"] if "moments" in schema["properties"] else schema
    for key in ("start_sentence", "end_sentence"):
        target["properties"][key].update({"minimum": lo, "maximum": hi})
    return schema


def visual_note(c: dict) -> str:
    v = c.get("visual") or {}
    s = c.get("signals") or {}
    parts = [f"VISUAL {media.timecode(c['start'])}-{media.timecode(c['end'])}: {v.get('summary') or 'unclear'}"]
    if v.get("emotion") and v["emotion"] not in ("none", "neutral"):
        parts.append(f"emotion: {v['emotion']}")
    if v.get("events"):
        parts.append("events: " + "; ".join(v["events"]))
    if v.get("on_screen_text"):
        parts.append(f"text on screen: {v['on_screen_text']}")
    parts.append(f"interest {v.get('visual_interest', 0)}/10")
    if s.get("loudness_peak_z", 0) >= 1.8:
        parts.append("loud audio peak")
    if s.get("cuts", 0) >= 3:
        parts.append("fast cutting")
    return " | ".join(parts)


def _windows(units: list[dict], chunks: list[dict], budget: int, overlap: int = 3) -> list[tuple[int, int]]:
    """Split units into consecutive windows of about `budget` prompt characters, overlapping slightly.
    The VISUAL notes are counted too, so a quiet stretch with many notes cannot overflow the context."""
    costs = [len(u["text"]) + 14 for u in units]
    k = 0
    for c in chunks:                      # each note is printed before the first sentence it overlaps
        while k < len(units) - 1 and units[k]["end"] < c["start"]:
            k += 1
        if units:
            costs[k] += len(visual_note(c)) + 4
    for i, u in enumerate(units):         # time marker lines
        if i == 0 or int(u["start"] // MARKER_EVERY) != int(units[i - 1]["start"] // MARKER_EVERY):
            costs[i] += 20
    out: list[tuple[int, int]] = []
    i, n = 0, len(units)
    while i < n:
        size, j = 0, i
        while j < n and (size < budget or j == i):
            size += costs[j]
            j += 1
        out.append((i, j - 1))
        if j >= n:
            break
        i = max(i + 1, j - overlap)
    return out


def propose(project: dict, units: list[dict], chunks: list[dict], model: str, target: int,
            on_progress: Callable[[float, str], None]) -> list[dict]:
    """Nominate moments from every part of the video. Returns raw proposals (unverified)."""
    rtl = (project.get("language") or "en") in ("ar", "fa", "ur", "he")
    # Sized for config.OLLAMA_NUM_CTX: instructions (~450 tokens) + section + reply must fit in 4096.
    windows = _windows(units, chunks, 4600 if rtl else 7200)
    per_window = max(3, min(6, math.ceil(target * 2.2 / max(1, len(windows)))))
    summaries: list[str] = []
    proposals: list[dict] = []
    queue = list(windows)
    n = -1
    while queue:
        lo, hi = queue.pop(0)
        n += 1
        earlier = " ".join(summaries[-4:]) or "This is the start of the video."
        user = (f"Video title: {project.get('title') or 'Unknown'}\n"
                f"Channel: {project.get('channel') or 'Unknown'}\n"
                f"Total length: {media.timecode(project.get('duration') or 0)}\n"
                f"Earlier in the video: {earlier}\n\n"
                f"TIMELINE SECTION {media.timecode(units[lo]['start'])}-{media.timecode(units[hi]['end'])}. "
                f"Sentence numbers in this section run from S{lo} to S{hi}.\n"
                f"{timeline_lines(units, chunks, lo, hi)}\n\n"
                f"Return up to {per_window} moments from this section, strongest first. "
                f"start_sentence and end_sentence must be sentence numbers between {lo} and {hi}.")
        try:
            result = ollama.chat_json(model, PROPOSE_SYSTEM, user, _bounded(PROPOSE_SCHEMA, lo, hi),
                                      temperature=0.2, num_predict=800, retries=1)
        except ollama.OllamaError as exc:
            # Too much text for the model's context (dense or non-Latin speech): halve the section and retry.
            if hi > lo:
                mid = (lo + hi) // 2
                queue[:0] = [(lo, mid), (mid + 1, hi)]
                windows = windows + [(lo, hi)]        # keeps the progress total honest
                log.warning("section S%d-S%d was too large for the model (%s); split in two", lo, hi, exc)
                continue
            log.error("sentence S%d could not be read by the model and is skipped: %s", lo, exc)
            continue
        if result.get("section_summary"):
            summaries.append(str(result["section_summary"]).strip()[:240])
        for m in result.get("moments") or []:
            if isinstance(m, dict):
                proposals.append({**m, "window": (lo, hi)})
                log.info("nominated S%s-S%s strength %s: %r", m.get("start_sentence"), m.get("end_sentence"),
                         m.get("strength"), str(m.get("quote"))[:120])
        on_progress(min(0.99, (n + 1) / len(windows)),
                    f"Finding the strongest moments: part {n + 1} of {len(windows)} ({len(proposals)} candidates so far)")
    return proposals


def judge(project: dict, units: list[dict], chunks: list[dict], cand: dict, model: str) -> dict:
    """Second opinion on one candidate, with context. Returns the raw judge output."""
    lo, hi = cand["start_unit"], cand["end_unit"]
    ctx_lo, ctx_hi = max(0, lo - 3), min(len(units) - 1, hi + 3)
    context = {u["idx"] for u in units[ctx_lo:ctx_hi + 1] if u["idx"] < lo or u["idx"] > hi}
    language = LANG_NAMES.get(project.get("language") or "en", "the language spoken in the video")
    duration = units[hi]["end"] - units[lo]["start"]
    user = (f"Video title: {project.get('title') or 'Unknown'}\n"
            f"Channel: {project.get('channel') or 'Unknown'}\n"
            f"Candidate clip: S{lo} to S{hi}, {duration:.0f} seconds, "
            f"{media.timecode(units[lo]['start'])}-{media.timecode(units[hi]['end'])}.\n"
            f"Why it was nominated: {cand.get('why') or 'not stated'}\n\n"
            f"{timeline_lines(units, chunks, ctx_lo, ctx_hi, context)}")
    system = JUDGE_SYSTEM.replace("LANGUAGE", language)
    return ollama.chat_json(model, system, user, _bounded(JUDGE_SCHEMA, ctx_lo, ctx_hi), temperature=0.2,
                            num_predict=700)
