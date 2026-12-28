"""ResumeGrill live editor and Grill Assistant unit tests (no network).

Editor: every page size (A4 / US Letter / US Legal / Executive) is exact in the PDF (every page) and the DOCX; one
StyleConfig gives the same fonts, colours, heading scale, hidden sections, section order and renamed headings in the
HTML preview, the PDF and the DOCX; edits survive a switch to any of the 50 templates; the dummy preview never
touches the user's data; a hidden section is left out of the text the grill receives.
Shared grill: a built resume and the same resume uploaded as a PDF / DOCX go through the same `griller` functions and
give the same sections.
Grill Assistant: language detection (English / Hindi / Hinglish), redaction of everything sent, the question list and
the full answers of the questions a message names, the no-invented-numbers check, offline replies through the fake
model (grounded, language kept, mock interview scoring), saved replies in the PDF and Markdown Prep Kits.

    python -m unittest tests.test_resume_grill_editor -v
"""

from __future__ import annotations

import copy
import io
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pymupdf  # noqa: E402
from docx import Document  # noqa: E402
from docx.shared import Mm  # noqa: E402

from src.agents import prompts as P  # noqa: E402
from src.e2e_fake import FakeChatModel  # noqa: E402
from src.resume_grill import assistant, griller, parser, render_docx, render_html, render_pdf  # noqa: E402
from src.resume_grill import templates as tpl  # noqa: E402
from src.resume_grill.schema import GrillResult, Resume, StyleConfig, build_blocks, resume_to_text  # noqa: E402

SAMPLE = tpl.SAMPLE_PROFILE
NAME = SAMPLE["personal"]["full_name"]
MM_PT = 72 / 25.4
NO_SLEEP = lambda seconds: None  # noqa: E731


def pdf_pages(data: bytes):
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        return [(p.rect.width, p.rect.height) for p in doc]


def pdf_text(data: bytes) -> str:
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        return "\n".join(page.get_text() for page in doc)


def pdf_fonts(data: bytes) -> set:
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        return {f[3].split("+")[-1] for page in doc for f in page.get_fonts()}


def pdf_spans(data: bytes):
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        for page in doc:
            for block in page.get_text("dict")["blocks"]:
                for line in block.get("lines", []):
                    for span in line["spans"]:
                        yield span


def docx_text(data: bytes) -> str:
    doc = Document(io.BytesIO(data))
    parts = [p.text for p in doc.paragraphs]
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                parts += [p.text for p in cell.paragraphs]
    return "\n".join(parts)


def docx_runs(data: bytes):
    doc = Document(io.BytesIO(data))
    paragraphs = list(doc.paragraphs)
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                paragraphs += cell.paragraphs
    for p in paragraphs:
        for run in p.runs:
            yield run


def edited_resume() -> Resume:
    """The sample with the editor's content edits: a renamed heading and a custom section."""
    data = copy.deepcopy(SAMPLE)
    data["custom_sections"] = [{"heading": "Patents", "items": "Filed a provisional patent on log parsing",
                                "id": "p1"}]
    data["section_titles"] = {"projects": "Selected Builds"}
    return Resume.from_dict(data)


EDITED_STYLE = StyleConfig(
    page_size="Letter", margin_mm=13.0, font_family="editorial_serif", body_pt=10.5, heading_scale=1.3,
    accent_color="#7A1F3D", heading_color="#123456", body_color="#222222",
    section_order=["custom_p1", "projects", "education"], hidden_sections=["achievements"])


# --------------------------------------------------------------------------------------------------------
# Page sizes
# --------------------------------------------------------------------------------------------------------

