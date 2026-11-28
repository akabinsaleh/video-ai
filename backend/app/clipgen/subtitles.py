"""Animated subtitles as an ASS file, built only from Whisper's word timestamps.

Words are grouped into short phrases. With karaoke on, the word being spoken is coloured as it is said;
keywords stay in an accent colour. Arabic and other right-to-left text is laid out by libass (HarfBuzz +
FriBidi), so shaping and word order are correct.
"""
from __future__ import annotations

import os
from pathlib import Path

from . import ranking

WHITE = "&H00FFFFFF"
ACTIVE = "&H000AD6FF"     # warm yellow (ASS colours are BGR)
KEYWORD = "&H0078F0A0"    # soft green
BLACK = "&H00000000"
RLM = "‏"            # right-to-left mark

PRESETS = {
    # size: fraction of output width (vertical) / height (original); words and chars: phrase limits
    "pop":   {"v_size": 0.082, "h_size": 0.066, "outline": 0.085, "shadow": 0.035, "bold": 1,
              "v_words": 3, "v_chars": 17, "h_words": 6, "h_chars": 34, "upper": True, "border_style": 1},
    "clean": {"v_size": 0.054, "h_size": 0.048, "outline": 0.055, "shadow": 0.0, "bold": 1,
              "v_words": 5, "v_chars": 26, "h_words": 9, "h_chars": 46, "upper": False, "border_style": 1},
    "box":   {"v_size": 0.058, "h_size": 0.050, "outline": 0.22, "shadow": 0.0, "bold": 1,
              "v_words": 4, "v_chars": 22, "h_words": 8, "h_chars": 42, "upper": False, "border_style": 3},
}

PHRASE_END = (".", "!", "?", "…", "؟", "۔", ",", "،", ";", "؛", ":")


def _font(preset: str, rtl: bool) -> str:
    fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    if rtl:
        return "Segoe UI" if (fonts / "segoeuib.ttf").exists() else "Arial"
    if preset == "pop":
        if (fonts / "seguibl.ttf").exists():
            return "Segoe UI Black"
        if (fonts / "ariblk.ttf").exists():
            return "Arial Black"
        return "Arial"
    return "Segoe UI Semibold" if (fonts / "seguisb.ttf").exists() else "Arial"


def _ts(seconds: float) -> str:
    cs = max(0, int(round(seconds * 100)))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _escape(text: str) -> str:
    return text.replace("\\", "").replace("{", "(").replace("}", ")").replace("\n", " ")


def _phrases(words: list[dict], max_words: int, max_chars: int) -> list[list[dict]]:
    """Group words into display phrases, breaking at punctuation, pauses and length limits."""
    out: list[list[dict]] = []
    cur: list[dict] = []
    chars = 0
    for i, w in enumerate(words):
        length = len(w["w"]) + (1 if cur else 0)
        if cur and (len(cur) >= max_words or chars + length > max_chars):
            out.append(cur)
            cur, chars = [], 0
            length = len(w["w"])
        cur.append(w)
        chars += length
        nxt = words[i + 1] if i + 1 < len(words) else None
        pause = nxt is not None and nxt["s"] - w["e"] > 0.55
        if w["w"].endswith(PHRASE_END) and len(cur) >= 2 or pause:
            out.append(cur)
            cur, chars = [], 0
    if cur:
        out.append(cur)
    return out


def words_in_range(sentences: list[dict], start: float, end: float) -> list[dict]:
    """Words whose midpoint falls inside the clip."""
    return [w for s in sentences for w in s["words"] if start <= (w["s"] + w["e"]) / 2 <= end]


