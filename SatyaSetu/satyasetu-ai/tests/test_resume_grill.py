"""ResumeGrill unit tests (no network): 25 templates render to HTML, PDF and DOCX; empty fields and sections are
omitted everywhere; custom sections show up in all three outputs; the upload parser handles PDF / DOCX / TXT and bad
input; the griller returns 15-20 section-wise questions through the offline fake model, repairs fenced / broken JSON
and never keeps Experience questions for a resume without internships.

    python -m unittest tests.test_resume_grill -v
"""

from __future__ import annotations

import copy
import io
import re
import sys
import unittest
from pathlib import Path
from typing import List

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pymupdf  # noqa: E402
from docx import Document  # noqa: E402
from langchain_core.messages import AIMessage  # noqa: E402

from src.e2e_fake import FakeChatModel  # noqa: E402
from src.resume_grill import griller, parser, render_docx, render_html, render_pdf  # noqa: E402
from src.resume_grill import templates as tpl  # noqa: E402
from src.resume_grill.schema import (QA_SECTIONS, GrillResult, Resume, build_blocks, clean_lines,  # noqa: E402
                                     resume_to_text, split_items)

SAMPLE = tpl.SAMPLE_PROFILE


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


class TemplateLibraryTests(unittest.TestCase):
    def test_25_unique_templates_in_5_categories(self):
        self.assertEqual(len(tpl.TEMPLATES), 25)
        self.assertEqual(len({t.id for t in tpl.TEMPLATES}), 25)
        self.assertEqual(len({t.name for t in tpl.TEMPLATES}), 25)
        self.assertEqual(len(tpl.CATEGORIES), 5)
        for cat in tpl.CATEGORIES:
            self.assertEqual(len(tpl.in_category(cat)), 5, cat)
        for t in tpl.TEMPLATES:
            self.assertIn(t.category, tpl.CATEGORIES)
            self.assertTrue(t.best_for)

    def test_templates_are_structurally_distinct(self):
        """Not 25 colour swaps: every template differs from every other in its structural spec."""
        def spec(t):
            return (t.layout, t.header, t.heading, t.font, t.name_font, t.size, t.dates, t.skills, t.order, t.side,
                    t.side_fill, t.caps_name, t.timeline)
        self.assertEqual(len({spec(t) for t in tpl.TEMPLATES}), 25)
        self.assertGreaterEqual(len({t.layout for t in tpl.TEMPLATES}), 3)
        self.assertGreaterEqual(len({t.header for t in tpl.TEMPLATES}), 6)
        self.assertGreaterEqual(len({t.heading for t in tpl.TEMPLATES}), 9)
        self.assertGreaterEqual(len({t.skills for t in tpl.TEMPLATES}), 5)

    def test_every_template_renders_html_pdf_and_docx(self):
        resume = Resume.from_dict(SAMPLE)
        html_set = set()
        for t in tpl.TEMPLATES:
            with self.subTest(template=t.id):
                html = render_html.render_resume(resume, t.id)
                self.assertIn("Aarav Sharma", html)
                self.assertIn(f"rg-t-{t.id}", html)
                html_set.add(html)
                pdf = render_pdf.render_resume_pdf(resume, t.id, "Forest")
                self.assertTrue(pdf.startswith(b"%PDF-"))
                text = pdf_text(pdf)  # real, selectable text (not an image)
                self.assertIn("Sharma", text.title())
                self.assertIn("FastAPI", text)
                docx = render_docx.render_resume_docx(resume, t.id, "Burgundy")
                self.assertTrue(docx.startswith(b"PK"))
                self.assertIn("FastAPI", docx_text(docx))
                self.assertTrue(render_html.thumbnail(t.id).startswith('<div class="rg-thumb"'))
        self.assertEqual(len(html_set), 25)

    def test_long_resume_breaks_across_pages_in_both_columns(self):
        big = copy.deepcopy(SAMPLE)
        big["experience"] = big["experience"] * 8
        big["projects"] = big["projects"] * 5
        for template_id in ("classic_chronological", "modern_tech_pro", "accent_sidebar_pro", "timeline_visual"):
            with self.subTest(template=template_id):
                data = render_pdf.render_resume_pdf(Resume.from_dict(big), template_id)
                with pymupdf.open(stream=data, filetype="pdf") as doc:
                    self.assertGreaterEqual(doc.page_count, 3)
                    for page in doc:  # nothing drawn outside the page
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
        for template_id in ("classic_chronological", "modern_tech_pro", "research_cv", "accent_sidebar_pro"):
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


