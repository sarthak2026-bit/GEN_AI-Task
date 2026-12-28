"""ResumeGrill unit tests (no network).

Templates: 50 unique, structurally distinct templates (10 per category); every one renders HTML (A4-scaled sheet),
an A4 PDF (210 x 297 mm, every page) and an A4 DOCX with its own 11-16 mm margins; the dummy preview renders for every
template without touching the user's data; empty fields and sections are omitted everywhere.
Parser: PDF / DOCX / TXT in memory, friendly errors, redaction.
Griller: weightage (heavy sections above 20, no internships = Experience 0), custom per-section counts in batches of
at most 8, zero repeats (deduplication), "+10 more", backoff retry, the background worker, and the grounding guards
(redaction before every call, no invented numbers or internships). All through the offline fake model.

    python -m unittest tests.test_resume_grill -v
"""

from __future__ import annotations

import copy
import io
import json
import re
import sys
import unittest
from itertools import combinations
from pathlib import Path
from typing import List

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pymupdf  # noqa: E402
from docx import Document  # noqa: E402
from docx.shared import Mm  # noqa: E402
from langchain_core.messages import AIMessage  # noqa: E402

from src.agents import prompts as P  # noqa: E402
from src.e2e_fake import FakeChatModel  # noqa: E402
from src.resume_grill import griller, parser, render_docx, render_html, render_pdf  # noqa: E402
from src.resume_grill import templates as tpl  # noqa: E402
from src.resume_grill.schema import (QA_SECTIONS, GrillResult, Resume, build_blocks, clean_lines,  # noqa: E402
                                     resume_to_text, split_items)

SAMPLE = tpl.SAMPLE_PROFILE
A4_PT = (595.28, 841.89)
NO_SLEEP = lambda seconds: None  # noqa: E731


def pdf_text(data: bytes) -> str:
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        return "\n".join(page.get_text() for page in doc)


def docx_text(data: bytes) -> str:
    doc = Document(io.BytesIO(data))
    parts = [p.text for p in doc.paragraphs]
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                parts += [p.text for p in cell.paragraphs]
    return "\n".join(parts)


def html_text(html: str) -> str:
    body = re.sub(r"<style>.*?</style>", "", html, flags=re.S)
    return re.sub(r"<[^>]+>", " ", body)


def minimal() -> Resume:
    """Only a name and one project bullet: every other section and field skipped, some with "N/A"."""
    return Resume.from_dict({
        "personal": {"full_name": "Riya Verma", "email": "", "phone": "N/A", "linkedin": "  "},
        "summary": "",
        "education": [{"degree": "", "institute": "", "score": "N/A"}],
        "experience": [{"role": "", "company": "", "bullets": ""}],
        "projects": [{"title": "Weather App", "tech": "", "bullets": "Built a small weather app\n\nN/A"}],
        "skills": {"languages": "", "tools": "n/a"},
        "certifications": [{"name": "", "issuer": "Coursera"}],
        "custom_sections": [{"heading": "Patents", "items": ""}, {"heading": "", "items": "orphan item"}],
    })


def no_experience_text() -> str:
    data = copy.deepcopy(SAMPLE)
    data["experience"] = []
    return resume_to_text(Resume.from_dict(data))


# --------------------------------------------------------------------------------------------------------
# Templates and A4 output
# --------------------------------------------------------------------------------------------------------

