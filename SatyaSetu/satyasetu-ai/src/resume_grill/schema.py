"""Resume and interview Q&A data, and the block model every renderer reads.

`build_blocks(resume)` turns a `Resume` into an ordered dict of non-empty `Section`s. The HTML, PDF and DOCX
renderers only ever see these blocks, so the skip rule is enforced in ONE place: a section or field the user left
empty never becomes a block, so no renderer can print an empty heading, a stray label or "N/A".
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field, fields
from typing import Any, Dict, List, Optional

# Placeholder words that must never reach a resume: a field holding only one of these counts as empty.
_EMPTY_WORDS = {"", "n/a", "na", "none", "nil", "null", "-", "--", "nothing", "not applicable", "tbd"}


def clean(value: Any) -> str:
    """One trimmed line of text; placeholder values ("N/A", "none", "-") become ""."""
    text = " ".join(str(value or "").split())
    return "" if text.lower() in _EMPTY_WORDS else text


def clean_lines(value: Any) -> List[str]:
    """Bullet lines from a list or a multi-line string: bullets/numbers stripped, empty and "N/A" lines dropped."""
    raw = value if isinstance(value, (list, tuple)) else str(value or "").splitlines()
    out = []
    for line in raw:
        text = re.sub(r"^\s*(?:[-*•▪●–>]+|\d{1,2}[.)])\s*", "", str(line or ""))
        text = clean(text)
        if text:
            out.append(text)
    return out


def split_items(value: Any) -> List[str]:
    """Comma / semicolon / newline / pipe separated items (skills, languages, interests), de-duplicated."""
    # Split on separators outside brackets, so "AWS (EC2, S3)" stays one item.
    raw = value if isinstance(value, (list, tuple)) else re.split(r"[,;\n|](?![^()\[\]]*[)\]])", str(value or ""))
    seen, out = set(), []
    for item in raw:
        text = clean(item)
        if text and text.lower() not in seen:
            seen.add(text.lower())
            out.append(text)
    return out


def date_range(start: str, end: str) -> str:
    start, end = clean(start), clean(end)
    if start and end:
        return f"{start} – {end}"
    return start or end


def _from(cls, data: Any):
    """Build a dataclass from a dict, ignoring unknown keys (tolerant of older session data)."""
    if isinstance(data, cls):
        return data
    data = data if isinstance(data, dict) else {}
    names = {f.name for f in fields(cls)}
    return cls(**{k: v for k, v in data.items() if k in names})


# --------------------------------------------------------------------------------------------------------
# Resume data
# --------------------------------------------------------------------------------------------------------

@dataclass
class Personal:
    full_name: str = ""
    title: str = ""
    email: str = ""
    phone: str = ""
    location: str = ""
    linkedin: str = ""
    github: str = ""
    website: str = ""


@dataclass
class Education:
    degree: str = ""
    institute: str = ""
    location: str = ""
    start: str = ""
    end: str = ""
    score: str = ""
    coursework: str = ""


@dataclass
class Project:
    title: str = ""
    tech: str = ""
    link: str = ""
    start: str = ""
    end: str = ""
    bullets: List[str] = field(default_factory=list)


@dataclass
class Experience:
    role: str = ""
    company: str = ""
    location: str = ""
    start: str = ""
    end: str = ""
    bullets: List[str] = field(default_factory=list)


@dataclass
class Certification:
    name: str = ""
    issuer: str = ""
    date: str = ""
    link: str = ""


@dataclass
class Achievement:
    title: str = ""
    detail: str = ""
    date: str = ""


@dataclass
class CustomSection:
    heading: str = ""
    items: List[str] = field(default_factory=list)
    id: str = ""          # stable id: its block key is custom_<id>, so moving / hiding it survives edits


SKILL_GROUPS = [  # (key, label) in display order
    ("languages", "Languages"),
    ("frameworks", "Frameworks & Libraries"),
    ("tools", "Tools & Cloud"),
    ("databases", "Databases"),
    ("concepts", "Core Concepts"),
    ("soft", "Soft Skills"),
]


@dataclass
class Resume:
    personal: Personal = field(default_factory=Personal)
    summary: str = ""
    education: List[Education] = field(default_factory=list)
    skills: Dict[str, str] = field(default_factory=dict)  # group key -> comma separated items
    projects: List[Project] = field(default_factory=list)
    experience: List[Experience] = field(default_factory=list)
    certifications: List[Certification] = field(default_factory=list)
    achievements: List[Achievement] = field(default_factory=list)
    leadership: List[str] = field(default_factory=list)
    languages: str = ""   # spoken languages
    interests: str = ""
    custom_sections: List[CustomSection] = field(default_factory=list)
    section_titles: Dict[str, str] = field(default_factory=dict)  # renamed headings: block key -> title

    @classmethod
    def from_dict(cls, data: Optional[Dict[str, Any]]) -> "Resume":
        data = data or {}
        return cls(
            section_titles={str(k): str(v) for k, v in (data.get("section_titles") or {}).items() if clean(v)},
            personal=_from(Personal, data.get("personal")),
            summary=str(data.get("summary") or ""),
            education=[_from(Education, e) for e in data.get("education") or []],
            skills={str(k): str(v or "") for k, v in (data.get("skills") or {}).items()},
            projects=[_from(Project, p) for p in data.get("projects") or []],
            experience=[_from(Experience, e) for e in data.get("experience") or []],
            certifications=[_from(Certification, c) for c in data.get("certifications") or []],
            achievements=[_from(Achievement, a) for a in data.get("achievements") or []],
            leadership=list(data.get("leadership") or []),
            languages=str(data.get("languages") or ""),
            interests=str(data.get("interests") or ""),
            custom_sections=[_from(CustomSection, c) for c in data.get("custom_sections") or []],
        )

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @property
    def name(self) -> str:
        return clean(self.personal.full_name)


# --------------------------------------------------------------------------------------------------------
# Block model (renderer-neutral)
# --------------------------------------------------------------------------------------------------------

@dataclass
class Entry:
    """One item of a section: every field optional; renderers print only what is set."""
    title: str = ""      # bold first line (degree, role, project title, certificate)
    org: str = ""        # institute / company / issuer
    date: str = ""
    location: str = ""
    detail: str = ""     # one secondary line (tech stack, CGPA, coursework)
    link: str = ""
    bullets: List[str] = field(default_factory=list)


@dataclass
class Section:
    key: str             # summary, skills, education, experience, projects, certifications, achievements,
                         # leadership, languages, interests, custom_<n>
    title: str
    kind: str            # "text" | "skills" | "entries" | "list" | "chips"
    text: str = ""
    groups: List[tuple] = field(default_factory=list)   # skills: [(label, [items])]
    entries: List[Entry] = field(default_factory=list)
    items: List[str] = field(default_factory=list)


@dataclass
class Contact:
    kind: str    # email | phone | location | linkedin | github | website
    text: str    # as shown
    url: str = ""


def _url(value: str, kind: str) -> str:
    value = clean(value)
    if not value:
        return ""
    if kind == "email":
        return f"mailto:{value}"
    if kind == "phone":
        return "tel:" + re.sub(r"[^\d+]", "", value)
    if re.match(r"^[a-z][a-z0-9+.-]*://", value, re.I):
        return value if value.lower().startswith(("http://", "https://")) else ""
    return "https://" + value


def _short(value: str) -> str:
    """A link as printed on a resume: no scheme, no trailing slash."""
    return re.sub(r"^https?://(www\.)?", "", clean(value), flags=re.I).rstrip("/")


def contacts(resume: Resume) -> List[Contact]:
    p = resume.personal
    out = []
    for kind in ("email", "phone", "location", "linkedin", "github", "website"):
        value = clean(getattr(p, kind))
        if not value:
            continue
        shown = _short(value) if kind in ("linkedin", "github", "website") else value
        out.append(Contact(kind, shown, "" if kind == "location" else _url(value, kind)))
    return out


SECTION_TITLES = {
    "summary": "Summary",
    "skills": "Skills",
    "education": "Education",
    "experience": "Experience",
    "projects": "Projects",
    "certifications": "Certifications",
    "achievements": "Achievements & Awards",
    "leadership": "Leadership & Activities",
    "languages": "Languages",
    "interests": "Interests",
}


def build_blocks(resume: Resume) -> Dict[str, Section]:
    """Every non-empty section, keyed by section key (custom sections as custom_0, custom_1, ...).

    Entries with no visible text are dropped, and so is a section left with no entries."""
    blocks: Dict[str, Section] = {}

    summary = clean(resume.summary.replace("\n", " "))
    if summary:
        blocks["summary"] = Section("summary", SECTION_TITLES["summary"], "text", text=summary)

    groups = []
    for key, label in SKILL_GROUPS:
        items = split_items(resume.skills.get(key, ""))
        if items:
            groups.append((label, items))
    if groups:
        blocks["skills"] = Section("skills", SECTION_TITLES["skills"], "skills", groups=groups)

    edu = []
    for e in resume.education:
        coursework = clean(e.coursework)
        details = [clean(e.score), f"Coursework: {coursework}" if coursework else ""]
        entry = Entry(title=clean(e.degree), org=clean(e.institute), date=date_range(e.start, e.end),
                      location=clean(e.location), detail=" · ".join(d for d in details if d))
        if entry.title or entry.org:
            edu.append(entry)
    if edu:
        blocks["education"] = Section("education", SECTION_TITLES["education"], "entries", entries=edu)

    exp = []
    for e in resume.experience:
        entry = Entry(title=clean(e.role), org=clean(e.company), date=date_range(e.start, e.end),
                      location=clean(e.location), bullets=clean_lines(e.bullets))
        if entry.title or entry.org:
            exp.append(entry)
    if exp:
        blocks["experience"] = Section("experience", SECTION_TITLES["experience"], "entries", entries=exp)

    proj = []
    for p in resume.projects:
        tech = ", ".join(split_items(p.tech))
        entry = Entry(title=clean(p.title), date=date_range(p.start, p.end), detail=tech, link=_short(p.link),
                      bullets=clean_lines(p.bullets))
        if entry.title:
            proj.append(entry)
    if proj:
        blocks["projects"] = Section("projects", SECTION_TITLES["projects"], "entries", entries=proj)

    certs = []
    for c in resume.certifications:
        entry = Entry(title=clean(c.name), org=clean(c.issuer), date=clean(c.date), link=_short(c.link))
        if entry.title:
            certs.append(entry)
    if certs:
        blocks["certifications"] = Section("certifications", SECTION_TITLES["certifications"], "entries",
                                           entries=certs)

    ach = []
    for a in resume.achievements:
        entry = Entry(title=clean(a.title), date=clean(a.date), detail=clean(a.detail))
        if entry.title:
            ach.append(entry)
    if ach:
        blocks["achievements"] = Section("achievements", SECTION_TITLES["achievements"], "entries", entries=ach)

    lead = clean_lines(resume.leadership)
    if lead:
        blocks["leadership"] = Section("leadership", SECTION_TITLES["leadership"], "list", items=lead)
    langs = split_items(resume.languages)
    if langs:
        blocks["languages"] = Section("languages", SECTION_TITLES["languages"], "chips", items=langs)
    interests = split_items(resume.interests)
    if interests:
        blocks["interests"] = Section("interests", SECTION_TITLES["interests"], "chips", items=interests)

    n = 0
    for c in resume.custom_sections:
        heading, items = clean(c.heading), clean_lines(c.items)
        if heading and items:
            key = f"custom_{clean(c.id) or n}"
            blocks[key] = Section(key, heading, "list", items=items)
            n += 1
    for key, title in resume.section_titles.items():  # headings the user renamed in the editor
        if key in blocks and clean(title):
            blocks[key].title = clean(title)
    return blocks


def visible_blocks(resume: Resume, style: Optional["StyleConfig"] = None) -> Dict[str, Section]:
    """build_blocks without the sections the user hid in the editor (their content is kept, just not printed)."""
    blocks = build_blocks(resume)
    hidden = set(style.hidden_sections) if style else set()
    return {k: v for k, v in blocks.items() if k not in hidden}


# --------------------------------------------------------------------------------------------------------
# Style: the editor's design choices, applied identically by the HTML, PDF and DOCX renderers
# --------------------------------------------------------------------------------------------------------

@dataclass
class StyleConfig:
    """Every design choice of the live editor. A value left at None / "" / [] means "the template's own", so a
    template switch keeps what the user changed and takes the new template's defaults for everything else.
    `templates.look()` merges this with a template into the one set of numbers all three renderers draw with."""
    page_size: str = "A4"                     # A4 | Letter | Legal | Executive (templates.PAGE_SIZES)
    margin_mm: Optional[float] = None         # every side; None = the template's margin
    compact_fit: bool = False                 # "Compact 1-Page Fit": tighter margins / line height / gaps
    font_family: str = ""                     # templates.FONT_FAMILIES key; "" = the template's fonts
    body_pt: Optional[float] = None           # 8.5 - 12.0
    heading_scale: float = 1.0                # 1.0 - 1.45 x the template's heading size
    line_height: Optional[float] = None       # 1.15 - 1.50
    section_gap_pt: Optional[float] = None    # space between sections
    accent_color: str = ""                    # "#RRGGBB" or an accent preset name; "" = the template's accent
    heading_color: str = ""                   # section heading text; "" = the accent
    body_color: str = ""                      # body text; "" = near-black ink
    tint_color: str = ""                      # header band / sidebar tint; "" = a light tint of the accent
    section_order: List[str] = field(default_factory=list)    # block keys; [] = the template's order
    hidden_sections: List[str] = field(default_factory=list)  # block keys left out of every output
    target_pages: Optional[int] = None        # 1-4 pages the user asked for; None = auto (natural length, and a
                                              # nearly empty last page is tightened away)
    page_break_before: List[str] = field(default_factory=list)  # block keys that start on a new page

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Optional[Dict[str, Any]]) -> "StyleConfig":
        style = _from(cls, data)
        style.section_order = [str(k) for k in style.section_order or []]
        style.hidden_sections = [str(k) for k in style.hidden_sections or []]
        style.page_break_before = [str(k) for k in style.page_break_before or []]
        style.target_pages = clamp_pages(style.target_pages)
        return style


MAX_PAGES = 4


def clamp_pages(value: Any) -> Optional[int]:
    """A target page count: None (auto) or an int 1-MAX_PAGES."""
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    return max(1, min(MAX_PAGES, n))


def resume_to_text(resume: Resume, style: Optional[StyleConfig] = None) -> str:
    """Plain-text resume (what "Grill This Resume" sends to the griller), with the usual section headings. With the
    editor's `style`, hidden sections are left out (the grill asks only about what the recruiter will see) and
    sections follow the editor's order."""
    lines: List[str] = []
    if resume.name:
        lines.append(resume.name)
    if clean(resume.personal.title):
        lines.append(clean(resume.personal.title))
    info = [c.text for c in contacts(resume)]
    if info:
        lines.append(" | ".join(info))
    blocks = visible_blocks(resume, style)
    rank = {k: i for i, k in enumerate(style.section_order)} if style else {}
    for sec in sorted(blocks.values(), key=lambda b: rank.get(b.key, len(rank))):   # stable: unranked keep order
        lines += ["", sec.title.upper()]
        if sec.kind == "text":
            lines.append(sec.text)
        elif sec.kind == "skills":
            lines += [f"{label}: {', '.join(items)}" for label, items in sec.groups]
        elif sec.kind in ("list", "chips"):
            lines += [f"- {item}" for item in sec.items] if sec.kind == "list" else [", ".join(sec.items)]
        else:
            for e in sec.entries:
                head = " | ".join(x for x in (e.title, e.org, e.location, e.date) if x)
                lines.append(head)
                if e.detail:
                    lines.append(e.detail)
                if e.link:
                    lines.append(e.link)
                lines += [f"- {b}" for b in e.bullets]
    return "\n".join(lines).strip()


