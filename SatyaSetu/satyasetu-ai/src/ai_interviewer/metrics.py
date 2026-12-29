"""Scoring maths for the AI Interviewer report: delivery analysis (English + Hinglish fillers, words per minute),
the browser camera metrics, and the weighted scorecard out of 100.

Weights (they ALWAYS add up to exactly 100 %):
    camera ON :  Correctness & Depth 30 · Clarity & Structure 20 · Resume & JD Relevance 15 ·
                 Voice Confidence & Delivery 15 · Problem Solving & Follow-ups 10 · Face Expression & Eye Contact 10
    camera OFF:  the camera's 10 % is shared out proportionally over the other five (33.3 / 22.2 / 16.7 / 16.7 /
                 11.1), so a missing camera is never a fake 0 %.
Weights are computed in tenths of a percent with a largest-remainder rounding, so the displayed weights sum to
100.0 exactly; the total is the sum of the per-parameter contributions.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from src.ai_interviewer.schema import SECTIONS, Session, Turn

# (key, label, weight in % with the camera on)
PARAMETERS: Tuple[Tuple[str, str, int], ...] = (
    ("correctness", "Correctness & Depth", 30),
    ("clarity", "Clarity & Structure", 20),
    ("relevance", "Resume & JD Relevance", 15),
    ("delivery", "Voice Confidence & Delivery", 15),
    ("problem_solving", "Problem Solving & Follow-ups", 10),
    ("camera", "Face Expression & Eye Contact", 10),
)
CAMERA_KEY = "camera"
MIN_CAMERA_SAMPLES = 5   # fewer browser samples than this = "Not recorded"

VERDICTS = ((85, "Interview Ready"), (70, "Strong"), (50, "Developing"), (0, "Needs Fundamentals"))

# --- Delivery: fillers ------------------------------------------------------------------------------------------

_W = r"[\wऀ-ॿঀ-৿]"   # word characters incl. Devanagari / Bengali letters AND their matras
# (label, pattern). Longest phrases first; each match is removed before shorter ones are counted (no double counts).
_FILLERS: List[Tuple[str, str]] = [
    # English
    ("you know", r"you know"), ("i mean", r"i mean"), ("sort of", r"sort of"), ("kind of", r"kind of"),
    ("so yeah", r"so yeah"), ("okay so", r"ok(?:ay)? so"), ("basically", r"basically"), ("actually", r"actually"),
    ("literally", r"literally"), ("um", r"u+m+"), ("uh", r"u+h+"), ("er", r"e+r+m*"), ("ah", r"a+h+"),
    ("hmm", r"h+m+"), ("like", r"(?<=,\s)like|like(?=,)"),
    # Hinglish (Roman)
    ("kya bolte hain", r"kya bolte (?:hain|hai)"), ("kya kehte hain", r"kya kehte (?:hain|hai)"),
    ("woh kya hai", r"wo(?:h)? kya hai"), ("toh basically", r"to(?:h)? basically"), ("haan toh", r"haan to(?:h)?"),
    ("acha toh", r"ach(?:h)?a to(?:h)?"), ("jaise ki", r"jaise ki"), ("matlab", r"matlab"), ("yaani", r"yaani|yani"),
    ("dekho", r"dekho|dekhiye"), ("yaar", r"yaar"), ("arre", r"arre"),
    # Hindi (Devanagari)
    ("क्या बोलते हैं", r"क्या बोलते (?:हैं|है)"), ("वो क्या है", r"वो क्या है"), ("मतलब", r"मतलब"), ("यानी", r"यानी"),
    ("देखिए", r"देखिए|देखो"), ("हाँ तो", r"हाँ तो"), ("अच्छा तो", r"अच्छा तो"),
]
_FILLER_RES = [(label, re.compile(rf"(?<!{_W})(?:{pattern})(?!{_W})", re.I)) for label, pattern in _FILLERS]


def word_count(text: str) -> int:
    return len(re.findall(rf"{_W}+", text or ""))


def filler_stats(texts: Iterable[str]) -> Dict[str, Any]:
    """English + Hinglish (Roman and Devanagari) filler words: total, per 100 words and the top three."""
    counts: Counter = Counter()
    words = 0
    for text in texts:
        rest = str(text or "")
        words += word_count(rest)
        for label, pattern in _FILLER_RES:
            found = pattern.findall(rest)
            if found:
                counts[label] += len(found)
                rest = pattern.sub(" ", rest)
    total = sum(counts.values())
    return {"total": total, "words": words, "per_100_words": round(100 * total / words, 1) if words else 0.0,
            "top": counts.most_common(3)}


def words_per_minute(words: int, seconds: Optional[float]) -> Optional[float]:
    if not seconds or seconds < 3 or words <= 0:
        return None
    return round(words / (seconds / 60.0), 0)


def delivery_snapshot(turns: Sequence[Turn]) -> Dict[str, Any]:
    """Average words per answer, fillers and (when spoken answers have timings) estimated words per minute."""
    spoken = [t for t in turns if t.answered and not t.skipped]
    fillers = filler_stats(t.answer for t in spoken)
    counts = [word_count(t.answer) for t in spoken]
    timed = [(word_count(t.answer), t.seconds) for t in spoken if t.mode == "voice" and t.seconds]
    wpm = words_per_minute(sum(w for w, _ in timed), sum(s for _, s in timed)) if timed else None
    return {
        "answers": len(spoken),
        "skipped": sum(1 for t in turns if t.skipped),
        "voice_answers": sum(1 for t in spoken if t.mode == "voice"),
        "avg_words": round(sum(counts) / len(counts), 1) if counts else 0.0,
        "fillers": fillers["total"],
        "fillers_per_100": fillers["per_100_words"],
        "top_fillers": fillers["top"],
        "wpm": wpm,
    }


def delivery_score(turns: Sequence[Turn]) -> float:
    """0-100: confident delivery = few fillers, answers of a useful length, a steady pace, no skipped questions."""
    answered = [t for t in turns if t.answered]
    snap = delivery_snapshot(turns)
    if not answered or not snap["answers"]:
        return 0.0
    score = 100.0
    score -= min(35.0, snap["fillers_per_100"] * 3.5)
    avg = snap["avg_words"]
    if avg < 15:
        score -= 30
    elif avg < 30:
        score -= 15
    elif avg > 220:
        score -= 10
    if snap["wpm"] is not None:
        low, high = 100, 175
        off = (low - snap["wpm"]) if snap["wpm"] < low else (snap["wpm"] - high if snap["wpm"] > high else 0)
        score -= min(20.0, off / 3)
    score -= 40.0 * snap["skipped"] / len(answered)
    return round(max(0.0, min(100.0, score)), 1)


# --- Camera -----------------------------------------------------------------------------------------------------

CAMERA_FIELDS = (("face", "Face presence"), ("gaze", "Eye contact / gaze"), ("expression", "Positive / composed"),
                 ("stability", "Head stability / posture"))


_CAMERA_WEIGHTS = {"face": 0.3, "gaze": 0.3, "expression": 0.2, "stability": 0.2}
_CAMERA_REQUIRED = ("face", "gaze", "stability")   # expression needs MediaPipe; the simpler fallback can't read it


def camera_recorded(camera: Optional[Dict[str, Any]]) -> bool:
    """True when the browser monitor ran with the camera on long enough to measure something."""
    camera = camera or {}
    return camera.get("status") == "on" and int(camera.get("samples") or 0) >= MIN_CAMERA_SAMPLES \
        and all(isinstance(camera.get(k), (int, float)) for k in _CAMERA_REQUIRED)


def camera_values(camera: Optional[Dict[str, Any]]) -> Dict[str, Optional[float]]:
    """The measured percentages (expression None when the browser could only run the simple detector)."""
    c = camera or {}
    return {k: (max(0.0, min(100.0, float(c[k]))) if isinstance(c.get(k), (int, float)) else None)
            for k, _ in CAMERA_FIELDS}


def camera_score(camera: Optional[Dict[str, Any]]) -> Optional[float]:
    """0-100 from the browser percentages; a field that could not be measured shares its weight out."""
    if not camera_recorded(camera):
        return None
    values = camera_values(camera)
    used = {k: w for k, w in _CAMERA_WEIGHTS.items() if values[k] is not None}
    return round(sum(values[k] * w for k, w in used.items()) / sum(used.values()), 1)


# --- Weights and scorecard --------------------------------------------------------------------------------------

def weights(camera_on: bool) -> Dict[str, float]:
    """Parameter weights in %, summing to exactly 100.0 (camera off: its share redistributed proportionally)."""
    params = [(k, w) for k, _, w in PARAMETERS if camera_on or k != CAMERA_KEY]
    base = sum(w for _, w in params)
    exact = {k: w * 1000 / base for k, w in params}            # tenths of a percent
    tenths = {k: int(v) for k, v in exact.items()}
    left = 1000 - sum(tenths.values())
    for k in sorted(exact, key=lambda k: -(exact[k] - tenths[k]))[:left]:
        tenths[k] += 1
    return {k: tenths[k] / 10 for k, _ in params}


def verdict(total: float) -> str:
    return next(label for floor, label in VERDICTS if total >= floor)


def _mean(values: List[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def parameter_scores(session: Session) -> Dict[str, Optional[float]]:
    """Each parameter on 0-100 (camera None when not recorded). Skipped questions count as 0."""
    turns = session.answered
    sub = lambda key: [float(t.subscores.get(key, t.score or 0.0)) for t in turns]  # noqa: E731
    correctness = [(c + d) / 2 for c, d in zip(sub("correctness"), sub("depth"))]
    # Follow-ups (every question after the first) weigh 1.5x for problem solving.
    ps_values, ps_weights = sub("problem_solving"), [1.0 if t.index == 1 else 1.5 for t in turns]
    problem = sum(v * w for v, w in zip(ps_values, ps_weights)) / sum(ps_weights) if turns else 0.0
    return {
        "correctness": round(10 * _mean(correctness), 1),
        "clarity": round(10 * _mean(sub("clarity")), 1),
        "relevance": round(10 * _mean(sub("relevance")), 1),
        "delivery": delivery_score(session.turns),
        "problem_solving": round(10 * problem, 1),
        "camera": camera_score(session.camera),
    }


def section_scores(session: Session) -> Dict[str, float]:
    """Average score per section on 0-100, in interview order."""
    out: Dict[str, List[float]] = {}
    for t in session.answered:
        out.setdefault(t.section, []).append(10 * float(t.score or 0.0))
    return {s: round(_mean(out[s]), 1) for s in SECTIONS if s in out}


def trail_text(levels: Sequence[int]) -> str:
    return " → ".join(f"L{level}" for level in levels) or "-"


def scorecard(session: Session) -> Dict[str, Any]:
    """The full weighted report: total /100, verdict, weights (sum 100), per-parameter rows, sections, trail,
    delivery snapshot and camera summary."""
    scores = parameter_scores(session)
    camera_on = scores["camera"] is not None
    w = weights(camera_on)
    rows = []
    for key, label, _ in PARAMETERS:
        if key not in w:
            continue
        score = float(scores[key] or 0.0)
        rows.append({"key": key, "label": label, "weight": w[key], "score": score,
                     "contribution": w[key] * score / 100})
    total_exact = sum(r["contribution"] for r in rows)
    total = int(round(total_exact))
    for r in rows:
        r["contribution"] = round(r["contribution"], 1)
    return {
        "total": total,
        "verdict": verdict(total),
        "camera_on": camera_on,
        "weights": w,
        "weights_sum": round(sum(w.values()), 1),
        "rows": rows,
        "sections": section_scores(session),
        "trail": trail_text(session.trail),
        "levels": list(session.trail),
        "delivery": delivery_snapshot(session.turns),
        "camera": camera_values(session.camera) if camera_on else None,
        "questions": len(session.answered),
    }
