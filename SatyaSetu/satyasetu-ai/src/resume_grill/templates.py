"""The 25 ResumeGrill templates (5 categories x 5), the ATS-safe accent presets and a sample profile.

A template is a style spec, not a file: the HTML, PDF and DOCX renderers each read the same fields, so a template
looks the same in the preview and in both downloads. The fields vary the real structure of the page:

    layout      single | sidebar_left | sidebar_right   (single column, or a main column plus a side column)
    side_w      side column share of the width (0.28 - 0.42)
    side_fill   none | tint | solid                     (side column background; solid = accent with white text)
    header      center | left | split | band | tint | sidebar   (name block style; "sidebar" puts it in the side column)
    heading     rule | caps_rule | smallcaps | plain | bar | band | boxed | dot | short | double
    font        sans | serif   (body)       name_font  sans | serif
    size        body size in pt (9.5 - 11)
    dates       right | inline | gutter     (gutter = dates in a left column; timeline adds a line and dots)
    skills      grouped | table | chips | inline | bullets
    order       section order; "custom" marks where user-added sections go
    side        section keys placed in the side column (sidebar layouts only)

Every font is a standard PDF core font (Helvetica / Times), so PDFs stay small, selectable and ATS-parseable.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Tuple

CATEGORIES = [
    "ATS-Friendly & Classic",
    "Software, Data & AI Tech",
    "Business, Finance & Consulting",
    "Creative, Design & Modern",
    "Academic, Specialized & Core Eng",
]

# Dark, high-contrast accents only (each passes WCAG AA as text on white), so every pick stays ATS- and print-safe.
ACCENTS: Dict[str, str] = {
    "Navy": "#1F3A5F",
    "Indigo": "#3730A3",
    "Slate": "#334155",
    "Charcoal": "#2B2B2B",
    "Forest": "#1F5130",
    "Burgundy": "#7A1F2B",
}

ALL_KEYS = ["summary", "skills", "experience", "projects", "education", "certifications", "achievements",
            "leadership", "custom", "languages", "interests"]


@dataclass(frozen=True)
class Template:
    id: str
    name: str
    category: str
    best_for: str
    accent: str
    layout: str = "single"
    header: str = "center"
    heading: str = "rule"
    font: str = "sans"
    name_font: str = "sans"
    size: float = 10.0
    dates: str = "right"
    skills: str = "grouped"
    order: Tuple[str, ...] = tuple(ALL_KEYS)
    side: Tuple[str, ...] = ()
    side_w: float = 0.32
    side_fill: str = "none"
    caps_name: bool = False
    timeline: bool = False
    tags: Tuple[str, ...] = field(default_factory=tuple)

    @property
    def two_column(self) -> bool:
        return self.layout != "single"


def _t(*args, **kw) -> Template:
    for key in ("order", "side", "tags"):
        if key in kw:
            kw[key] = tuple(kw[key])
    return Template(*args, **kw)


A, T, B, C, R = CATEGORIES
_NAVY, _INDIGO, _SLATE, _CHAR, _FOREST, _BURG = ACCENTS.values()

TEMPLATES: List[Template] = [
    # --- ATS-Friendly & Classic --------------------------------------------------------------------------
    _t("classic_chronological", "Classic Chronological", A, "Any role, any recruiter: the safe default",
       _CHAR, header="center", heading="caps_rule", font="serif", name_font="serif",
       order=["summary", "experience", "projects", "education", "skills", "certifications", "achievements",
              "leadership", "custom", "languages", "interests"]),
    _t("ats_minimalist", "ATS Minimalist", A, "Online portals and strict ATS parsers",
       _SLATE, header="left", heading="plain", dates="inline", skills="inline", size=10.0,
       order=["summary", "skills", "experience", "projects", "education", "certifications", "achievements",
              "leadership", "custom", "languages", "interests"]),
    _t("harvard_academic", "Harvard Academic", A, "Students and grads from strong programs",
       _NAVY, header="center", heading="smallcaps", font="serif", name_font="serif", caps_name=True,
       order=["education", "experience", "projects", "leadership", "achievements", "certifications", "skills",
              "custom", "languages", "interests", "summary"]),
    _t("corporate_executive", "Corporate Executive", A, "Senior and leadership roles",
       _NAVY, header="band", heading="bar", size=10.5, skills="table",
       order=["summary", "experience", "achievements", "projects", "education", "certifications", "skills",
              "leadership", "custom", "languages", "interests"]),
    _t("simple_freshers", "Simple Freshers", A, "First job, campus placements",
       _INDIGO, header="center", heading="rule", size=10.5,
       order=["summary", "education", "skills", "projects", "experience", "certifications", "achievements",
              "leadership", "custom", "languages", "interests"]),

    # --- Software, Data & AI Tech --------------------------------------------------------------------------
    _t("modern_tech_pro", "Modern Tech Pro", T, "Software engineers with a broad stack",
       _INDIGO, layout="sidebar_left", side_fill="tint", header="left", heading="bar", skills="chips",
       side=["skills", "certifications", "languages", "interests"], side_w=0.32,
       order=["summary", "experience", "projects", "education", "achievements", "leadership", "custom",
              "skills", "certifications", "languages", "interests"]),
    _t("faang_single", "FAANG Single-Column", T, "Big-tech SWE loops: dense, impact-first",
       _CHAR, header="split", heading="caps_rule", size=9.5, skills="table",
       order=["experience", "projects", "education", "skills", "achievements", "certifications", "leadership",
              "custom", "summary", "languages", "interests"]),
    _t("data_science_ml", "Data Science & ML", T, "Data scientists, ML and AI engineers",
       _FOREST, header="left", heading="short", skills="chips",
       order=["summary", "skills", "projects", "experience", "education", "certifications", "achievements",
              "custom", "leadership", "languages", "interests"]),
    _t("devops_cloud_grid", "DevOps & Cloud Grid", T, "DevOps, SRE and cloud engineers",
       _SLATE, layout="sidebar_right", header="band", heading="boxed", skills="bullets", side_w=0.38,
       side=["skills", "certifications", "education", "languages", "interests"],
       order=["summary", "experience", "projects", "achievements", "leadership", "custom", "skills",
              "certifications", "education", "languages", "interests"]),
    _t("fullstack_two_column", "Full-Stack Two-Column", T, "Full-stack and web developers",
       _INDIGO, layout="sidebar_right", side_fill="tint", header="center", heading="dot", skills="chips",
       side=["skills", "education", "certifications", "languages", "interests"], side_w=0.34,
       order=["summary", "projects", "experience", "achievements", "leadership", "custom", "skills",
              "education", "certifications", "languages", "interests"]),

    # --- Business, Finance & Consulting -------------------------------------------------------------------
    _t("mckinsey_consulting", "McKinsey Consulting", B, "Consulting and strategy applications",
       _NAVY, header="center", heading="caps_rule", font="serif", name_font="serif", caps_name=True,
       skills="inline",
       order=["summary", "experience", "education", "leadership", "achievements", "projects", "certifications",
              "skills", "custom", "languages", "interests"]),
    _t("wall_street_finance", "Wall Street Finance", B, "IB, PE, equity research, finance",
       _CHAR, header="center", heading="double", font="serif", name_font="serif", size=9.5, skills="inline",
       order=["education", "experience", "projects", "leadership", "achievements", "certifications", "skills",
              "custom", "languages", "interests", "summary"]),
    _t("product_manager_split", "Product Manager Split", B, "Product and program managers",
       _INDIGO, layout="sidebar_left", header="split", heading="bar", skills="bullets", side_w=0.30,
       side=["skills", "education", "certifications", "languages", "interests"],
       order=["summary", "experience", "projects", "achievements", "leadership", "custom", "skills", "education",
              "certifications", "languages", "interests"]),
    _t("business_analyst_clean", "Business Analyst Clean", B, "Business, data and MIS analysts",
       _SLATE, header="left", heading="short", skills="table",
       order=["summary", "skills", "experience", "projects", "education", "certifications", "achievements",
              "leadership", "custom", "languages", "interests"]),
    _t("operations_supply_chain", "Operations & Supply Chain", B, "Operations, logistics, supply chain",
       _FOREST, header="tint", heading="band", dates="inline",
       order=["summary", "experience", "achievements", "projects", "certifications", "education", "skills",
              "leadership", "custom", "languages", "interests"]),

    # --- Creative, Design & Modern ----------------------------------------------------------------------
    _t("minimalist_editorial", "Minimalist Editorial", C, "Designers, writers, content roles",
       _CHAR, header="left", heading="plain", name_font="serif", dates="gutter", skills="inline", size=10.0,
       order=["summary", "experience", "projects", "education", "skills", "achievements", "certifications",
              "leadership", "custom", "languages", "interests"]),
    _t("accent_sidebar_pro", "Accent Sidebar Pro", C, "Stand out while staying parseable",
       _BURG, layout="sidebar_left", side_fill="solid", header="sidebar", heading="caps_rule", skills="bullets",
       side=["skills", "languages", "interests", "certifications"], side_w=0.33,
       order=["summary", "experience", "projects", "education", "achievements", "leadership", "custom", "skills",
              "languages", "interests", "certifications"]),
    _t("nordic_clean", "Nordic Clean", C, "Calm, airy look for modern teams",
       _SLATE, header="left", heading="dot", skills="chips", size=10.0,
       order=["summary", "experience", "projects", "skills", "education", "certifications", "achievements",
              "leadership", "custom", "languages", "interests"]),
    _t("bold_header_modern", "Bold Header Modern", C, "Startups and marketing roles",
       _BURG, header="band", heading="bar", skills="chips", size=10.5,
       order=["summary", "skills", "experience", "projects", "achievements", "education", "certifications",
              "leadership", "custom", "languages", "interests"]),
    _t("timeline_visual", "Timeline Visual", C, "Showing a clear career progression",
       _INDIGO, header="left", heading="rule", dates="gutter", timeline=True,
       order=["summary", "experience", "education", "projects", "skills", "certifications", "achievements",
              "leadership", "custom", "languages", "interests"]),

    # --- Academic, Specialized & Core Eng -----------------------------------------------------------------
    _t("research_cv", "Research & Publication CV", R, "PhD, research and teaching posts",
       _NAVY, header="center", heading="smallcaps", font="serif", name_font="serif",
       order=["summary", "education", "custom", "experience", "projects", "achievements", "certifications",
              "skills", "leadership", "languages", "interests"]),
    _t("core_engineering_spec", "Core Engineering Spec", R, "Mechanical, civil, electrical, ECE",
       _SLATE, header="split", heading="boxed", skills="table",
       order=["summary", "skills", "experience", "projects", "education", "certifications", "achievements",
              "leadership", "custom", "languages", "interests"]),
    _t("functional_skills_first", "Functional Skills-First", R, "Career switchers and gaps",
       _FOREST, header="center", heading="caps_rule", skills="bullets", size=10.5,
       order=["summary", "skills", "achievements", "projects", "experience", "education", "certifications",
              "leadership", "custom", "languages", "interests"]),
    _t("hybrid_impact", "Hybrid Impact", R, "Experienced hires: skills plus track record",
       _BURG, layout="sidebar_right", header="split", heading="short", skills="grouped", side_w=0.30,
       side=["skills", "certifications", "languages", "interests"],
       order=["summary", "achievements", "experience", "projects", "education", "leadership", "custom",
              "skills", "certifications", "languages", "interests"]),
    _t("intern_entry_compact", "Intern & Entry Compact", R, "Internship applications: one tight page",
       _INDIGO, header="split", heading="caps_rule", size=9.5, dates="inline", skills="inline",
       order=["education", "skills", "projects", "experience", "achievements", "certifications", "leadership",
              "custom", "summary", "languages", "interests"]),
]

BY_ID: Dict[str, Template] = {t.id: t for t in TEMPLATES}
DEFAULT_ID = "classic_chronological"


def get(template_id: str) -> Template:
    return BY_ID.get(template_id) or BY_ID[DEFAULT_ID]


def in_category(category: str) -> List[Template]:
    return [t for t in TEMPLATES if t.category == category]


def accent_for(template: Template, accent: str = "") -> str:
    """The accent hex: a preset name ("Navy"), a hex, or "" for the template's own."""
    if accent in ACCENTS:
        return ACCENTS[accent]
    if isinstance(accent, str) and len(accent) == 7 and accent.startswith("#"):
        return accent
    return template.accent