class TemplateLibraryTests(unittest.TestCase):
    def test_50_unique_templates_10_per_category(self):
        self.assertEqual(len(tpl.TEMPLATES), 50)
        self.assertEqual(len({t.id for t in tpl.TEMPLATES}), 50)
        self.assertEqual(len({t.name for t in tpl.TEMPLATES}), 50)
        self.assertEqual(tpl.CATEGORIES, ["ATS-Friendly & Classic", "Software, Data & AI Tech",
                                          "Business, Finance & Consulting", "Creative, Design & Modern",
                                          "Academic, Core Eng & Freshers"])
        for cat in tpl.CATEGORIES:
            self.assertEqual(len(tpl.in_category(cat)), 10, cat)
        for t in tpl.TEMPLATES:
            self.assertIn(t.category, tpl.CATEGORIES)
            self.assertTrue(t.best_for)
            self.assertIs(tpl.get(t.id), t)

    def test_templates_are_structurally_distinct(self):
        """Not colour swaps: every pair of templates differs in at least 3 parts of its structure (layout, header,
        heading style, fonts, dates, skills, sidebar fill, density, caps, timeline, section order, sidebar width)."""
        for a, b in combinations(tpl.TEMPLATES, 2):
            diff = sum(x != y for x, y in zip(a.signature(), b.signature()))
            self.assertGreaterEqual(diff, 3, f"{a.id} vs {b.id} differ in only {diff} structural fields")
            self.assertGreaterEqual(sum(getattr(a, f) != getattr(b, f) for f in tpl.STRUCTURE), 2, (a.id, b.id))
        self.assertEqual(len({t.signature() for t in tpl.TEMPLATES}), 50)
        variety = {f: len({getattr(t, f) for t in tpl.TEMPLATES}) for f in tpl.STRUCTURE}
        self.assertGreaterEqual(variety["layout"], 4)
        self.assertGreaterEqual(variety["header"], 9)
        self.assertGreaterEqual(variety["heading"], 12)
        self.assertGreaterEqual(variety["skills"], 6)
        self.assertGreaterEqual(variety["dates"], 4)
        self.assertEqual(variety["density"], 3)

    def test_a4_typography_ranges(self):
        for t in tpl.TEMPLATES:
            with self.subTest(template=t.id):
                self.assertTrue(11 <= t.margin <= 16, t.margin)
                self.assertTrue(9 <= t.size <= 10.5, t.size)
                self.assertTrue(1.22 <= t.lh <= 1.35, t.lh)
                normal, compact = tpl.metrics(t), tpl.metrics(t, compact=True)
                self.assertEqual(compact.size, normal.size)  # compact never shrinks the text
                self.assertLessEqual(compact.margin, normal.margin)
                self.assertGreaterEqual(compact.margin, 10)
                self.assertLess(compact.gap, normal.gap)

    def test_search_and_filters(self):
        self.assertEqual(len(tpl.search("", "All")), 50)
        self.assertEqual(len(tpl.search("", "")), 50)
        self.assertEqual(len(tpl.search("", tpl.CATEGORIES[1])), 10)
        self.assertEqual(tpl.search("no-such-template-word"), [])
        fresher = tpl.search("fresher")
        self.assertTrue(fresher)
        self.assertTrue(all("fresher" in t.searchable() for t in fresher))
        both = tpl.search("finance", tpl.CATEGORIES[2])
        self.assertTrue(both and all(t.category == tpl.CATEGORIES[2] for t in both))

    def test_every_template_renders_a4_html_pdf_and_docx(self):
        resume = Resume.from_dict(SAMPLE)
        html_set = set()
        for t in tpl.TEMPLATES:
            with self.subTest(template=t.id):
                layout = render_pdf.paginate(resume, t.id)
                margin = tpl.look(t, None, fit=layout.fit).margin   # the template's own, less any page-fit step
                self.assertLessEqual(margin, tpl.metrics(t).margin)
                html = render_html.render_resume(resume, t.id)
                self.assertIn("Aarav Sharma", html)
                self.assertIn(f"rg-t-{t.id}", html)
                self.assertIn(f"--pages:{layout.pages}", html)
                self.assertEqual(html.count('role="document"'), layout.pages)   # one sheet per page
                self.assertIn(f"--m:{margin}", html)
                self.assertIn("A4", html)
                html_set.add(html)

                pdf = render_pdf.render_resume_pdf(resume, t.id, "Forest")
                self.assertTrue(pdf.startswith(b"%PDF-"))
                with pymupdf.open(stream=pdf, filetype="pdf") as doc:
                    for page in doc:  # every page is A4 portrait, nothing drawn off it
                        self.assertAlmostEqual(page.rect.width, A4_PT[0], delta=0.5)
                        self.assertAlmostEqual(page.rect.height, A4_PT[1], delta=0.5)
                        for block in page.get_text("blocks"):
                            self.assertLessEqual(block[3], page.rect.height + 0.5)
                            self.assertLessEqual(block[2], page.rect.width + 0.5)
                text = pdf_text(pdf)  # real, selectable text (not an image)
                self.assertIn("Sharma", text.title())
                self.assertIn("FastAPI", text)

                docx = render_docx.render_resume_docx(resume, t.id, "Burgundy")
                self.assertTrue(docx.startswith(b"PK"))
                self.assertIn("FastAPI", docx_text(docx))
                section = Document(io.BytesIO(docx)).sections[0]
                self.assertAlmostEqual(section.page_width, Mm(210), delta=Mm(0.1))
                self.assertAlmostEqual(section.page_height, Mm(297), delta=Mm(0.1))
                for side in ("left_margin", "right_margin", "top_margin", "bottom_margin"):
                    self.assertTrue(Mm(10) - 1 <= getattr(section, side) <= Mm(16) + 1, (side, t.margin))
                self.assertAlmostEqual(section.left_margin, Mm(margin), delta=Mm(0.1))
                self.assertTrue(render_html.thumbnail(t.id).startswith('<div class="rg-thumb"'))
        self.assertEqual(len(html_set), 50)

    def test_html_sheet_keeps_the_a4_ratio(self):
        html = render_html.render_resume(Resume.from_dict(SAMPLE), tpl.DEFAULT_ID)
        css = html.split("</style>", 1)[0]
        self.assertIn("--u: calc(100cqw / var(--pw))", css)           # 1 mm of the sheet = width / page width
        self.assertIn("--page: calc(var(--ph) * var(--u))", css)      # page height in sheet millimetres
        self.assertIn("--pw:210.0;--ph:297.0;", html)                 # the default page is A4
        self.assertIn("min-height: var(--page)", css)                  # each sheet is one page tall
        self.assertIn("aspect-ratio: 210 / 297", render_html.THUMB_CSS)

    def test_dummy_preview_for_every_template_never_touches_user_data(self):
        demo_before, sample_before = copy.deepcopy(tpl.DEMO_PROFILE), copy.deepcopy(SAMPLE)
        user = Resume.from_dict(SAMPLE)
        user_before = user.to_dict()
        demo = Resume.from_dict(tpl.DEMO_PROFILE)
        self.assertNotEqual(demo.name, user.name)
        for t in tpl.TEMPLATES:
            with self.subTest(template=t.id):
                html = render_html.render_resume(demo, t.id, banner=tpl.DEMO_LABEL)
                self.assertIn("Dummy Preview — Your data replaces this", html)
                self.assertIn(demo.name, html)
                self.assertNotIn("Aarav", html)
        self.assertEqual(tpl.DEMO_PROFILE, demo_before)
        self.assertEqual(SAMPLE, sample_before)
        self.assertEqual(user.to_dict(), user_before)
        for value in json.dumps(tpl.DEMO_PROFILE).split('"'):  # fictional contacts only
            if "@" in value:
                self.assertTrue(value.endswith("example.com"), value)

    def test_compact_fit_and_page_count(self):
        resume = Resume.from_dict(SAMPLE)
        for t in tpl.TEMPLATES:
            with self.subTest(template=t.id):
                normal = render_pdf.count_pages(resume, t.id)
                compact = render_pdf.count_pages(resume, t.id, compact=True)
                self.assertGreaterEqual(normal, 1)
                self.assertLessEqual(compact, normal)
        self.assertEqual(render_pdf.count_pages(minimal(), tpl.DEFAULT_ID), 1)

    def test_long_resume_breaks_across_pages_in_every_layout(self):
        big = copy.deepcopy(SAMPLE)
        big["experience"] = big["experience"] * 8
        big["projects"] = big["projects"] * 5
        layouts = {}
        for t in tpl.TEMPLATES:
            layouts.setdefault(t.layout, t.id)
        for template_id in layouts.values():
            with self.subTest(template=template_id):
                data = render_pdf.render_resume_pdf(Resume.from_dict(big), template_id)
                with pymupdf.open(stream=data, filetype="pdf") as doc:
                    self.assertGreaterEqual(doc.page_count, 3)
                    for page in doc:
                        self.assertAlmostEqual(page.rect.height, A4_PT[1], delta=0.5)
                        for block in page.get_text("blocks"):
                            self.assertLessEqual(block[3], page.rect.height + 0.5)

    def test_arrange_keeps_every_section(self):
        keys = list(build_blocks(Resume.from_dict(SAMPLE)))
        for t in tpl.TEMPLATES:
            main, side = tpl.arrange(t, keys)
            self.assertEqual(sorted(main + side), sorted(keys), t.id)


