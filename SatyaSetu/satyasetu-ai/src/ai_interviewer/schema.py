"""Data for one AI Interviewer session: the setup, every question / answer turn, and the live state.

Everything lives in st.session_state only (the page holds one `Session`); nothing here touches a disk or a
database, so Guest Mode stays write-free.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional

# --- Setup choices -------------------------------------------------------------------------------------------

CANDIDATE_LEVELS = ("College Student", "Fresher (0–1 yr)", "Experienced (1–3 yrs)", "Senior (3+ yrs)")

WARM_UP, SKILLS, PROJECTS, EXPERIENCE, TECHNICAL, HR = (
    "Warm-up", "Skills", "Projects", "Experience", "Technical", "HR & Behavioral")
SECTIONS = (WARM_UP, SKILLS, PROJECTS, EXPERIENCE, TECHNICAL, HR)

FULL_INTERVIEW = "Full Realistic Interview"
# Targetable sections as the wizard labels them -> the canonical section.
TARGETS: Dict[str, str] = {
    "Skills": SKILLS,
    "Projects": PROJECTS,
    "Internship / Experience": EXPERIENCE,
    "Technical Round": TECHNICAL,
    "HR & Behavioral": HR,
}

LENGTHS: Dict[str, Optional[int]] = {
    "Quick (5 Qs)": 5,
    "Standard (10 Qs)": 10,
    "Full (15 Qs)": 15,
    "Open-Ended (until End Interview)": None,
}

CUSTOM_LENGTH = "Custom counts per section"
# "Custom counts per section": the sections the user sets a count for, in interview order (no Warm-up: the user
# chooses every question), with their short labels for the summary line.
CUSTOM_SECTIONS = (SKILLS, PROJECTS, EXPERIENCE, TECHNICAL, HR)
SHORT_LABELS: Dict[str, str] = {SKILLS: "Skills", PROJECTS: "Projects", EXPERIENCE: "Experience",
                                TECHNICAL: "Technical", HR: "HR"}
MIN_SECTION_COUNT, MAX_SECTION_COUNT = 1, 15   # per enabled section (an unticked section is 0)
DEFAULT_SECTION_COUNTS: Dict[str, int] = {SKILLS: 2, PROJECTS: 3, EXPERIENCE: 2, TECHNICAL: 3, HR: 2}

MIN_LEVEL, MAX_LEVEL = 1, 5
LEVEL_UP_AT = 7.5     # score >= this: harder follow-up (+1)
HOLD_AT = 4.5         # 4.5 - 7.4: hold the level and probe the missed point; below: gentler question (-1)

# What each difficulty level asks for (fed to the question prompt).
LEVEL_GUIDE: Dict[int, str] = {
    1: "Level 1 (welcoming): a simple, friendly opener or a basic 'what / why' question about something on the "
       "resume. Build confidence.",
    2: "Level 2 (foundational): explain a concept or a choice the candidate made, in their own words.",
    3: "Level 3 (applied): how exactly it works or was built, steps taken, a concrete situation, a small "
       "trade-off.",
    4: "Level 4 (challenging): trade-offs, edge cases, failure modes, debugging, measuring impact, a scenario "
       "the candidate must reason through.",
    5: "Level 5 (expert): system design or scaling at a larger scope, deep trade-off analysis, what they would "
       "change and why, cross-questioning their own decisions.",
}


@dataclass
class InterviewConfig:
    """The wizard's choices. `resume_text` is ALREADY redacted (no name, email, phone or links)."""

    resume_text: str
    role: str
    candidate_level: str = CANDIDATE_LEVELS[1]
    jd: str = ""
    language: str = "en"               # a VaaniSetu LANGUAGES code: en, hinglish, hi, bn, mr, bho, mai
    language_name: str = "English"     # e.g. "Hinglish"
    script: str = "Latin"              # script every question and reply must use
    language_rule: str = "Reply only in clear, simple English."
    voice: str = "en-IN-NeerjaNeural"  # edge-tts voice id for the spoken question
    focus: List[str] = field(default_factory=lambda: [FULL_INTERVIEW])   # FULL_INTERVIEW or canonical sections
    total: Optional[int] = 10          # None = open-ended (until End Interview)
    camera: bool = False
    has_experience: bool = True        # False: the Experience section is skipped (never invented)
    # "Custom counts per section": exact questions per section (CUSTOM_SECTIONS), {} = one of the fixed lengths.
    # engine.new_session normalizes it (Experience 0 without experience) and sets `total` to its sum.
    section_counts: Dict[str, int] = field(default_factory=dict)

    @property
    def full(self) -> bool:
        return FULL_INTERVIEW in self.focus or not self.focus

    @property
    def custom(self) -> bool:
        return bool(self.section_counts)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class Turn:
    """One question and (once given) its answer and silent evaluation."""

    index: int                    # 1-based question number
    section: str
    level: int                    # difficulty the question was asked at (1..5)
    question: str
    answer: str = ""
    mode: str = ""                # "typed" | "voice" | "skipped" ("" = not answered yet)
    seconds: Optional[float] = None   # length of a spoken answer (for words per minute)
    score: Optional[float] = None     # 0..10 overall
    subscores: Dict[str, float] = field(default_factory=dict)  # correctness, depth, relevance, clarity, problem_solving
    well: str = ""
    missing: str = ""
    ideal_answer: str = ""
    decision: str = ""            # "up" | "hold" | "down" (the ladder's move after this answer)
    estimated: bool = False       # True when the AI evaluator was unavailable and a heuristic scored it

    @property
    def answered(self) -> bool:
        return bool(self.mode)

    @property
    def skipped(self) -> bool:
        return self.mode == "skipped"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class Session:
    config: InterviewConfig
    plan: List[str] = field(default_factory=list)     # section of each planned question (grows when open-ended)
    turns: List[Turn] = field(default_factory=list)
    level: int = 1                                    # current difficulty
    ended: bool = False
    camera: Dict[str, Any] = field(default_factory=dict)   # browser-side metrics (percentages), {} = not recorded
    # The detected candidate name: kept ONLY to redact answers before they are sent; never sent, shown or exported.
    name: str = field(default="", repr=False)

    @property
    def current(self) -> Optional[Turn]:
        return self.turns[-1] if self.turns and not self.turns[-1].answered else None

    @property
    def answered(self) -> List[Turn]:
        return [t for t in self.turns if t.answered]

    @property
    def trail(self) -> List[int]:
        """Difficulty of every question asked, in order (e.g. [1, 2, 3, 3, 4])."""
        return [t.level for t in self.turns]

    def to_dict(self) -> Dict[str, Any]:
        return {"config": self.config.to_dict(), "plan": list(self.plan), "turns": [t.to_dict() for t in self.turns],
                "level": self.level, "ended": self.ended, "camera": dict(self.camera)}