def arrange(template: Template, keys: List[str]) -> Tuple[List[str], List[str]]:
    """(main column keys, side column keys) for the non-empty section keys, in the template's order.

    Custom sections (custom_0, custom_1, ...) go where the template's order says "custom"; a key the order does
    not name is appended to the main column, so no section is ever lost."""
    present = list(keys)
    customs = [k for k in present if k.startswith("custom_")]
    ordered: List[str] = []
    for key in template.order:
        if key == "custom":
            ordered += customs
        elif key in present:
            ordered.append(key)
    ordered += [k for k in present if k not in ordered]
    if not template.two_column:
        return ordered, []
    side = [k for k in ordered if k in template.side]
    main = [k for k in ordered if k not in side]
    if not main:  # nothing but side sections: use one column
        return side, []
    return main, side


# --------------------------------------------------------------------------------------------------------
# Sample profile ("Load Sample Profile"): fictional, so every template can be tried in one click
# --------------------------------------------------------------------------------------------------------

SAMPLE_PROFILE: Dict = {
    "personal": {
        "full_name": "Aarav Sharma",
        "title": "Software Engineer (Backend & AI)",
        "email": "aarav.sharma@example.com",
        "phone": "+91 98765 43210",
        "location": "Bengaluru, India",
        "linkedin": "linkedin.com/in/aarav-sharma-example",
        "github": "github.com/aarav-example",
        "website": "aarav.dev",
    },
    "summary": ("Backend-focused software engineer with hands-on experience building Python APIs, retrieval-"
                "augmented generation systems and data pipelines. Comfortable owning a feature end to end, from "
                "schema design to deployment on the cloud."),
    "education": [
        {"degree": "B.Tech in Computer Science and Engineering", "institute": "National Institute of Technology",
         "location": "Tiruchirappalli", "start": "2021", "end": "2025", "score": "CGPA 8.7/10",
         "coursework": "Data Structures, Operating Systems, DBMS, Computer Networks, Machine Learning"},
        {"degree": "Class XII (CBSE)", "institute": "Delhi Public School", "location": "Pune", "start": "",
         "end": "2021", "score": "92.4%", "coursework": ""},
    ],
    "skills": {
        "languages": "Python, Java, SQL, JavaScript",
        "frameworks": "FastAPI, Django, React, LangChain, PyTorch",
        "tools": "Docker, Git, AWS (EC2, S3), GitHub Actions, Linux",
        "databases": "PostgreSQL, MongoDB, Redis, Qdrant",
        "concepts": "REST APIs, System Design, OOP, RAG, CI/CD",
        "soft": "Ownership, Clear writing, Mentoring",
    },
    "projects": [
        {"title": "DocQuery: RAG search over company PDFs", "tech": "Python, FastAPI, Qdrant, LangChain",
         "link": "github.com/aarav-example/docquery", "start": "Jan 2025", "end": "Mar 2025",
         "bullets": ["Built a hybrid retriever combining BM25 and dense embeddings with a cross-encoder reranker",
                     "Added an answer verifier that rejects responses not supported by retrieved passages",
                     "Containerised the service with Docker and deployed it on an AWS EC2 instance"]},
        {"title": "CampusCart: student marketplace", "tech": "React, Django, PostgreSQL",
         "link": "", "start": "Aug 2024", "end": "Nov 2024",
         "bullets": ["Designed the listing and chat data model in PostgreSQL with indexed search",
                     "Implemented JWT authentication and role-based access for buyers and sellers"]},
    ],
    "experience": [
        {"role": "Software Engineering Intern", "company": "Finlytics Pvt. Ltd.", "location": "Bengaluru",
         "start": "May 2024", "end": "Jul 2024",
         "bullets": ["Built REST endpoints in FastAPI for the transaction reconciliation service",
                     "Wrote PostgreSQL queries and indexes for the monthly reporting job",
                     "Added unit tests with pytest and set up a GitHub Actions pipeline"]},
    ],
    "certifications": [
        {"name": "AWS Certified Cloud Practitioner", "issuer": "Amazon Web Services", "date": "2024", "link": ""},
        {"name": "Deep Learning Specialization", "issuer": "Coursera", "date": "2023", "link": ""},
    ],
    "achievements": [
        {"title": "Finalist, Smart India Hackathon", "detail": "Built an offline-first crop advisory app",
         "date": "2023"},
        {"title": "Top 5% in LeetCode weekly contests", "detail": "", "date": "2024"},
    ],
    "leadership": ["Coordinator, Coding Club: ran weekly DSA sessions for juniors",
                   "Volunteer, NSS: digital literacy drive in nearby villages"],
    "languages": "English, Hindi, Tamil",
    "interests": "Open source, Chess, Trekking",
    "custom_sections": [
        {"heading": "Open Source", "items": ["Contributed documentation fixes and a bug fix to LangChain",
                                             "Maintainer of a small Python CLI for PDF text extraction"]},
    ],
}