class SkipRuleTests(unittest.TestCase):
    def test_blocks_omit_empty_sections_and_placeholders(self):
        blocks = build_blocks(minimal())
        self.assertEqual(list(blocks), ["projects"])
        self.assertEqual(blocks["projects"].entries[0].bullets, ["Built a small weather app"])

    def test_outputs_have_no_empty_headings_or_na(self):
        resume = minimal()
        absent = ["Summary", "Education", "Experience", "Skills", "Certifications", "Patents", "Coursera",
                  "N/A", "n/a", "None", "Languages", "Interests"]
        for t in tpl.TEMPLATES:
            with self.subTest(template=t.id):
                outputs = {"html": html_text(render_html.render_resume(resume, t.id)),
                           "pdf": pdf_text(render_pdf.render_resume_pdf(resume, t.id)),
                           "docx": docx_text(render_docx.render_resume_docx(resume, t.id))}
                for kind, text in outputs.items():
                    self.assertIn("Weather App", text, kind)
                    for word in absent:
                        self.assertNotRegex(text, rf"(?i)\b{re.escape(word)}\b" if word[0].isalpha() and
                                            word not in ("N/A", "n/a") else re.escape(word),
                                            f"{kind} of {t.id} shows {word!r}")
                self.assertNotIn("|", outputs["pdf"].strip().splitlines()[0])  # no dangling contact separator

    def test_custom_sections_render_everywhere(self):
        data = copy.deepcopy(SAMPLE)
        data["custom_sections"] = [{"heading": "Patents", "items": ["Low-power sensor patent"]},
                                   {"heading": "Volunteer Work", "items": "Taught coding\nRan blood drives"}]
        resume = Resume.from_dict(data)
        for template_id in ("classic_chronological", "modern_tech_pro", "research_cv", "accent_sidebar_pro",
                            "strategy_top_grid", "side_label_professional"):
            with self.subTest(template=template_id):
                html = html_text(render_html.render_resume(resume, template_id))
                pdf = pdf_text(render_pdf.render_resume_pdf(resume, template_id)).upper()
                docx = docx_text(render_docx.render_resume_docx(resume, template_id)).upper()
                for heading, item in (("Patents", "Low-power sensor patent"), ("Volunteer Work", "Ran blood drives")):
                    self.assertIn(heading, html)
                    self.assertIn(item, html)
                    self.assertIn(heading.upper(), pdf)
                    self.assertIn(item.upper(), pdf)
                    self.assertIn(heading.upper(), docx)
                    self.assertIn(item.upper(), docx)

    def test_helpers(self):
        self.assertEqual(split_items("Docker, AWS (EC2, S3); Git | git"), ["Docker", "AWS (EC2, S3)", "Git"])
        self.assertEqual(clean_lines("- one\n* two\n\n3) three\nN/A"), ["one", "two", "three"])
        text = resume_to_text(Resume.from_dict(SAMPLE))
        self.assertTrue(text.startswith("Aarav Sharma"))
        self.assertIn("PROJECTS", text)

    def test_unicode_text_never_breaks_pdf(self):
        data = copy.deepcopy(SAMPLE)
        data["personal"]["full_name"] = "Zoë Ñúñez"
        data["summary"] = "Saved ₹2 lakh → shipped ✓ in 2024 • “quoted” — done 😀 नमस्ते"
        pdf = render_pdf.render_resume_pdf(Resume.from_dict(data), "nordic_clean")
        text = pdf_text(pdf)
        self.assertIn("Zoë Ñúñez", text)
        self.assertIn("Rs. 2 lakh", text)
        self.assertIn("नमस्ते", docx_text(render_docx.render_resume_docx(Resume.from_dict(data), "nordic_clean")))


