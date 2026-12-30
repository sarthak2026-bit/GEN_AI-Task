"""Unit tests for the AI Interviewer backend (src/ai_interviewer/): PII redaction, the adaptive L1-5 ladder, the
question plan (Experience skipped when the resume has none), delivery analysis (English + Hinglish fillers, words per
minute), the 100% weighting with the camera on and off, and the PDF / Markdown export.

Run from the satyasetu-ai folder:  python -m unittest discover -s tests -v
No network and no LLM calls: evaluations are passed in, or the model call is patched to fail (heuristic path).
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "ui")]

from src.ai_interviewer import engine as E  # noqa: E402
from src.ai_interviewer import metrics as M  # noqa: E402
from src.ai_interviewer import report_pdf as R  # noqa: E402
from src.ai_interviewer.schema import (EXPERIENCE, FULL_INTERVIEW, HR, PROJECTS, SKILLS, TECHNICAL,  # noqa: E402
                                       WARM_UP, InterviewConfig, Turn)

# A fictional resume (no real person): name, email, phone and a link must never leave the machine.
RESUME_WITH_JOB = """Riya Verma
riya.verma.demo@example.com | +91 98765 43210 | linkedin.com/in/riya-verma-demo

EDUCATION
B.Tech Computer Science, 2025
Class XII (CBSE), 2021

SKILLS
Python, SQL, FastAPI, Docker, React

PROJECTS
Smart Attendance System - Python, OpenCV-free face matching with a REST API; cut roll-call time by 70%.
Expense Tracker - React and FastAPI app with JWT login and charts.