class ScriptedLLM:
    """Returns the given replies in order (then repeats the last), counting calls."""

    def __init__(self, replies: List[str]):
        self.replies, self.calls = replies, 0

    def invoke(self, messages):
        reply = self.replies[min(self.calls, len(self.replies) - 1)]
        self.calls += 1
        return AIMessage(content=reply)


class GrillerTests(unittest.TestCase):
    def setUp(self):
        self.fake = FakeChatModel()
        self.text = resume_to_text(Resume.from_dict(SAMPLE))

    def test_counts_and_sections(self):
        for count in (15, 18, 20):
            with self.subTest(count=count):
                result = griller.grill(self.text, count=count, llm=self.fake, target_role="Backend Engineer")
                self.assertEqual(len(result.questions), count)
                self.assertEqual(result.candidate_name, "Aarav Sharma")
                sections = {q.section for q in result.questions}
                self.assertEqual(sections, set(QA_SECTIONS))
                for q in result.questions:
                    self.assertIn(q.section, QA_SECTIONS)
                    self.assertIn(q.difficulty, ("Easy", "Medium", "Hard"))
                    self.assertTrue(q.question and q.best_answer and q.what_they_test and q.follow_up)
                    self.assertTrue(q.best_answer.startswith("I "))
                    self.assertNotIn("Candidate", q.best_answer)

    def test_no_internships_redistributes_without_inventing(self):
        data = copy.deepcopy(SAMPLE)
        data["experience"] = []
        text = resume_to_text(Resume.from_dict(data))
        result = griller.grill(text, count=20, llm=self.fake)
        self.assertEqual(len(result.questions), 20)
        self.assertEqual(result.counts()["Experience"], 0)
        self.assertTrue(any("No internships" in n for n in result.notes))
        self.assertGreater(result.counts()["Projects"], 4)

    def test_invented_experience_questions_are_dropped(self):
        data = copy.deepcopy(SAMPLE)
        data["experience"] = []
        text = resume_to_text(Resume.from_dict(data))
        q = {"difficulty": "Medium", "question": "Tell me about X", "best_answer": "I did X.",
             "what_they_test": "t", "follow_up": "f"}
        bad = {"questions": [dict(q, section="Experience", question=f"Your internship at Google {i}?")
                             for i in range(10)]
               + [dict(q, section=s, question=f"{s} question {i}") for s in QA_SECTIONS if s != "Experience"
                  for i in range(10)]}
        result = griller.grill(text, count=15, llm=ScriptedLLM(["```json\n" + __import__("json").dumps(bad)
                                                                 + "\n```"]))
        self.assertEqual(len(result.questions), 15)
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

    def test_plan_and_result_roundtrip(self):
        parsed = parser.parse_resume(self.text)
        for count in (15, 16, 18, 20):
            plan, _ = griller.plan_questions(parsed, count)
            self.assertEqual(sum(plan.values()), count)
        result = griller.grill(self.text, count=15, llm=self.fake)
        again = GrillResult.from_dict(result.to_dict())
        self.assertEqual(again.counts(), result.counts())
        md = render_docx.prep_kit_markdown(result)
        self.assertIn("## Q15.", md)
        self.assertIn("**Ideal spoken answer**", md)
        kit = render_pdf.render_prep_kit_pdf(result)
        self.assertIn("Interview Prep Kit", pdf_text(kit))

    def test_short_text_and_dead_models(self):
        with self.assertRaises(griller.GrillError):
            griller.grill("too short", llm=self.fake)
        with self.assertRaises(griller.GrillError):
            griller.grill(self.text, llm=ScriptedLLM(["still not json"]))

    def test_summary_drops_invented_numbers(self):
        llm = ScriptedLLM(['{"summary": "Backend engineer building Python APIs. Led a team of 12 engineers."}'])
        summary = griller.write_summary(Resume.from_dict(SAMPLE), llm=llm)
        self.assertEqual(summary, "Backend engineer building Python APIs.")


if __name__ == "__main__":
    unittest.main()