# --------------------------------------------------------------------------------------------------------
# Interview Q&A
# --------------------------------------------------------------------------------------------------------

QA_SECTIONS = ["Skills", "Projects", "Experience", "Technical", "HR & Behavioral"]
DIFFICULTIES = ["Easy", "Medium", "Hard"]


@dataclass
class InterviewQA:
    section: str
    difficulty: str
    question: str
    best_answer: str
    what_they_test: str = ""
    follow_up: str = ""
    tip: str = ""        # optional coaching note (e.g. "add your real metric"); never part of the spoken answer
    id: str = ""         # stable id (keys the question's widgets while more questions are added around it)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class GrillResult:
    candidate_name: str
    sections_found: List[str]
    questions: List[InterviewQA]
    target_role: str = ""
    difficulty: str = "Balanced"
    notes: List[str] = field(default_factory=list)   # e.g. "No internships found: Experience gets 0 questions"
    model_notes: List[str] = field(default_factory=list)
    targets: Dict[str, int] = field(default_factory=dict)   # questions asked for, per section

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "GrillResult":
        return cls(
            candidate_name=str(data.get("candidate_name") or ""),
            sections_found=list(data.get("sections_found") or []),
            questions=[_from(InterviewQA, q) for q in data.get("questions") or []],
            target_role=str(data.get("target_role") or ""),
            difficulty=str(data.get("difficulty") or "Balanced"),
            notes=list(data.get("notes") or []),
            model_notes=list(data.get("model_notes") or []),
            targets={str(k): int(v) for k, v in (data.get("targets") or {}).items()},
        )

    def counts(self) -> Dict[str, int]:
        out = {s: 0 for s in QA_SECTIONS}
        for q in self.questions:
            out[q.section] = out.get(q.section, 0) + 1
        return out