EXPERIENCE
Software Engineering Intern, Demo Labs (Jun 2024 - Aug 2024)
Built FastAPI endpoints and reduced API latency by 30% with caching.
"""

RESUME_NO_JOB = RESUME_WITH_JOB.split("EXPERIENCE")[0]


def config(**kw) -> InterviewConfig:
    base = dict(resume_text="Skills: Python, SQL, FastAPI. Projects: Expense Tracker in React and FastAPI.",
                role="Backend Developer", candidate_level="Fresher (0–1 yr)", total=5)
    base.update(kw)
    return InterviewConfig(**base)


def ev(score: float, **sub) -> dict:
    """An evaluation as the AI evaluator would return it (all subscores = score unless given)."""
    return {"score": score, **{k: sub.get(k, score) for k in E.SUBSCORES}, "well": "Clear example.",
            "missing": "Mention the trade-off.", "ideal_answer": "A short ideal answer."}


def answered_session(scores, camera=None, mode="typed", seconds=None, total=None):
    s = E.new_session(config(total=total or len(scores)))
    for score in scores:
        turn = E.begin_turn(s)
        turn.question = f"Question {turn.index} about FastAPI?"
        E.submit_answer(s, "I built FastAPI endpoints because caching cut latency, then I measured the result "
                           "and improved it further for the team.", mode=mode, seconds=seconds, evaluation=ev(score))
    s.camera = camera or {}
    return s


# ---------------------------------------------------------------------------------------------------------------
# Privacy
# ---------------------------------------------------------------------------------------------------------------

class TestRedaction(unittest.TestCase):
    def test_name_email_phone_and_links_are_removed_before_any_call(self):
        text, has_experience, name = E.prepare_resume(RESUME_WITH_JOB)
        self.assertEqual(name, "Riya Verma")
        for secret in ("Riya", "Verma", "riya.verma.demo@example.com", "98765", "linkedin.com/in"):
            self.assertNotIn(secret, text)
        self.assertIn("FastAPI", text)   # the content that matters stays
        self.assertTrue(has_experience)

    def test_resume_without_jobs_has_no_experience(self):
        _, has_experience, _ = E.prepare_resume(RESUME_NO_JOB)
        self.assertFalse(has_experience)

    def test_answers_are_redacted_before_the_evaluator(self):
        text, _, name = E.prepare_resume(RESUME_WITH_JOB)
        s = E.new_session(config(resume_text=text), name=name)
        turn = E.begin_turn(s)
        turn.question = "Tell me about yourself."
        turn.answer, turn.mode = "I am Riya Verma, mail me at riya.verma.demo@example.com.", "typed"
        sent = {}

        def fake_call(system, user, **kw):
            sent["user"] = user
            return {"score": 6, "well": "", "missing": "", "ideal_answer": ""}, {}

        with mock.patch("src.agents.nodes.call_llm_json", side_effect=fake_call):
            E.evaluate(s, turn)
        self.assertNotIn("Riya", sent["user"])
        self.assertNotIn("example.com", sent["user"])

    def test_session_dict_never_holds_the_name(self):
        s = E.new_session(config(), name="Riya Verma")
        self.assertNotIn("Riya", repr(s))
        self.assertNotIn("name", s.to_dict())


# ---------------------------------------------------------------------------------------------------------------
# Adaptive ladder L1..L5
# ---------------------------------------------------------------------------------------------------------------

class TestLadder(unittest.TestCase):
    def test_thresholds(self):
        self.assertEqual(E.next_level(2, 7.5), (3, "up"))
        self.assertEqual(E.next_level(2, 7.4), (2, "hold"))
        self.assertEqual(E.next_level(2, 4.5), (2, "hold"))
        self.assertEqual(E.next_level(2, 4.4), (1, "down"))

    def test_bounded_between_1_and_5(self):
        self.assertEqual(E.next_level(5, 10), (5, "up"))
        self.assertEqual(E.next_level(1, 0), (1, "down"))

    def test_welcoming_start(self):
        self.assertEqual(E.start_level("College Student"), 1)
        self.assertEqual(E.start_level("Fresher (0–1 yr)"), 1)
        self.assertEqual(E.start_level("Experienced (1–3 yrs)"), 2)
        self.assertEqual(E.start_level("Senior (3+ yrs)"), 2)

    def test_climbs_to_5_and_back_down_to_1(self):
        s = answered_session([9, 9, 9, 9, 9, 2, 2, 2, 2, 2])
        self.assertEqual(s.trail, [1, 2, 3, 4, 5, 5, 4, 3, 2, 1])
        self.assertEqual(s.level, 1)
        self.assertEqual([t.decision for t in s.turns[:5]], ["up"] * 5)

    def test_skip_scores_zero_and_goes_gentler(self):
        s = answered_session([9])
        E.begin_turn(s).question = "Next?"
        turn = E.skip(s)
        self.assertTrue(turn.skipped)
        self.assertEqual(turn.score, 0.0)
        self.assertEqual(turn.decision, "down")


# ---------------------------------------------------------------------------------------------------------------
# Plan
# ---------------------------------------------------------------------------------------------------------------

class TestPlan(unittest.TestCase):
    def test_full_interview_starts_with_warm_up_and_covers_every_section(self):
        plan = E.build_plan(config(total=10))
        self.assertEqual(len(plan), 10)
        self.assertEqual(plan[0], WARM_UP)
        self.assertEqual(set(plan), {WARM_UP, SKILLS, PROJECTS, EXPERIENCE, TECHNICAL, HR})

    def test_experience_is_skipped_without_any(self):
        for total in (5, 10, 15):
            plan = E.build_plan(config(total=total, has_experience=False))
            self.assertNotIn(EXPERIENCE, plan)
            self.assertEqual(len(plan), total)

    def test_targeted_sections_only(self):
        plan = E.build_plan(config(total=5, focus=[TECHNICAL, HR]))
        self.assertEqual(set(plan), {TECHNICAL, HR})
        self.assertEqual(len(plan), 5)

    def test_experience_only_without_experience_practises_projects(self):
        self.assertEqual(set(E.build_plan(config(total=5, focus=[EXPERIENCE], has_experience=False))), {PROJECTS})

    def test_quick_interview_keeps_the_most_important_sections(self):
        plan = E.build_plan(config(total=5, focus=[FULL_INTERVIEW]))
        self.assertEqual(plan[0], WARM_UP)
        self.assertIn(PROJECTS, plan)
        self.assertIn(TECHNICAL, plan)

    def test_open_ended_grows_on_demand(self):
        s = E.new_session(config(total=None))
        for _ in range(len(s.plan) + 3):
            turn = E.begin_turn(s)
            turn.question = "Q?"
            E.submit_answer(s, "An answer.", evaluation=ev(6))
        self.assertGreater(len(s.plan), len(s.turns) - 1)
        self.assertFalse(E.is_complete(s))

    def test_fixed_interview_completes(self):
        s = answered_session([6, 6, 6], total=3)
        self.assertTrue(E.is_complete(s))


# ---------------------------------------------------------------------------------------------------------------
# Custom counts per section
# ---------------------------------------------------------------------------------------------------------------

CUSTOM = {SKILLS: 2, PROJECTS: 3, EXPERIENCE: 0, TECHNICAL: 1, HR: 2}


def run_custom(session, scores):
    """Answer every planned question with the given scores; returns (section, level, HUD progress) per turn."""
    seen = []
    for score in scores:
        turn = E.begin_turn(session)
        turn.question = f"Q{turn.index}?"
        seen.append((turn.section, turn.level, E.progress(session)))
        E.submit_answer(session, "An answer.", evaluation=ev(score))
    return seen


class TestCustomCounts(unittest.TestCase):
    def test_exact_sections_counts_order_total_and_clean_finish(self):
        s = E.new_session(config(section_counts=dict(CUSTOM), total=None))
        self.assertEqual(s.config.total, 8)
        self.assertEqual(s.plan, [SKILLS, SKILLS, PROJECTS, PROJECTS, PROJECTS, TECHNICAL, HR, HR])
        self.assertNotIn(WARM_UP, s.plan, "the user chooses every question")
        seen = run_custom(s, [6] * 7)
        self.assertFalse(E.is_complete(s), "one question still to go")
        seen += run_custom(s, [6])
        self.assertTrue(E.is_complete(s), "finishes right after the last planned answer")
        self.assertEqual([sec for sec, _, _ in seen], s.plan)
        self.assertEqual({sec: [x for x, _, _ in seen].count(sec) for sec in CUSTOM if CUSTOM[sec]},
                         {SKILLS: 2, PROJECTS: 3, TECHNICAL: 1, HR: 2})
        # HUD: section progress and overall progress, e.g. "Projects (2/3) · Overall 4/8".
        hud = [(p["section"], p["section_pos"], p["section_total"], p["number"], p["total"]) for _, _, p in seen]
        self.assertEqual(hud[0], (SKILLS, 1, 2, 1, 8))
        self.assertEqual(hud[3], (PROJECTS, 2, 3, 4, 8))
        self.assertEqual(hud[5], (TECHNICAL, 1, 1, 6, 8))
        self.assertEqual(hud[7], (HR, 2, 2, 8, 8))
        self.assertEqual(E.plan_summary(CUSTOM), "Total: 8 questions — Skills 2 · Projects 3 · Technical 1 · HR 2")

    def test_missing_experience_stays_zero(self):
        ticked = {**CUSTOM, EXPERIENCE: 4}   # Experience was ticked for an earlier resume
        self.assertEqual(E.normalize_counts(ticked, has_experience=False)[EXPERIENCE], 0)
        s = E.new_session(config(section_counts=ticked, has_experience=False))
        self.assertNotIn(EXPERIENCE, s.plan)
        self.assertEqual((s.config.total, s.config.section_counts[EXPERIENCE]), (8, 0))
        self.assertNotIn("Experience", E.plan_summary(ticked, has_experience=False))
        # The same choice with a resume that has a job keeps it, in order after Projects.
        with_job = E.new_session(config(section_counts=ticked, has_experience=True))
        self.assertEqual(with_job.plan[5:9], [EXPERIENCE] * 4)
        self.assertEqual(with_job.config.total, 12)

    def test_counts_are_clamped_and_unknown_sections_dropped(self):
        counts = E.normalize_counts({SKILLS: 99, PROJECTS: -3, TECHNICAL: "2", "Warm-up": 5, HR: None})
        self.assertEqual(counts, {SKILLS: 15, PROJECTS: 0, EXPERIENCE: 0, TECHNICAL: 2, HR: 0})

    def test_ladder_keeps_adapting_across_section_boundaries(self):
        s = E.new_session(config(section_counts=dict(CUSTOM)))
        seen = run_custom(s, [9, 9, 9, 9, 2, 2, 9, 9])
        levels = [lvl for _, lvl, _ in seen]
        self.assertEqual(levels, [1, 2, 3, 4, 5, 4, 3, 4])
        # Skills -> Projects (Q2 -> Q3) and Projects -> Technical (Q5 -> Q6): the level carries over, no reset.
        self.assertEqual((seen[1][0], seen[2][0], levels[2]), (SKILLS, PROJECTS, 3))
        self.assertEqual((seen[4][0], seen[5][0], levels[5]), (PROJECTS, TECHNICAL, 4))
        self.assertTrue(all(1 <= lvl <= 5 for lvl in levels))

    def test_total_zero_is_rejected(self):
        for counts in ({s: 0 for s in CUSTOM}, {EXPERIENCE: 3}):
            with self.subTest(counts=counts), self.assertRaises(E.PlanError):
                E.new_session(config(section_counts=counts, has_experience=False))
        self.assertEqual(E.plan_summary({}), "Total: 0 questions")

    def test_fixed_lengths_are_unchanged(self):
        self.assertFalse(config().custom)
        self.assertEqual(len(E.new_session(config(total=10)).plan), 10)
        self.assertEqual(E.new_session(config(total=5)).plan[0], WARM_UP)

    def test_practice_weak_section_after_a_custom_plan(self):
        s = E.new_session(config(section_counts=dict(CUSTOM)))
        run_custom(s, [8, 8, 2, 2, 2, 8, 8, 8])
        practice = E.practice_config(s)
        self.assertEqual((practice.focus, practice.total, practice.section_counts), ([PROJECTS], 5, {}))
        again = E.new_session(practice)
        self.assertEqual(again.plan, [PROJECTS] * 5)
        self.assertEqual(E.progress(again)["total"], 5)


# ---------------------------------------------------------------------------------------------------------------
# Delivery: fillers and words per minute
# ---------------------------------------------------------------------------------------------------------------

class TestDelivery(unittest.TestCase):
    def test_english_fillers(self):
        stats = M.filler_stats(["Um, so basically I, you know, built the API. Uh, it was, like, fast."])
        top = dict(stats["top"])
        self.assertEqual(stats["total"], 5)
        self.assertEqual(top.get("um"), 1)
        # "like" as a verb is not a filler; only the comma-wrapped ", like," is.
        self.assertEqual(M.filler_stats(["I like Python and would like to learn Go."])["total"], 0)
        self.assertEqual(M.filler_stats(["It was, like, really fast."])["top"], [("like", 1)])

    def test_hinglish_and_hindi_fillers(self):
        stats = M.filler_stats(["Matlab maine API banaya, yaar, toh basically caching lagayi. Dekho, yaani fast hua.",
                                "मतलब मैंने API बनाया, देखिए, यानी तेज़ हुआ।"])
        # Roman: matlab, yaar, toh basically, dekho, yaani (5); Devanagari: मतलब, देखिए, यानी (3)
        self.assertEqual(stats["total"], 8)
        self.assertEqual(M.filler_stats(["मतलब मैंने API बनाया, देखिए, यानी तेज़ हुआ।"])["total"], 3)

    def test_fillers_are_whole_words(self):
        self.assertEqual(M.filler_stats(["Umbrella summary: the user hummed and uhlans erred."])["total"], 0)

    def test_longest_phrase_counted_once(self):
        self.assertEqual(M.filler_stats(["toh basically it works"])["total"], 1)

    def test_words_per_minute(self):
        self.assertEqual(M.words_per_minute(130, 60), 130)
        self.assertEqual(M.words_per_minute(65, 30), 130)
        self.assertIsNone(M.words_per_minute(10, 2))     # too short to estimate
        self.assertIsNone(M.words_per_minute(10, None))  # typed answers have no timing

    def test_snapshot_uses_only_timed_voice_answers(self):
        s = answered_session([6, 6], mode="voice", seconds=10)
        snap = M.delivery_snapshot(s.turns)
        self.assertEqual(snap["voice_answers"], 2)
        self.assertIsNotNone(snap["wpm"])
        typed = M.delivery_snapshot(answered_session([6, 6]).turns)
        self.assertIsNone(typed["wpm"])


# ---------------------------------------------------------------------------------------------------------------
# Scorecard: weights always sum to exactly 100%
# ---------------------------------------------------------------------------------------------------------------

CAMERA_ON = {"status": "on", "samples": 40, "face": 96.0, "gaze": 78.0, "expression": 64.0, "stability": 88.0}


class TestScorecard(unittest.TestCase):
    def test_weights_camera_on(self):
        w = M.weights(True)
        self.assertEqual(w, {"correctness": 30.0, "clarity": 20.0, "relevance": 15.0, "delivery": 15.0,
                             "problem_solving": 10.0, "camera": 10.0})
        self.assertAlmostEqual(sum(w.values()), 100.0, places=6)

    def test_weights_camera_off_redistributed_proportionally(self):
        w = M.weights(False)
        self.assertNotIn("camera", w)
        self.assertEqual(w, {"correctness": 33.3, "clarity": 22.2, "relevance": 16.7, "delivery": 16.7,
                             "problem_solving": 11.1})
        self.assertAlmostEqual(sum(w.values()), 100.0, places=6)

    def test_card_with_camera(self):
        card = M.scorecard(answered_session([8, 8, 8], camera=CAMERA_ON))
        self.assertTrue(card["camera_on"])
        self.assertEqual(card["weights_sum"], 100.0)
        self.assertEqual(len(card["rows"]), 6)
        self.assertEqual(card["total"], round(sum(r["weight"] * r["score"] / 100 for r in card["rows"])))
        self.assertIn(card["verdict"], {"Interview Ready", "Strong", "Developing", "Needs Fundamentals"})

    def test_card_without_camera_never_shows_a_fake_zero(self):
        for camera in ({}, {"status": "off"}, {"status": "on", "samples": 2, "face": 90, "gaze": 90, "stability": 90},
                       {"status": "denied"}):
            card = M.scorecard(answered_session([8, 8], camera=camera))
            self.assertFalse(card["camera_on"], camera)
            self.assertEqual([r["key"] for r in card["rows"]],
                             ["correctness", "clarity", "relevance", "delivery", "problem_solving"])
            self.assertEqual(card["weights_sum"], 100.0)
            self.assertIsNone(card["camera"])

    def test_camera_without_expression_still_counts(self):
        camera = {**CAMERA_ON, "expression": None}
        self.assertTrue(M.camera_recorded(camera))
        self.assertAlmostEqual(M.camera_score(camera), (96 * .3 + 78 * .3 + 88 * .2) / .8, places=1)

    def test_perfect_and_empty_interviews(self):
        top = M.scorecard(answered_session([10, 10, 10], camera=CAMERA_ON | {"face": 100, "gaze": 100,
                                                                            "expression": 100, "stability": 100}))
        self.assertLessEqual(top["total"], 100)
        self.assertGreaterEqual(top["total"], 85)
        self.assertEqual(top["verdict"], "Interview Ready")
        empty = M.scorecard(E.new_session(config()))
        self.assertEqual(empty["total"], 0)
        self.assertEqual(empty["verdict"], "Needs Fundamentals")

    def test_verdict_bands(self):
        self.assertEqual(M.verdict(85), "Interview Ready")
        self.assertEqual(M.verdict(84), "Strong")
        self.assertEqual(M.verdict(70), "Strong")
        self.assertEqual(M.verdict(69), "Developing")
        self.assertEqual(M.verdict(50), "Developing")
        self.assertEqual(M.verdict(49), "Needs Fundamentals")

    def test_trail_and_sections(self):
        s = answered_session([9, 9, 3])
        card = M.scorecard(s)
        self.assertEqual(card["trail"], "L1 → L2 → L3")
        self.assertEqual(list(card["sections"])[0], WARM_UP)

    def test_weakest_section_is_never_warm_up(self):
        s = answered_session([1, 9, 4, 9, 9])
        self.assertNotEqual(E.weakest_section(s), WARM_UP)


# ---------------------------------------------------------------------------------------------------------------
# Feedback and export
# ---------------------------------------------------------------------------------------------------------------

class TestExport(unittest.TestCase):
    def setUp(self):
        self.session = answered_session([8, 6, 4], camera=CAMERA_ON)
        self.card = M.scorecard(self.session)
        with mock.patch("src.agents.nodes.call_llm_json", side_effect=RuntimeError("offline")):
            self.feedback = E.final_feedback(self.session, self.card)

    def test_feedback_has_exactly_three_strengths_and_improvements(self):
        self.assertEqual(len(self.feedback["strengths"]), 3)
        self.assertEqual(len(self.feedback["improvements"]), 3)
        self.assertTrue(self.feedback["estimated"])

    def test_markdown_report(self):
        md = R.report_markdown(self.session, self.card, self.feedback)
        self.assertIn(f"**Score: {self.card['total']} / 100%**", md)
        self.assertIn("| **Total** | **100.0%** |", md)
        self.assertIn("Face Expression & Eye Contact", md)
        self.assertIn("## Top 3 strengths", md)
        self.assertIn("### Q3", md)

    def test_markdown_camera_off_note(self):
        s = answered_session([7, 7])
        card = M.scorecard(s)
        md = R.report_markdown(s, card, E.fallback_feedback(s, card))
        self.assertIn("Camera: Not recorded", md)
        self.assertIn("shared proportionally", md)
        self.assertNotIn("Face Expression & Eye Contact |", md)

    def test_pdf_report(self):
        pdf = R.report_pdf(self.session, self.card, self.feedback)
        self.assertIsInstance(pdf, (bytes, bytearray))
        self.assertTrue(bytes(pdf).startswith(b"%PDF"))
        self.assertGreater(len(pdf), 1500)

    def test_pdf_with_devanagari_text_does_not_crash(self):
        s = E.new_session(config(language="hi", language_name="Hindi", script="Devanagari", total=1))
        turn = E.begin_turn(s)
        turn.question = "अपने प्रोजेक्ट के बारे में बताइए।"
        E.submit_answer(s, "मैंने FastAPI से API बनाया।", evaluation=ev(6))
        card = M.scorecard(s)
        pdf = R.report_pdf(s, card, E.fallback_feedback(s, card))
        self.assertTrue(bytes(pdf).startswith(b"%PDF"))
        self.assertIn("अपने प्रोजेक्ट", R.report_markdown(s, card, E.fallback_feedback(s, card)))


class TestHeuristicFallback(unittest.TestCase):
    def test_evaluator_down_uses_a_marked_estimate(self):
        s = E.new_session(config())
        turn = E.begin_turn(s)
        turn.question = "How did you build the Expense Tracker?"
        with mock.patch("src.agents.nodes.call_llm_json", side_effect=RuntimeError("all models failed")):
            E.submit_answer(s, "First I designed the FastAPI backend because React needed a REST API, then I added "
                               "JWT login and measured the result.")
        self.assertTrue(turn.estimated)
        self.assertGreater(turn.score, 0)
        self.assertLessEqual(turn.score, 10)

    def test_empty_answer_scores_zero(self):
        self.assertEqual(E.heuristic_eval("Q?", "", "")["score"], 0.0)

    def test_clean_question_strips_labels(self):
        self.assertEqual(E.clean_question("**Question 3:** Why FastAPI?"), "Why FastAPI?")

    def test_fallback_question_is_never_empty(self):
        for section in (WARM_UP, SKILLS, PROJECTS, EXPERIENCE, TECHNICAL, HR):
            self.assertTrue(E.fallback_question(Turn(index=1, section=section, level=1, question="")).strip())


if __name__ == "__main__":
    unittest.main()