class PageSizeTests(unittest.TestCase):
    def test_every_page_size_is_exact_in_pdf_and_docx(self):
        resume = Resume.from_dict(SAMPLE)
        for key, (_, short, w, h) in tpl.PAGE_SIZES.items():
            style = StyleConfig(page_size=key)
            for template_id in (tpl.DEFAULT_ID, "cloud_architect_sidebar"):
                with self.subTest(page=key, template=template_id):
                    pages = pdf_pages(render_pdf.render_resume_pdf(resume, template_id, style=style))
                    self.assertGreaterEqual(len(pages), 1)
                    for pw, ph in pages:   # every page, not just the first
                        self.assertAlmostEqual(pw, w * MM_PT, delta=0.5)
                        self.assertAlmostEqual(ph, h * MM_PT, delta=0.5)
                    section = Document(io.BytesIO(
                        render_docx.render_resume_docx(resume, template_id, style=style))).sections[0]
                    self.assertAlmostEqual(section.page_width, Mm(w), delta=Mm(0.2))
                    self.assertAlmostEqual(section.page_height, Mm(h), delta=Mm(0.2))
                    html = render_html.render_resume(resume, template_id, style=style)
                    self.assertIn(f"--pw:{w};--ph:{h};", html)
                    self.assertIn(f"rg-page-{key.lower()}", html)

    def test_unknown_page_size_falls_back_to_a4(self):
        lk = tpl.look(tpl.get(tpl.DEFAULT_ID), StyleConfig(page_size="Tabloid"))
        self.assertEqual((lk.page, lk.page_w, lk.page_h), ("A4", 210.0, 297.0))

    def test_all_50_templates_render_on_every_page_size(self):
        resume = Resume.from_dict(SAMPLE)
        for key, (_, _, w, h) in tpl.PAGE_SIZES.items():
            style = StyleConfig(page_size=key)
            for t in tpl.TEMPLATES:
                with self.subTest(page=key, template=t.id):
                    pw, ph = pdf_pages(render_pdf.render_resume_pdf(resume, t.id, style=style))[0]
                    self.assertAlmostEqual(pw, w * MM_PT, delta=0.5)
                    self.assertAlmostEqual(ph, h * MM_PT, delta=0.5)

    def test_margin_presets_and_compact_fit(self):
        t = tpl.get(tpl.DEFAULT_ID)
        self.assertEqual(tpl.MARGIN_PRESETS, {"Narrow": 10.0, "Balanced": 13.0, "Spacious": 17.0})
        for mm in tpl.MARGIN_PRESETS.values():
            style = StyleConfig(margin_mm=mm)
            self.assertEqual(tpl.look(t, style).margin, mm)
            doc = Document(io.BytesIO(render_docx.render_resume_docx(Resume.from_dict(SAMPLE), t.id, style=style)))
            # A margin the user picked is never changed by the page-fit steps (they only tighten template
            # defaults); Word uses exactly that margin, like the PDF and the preview.
            fit = render_pdf.paginate(Resume.from_dict(SAMPLE), t.id, style=style).fit
            self.assertEqual(tpl.look(t, style, fit=fit).margin, mm)
            self.assertAlmostEqual(doc.sections[0].left_margin, Mm(mm), delta=Mm(0.2))
        compact = tpl.look(t, StyleConfig(compact_fit=True))
        normal = tpl.look(t, StyleConfig())
        self.assertLess(compact.margin, normal.margin)
        self.assertGreaterEqual(compact.margin, 10.0)
        self.assertEqual(compact.size, normal.size)   # compact never shrinks the text
        resume = Resume.from_dict(SAMPLE)
        self.assertLessEqual(render_pdf.count_pages(resume, t.id, style=StyleConfig(compact_fit=True)),
                             render_pdf.count_pages(resume, t.id, style=StyleConfig()))


# --------------------------------------------------------------------------------------------------------
# One StyleConfig, three identical outputs
# --------------------------------------------------------------------------------------------------------