class ParserTests(unittest.TestCase):
    def test_pdf_docx_txt_roundtrip(self):
        resume = Resume.from_dict(SAMPLE)
        cases = {"resume.pdf": render_pdf.render_resume_pdf(resume, "faang_single"),
                 "resume.docx": render_docx.render_resume_docx(resume, "modern_tech_pro"),
                 "resume.txt": resume_to_text(resume).encode("utf-8")}
        for name, data in cases.items():
            with self.subTest(file=name):
                text = parser.extract_text(data, name)
                parsed = parser.parse_resume(text)
                self.assertEqual(parsed.name, "Aarav Sharma")
                for key in ("skills", "projects", "experience", "education"):
                    self.assertTrue(parsed.has(key), f"{name}: {key} not detected")

    def test_bad_inputs_raise_friendly_errors(self):
        blank_pdf = render_pdf.Doc()
        blank_pdf.add_page()  # a page with no text, like a scanned image
        cases = {
            "empty.pdf": b"",
            "scan.pdf": bytes(blank_pdf.output()),
            "broken.pdf": b"%PDF-1.4\n this is not really a pdf",
            "broken.docx": b"PK\x03\x04 not a zip at all",
            "old.doc": b"\xd0\xcf\x11\xe0 legacy word",
            "tiny.txt": b"hello",
            "binary.bin": b"\x00\x01\x02" * 100,
        }
        for name, data in cases.items():
            with self.subTest(file=name):
                with self.assertRaises(parser.ResumeParseError) as ctx:
                    parser.extract_text(data, name)
                self.assertTrue(str(ctx.exception))
        with self.assertRaises(parser.ResumeParseError):
            parser.extract_text(b"x" * (parser.MAX_BYTES + 1), "big.txt")

    def test_txt_encodings_and_messy_headings(self):
        text = ("PRIYA NAIR\npriya@example.com | +91 99999 88888\n\nTECHNICAL SKILLS:\nPython, SQL\n\n"
                "## Academic Projects\nChat app using sockets\n\nEducation —\nB.E. ECE, 2024\n").encode("cp1252")
        parsed = parser.parse_resume(parser.extract_text(text, "r.txt"))
        self.assertEqual(parsed.name, "Priya Nair")
        self.assertTrue(parsed.has("skills") and parsed.has("projects") and parsed.has("education"))
        self.assertFalse(parsed.has("experience"))

    def test_redact_removes_contacts_and_name(self):
        out = parser.redact("Aarav Sharma\naarav@x.com | +91 98765 43210 | linkedin.com/in/aarav\n2021 - 2025 "
                            "Sharma led", "Aarav Sharma")
        for secret in ("aarav@x.com", "98765", "linkedin.com/in/aarav", "Sharma", "Aarav"):
            self.assertNotIn(secret, out)
        self.assertIn("2021 - 2025", out)
        # a year next to a score is not a phone number; real numbers in other formats still are
        kept = parser.redact("Class XII | 2021 92.4%\nCall 98765 43210 or (080) 2345-6789", "")
        self.assertIn("2021 92.4%", kept)
        self.assertNotIn("43210", kept)
        self.assertNotIn("2345-6789", kept)
        sample = parser.redact(resume_to_text(Resume.from_dict(SAMPLE)), "Aarav Sharma")
        self.assertIn("92.4%", sample)
        self.assertNotIn(SAMPLE["personal"]["phone"], sample)


