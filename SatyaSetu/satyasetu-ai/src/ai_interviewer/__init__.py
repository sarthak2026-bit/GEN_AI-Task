"""AI Interviewer: an adaptive, resume-grounded mock interview with voice, live text and a weighted report.

    schema.py      setup choices, Turn / Session data (session_state only)
    engine.py      section plan, difficulty ladder (L1-L5), streamed questions, silent scoring, closing feedback
    metrics.py     fillers (English + Hinglish), words per minute, camera metrics, the /100 weighted scorecard
    report_pdf.py  A4 PDF (fpdf2) and Markdown export

Page: ui/app_pages/ai_interviewer.py (browser-only camera monitor: ui/interview_camera.py).
"""