class StyleParityTests(unittest.TestCase):
    def setUp(self):
        self.resume = edited_resume()
        self.style = EDITED_STYLE
        self.html = render_html.render_resume(self.resume, tpl.DEFAULT_ID, style=self.style)
        self.pdf = render_pdf.render_resume_pdf(self.resume, tpl.DEFAULT_ID, style=self.style)
        self.docx = render_docx.render_resume_docx(self.resume, tpl.DEFAULT_ID, style=self.style)

    def test_fonts_match(self):
        lk = tpl.look(tpl.get(tpl.DEFAULT_ID), self.style)
        self.assertEqual((lk.body.pdf, lk.body.docx), ("Gelasio", "Georgia"))
        self.assertIn("Gelasio", self.html)
        self.assertIn("app/static/fonts/Gelasio-Regular.ttf", self.html)   # the same file the PDF embeds
        self.assertTrue(any(f.startswith("Gelasio") for f in pdf_fonts(self.pdf)), pdf_fonts(self.pdf))
        fonts = {run.font.name for run in docx_runs(self.docx) if run.font.name}
        normal = Document(io.BytesIO(self.docx)).styles["Normal"].font.name
        self.assertIn("Georgia", fonts | {normal})
        for name in ("Carlito", "Gelasio", "Caladea"):   # every bundled TTF is present with all 4 styles
            for style in ("Regular", "Bold", "Italic", "BoldItalic"):
                self.assertTrue((render_pdf.FONT_DIR / f"{name}-{style}.ttf").is_file(), (name, style))

    def test_colours_and_heading_scale_match(self):
        self.assertIn("--hc:#123456;", self.html)
        self.assertIn("--ink:#222222;", self.html)
        self.assertIn("--acc:#7A1F3D;", self.html)
        self.assertIn("--hs:1.3;", self.html)
        colours = {span["color"] for span in pdf_spans(self.pdf)}
        self.assertIn(0x123456, colours)
        self.assertIn(0x222222, colours)
        docx_colours = {str(run.font.color.rgb) for run in docx_runs(self.docx)
                        if run.font.color is not None and run.font.color.type is not None}
        self.assertIn("123456", docx_colours)
        # The heading scale makes the PDF headings bigger by that factor (same text, same template).
        plain = render_pdf.render_resume_pdf(self.resume, tpl.DEFAULT_ID,
                                             style=StyleConfig(**{**self.style.to_dict(), "heading_scale": 1.0}))
        def heading_size(data: bytes) -> float:
            return max(s["size"] for s in pdf_spans(data) if s["text"].strip().upper() == "EDUCATION")
        self.assertAlmostEqual(heading_size(self.pdf) / heading_size(plain), 1.3, delta=0.03)

    def test_hidden_sections_order_and_titles_match(self):
        html_body = self.html.split("</style>")[-1]
        pdf_body = pdf_text(self.pdf).upper()
        docx_body = docx_text(self.docx).upper()
        achievement = SAMPLE["achievements"][0]["title"]
        for where, body in (("html", html_body), ("pdf", pdf_text(self.pdf)), ("docx", docx_text(self.docx))):
            with self.subTest(output=where):
                self.assertNotIn(achievement, body)          # hidden in every output
                self.assertIn("Filed a provisional patent", body)
                self.assertIn("Selected Builds".upper(), body.upper())
        for where, body in (("pdf", pdf_body), ("docx", docx_body), ("html", html_body.upper())):
            with self.subTest(order=where):
                self.assertLess(body.index("PATENTS"), body.index("SELECTED BUILDS"))
                self.assertLess(body.index("SELECTED BUILDS"), body.index("EDUCATION"))
        # Hidden content is kept, only not printed.
        self.assertIn("achievements", build_blocks(self.resume))

    def test_readability_warnings(self):
        t = tpl.get(tpl.DEFAULT_ID)
        self.assertEqual(tpl.readability_warnings(tpl.look(t, StyleConfig())), [])
        pale = tpl.look(t, StyleConfig(body_color="#CCCCCC", heading_color="#EEEEEE"))
        warnings = " ".join(tpl.readability_warnings(pale))
        self.assertIn("Body text is hard to read", warnings)
        self.assertIn("Headings are hard to read", warnings)
        self.assertEqual(tpl.contrast("#000000", "#FFFFFF"), 21.0)

    def test_style_roundtrip(self):
        again = StyleConfig.from_dict(self.style.to_dict())
        self.assertEqual(again, self.style)
        self.assertEqual(StyleConfig.from_dict(None), StyleConfig())

    def test_metrics_and_look_agree(self):
        for t in tpl.TEMPLATES:
            for compact in (False, True):
                m, lk = tpl.metrics(t, compact), tpl.look(t, None, "", compact)
                self.assertEqual((m.margin, m.lh, m.gap, m.size), (lk.margin, lk.lh, lk.gap, lk.size))