# --------------------------------------------------------------------------------------------------------
# The per-section grill
# --------------------------------------------------------------------------------------------------------

class ScriptedLLM:
    """Returns the given replies in order (then repeats the last), counting calls."""

    def __init__(self, replies: List[str]):
        self.replies, self.calls = replies, 0

    def invoke(self, messages):
        reply = self.replies[min(self.calls, len(self.replies) - 1)]
        self.calls += 1
        return AIMessage(content=reply)


class RecordingFake:
    """The offline E2E fake, recording every prompt it is sent (thread-safe enough: list.append)."""

    def __init__(self, fail_first: int = 0):
        self.fake, self.prompts, self.fail_first = FakeChatModel(), [], fail_first

    def invoke(self, messages):
        self.prompts.append("\n".join(str(m.content) for m in messages))
        if self.fail_first > 0:
            self.fail_first -= 1
            raise RuntimeError("503 high demand")
        return self.fake.invoke(messages)

    def plans(self) -> List[str]:
        return [m.group(1) for p in self.prompts for m in [re.search(r"QUESTION_PLAN: (.+)", p)] if m]


def qa_item(section: str, question: str) -> dict:
    return {"section": section, "difficulty": "Medium", "question": question, "best_answer": "I did it this way.",
            "what_they_test": "t", "follow_up": "f", "tip": ""}


class WeightageTests(unittest.TestCase):
    def test_sample_resume_recommendation(self):
        analysis = griller.analyse(resume_to_text(Resume.from_dict(SAMPLE)))
        rec = analysis.recommended()
        self.assertEqual(set(rec), set(QA_SECTIONS))
        for section, n in rec.items():
            self.assertTrue(15 <= n <= 25, (section, n))
        self.assertEqual(rec["HR & Behavioral"], 15)
        self.assertGreater(rec["Technical"], 20)           # 26 listed skills + projects + a role
        self.assertTrue(analysis.sections["Projects"].basis.startswith("2 projects"))
        self.assertTrue(analysis.sections["Experience"].basis.startswith("1 role"))

    def test_heavy_sections_get_more_than_20(self):
        data = copy.deepcopy(SAMPLE)
        data["projects"] = data["projects"] + copy.deepcopy(data["projects"])
        data["experience"] = data["experience"] * 3
        rec = griller.analyse(resume_to_text(Resume.from_dict(data))).recommended()
        self.assertGreater(rec["Projects"], 20)
        self.assertGreater(rec["Experience"], 20)
        self.assertGreater(rec["Technical"], 20)
        self.assertTrue(all(n <= griller.HEAVY for n in rec.values()))

    def test_no_internships_means_experience_zero(self):
        analysis = griller.analyse(no_experience_text())
        info = analysis.sections["Experience"]
        self.assertFalse(info.present)
        self.assertEqual(info.recommended, 0)
        self.assertNotIn("Experience", analysis.recommended())
        self.assertIn("nothing is invented", info.basis)
        self.assertTrue(any("No internships" in n for n in analysis.notes))
        self.assertEqual(griller.new_job(no_experience_text(), {"Experience": 20, "Skills": 5})["targets"],
                         {"Skills": 5})
        with self.assertRaises(griller.GrillError):
            griller.new_job(no_experience_text(), {"Experience": 20})

    def test_estimate(self):
        self.assertEqual(griller.estimate_seconds({}), (0, 0))
        lo, hi = griller.estimate_seconds({"Skills": 20, "Projects": 16})  # 3 + 2 batches -> 3 rounds of 2
        self.assertEqual((lo, hi), (3 * griller.SECONDS_PER_ROUND[0], 3 * griller.SECONDS_PER_ROUND[1]))


