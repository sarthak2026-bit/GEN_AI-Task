"""ResumeGrill: a free resume builder (50 templates, A4 preview, A4 PDF and DOCX export) and a resume griller
(per-section interview questions with spoken answers, batched on the free LLMs) for SatyaSetu AI.

Modules:
    schema       resume and interview Q&A data, plus the renderer-neutral block model (`build_blocks`)
    templates    the 50 template definitions (10 in each of 5 categories), A4 metrics, accents, sample and demo data
    render_html  A4-scaled live preview + gallery thumbnails (white paper, readable in light and dark mode)
    render_pdf   selectable-text A4 PDF (fpdf2, pure Python) for every template, page count, Interview Prep Kit PDF
    render_docx  editable A4 Word export (python-docx), Interview Prep Kit Markdown
    parser       text extraction from PDF / DOCX / TXT uploads, heuristic section detection, redaction
    griller      free-LLM bullet polish, summary, section weightage and the batched, deduplicated grill
"""