class TemplateSwitchTests(unittest.TestCase):
    def test_edits_survive_a_switch_to_every_template(self):
        """The editor keeps one Resume and one StyleConfig; switching the template only changes its id, so every
        content edit and every design choice the user made shows up in all 50 templates."""
        resume, style = edited_resume(), EDITED_STYLE
        for t in tpl.TEMPLATES:
            with self.subTest(template=t.id):
                html = render_html.render_resume(resume, t.id, style=style)
                body = html.split("</style>")[-1]
                self.assertIn("Filed a provisional patent", body)
                self.assertIn("Selected Builds", body)
                self.assertNotIn(SAMPLE["achievements"][0]["title"], body)
                self.assertIn("--hc:#123456;", html)
                self.assertIn("--pw:215.9;--ph:279.4;", html)
                self.assertIn(f"rg-t-{t.id}", html)
                lk = tpl.look(t, style)
                self.assertEqual((lk.body.key, lk.size, lk.margin), ("gelasio", 10.5, 13.0))

    def test_template_defaults_return_when_the_user_changed_nothing(self):
        a, b = tpl.get(tpl.DEFAULT_ID), next(t for t in tpl.TEMPLATES if t.margin != tpl.get(tpl.DEFAULT_ID).margin)
        self.assertEqual(tpl.look(a, StyleConfig()).margin, a.margin)
        self.assertEqual(tpl.look(b, StyleConfig()).margin, b.margin)

    def test_dummy_preview_never_overwrites_user_data(self):
        user = edited_resume()
        before = user.to_dict()
        demo = Resume.from_dict(tpl.DEMO_PROFILE)
        for t in tpl.TEMPLATES[:10]:
            html = render_html.render_resume(demo, t.id, banner=tpl.DEMO_LABEL, style=EDITED_STYLE)
            self.assertIn(tpl.DEMO_LABEL, html)
            self.assertNotIn(NAME, html)
        self.assertEqual(user.to_dict(), before)
        self.assertNotEqual(demo.name, user.name)


# --------------------------------------------------------------------------------------------------------
# Built and uploaded resumes share one grill
# --------------------------------------------------------------------------------------------------------

class SharedGrillTests(unittest.TestCase):
    def test_built_and_uploaded_resumes_get_the_same_grill(self):
        resume = Resume.from_dict(SAMPLE)
        built = resume_to_text(resume, StyleConfig())
        uploads = {"resume.pdf": render_pdf.render_resume_pdf(resume, tpl.DEFAULT_ID),
                   "resume.docx": render_docx.render_resume_docx(resume, tpl.DEFAULT_ID)}
        built_analysis = griller.analyse(built)
        built_present = {s for s, info in built_analysis.sections.items() if info.present}
        built_grill = griller.grill(built, counts={"Skills": 5, "Projects": 5}, llm=FakeChatModel(), sleep=NO_SLEEP)
        for name, data in uploads.items():
            with self.subTest(upload=name):
                text = parser.extract_text(data, name)
                analysis = griller.analyse(text)
                self.assertEqual({s for s, info in analysis.sections.items() if info.present}, built_present)
                result = griller.grill(text, counts={"Skills": 5, "Projects": 5}, llm=FakeChatModel(),
                                       sleep=NO_SLEEP)
                self.assertEqual(result.counts(), built_grill.counts())

    def test_hidden_sections_are_not_grilled(self):
        resume = Resume.from_dict(SAMPLE)
        shown = resume_to_text(resume, StyleConfig())
        hidden = resume_to_text(resume, StyleConfig(hidden_sections=["experience"]))
        self.assertIn(SAMPLE["experience"][0]["company"], shown)
        self.assertNotIn(SAMPLE["experience"][0]["company"], hidden)
        self.assertFalse(griller.analyse(hidden).sections["Experience"].present)
        ordered = resume_to_text(resume, StyleConfig(section_order=["education", "skills"]))
        self.assertLess(ordered.index("EDUCATION"), ordered.index("SKILLS"))


# --------------------------------------------------------------------------------------------------------
# Grill Assistant (chat)
# --------------------------------------------------------------------------------------------------------

def small_result() -> GrillResult:
    text = resume_to_text(Resume.from_dict(SAMPLE))
    return griller.grill(text, counts={"Skills": 5, "Projects": 5}, llm=FakeChatModel(), sleep=NO_SLEEP)


class AssistantTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = resume_to_text(Resume.from_dict(SAMPLE))
        cls.result = small_result()

    def test_language_detection(self):
        cases = {
            "Give me 5 tough cross-questions on my projects": "english",
            "Do the main thing to me": "english",                    # English words that are also Hindi words
            "मेरे प्रोजेक्ट के बारे में बताइए": "hindi",
            "Mujhe SQL samjhao": "hinglish",
            "Mera HR answer confident Hinglish mein likho": "hinglish",
            "Rewrite my HR answer in confident Hinglish": "hinglish",  # asked for by name
            "Explain Q3 in Hindi": "hindi",
        }
        for message, language in cases.items():
            with self.subTest(message=message):
                self.assertEqual(assistant.detect_language(message), language)
        self.assertEqual(set(P.RESUMEGRILL_CHAT_LANGUAGES), {"english", "hindi", "hinglish"})

    def test_chips(self):
        labels = [label for label, _ in assistant.CHIPS]
        self.assertEqual(labels, ["5 tough cross-questions on my projects", "60-sec Tell me about yourself",
                                  "Quiz me 1 question at a time", "Explain my weakest area simply"])

    def test_referenced_questions(self):
        self.assertEqual(assistant.referenced_questions("Make Q2 shorter, then q 12 and question 2", 20), [2, 12])
        self.assertEqual(assistant.referenced_questions("no numbers here", 20), [])
        self.assertIn("Q99 does not exist", assistant.full_answers(self.result.questions, [99]))

    def test_messages_are_grounded_and_redacted(self):
        history = [{"user": f"I am {NAME}, mail me at {SAMPLE['personal']['email']}", "assistant": "Sure."}]
        messages, language = assistant.build_messages(self.text, NAME, self.result, history,
                                                      f"Make Q2's answer shorter. My phone is {SAMPLE['personal']['phone']}")
        self.assertEqual(language, "english")
        sent = "\n".join(str(m.content) for m in messages)
        for private in (NAME, SAMPLE["personal"]["email"], SAMPLE["personal"]["phone"]):
            self.assertNotIn(private, sent)
        system = str(messages[0].content)
        self.assertIn("RESUMEGRILL_CHAT", system)
        self.assertIn("Python", system)                                  # the resume itself
        self.assertIn(f"Generated interview questions ({len(self.result.questions)})", system)
        self.assertIn("Q1 [", system)
        self.assertIn("Q2 full ideal answer", system)                    # the named question's full answer
        self.assertEqual([m.type for m in messages], ["system", "human", "ai", "human"])

    def test_history_and_message_are_bounded(self):
        history = [{"user": "x" * 5000, "assistant": "y" * 5000}] * 20
        messages, _ = assistant.build_messages(self.text, NAME, None, history, "z" * 9000)
        self.assertEqual(len(messages), 1 + 2 * assistant.MAX_HISTORY_TURNS + 1)
        self.assertLessEqual(len(str(messages[1].content)), assistant.MAX_TURN_CHARS)
        self.assertLessEqual(len(str(messages[-1].content)), assistant.MAX_MESSAGE_CHARS)
        self.assertIn("Generated interview questions (0)", str(messages[0].content))

    def test_offline_replies_keep_the_language_and_quote_the_resume(self):
        def reply(message, history=()):
            messages, language = assistant.build_messages(self.text, NAME, self.result, list(history), message)
            usage = {}
            text = "".join(assistant.stream_reply(messages, language, llm=FakeChatModel(), usage=usage))
            self.assertEqual(usage["llm_calls"], 1)
            self.assertGreater(usage["output_tokens"], 0)
            return text
        self.assertIn("your resume lists Python", reply("Give me 5 tough cross-questions on my projects"))
        self.assertIn("about Q2", reply("Make Q2's answer shorter"))
        self.assertIn("आपके रिज़्यूमे में", reply("मेरे प्रोजेक्ट के बारे में बताइए"))
        self.assertIn("Aapke resume mein", reply("Mera HR answer confident Hinglish mein likho"))
        question = reply("Quiz me 1 question at a time")
        self.assertTrue(question.startswith("Mock question 1"))
        scored = reply("I used Python for the API", [{"user": "Quiz me 1 question at a time", "assistant": question}])
        self.assertIn("Score: 6/10", scored)
        self.assertIn("Mock question 2", scored)

    def test_invented_numbers_are_flagged(self):
        reply = "Score: 7/10. Say you cut latency by 37% for 12000 users, like your 2 projects."
        flagged = assistant.unsupported_numbers(reply, self.text, self.result, [], "Rewrite my answer")
        self.assertIn("37", flagged)
        self.assertIn("12000", flagged)
        self.assertNotIn("10", flagged)            # the coach's own score scale
        clean_reply = "Score: 8/10. Use the Python project you listed."
        self.assertEqual(assistant.unsupported_numbers(clean_reply, self.text, self.result, [], "hi"), [])
        self.assertEqual(assistant.unsupported_numbers("I said 37 earlier", self.text, None,
                                                       [{"user": "my number is 37", "assistant": ""}], "ok"), [])

    def test_saved_replies_go_into_both_prep_kits(self):
        notes = [("60-sec Tell me about yourself", "I build Python APIs and care about reliable systems."),
                 ("Hindi", "मैं पायथन में API बनाता हूँ।")]
        md = render_docx.prep_kit_markdown(self.result, notes)
        self.assertIn("## Saved from Grill Assistant (2)", md)
        self.assertIn("### 1. 60-sec Tell me about yourself", md)
        self.assertIn("मैं पायथन में API बनाता हूँ।", md)
        kit = pdf_text(render_pdf.render_prep_kit_pdf(self.result, notes))
        self.assertIn("SAVED FROM GRILL ASSISTANT (2)", kit)
        self.assertIn("I build Python APIs", kit)
        self.assertIn("Markdown", kit)            # the Devanagari reply points to the Markdown kit
        self.assertTrue(render_pdf.drawable("Plain English, café"))
        self.assertFalse(render_pdf.drawable("मैं"))
        self.assertNotIn("Saved from Grill Assistant", render_docx.prep_kit_markdown(self.result))