class GrillerTests(unittest.TestCase):
    def setUp(self):
        self.fake = FakeChatModel()
        self.text = resume_to_text(Resume.from_dict(SAMPLE))

    def test_recommended_grill_is_complete_batched_and_has_zero_repeats(self):
        llm = RecordingFake()
        result = griller.grill(self.text, llm=llm, target_role="Backend Engineer", sleep=NO_SLEEP)
        rec = griller.analyse(self.text).recommended()
        self.assertEqual(result.counts(), {s: rec.get(s, 0) for s in QA_SECTIONS})
        self.assertEqual(len(result.questions), sum(rec.values()))
        self.assertEqual(result.candidate_name, "Aarav Sharma")
        for plan in llm.plans():  # one section per call, at most 8 questions
            section, n = plan.rsplit("=", 1)
            self.assertIn(section, QA_SECTIONS)
            self.assertLessEqual(int(n), griller.BATCH_SIZE)
        texts = [q.question for q in result.questions]
        self.assertEqual(len(set(texts)), len(texts))
        for i, q in enumerate(texts):
            self.assertFalse(griller.is_duplicate(q, texts[:i] + texts[i + 1:]), q)
        self.assertEqual(len({q.id for q in result.questions}), len(texts))
        for q in result.questions:
            self.assertIn(q.difficulty, ("Easy", "Medium", "Hard"))
            self.assertTrue(q.question and q.best_answer and q.what_they_test and q.follow_up)
            self.assertTrue(q.best_answer.startswith("I "))

    def test_custom_section_counts(self):
        llm = RecordingFake()
        result = griller.grill(self.text, counts={"Projects": 12}, llm=llm, sleep=NO_SLEEP)
        self.assertEqual(result.counts()["Projects"], 12)
        self.assertEqual(len(result.questions), 12)
        self.assertEqual(llm.plans(), ["Projects=8", "Projects=4"])
        self.assertNotIn("ALREADY_ASKED in", llm.prompts[0])
        self.assertIn("ALREADY_ASKED in Projects (8)", llm.prompts[1])  # the second batch is told what was asked
        self.assertNotEqual(re.search(r"FOCUS: (.+)", llm.prompts[0]).group(1),
                            re.search(r"FOCUS: (.+)", llm.prompts[1]).group(1))
        two = griller.grill(self.text, counts={"Skills": 5, "HR & Behavioral": 6}, llm=self.fake, sleep=NO_SLEEP)
        self.assertEqual(two.counts(), {"Skills": 5, "Projects": 0, "Experience": 0, "Technical": 0,
                                        "HR & Behavioral": 6})

    def test_duplicates_are_dropped_and_calls_are_bounded(self):
        reply = json.dumps({"questions": [qa_item("Skills", f"How does the {w} module of Python work?")
                                          for w in ("asyncio", "threading", "pathlib", "logging", "typing",
                                                    "itertools", "functools", "dataclasses")]
                            + [qa_item("Skills", "How does Python's asyncio module work?")]})
        llm = ScriptedLLM([reply])  # the same 8 (+ a reworded repeat) every time
        result = griller.grill(self.text, counts={"Skills": 16}, llm=llm, sleep=NO_SLEEP)
        self.assertEqual(len(result.questions), 8)
        self.assertEqual(llm.calls, griller.max_calls({"targets": {"Skills": 16}}, "Skills"))  # 2 + 2 extra
        self.assertTrue(any("Only 8 of 16 Skills" in n for n in result.notes))

    def test_generate_more_adds_ten_new_questions(self):
        job = griller.new_job(self.text, {"Projects": 10, "Skills": 5})
        while not griller.is_done(job):
            griller.run_round(job, llm=self.fake, sleep=NO_SLEEP)
        self.assertEqual(griller.progress(job), (15, 15))
        before = [q["question"] for q in job["questions"]["Projects"]]
        self.assertEqual(griller.more(job, "Projects"), 10)
        self.assertEqual(job["targets"]["Projects"], 20)
        while not griller.is_done(job):
            griller.run_round(job, llm=self.fake, sleep=NO_SLEEP)
        after = [q["question"] for q in job["questions"]["Projects"]]
        self.assertEqual(len(after), 20)
        self.assertEqual(after[:10], before)
        everything = [q["question"] for qs in job["questions"].values() for q in qs]
        self.assertEqual(len(set(everything)), 25)
        for _ in range(6):  # capped at MAX_TARGET
            griller.add_more(job, "Projects")
        self.assertEqual(job["targets"]["Projects"], griller.MAX_TARGET)
        self.assertEqual(griller.add_more(job, "Projects"), 0)
        no_exp = griller.new_job(no_experience_text(), {"Skills": 5})
        self.assertEqual(griller.add_more(no_exp, "Experience"), 0)  # never invent an internship
        self.assertNotIn("Experience", no_exp["targets"])

    def test_backoff_retry_after_a_failed_chain(self):
        waits: List[float] = []
        llm = RecordingFake(fail_first=1)
        result = griller.grill(self.text, counts={"Skills": 5}, llm=llm, sleep=waits.append)
        self.assertEqual(len(result.questions), 5)
        self.assertEqual(waits, [griller.RETRY_BACKOFF_S[0]])
        always = RecordingFake(fail_first=99)
        with self.assertRaises(griller.GrillError):
            griller.grill(self.text, counts={"Skills": 5}, llm=always, sleep=NO_SLEEP)
        # 1 + len(RETRY_BACKOFF_S) tries per batch, and a bounded number of batches
        self.assertEqual(len(always.prompts), (1 + len(griller.RETRY_BACKOFF_S)) * griller.max_calls(
            {"targets": {"Skills": 5}}, "Skills"))

    def test_background_worker_fills_the_job_and_reports_usage(self):
        job = griller.new_job(self.text, {"Skills": 9, "HR & Behavioral": 5})
        self.assertTrue(griller.start_worker(job, llm=self.fake, sleep=NO_SLEEP))
        self.assertTrue(griller.wait(job, 30))
        self.assertTrue(griller.is_done(job))
        self.assertFalse(griller.is_running(job))
        self.assertEqual(griller.progress(job), (14, 14))
        usage, busy_ms = griller.take_usage(job)
        self.assertEqual(usage["llm_calls"], 3)  # Skills 8 + 1, HR 5
        self.assertGreaterEqual(busy_ms, 0)
        self.assertIsNone(griller.take_usage(job))  # counters start over
        self.assertFalse(griller.start_worker(job, llm=self.fake))  # nothing left to do

        stopped = griller.new_job(self.text, {"Skills": 5})
        griller.stop(stopped)
        self.assertTrue(griller.is_done(stopped))
        self.assertFalse(griller.start_worker(stopped, llm=self.fake))
        griller.retry(stopped)
        self.assertTrue(griller.start_worker(stopped, llm=self.fake, sleep=NO_SLEEP))
        self.assertTrue(griller.wait(stopped, 30))
        self.assertEqual(griller.progress(stopped), (5, 5))

    def test_prompts_are_redacted_and_grounded(self):
        llm = RecordingFake()
        griller.grill(self.text, counts={"Projects": 5, "HR & Behavioral": 5}, llm=llm, sleep=NO_SLEEP)
        personal = SAMPLE["personal"]
        for prompt in llm.prompts:
            for secret in ("Aarav", "Sharma", personal["email"], personal["phone"], personal["linkedin"],
                           personal["github"]):
                if secret:
                    self.assertNotIn(secret, prompt)
        system = P.RESUMEGRILL_QA_SYSTEM
        for rule in ("NEVER invent numbers", "endpoint", "table / column / index names", "pipeline jobs",
                     "NEVER invent one", "ALREADY_ASKED", "Mention your actual"):
            self.assertIn(rule, system)

    def test_invented_experience_questions_are_dropped(self):
        bad = {"questions": [qa_item("Experience", f"Tell me about your internship at Google, part {i}?")
                             for i in range(4)]
               + [qa_item("Skills", f"Explain {w} in Python?") for w in ("generators", "decorators", "closures",
                                                                         "context managers", "metaclasses")]}
        result = griller.grill(no_experience_text(), counts={"Skills": 5}, llm=ScriptedLLM([json.dumps(bad)]),
                               sleep=NO_SLEEP)
        self.assertEqual(len(result.questions), 5)
        self.assertEqual(result.counts()["Experience"], 0)
        self.assertFalse(any("internship" in x.question.lower() for x in result.questions))

    def test_json_repair_and_retry(self):
        self.assertEqual(griller.extract_json('Here you go:\n```json\n{"a": [1, 2,],}\n```'), {"a": [1, 2]})
        self.assertEqual(griller.extract_json('[{"q": "a } b"}] trailing'), [{"q": "a } b"}])
        self.assertIsNone(griller.extract_json("no json here"))
        # First reply is not JSON, the retry is: the helper repairs once and succeeds.
        llm = ScriptedLLM(["Sorry, here are the bullets: none", '{"bullets": ["Designed the API"]}'])
        bullets, kept = griller.polish_bullets(["designed api"], "intern", llm=llm)
        self.assertEqual((bullets, kept, llm.calls), (["Designed the API"], 0, 2))

    def test_polish_never_adds_numbers(self):
        llm = ScriptedLLM(['{"bullets": ["Cut latency by 40% for 10k users", "Wrote clean, tested endpoints"]}'])
        bullets, kept = griller.polish_bullets(["Made the API faster", "Wrote endpoints"], "intern", llm=llm)
        self.assertEqual(bullets, ["Made the API faster", "Wrote clean, tested endpoints"])
        self.assertEqual(kept, 1)
        bullets, _ = griller.polish_bullets(["built api"], "", llm=self.fake)  # the E2E fake path
        self.assertEqual(bullets, ["Delivered: built api"])

    def test_answer_guards_move_placeholders_and_flag_numbers(self):
        qa = griller.normalize_question({"section": "projects", "difficulty": "hard", "question": "Q?",
                                         "best_answer": "I made [Candidate]'s app 3x faster [add your real metric].",
                                         "what_they_test": "t", "follow_up": "f"}, "Skills", "resume text")
        self.assertEqual(qa.section, "Projects")
        self.assertEqual(qa.difficulty, "Hard")
        self.assertNotIn("[", qa.best_answer)
        self.assertIn("my app", qa.best_answer)
        self.assertIn("real metric", qa.tip)
        self.assertIn("Check before you say it", qa.tip)

    def test_result_roundtrip_and_prep_kit_by_section(self):
        result = griller.grill(self.text, counts={"Skills": 5, "Projects": 6}, llm=self.fake, sleep=NO_SLEEP)
        again = GrillResult.from_dict(result.to_dict())
        self.assertEqual(again.counts(), result.counts())
        self.assertEqual(again.targets, {"Skills": 5, "Projects": 6})
        self.assertEqual([q.id for q in again.questions], [q.id for q in result.questions])
        md = render_docx.prep_kit_markdown(result)
        self.assertIn("## Skills (5)", md)
        self.assertIn("## Projects (6)", md)
        self.assertLess(md.index("## Skills (5)"), md.index("## Projects (6)"))
        self.assertIn("### Q11.", md)
        self.assertIn("**Ideal spoken answer**", md)
        kit = pdf_text(render_pdf.render_prep_kit_pdf(result))
        self.assertIn("Interview Prep Kit", kit)
        self.assertIn("SKILLS", kit)
        self.assertIn("PROJECTS", kit)
        with pymupdf.open(stream=render_pdf.render_prep_kit_pdf(result), filetype="pdf") as doc:
            self.assertAlmostEqual(doc[0].rect.width, A4_PT[0], delta=0.5)

    def test_short_text_and_dead_models(self):
        with self.assertRaises(griller.GrillError):
            griller.grill("too short", llm=self.fake)
        with self.assertRaises(griller.GrillError):
            griller.grill(self.text, counts={"Skills": 5}, llm=ScriptedLLM(["still not json"]), sleep=NO_SLEEP)
        with self.assertRaises(griller.GrillError):
            griller.new_job(self.text, {})

    def test_summary_drops_invented_numbers(self):
        llm = ScriptedLLM(['{"summary": "Backend engineer building Python APIs. Led a team of 12 engineers."}'])
        summary = griller.write_summary(Resume.from_dict(SAMPLE), llm=llm)
        self.assertEqual(summary, "Backend engineer building Python APIs.")


if __name__ == "__main__":
    unittest.main()