def build(words: list[dict], clip_start: float, clip_end: float, width: int, height: int, vertical: bool,
          style: dict, keywords: list[str], language: str | None) -> str | None:
    """Return ASS file text for the clip, or None when there is no speech to subtitle."""
    words = [w for w in words if clip_start <= (w["s"] + w["e"]) / 2 <= clip_end]
    if not words:
        return None
    preset_name = style.get("preset") if style.get("preset") in PRESETS else "pop"
    p = PRESETS[preset_name]
    rtl = ranking.is_rtl(language, " ".join(w["w"] for w in words[:40]))
    scale = max(0.5, min(1.8, float(style.get("font_scale") or 1.0)))
    size = round((width * p["v_size"] if vertical else height * p["h_size"]) * scale)
    outline = max(1.0, round(size * p["outline"], 1))
    shadow = round(size * p["shadow"], 1)
    raw_pos = style.get("position") if vertical else style.get("position_original")
    pos_pct = max(6.0, min(95.0, float(raw_pos) if raw_pos is not None else (72.0 if vertical else 86.0)))
    x, y = width // 2, round(height * pos_pct / 100.0)
    karaoke = bool(style.get("karaoke", True))
    key_set = {ranking.normalize(k) for k in (keywords or [])} if style.get("highlight_keywords", True) else set()
    upper = p["upper"] and not rtl
    box = p["border_style"] == 3
    outline_colour = "&H96000000" if box else BLACK   # semi-transparent box behind the text
    max_words = p["v_words"] if vertical else p["h_words"]
    max_chars = p["v_chars"] if vertical else p["h_chars"]

    header = "\n".join([
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {width}", f"PlayResY: {height}",
        "WrapStyle: 2", "ScaledBorderAndShadow: yes", "YCbCr Matrix: TV.709", "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
        "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, "
        "MarginR, MarginV, Encoding",
        f"Style: Main,{_font(preset_name, rtl)},{size},{WHITE},{WHITE},{outline_colour},&H80000000,{p['bold']},0,0,0,"
        # Encoding -1 makes libass lay out the whole line with the Unicode bidi algorithm. With an explicit
        # encoding it orders the per-word colour runs left to right, which reverses Arabic sentences.
        f"100,100,0,0,{p['border_style']},{outline},{shadow},5,40,40,40,{-1 if rtl else 1}",
        "", "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ])

    def render(phrase: list[dict], active: int | None, first: bool) -> str:
        parts: list[str] = []
        for i, w in enumerate(phrase):
            text = _escape(w["w"].upper() if upper else w["w"])
            if active is not None and i == active:
                colour = ACTIVE
            elif ranking.normalize(w["w"]) in key_set:
                colour = KEYWORD
            else:
                colour = WHITE
            parts.append(f"{{\\c{colour}}}{text}")
        # A right-to-left mark at the start of each line fixes the base direction even when the line
        # opens with a number or a Latin word.
        mark = RLM if rtl else ""
        line = mark + " ".join(parts)
        # Split long phrases over two balanced lines.
        if sum(len(w["w"]) + 1 for w in phrase) > max_chars * 0.75 and len(phrase) >= 4 and vertical:
            half = len(phrase) // 2
            line = mark + " ".join(parts[:half]) + "\\N" + mark + " ".join(parts[half:])
        pop = "\\fscx90\\fscy90\\t(0,90,\\fscx100\\fscy100)\\fad(40,0)" if first else ""
        return f"{{\\an5\\pos({x},{y}){pop}}}{line}"

    events: list[str] = []
    phrases = _phrases(words, max_words, max_chars)
    for n, phrase in enumerate(phrases):
        p_start = max(0.0, phrase[0]["s"] - clip_start)
        nxt_start = (phrases[n + 1][0]["s"] - clip_start) if n + 1 < len(phrases) else clip_end - clip_start
        p_end = min(phrase[-1]["e"] - clip_start + 0.35, nxt_start, clip_end - clip_start)
        if p_end <= p_start:
            continue
        if not karaoke:
            events.append(f"Dialogue: 0,{_ts(p_start)},{_ts(p_end)},Main,,0,0,0,,{render(phrase, None, True)}")
            continue
        for i, w in enumerate(phrase):
            a = p_start if i == 0 else max(p_start, w["s"] - clip_start)
            b = p_end if i == len(phrase) - 1 else max(a, phrase[i + 1]["s"] - clip_start)
            if b - a < 0.01:
                continue
            events.append(f"Dialogue: 0,{_ts(a)},{_ts(b)},Main,,0,0,0,,{render(phrase, i, i == 0)}")
    if not events:
        return None
    return header + "\n" + "\n".join(events) + "\n"
