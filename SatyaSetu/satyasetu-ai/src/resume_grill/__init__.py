"""ResumeGrill: a free resume builder (25 templates, HTML preview, PDF and DOCX export) and a resume griller
(15-20 section-wise interview questions with spoken answers) for SatyaSetu AI.

Modules:
    schema       resume and interview Q&A data, plus the renderer-neutral block model (`build_blocks`)
    templates    the 25 template definitions in 5 categories, and the accent presets
    render_html  live preview + gallery thumbnails (white paper, readable in light and dark mode)
    render_pdf   selectable-text PDF (fpdf2, pure Python) for every template, and the Interview Prep Kit PDF
    render_docx  editable Word export (python-docx)
    parser       text extraction from PDF / DOCX / TXT uploads and heuristic section detection
    griller      free-LLM bullet polish and question generation (JSON repair, top-up, grounding checks)
"""