# --------------------------------------------------------------------------------------------------------
# Pages: auto fit, + Add Page / - Remove Page (target_pages) and "Start on a new page" (page_break_before)
# --------------------------------------------------------------------------------------------------------

def docx_pages(data: bytes) -> int:
    """Pages of a DOCX as the export lays them out: 1 + its explicit page breaks."""
    xml = Document(io.BytesIO(data)).element.xml
    return 1 + xml.count("<w:pageBreakBefore/>") + xml.count('w:type="page"')


def words(text: str) -> set:
    return {w.strip(".,;:()|·•") for w in text.split()} - {""}


# One template of each layout: single column, side-label headings, sidebar (tinted), sidebar (solid, name in it),
# top grid.
LAYOUTS = [tpl.DEFAULT_ID, "side_label_professional", "cloud_architect_sidebar", "accent_sidebar_pro",
           "strategy_top_grid"]


class PagePlanTests(unittest.TestCase):
    def outputs(self, resume: Resume, template_id: str, style: StyleConfig):
        """(plan, PDF bytes, HTML, DOCX bytes) for one resume / template / style."""
        return (render_pdf.paginate(resume, template_id, style=style),
                render_pdf.render_resume_pdf(resume, template_id, style=style),
                render_html.render_resume(resume, template_id, style=style),
                render_docx.render_resume_docx(resume, template_id, style=style))

    def assert_pages(self, resume: Resume, template_id: str, style: StyleConfig, pages: int) -> tuple:
        plan, pdf, html, docx = self.outputs(resume, template_id, style)
        self.assertEqual(plan.pages, pages)
        self.assertEqual(len(pdf_pages(pdf)), pages)                                  # PDF
        self.assertEqual(html.count('role="document"'), pages)                        # one HTML sheet per page
        self.assertIn(f'data-pages="{pages}"', html)
        self.assertEqual(docx_pages(docx), pages)                                     # DOCX
        return plan, pdf, html, docx

    def test_style_round_trip_and_limits(self):
        style = StyleConfig.from_dict({"target_pages": "3", "page_break_before": ["projects", 7]})
        self.assertEqual((style.target_pages, style.page_break_before), (3, ["projects", "7"]))
        self.assertEqual(StyleConfig.from_dict(style.to_dict()), style)
        self.assertEqual(StyleConfig.from_dict({"target_pages": 9}).target_pages, 4)    # at most 4 pages
        self.assertEqual(StyleConfig.from_dict({"target_pages": 0}).target_pages, 1)
        self.assertIsNone(StyleConfig.from_dict({"target_pages": "auto"}).target_pages)
        self.assertIsNone(StyleConfig.from_dict({}).target_pages)

    def test_a_standard_one_page_resume_is_one_a4_page(self):
        resume = Resume.from_dict(SAMPLE)
        for template_id in LAYOUTS:
            with self.subTest(template=template_id):
                _, pdf, html, _ = self.assert_pages(resume, template_id, StyleConfig(), 1)
                self.assertEqual(tuple(round(x, 1) for x in pdf_pages(pdf)[0]), (595.3, 841.9))   # A4
                self.assertNotIn("Page 1 of", html)   # no page labels, no second (blank) sheet
        one = sum(render_pdf.paginate(resume, t.id).pages == 1 for t in tpl.TEMPLATES)
        self.assertGreaterEqual(one, 40, "the sample profile should fit one A4 page in nearly every template")
        demo = Resume.from_dict(tpl.DEMO_PROFILE)   # the dummy preview of the default template: one page too
        self.assertEqual(render_pdf.paginate(demo, tpl.DEFAULT_ID).pages, 1)

    def test_a_nearly_empty_last_page_is_tightened_away_without_losing_text(self):
        resume = Resume.from_dict(SAMPLE)
        writer = render_pdf.ResumeWriter(resume, tpl.DEFAULT_ID)   # the user's spacing, no fit step
        writer.render()
        self.assertEqual(writer.pages, 2)
        self.assertLess(writer.last_fill, render_pdf.NEAR_EMPTY)    # only a few lines spill onto page 2
        plan = render_pdf.paginate(resume, tpl.DEFAULT_ID)
        self.assertEqual((plan.pages, plan.natural), (1, 2))
        self.assertGreater(plan.fit, 0)
        lk = tpl.look(tpl.get(tpl.DEFAULT_ID), None, fit=plan.fit)
        self.assertGreaterEqual(lk.margin, 10.0)
        self.assertGreaterEqual(lk.lh, tpl.LINE_HEIGHT_RANGE[0])
        self.assertGreaterEqual(lk.size, 9.0)
        self.assertEqual(words(pdf_text(render_pdf.render_resume_pdf(resume, tpl.DEFAULT_ID))),
                         words(pdf_text(bytes(writer.pdf.output()))))

    def test_the_users_own_size_and_spacing_are_never_tightened(self):
        t = tpl.get(tpl.DEFAULT_ID)
        style = StyleConfig(body_pt=11.0, line_height=1.3, margin_mm=17.0, section_gap_pt=12.0)
        mine = tpl.look(t, style)
        for fit in range(1, len(tpl.FIT_STEPS)):
            with self.subTest(fit=fit):
                lk = tpl.look(t, style, fit=fit)
                self.assertEqual((lk.size, lk.lh, lk.margin, lk.gap), (mine.size, mine.lh, mine.margin, mine.gap))
                auto = tpl.look(t, StyleConfig(), fit=fit)   # template defaults: tightened
                self.assertLess(auto.margin, tpl.look(t, StyleConfig()).margin)
        # A bigger text size the user asked for stays bigger, even when it needs more room (a page more if need be).
        resume = Resume.from_dict(SAMPLE)
        plan = render_pdf.paginate(resume, tpl.DEFAULT_ID, style=StyleConfig(body_pt=11.0))
        self.assertEqual(tpl.look(t, StyleConfig(body_pt=11.0), fit=plan.fit).size, 11.0)

    def test_target_two_pages_and_a_manual_break_give_exactly_two_pages_everywhere(self):
        resume = Resume.from_dict(SAMPLE)
        base_text = words(pdf_text(render_pdf.render_resume_pdf(resume, tpl.DEFAULT_ID)))
        for template_id in LAYOUTS:
            for style in (StyleConfig(target_pages=2), StyleConfig(page_break_before=["projects"])):
                with self.subTest(template=template_id, style=style):
                    plan, pdf, html, docx = self.assert_pages(resume, template_id, style, 2)
                    self.assertTrue(plan.breaks)
                    first = plan.breaks[0]
                    self.assertEqual(plan.page_of(first), 2)            # that section opens page 2
                    sheets = html.split('role="document"')[1:]
                    self.assertIn(f'data-sec="{first}">', sheets[1])    # with its heading, on the second sheet
                    self.assertNotIn(f'data-sec="{first}"', sheets[0])
                    if template_id == tpl.DEFAULT_ID:
                        self.assertEqual(words(pdf_text(pdf)), base_text)   # same text, just on two pages
                        self.assertIn("Page 2 of 2", html)
        style = StyleConfig(page_break_before=["projects"])
        self.assertEqual(render_pdf.paginate(resume, tpl.DEFAULT_ID, style=style).breaks, ("projects",))

    def test_remove_page_returns_to_one_page_with_every_word_and_section(self):
        resume = Resume.from_dict(SAMPLE)
        for template_id in LAYOUTS:
            with self.subTest(template=template_id):
                two = StyleConfig(target_pages=2, page_break_before=["projects"])
                _, pdf2, html2, docx2 = self.assert_pages(resume, template_id, two, 2)
                # - Remove Page: target 1, the user's breaks that no longer fit are dropped (ui remove_page)
                one = StyleConfig(target_pages=1, page_break_before=[])
                _, pdf1, html1, docx1 = self.assert_pages(resume, template_id, one, 1)
                self.assertEqual(words(pdf_text(pdf1)), words(pdf_text(pdf2)))
                self.assertEqual(words(docx_text(docx1)), words(docx_text(docx2)))
                sections = set(build_blocks(resume))
                for html in (html1, html2):
                    for key in sections:
                        self.assertIn(f'data-sec="{key}"', html)

    def test_add_page_up_to_four(self):
        resume = Resume.from_dict(SAMPLE)
        pages = []
        for target in (1, 2, 3, 4):
            plan = render_pdf.paginate(resume, tpl.DEFAULT_ID, style=StyleConfig(target_pages=target))
            pages.append(plan.pages)
            self.assertFalse(plan.overflow)
        self.assertEqual(pages, [1, 2, 3, 4])
        self.assertFalse(render_pdf.paginate(resume, tpl.DEFAULT_ID, style=StyleConfig(target_pages=4)).can_add)
        self.assertTrue(render_pdf.paginate(resume, tpl.DEFAULT_ID, style=StyleConfig(target_pages=2)).can_add)
        self.assert_pages(resume, tpl.DEFAULT_ID, StyleConfig(target_pages=4), 4)

    def test_content_that_cannot_fit_the_target_is_never_cut(self):
        big = copy.deepcopy(SAMPLE)
        big["experience"] = big["experience"] * 8
        big["projects"] = big["projects"] * 4
        resume = Resume.from_dict(big)
        natural = render_pdf.paginate(resume, tpl.DEFAULT_ID)
        plan = render_pdf.paginate(resume, tpl.DEFAULT_ID, style=StyleConfig(target_pages=1))
        self.assertTrue(plan.overflow)                      # the UI shows a notice
        self.assertGreater(plan.pages, 1)
        self.assertLessEqual(plan.pages, natural.pages)     # tightened as far as it goes
        self.assertEqual(plan.fit, len(tpl.FIT_STEPS) - 1)
        tight = render_pdf.render_resume_pdf(resume, tpl.DEFAULT_ID, style=StyleConfig(target_pages=1))
        self.assertEqual(words(pdf_text(tight)), words(pdf_text(render_pdf.render_resume_pdf(resume, tpl.DEFAULT_ID))))

    def test_pieces_are_kept_whole_and_headings_stay_with_their_first_piece(self):
        big = copy.deepcopy(SAMPLE)
        big["projects"] = big["projects"] * 6
        resume = Resume.from_dict(big)
        plan = render_pdf.paginate(resume, tpl.DEFAULT_ID)
        self.assertGreater(plan.pages, 1)
        projects = plan.plan["projects"]
        self.assertEqual(list(projects), sorted(projects))          # pieces run forward, page by page
        self.assertGreater(len(set(projects)), 1)                   # the section continues on the next page
        html = render_html.render_resume(resume, tpl.DEFAULT_ID)
        self.assertIn('data-sec="projects" data-cont="1"', html)    # carried over without its heading
        pdf = render_pdf.render_resume_pdf(resume, tpl.DEFAULT_ID)
        with pymupdf.open(stream=pdf, filetype="pdf") as doc:
            for page_no, page in enumerate(doc, 1):                 # each entry's title is on the page planned
                titles = [i for i, p in enumerate(projects) if p == page_no]
                text = page.get_text()
                for i in titles:
                    self.assertIn(Resume.from_dict(big).projects[i].title.split(":")[0], text)


if __name__ == "__main__":
    unittest.main()
