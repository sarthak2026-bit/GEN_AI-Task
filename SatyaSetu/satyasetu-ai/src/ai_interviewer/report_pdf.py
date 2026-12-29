"""AI Interviewer report export: an A4 PDF (fpdf2, in memory) and a Markdown file with the same content.

The PDF uses fpdf2's built-in Latin fonts, so it never needs a font file on the server. Text in a non-Latin script
(Hindi, Marathi, Bhojpuri, Maithili in Devanagari; Bengali) cannot be drawn by those fonts: such a field is replaced
by a short note pointing to the Markdown report, which keeps every word in its own script. Nothing is written to
disk, and the candidate's name and contacts never appear (the resume was redacted before the interview).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List

from src.ai_interviewer.metrics import CAMERA_FIELDS
from src.ai_interviewer.schema import Session

_REPLACE = {"→": "->", "–": "-", "—": "-", "‘": "'", "’": "'", "“": '"', "”": '"', "…": "...", "•": "-", "·": "-",
            "₹": "Rs ", " ": " ", "​": "", "≥": ">=", "≤": "<=", "×": "x", "✓": "v"}


def _latin(text: Any) -> str:
    out = str(text if text is not None else "")
    for a, b in _REPLACE.items():
        out = out.replace(a, b)
    return out


def _pdf_text(text: Any, language: str) -> str:
    """Latin-1 text for the PDF; a non-Latin field becomes a note (the Markdown report has the original)."""
    out = _latin(text)
    try:
        out.encode("latin-1")
        return out
    except UnicodeEncodeError:
        return f"[{language} text - shown in full in the Markdown report]"


def cam_pct(value: Any) -> str:
    """'82%', or 'n/a' for a camera field the browser could not measure."""
    return f"{value:.0f}%" if isinstance(value, (int, float)) else "n/a"


def pace(delivery: Dict[str, Any]) -> str:
    """'132 words/min', or why there is no estimate."""
    wpm = delivery.get("wpm")
    return f"{wpm:.0f} words/min" if wpm else "n/a (no timed voice answers)"


def _date() -> str:
    return datetime.now().strftime("%d %b %Y, %H:%M")


# --------------------------------------------------------------------------------------------------------------
# Markdown
# --------------------------------------------------------------------------------------------------------------

def report_markdown(session: Session, card: Dict[str, Any], feedback: Dict[str, Any]) -> str:
    c = session.config
    lines: List[str] = [
        "# AI Interviewer report - SatyaSetu AI", "",
        f"**Score: {card['total']} / 100%** - {card['verdict']}", "",
        feedback.get("summary", ""), "",
        f"- Target role: {c.role or '-'}",
        f"- Candidate level: {c.candidate_level}",
        f"- Language: {c.language_name}",
        f"- Questions answered: {card['questions']}",
        f"- Difficulty trail: {card['trail']}",
        f"- Camera: {'recorded (browser only, never uploaded)' if card['camera_on'] else 'Not recorded'}",
        f"- Date: {_date()}", "",
        "## Weighted breakdown", "",
        "| Parameter | Weight | Score | Contribution |", "|---|---:|---:|---:|",
    ]
    for r in card["rows"]:
        lines.append(f"| {r['label']} | {r['weight']:.1f}% | {r['score']:.0f}/100 | {r['contribution']:.1f} |")
    lines.append(f"| **Total** | **{card['weights_sum']:.1f}%** | | **{card['total']}** |")
    if not card["camera_on"]:
        lines += ["", "_Camera was off, so its 10% weight was shared proportionally across the other five "
                      "parameters._"]
    if card["sections"]:
        lines += ["", "## Section scores", ""]
        lines += [f"- {s}: {v:.0f}/100" for s, v in card["sections"].items()]
    d = card["delivery"]
    lines += ["", "## Delivery snapshot", "",
              f"- Average words per answer: {d['avg_words']}",
              f"- Filler words: {d['fillers']} ({d['fillers_per_100']} per 100 words)"
              + (f" - top: {', '.join(f'{w} ({n})' for w, n in d['top_fillers'])}" if d["top_fillers"] else ""),
              f"- Estimated pace: {pace(d)}",
              f"- Voice answers: {d['voice_answers']} · skipped: {d['skipped']}"]
    if card["camera_on"] and card["camera"]:
        lines += ["", "## Face expression & eye contact (browser-only, anonymous)", ""]
        lines += [f"- {label}: {cam_pct(card['camera'][key])}" for key, label in CAMERA_FIELDS]
    lines += ["", "## Top 3 strengths", ""] + [f"{i}. {s}" for i, s in enumerate(feedback.get("strengths", []), 1)]
    lines += ["", "## Top 3 improvements", ""] + [f"{i}. {s}" for i, s in enumerate(feedback.get("improvements", []), 1)]
    lines += ["", "## Turn-by-turn review", ""]
    for t in session.answered:
        lines += [f"### Q{t.index} · {t.section} · Level {t.level} · {t.score or 0:.1f}/10"
                  + (" (estimated)" if t.estimated else ""), "",
                  f"**Question:** {t.question}", "",
                  f"**Your answer ({t.mode}):** {'_(skipped)_' if t.skipped else t.answer}", ""]
        if t.well:
            lines += [f"**What went well:** {t.well}", ""]
        if t.missing:
            lines += [f"**What was missing:** {t.missing}", ""]
        if t.ideal_answer:
            lines += [f"**Ideal spoken answer:** {t.ideal_answer}", ""]
    lines += ["---", "_Generated by SatyaSetu AI Interviewer. Practice tool: scores are AI estimates, not a hiring "
                     "decision._"]
    return "\n".join(lines).strip() + "\n"


# --------------------------------------------------------------------------------------------------------------
# PDF
# --------------------------------------------------------------------------------------------------------------

INDIGO = (79, 70, 229)
INK = (30, 41, 59)
MUTED = (100, 116, 139)
TRACK = (226, 232, 240)


def report_pdf(session: Session, card: Dict[str, Any], feedback: Dict[str, Any]) -> bytes:
    from fpdf import FPDF

    c = session.config
    lang = c.language_name
    pdf = FPDF(format="A4", unit="mm")
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.set_margins(16, 16, 16)
    pdf.set_title("AI Interviewer report")
    pdf.set_author("SatyaSetu AI")
    pdf.add_page()
    width = pdf.w - pdf.l_margin - pdf.r_margin

    def text(value: Any, size: float = 10, style: str = "", color=INK, h: float = 5.2) -> None:
        pdf.set_font("Helvetica", style, size)
        pdf.set_text_color(*color)
        pdf.multi_cell(0, h, _pdf_text(value, lang), new_x="LMARGIN", new_y="NEXT")

    def heading(value: str) -> None:
        pdf.ln(3)
        text(value, 13, "B", INDIGO, 7)
        pdf.ln(0.5)

    text("AI Interviewer report", 20, "B", INDIGO, 10)
    text(f"SatyaSetu AI - {_date()}", 9, "", MUTED)
    pdf.ln(3)
    text(f"{card['total']} / 100%", 30, "B", INK, 13)
    text(card["verdict"], 14, "B", INDIGO, 7)
    text(feedback.get("summary", ""), 10.5)
    pdf.ln(1)
    meta = (f"Role: {c.role or '-'}   |   Level: {c.candidate_level}   |   Language: {lang}   |   "
            f"Questions: {card['questions']}   |   Camera: {'recorded' if card['camera_on'] else 'Not recorded'}")
    text(meta, 9, "", MUTED)
    text(f"Difficulty trail: {card['trail']}", 9, "", MUTED)
    if c.script != "Latin":
        text(f"Note: this PDF uses built-in Latin fonts, so {lang} ({c.script} script) text is shown in full in the "
             "Markdown report.", 8.5, "I", MUTED)

    heading("Weighted breakdown (weights sum to 100%)")
    label_w, bar_w = 70, width - 70 - 30
    for r in card["rows"]:
        y = pdf.get_y()
        pdf.set_font("Helvetica", "", 9.5)
        pdf.set_text_color(*INK)
        pdf.cell(label_w, 6, _latin(f"{r['label']} ({r['weight']:.1f}%)"))
        pdf.set_fill_color(*TRACK)
        pdf.rect(pdf.l_margin + label_w, y + 1.6, bar_w, 3, style="F")
        pdf.set_fill_color(*INDIGO)
        pdf.rect(pdf.l_margin + label_w, y + 1.6, bar_w * max(0.0, min(1.0, r["score"] / 100)), 3, style="F")
        pdf.set_xy(pdf.l_margin + label_w + bar_w + 2, y)
        pdf.cell(28, 6, f"{r['score']:.0f}/100", align="R", new_x="LMARGIN", new_y="NEXT")
    if not card["camera_on"]:
        text("Camera was off: its 10% weight was shared proportionally across the other five parameters "
             "(never a fake 0%).", 8.5, "I", MUTED)

    if card["sections"]:
        heading("Section scores")
        text("   ".join(f"{s}: {v:.0f}/100" for s, v in card["sections"].items()), 9.5)

    d = card["delivery"]
    heading("Delivery snapshot")
    top = ", ".join(f"{w} ({n})" for w, n in d["top_fillers"]) or "none"
    text(f"Average words per answer: {d['avg_words']}   |   Filler words: {d['fillers']} "
         f"({d['fillers_per_100']} per 100 words; top: {top})", 9.5)
    text(f"Estimated pace: {pace(d)}   |   "
         f"Voice answers: {d['voice_answers']}   |   Skipped: {d['skipped']}", 9.5)
    if card["camera_on"] and card["camera"]:
        heading("Face expression & eye contact (browser-only, anonymous)")
        text("   ".join(f"{label}: {cam_pct(card['camera'][key])}" for key, label in CAMERA_FIELDS), 9.5)

    heading("Top 3 strengths")
    for i, s in enumerate(feedback.get("strengths", []), 1):
        text(f"{i}. {s}", 10)
    heading("Top 3 improvements")
    for i, s in enumerate(feedback.get("improvements", []), 1):
        text(f"{i}. {s}", 10)

    heading("Turn-by-turn review")
    for t in session.answered:
        text(f"Q{t.index} - {t.section} - Level {t.level} - {t.score or 0:.1f}/10"
             + (" (estimated)" if t.estimated else ""), 10.5, "B")
        text(f"Question: {t.question}", 9.5)
        text(f"Your answer ({t.mode}): {'(skipped)' if t.skipped else t.answer}", 9.5, "", MUTED)
        if t.well:
            text(f"What went well: {t.well}", 9.5)
        if t.missing:
            text(f"What was missing: {t.missing}", 9.5)
        if t.ideal_answer:
            text(f"Ideal spoken answer: {t.ideal_answer}", 9.5)
        pdf.ln(2)
    pdf.ln(2)
    text("Practice tool: scores are AI estimates, not a hiring decision.", 8, "I", MUTED)
    return bytes(pdf.output())
