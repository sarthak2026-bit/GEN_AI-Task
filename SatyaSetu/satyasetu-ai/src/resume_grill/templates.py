"""The 50 ResumeGrill templates (5 categories x 10), the ATS-safe accent presets and two fictional profiles.

A template is a style spec, not a file: the HTML, PDF and DOCX renderers each read the same fields, so a template
looks the same in the preview and in both downloads. The fields vary the real structure of the page, not just
its colour:

    layout      single | sidebar_left | sidebar_right | top_grid
                (top_grid = a row of 2-3 short sections side by side under the header, then one column)
    side_w      side column share of the width (0.26 - 0.42, sidebar layouts)
    side_fill   none | tint | solid | line   (side column background; solid = accent with white text;
                line = an accent divider instead of a grey one)
    header      center | left | split | band | tint | sidebar | right | boxed | rule_stack | monogram
                ("sidebar" puts the name block in the side column; "monogram" adds an initials badge)
    heading     rule | caps_rule | smallcaps | plain | bar | band | boxed | dot | short | double
                | numbered | tag | rule_after | side_label   (side_label = headings in a left label column)
    font        sans | serif   (body)       name_font  sans | serif
    size        body size in pt (9 - 10.5)
    dates       right | inline | gutter | below   (gutter = dates in a left column; timeline adds a line and dots)
    skills      grouped | table | chips | inline | bullets | columns | compact
    order       section order; "custom" marks where user-added sections go
    side        section keys placed in the side column / the top grid
    margin      page margin in mm (11 - 16), the same in PDF, DOCX and the preview
    lh          line height (1.22 - 1.35)
    density     compact | normal | airy   (vertical rhythm between sections and entries)

Every page is A4 (210 x 297 mm). Every font is a standard PDF core font (Helvetica / Times), so PDFs stay small,
selectable and ATS-parseable.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

CATEGORIES = [
    "ATS-Friendly & Classic",
    "Software, Data & AI Tech",
    "Business, Finance & Consulting",
    "Creative, Design & Modern",
    "Academic, Core Eng & Freshers",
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

A4_W_MM, A4_H_MM = 210.0, 297.0
DENSITY = {"compact": 0.72, "normal": 1.0, "airy": 1.25}   # multiplies section / entry gaps
# The fields that make up a template's structure (what the distinctness test compares).
STRUCTURE = ("layout", "header", "heading", "font", "name_font", "dates", "skills", "side_fill", "density",
             "caps_name", "timeline")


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
    margin: float = 14.0
    lh: float = 1.28
    density: str = "normal"
    tags: Tuple[str, ...] = field(default_factory=tuple)

    @property
    def two_column(self) -> bool:
        return self.layout in ("sidebar_left", "sidebar_right")

    @property
    def grid(self) -> bool:
        return self.layout == "top_grid"

    @property
    def side_heading(self) -> str:
        """Heading style inside a side column or a top-grid cell (a label column does not fit there)."""
        return "caps_rule" if self.heading == "side_label" else self.heading

    def signature(self) -> Tuple:
        return tuple(getattr(self, f) for f in STRUCTURE) + (self.order[:3], round(self.side_w, 2)
                                                             if self.two_column else 0)

    def searchable(self) -> str:
        return " ".join([self.name, self.category, self.best_for, *self.tags]).lower()


def _t(*args, **kw) -> Template:
    for key in ("order", "side", "tags"):
        if key in kw:
            kw[key] = tuple(kw[key])
    return Template(*args, **kw)


A, T, B, C, R = CATEGORIES
_NAVY, _INDIGO, _SLATE, _CHAR, _FOREST, _BURG = ACCENTS.values()


def _o(*first: str) -> List[str]:
    """A section order: the given keys first, then the rest in the default order."""
    return list(first) + [k for k in ALL_KEYS if k not in first]


TEMPLATES: List[Template] = [
    # --- ATS-Friendly & Classic -------------------------------------------------------------------------------
    _t("classic_chronological", "Classic Chronological", A, "Any role, any recruiter: the safe default",
       _CHAR, header="center", heading="caps_rule", font="serif", name_font="serif", margin=15, lh=1.3,
       order=_o("summary", "experience", "projects", "education", "skills")),
    _t("ats_minimalist", "ATS Minimalist", A, "Online portals and strict ATS parsers",
       _SLATE, header="left", heading="plain", dates="inline", skills="inline", margin=13, lh=1.26,
       order=_o("summary", "skills", "experience", "projects", "education")),
    _t("harvard_academic", "Harvard Academic", A, "Students and grads from strong programs",
       _NAVY, header="center", heading="smallcaps", font="serif", name_font="serif", caps_name=True, margin=14,
       lh=1.28, order=_o("education", "experience", "projects", "leadership", "achievements")),
    _t("corporate_executive", "Corporate Executive", A, "Senior and leadership roles",
       _NAVY, header="band", heading="bar", size=10.5, skills="table", margin=16, lh=1.32, density="airy",
       order=_o("summary", "experience", "achievements", "projects", "education")),
    _t("simple_freshers", "Simple Freshers", A, "First job, campus placements",
       _INDIGO, header="center", heading="rule", size=10.5, margin=15, lh=1.32,
       order=_o("summary", "education", "skills", "projects", "experience")),
    _t("ats_plain_text", "Plain-Text ATS", A, "Portals that strip formatting: pure text, nothing to break",
       _CHAR, header="rule_stack", heading="rule_after", dates="below", skills="compact", size=9.5, margin=12,
       lh=1.24, density="compact", order=_o("summary", "experience", "projects", "skills", "education"),
       tags=["ats", "plain"]),
    _t("right_aligned_classic", "Right-Aligned Classic", A, "Traditional employers that like a formal look",
       _NAVY, header="right", heading="rule", font="serif", name_font="serif", caps_name=True, margin=16, lh=1.3,
       density="airy", order=_o("experience", "education", "projects", "skills", "summary"), tags=["formal"]),
    _t("boxed_header_professional", "Boxed Header Professional", A, "Clean corporate applications",
       _SLATE, header="boxed", heading="caps_rule", dates="inline", skills="table", margin=14, lh=1.27,
       order=_o("summary", "experience", "skills", "projects", "education")),
    _t("side_label_professional", "Side-Label Professional", A, "Recruiters who skim: headings in a margin",
       _CHAR, header="left", heading="side_label", name_font="serif", skills="inline", margin=14, lh=1.27,
       order=_o("summary", "experience", "projects", "education", "skills"), tags=["skim", "label"]),
    _t("two_line_chronological", "Two-Line Chronological", A, "Long titles and company names",
       _FOREST, header="center", heading="numbered", font="serif", name_font="serif", dates="below", margin=15,
       lh=1.3, order=_o("summary", "experience", "education", "projects", "skills")),

    # --- Software, Data & AI Tech -----------------------------------------------------------------------------
    _t("modern_tech_pro", "Modern Tech Pro", T, "Software engineers with a broad stack",
       _INDIGO, layout="sidebar_left", side_fill="tint", header="left", heading="bar", skills="chips",
       side=["skills", "certifications", "languages", "interests"], side_w=0.32, margin=13, lh=1.28,
       order=_o("summary", "experience", "projects", "education", "achievements", "leadership", "custom")),
    _t("faang_single", "FAANG Single-Column", T, "Big-tech SWE loops: dense, impact-first",
       _CHAR, header="split", heading="caps_rule", size=9.5, skills="table", margin=11, lh=1.22,
       density="compact", order=_o("experience", "projects", "education", "skills", "achievements")),
    _t("data_science_ml", "Data Science & ML", T, "Data scientists, ML and AI engineers",
       _FOREST, header="left", heading="short", skills="chips", margin=14, lh=1.3,
       order=_o("summary", "skills", "projects", "experience", "education")),
    _t("devops_cloud_grid", "DevOps & Cloud Grid", T, "DevOps, SRE and cloud engineers",
       _SLATE, layout="sidebar_right", header="band", heading="boxed", skills="bullets", side_w=0.38,
       side=["skills", "certifications", "education", "languages", "interests"], margin=13, lh=1.27,
       order=_o("summary", "experience", "projects", "achievements", "leadership", "custom")),
    _t("fullstack_two_column", "Full-Stack Two-Column", T, "Full-stack and web developers",
       _INDIGO, layout="sidebar_right", side_fill="tint", header="center", heading="dot", skills="chips",
       side=["skills", "education", "certifications", "languages", "interests"], side_w=0.34, margin=13, lh=1.28,
       order=_o("summary", "projects", "experience", "achievements", "leadership", "custom")),
    _t("sde_monogram", "SDE Monogram", T, "Software developers who want a memorable header",
       _INDIGO, layout="sidebar_right", side_fill="line", header="monogram", heading="rule_after",
       skills="columns", side=["education", "certifications", "languages", "interests"], side_w=0.30, margin=13,
       lh=1.27, order=_o("summary", "skills", "experience", "projects", "achievements"), tags=["developer"]),
    _t("ml_research_engineer", "ML Research Engineer", T, "ML / AI engineers with research projects",
       _FOREST, layout="top_grid", header="split", heading="numbered", dates="gutter", skills="bullets",
       side=["skills", "education", "certifications"], margin=13, lh=1.26, density="compact",
       order=_o("summary", "projects", "experience", "achievements", "custom"), tags=["ai", "research"]),
    _t("backend_engineer_compact", "Backend Engineer Compact", T, "Backend and API engineers: one tight page",
       _SLATE, header="rule_stack", heading="tag", skills="table", size=9.5, margin=11, lh=1.24,
       density="compact", order=_o("summary", "experience", "projects", "skills", "education"), tags=["api"]),
    _t("cloud_architect_sidebar", "Cloud Architect Sidebar", T, "Cloud, platform and infra roles",
       _NAVY, layout="sidebar_left", side_fill="solid", header="left", heading="tag", dates="below",
       skills="chips", side=["skills", "certifications", "languages", "interests"], side_w=0.28, margin=12,
       lh=1.28, order=_o("summary", "experience", "projects", "education", "achievements"), tags=["aws", "infra"]),
    _t("frontend_product_engineer", "Frontend Product Engineer", T, "Frontend, mobile and product engineers",
       _BURG, layout="sidebar_left", side_fill="tint", header="center", heading="numbered", dates="inline",
       skills="bullets", side=["skills", "education", "languages", "interests"], side_w=0.40, margin=14,
       lh=1.3, order=_o("summary", "projects", "experience", "achievements", "certifications"), tags=["ui"]),

    # --- Business, Finance & Consulting ------------------------------------------------------------------------
    _t("mckinsey_consulting", "McKinsey Consulting", B, "Consulting and strategy applications",
       _NAVY, header="center", heading="caps_rule", font="serif", name_font="serif", caps_name=True,
       skills="inline", margin=15, lh=1.27,
       order=_o("summary", "experience", "education", "leadership", "achievements", "projects")),
    _t("wall_street_finance", "Wall Street Finance", B, "IB, PE, equity research, finance",
       _CHAR, header="center", heading="double", font="serif", name_font="serif", size=9.5, skills="inline",
       margin=12, lh=1.22, density="compact",
       order=_o("education", "experience", "projects", "leadership", "achievements")),
    _t("product_manager_split", "Product Manager Split", B, "Product and program managers",
       _INDIGO, layout="sidebar_left", header="split", heading="bar", skills="bullets", side_w=0.30,
       side=["skills", "education", "certifications", "languages", "interests"], margin=13, lh=1.28,
       order=_o("summary", "experience", "projects", "achievements", "leadership", "custom")),
    _t("business_analyst_clean", "Business Analyst Clean", B, "Business, data and MIS analysts",
       _SLATE, header="left", heading="short", skills="table", dates="below", margin=14, lh=1.3,
       order=_o("summary", "skills", "experience", "projects", "education")),
    _t("operations_supply_chain", "Operations & Supply Chain", B, "Operations, logistics, supply chain",
       _FOREST, header="tint", heading="band", dates="inline", margin=14, lh=1.3,
       order=_o("summary", "experience", "achievements", "projects", "certifications")),
    _t("investment_banking_dense", "Investment Banking Dense", B, "Banking and finance: everything on one page",
       _NAVY, header="rule_stack", heading="side_label", font="serif", name_font="serif", size=9.0,
       skills="compact", margin=11, lh=1.22, density="compact",
       order=_o("education", "experience", "leadership", "achievements", "skills"), tags=["ib", "finance"]),
    _t("strategy_top_grid", "Strategy Top Grid", B, "Strategy, consulting and general management",
       _BURG, layout="top_grid", header="center", heading="short", skills="inline",
       side=["skills", "certifications", "languages"], margin=14, lh=1.28,
       order=_o("summary", "experience", "projects", "education", "achievements"), tags=["mba"]),
    _t("sales_marketing_impact", "Sales & Marketing Impact", B, "Sales, growth and marketing roles",
       _BURG, header="monogram", heading="band", dates="below", skills="chips", size=10.5, margin=15, lh=1.32,
       density="airy", order=_o("summary", "achievements", "experience", "projects", "skills"),
       tags=["growth"]),
    _t("hr_people_partner", "HR & People Partner", B, "HR, talent and people operations",
       _FOREST, layout="sidebar_right", side_fill="tint", header="boxed", heading="dot", dates="inline",
       skills="bullets", side=["skills", "certifications", "languages", "interests"], side_w=0.32, margin=14,
       lh=1.3, order=_o("summary", "experience", "education", "leadership", "achievements"), tags=["talent"]),
    _t("mba_one_page", "MBA One-Page", B, "MBA and management trainee applications",
       _CHAR, header="center", heading="rule_after", font="serif", name_font="serif", caps_name=True,
       dates="inline", skills="table", margin=12, lh=1.24, density="compact",
       order=_o("education", "experience", "leadership", "achievements", "skills"), tags=["management"]),

    # --- Creative, Design & Modern --------------------------------------------------------------------------
    _t("minimalist_editorial", "Minimalist Editorial", C, "Designers, writers, content roles",
       _CHAR, header="left", heading="plain", name_font="serif", dates="gutter", skills="inline", margin=16,
       lh=1.35, density="airy", order=_o("summary", "experience", "projects", "education", "skills")),
    _t("accent_sidebar_pro", "Accent Sidebar Pro", C, "Stand out while staying parseable",
       _BURG, layout="sidebar_left", side_fill="solid", header="sidebar", heading="caps_rule", skills="bullets",
       side=["skills", "languages", "interests", "certifications"], side_w=0.33, margin=13, lh=1.3,
       order=_o("summary", "experience", "projects", "education", "achievements", "leadership", "custom")),
    _t("nordic_clean", "Nordic Clean", C, "Calm, airy look for modern teams",
       _SLATE, header="left", heading="dot", skills="chips", margin=16, lh=1.35, density="airy",
       order=_o("summary", "experience", "projects", "skills", "education")),
    _t("bold_header_modern", "Bold Header Modern", C, "Startups and marketing roles",
       _BURG, header="band", heading="bar", skills="chips", size=10.5, margin=14, lh=1.3,
       order=_o("summary", "skills", "experience", "projects", "achievements")),
    _t("timeline_visual", "Timeline Visual", C, "Showing a clear career progression",
       _INDIGO, header="left", heading="rule", dates="gutter", timeline=True, margin=14, lh=1.3,
       order=_o("summary", "experience", "education", "projects", "skills")),
    _t("designer_portfolio", "Designer Portfolio", C, "UI / UX, visual and product designers",
       _INDIGO, layout="sidebar_left", side_fill="solid", header="sidebar", heading="tag", name_font="serif",
       dates="below", skills="chips", side=["skills", "education", "languages", "interests"], side_w=0.36,
       margin=13, lh=1.3, order=_o("summary", "projects", "experience", "achievements", "certifications"),
       tags=["design", "ux"]),
    _t("magazine_split", "Magazine Split", C, "Content, media and communication roles",
       _CHAR, layout="top_grid", header="right", heading="rule_after", name_font="serif", dates="gutter",
       skills="grouped", side=["skills", "languages", "interests"], margin=15, lh=1.32,
       order=_o("summary", "experience", "projects", "education", "achievements"), tags=["media", "writer"]),
    _t("soft_tint_modern", "Soft Tint Modern", C, "Friendly modern look for startups",
       _FOREST, header="tint", heading="numbered", dates="below", skills="chips", margin=15, lh=1.32,
       density="airy", order=_o("summary", "skills", "projects", "experience", "education"), tags=["startup"]),
    _t("monoline_architect", "Monoline Architect", C, "Architects and spatial designers",
       _SLATE, header="rule_stack", heading="side_label", dates="inline", skills="columns", caps_name=True,
       margin=15, lh=1.3, density="airy", order=_o("summary", "projects", "experience", "education", "skills"),
       tags=["architecture"]),
    _t("startup_builder", "Startup Builder", C, "Founders, generalists and early-stage teams",
       _BURG, layout="sidebar_right", side_fill="line", header="monogram", heading="bar", skills="compact",
       side=["skills", "education", "languages", "interests"], side_w=0.30, margin=13, lh=1.27,
       order=_o("summary", "projects", "experience", "achievements", "leadership"), tags=["founder"]),

    # --- Academic, Core Eng & Freshers --------------------------------------------------------------------------
    _t("research_cv", "Research & Publication CV", R, "PhD, research and teaching posts",
       _NAVY, header="center", heading="smallcaps", font="serif", name_font="serif", dates="gutter", margin=15,
       lh=1.3,
       order=_o("summary", "education", "custom", "experience", "projects", "achievements")),
    _t("core_engineering_spec", "Core Engineering Spec", R, "Mechanical, civil, electrical, ECE",
       _SLATE, header="split", heading="boxed", skills="table", margin=13, lh=1.27,
       order=_o("summary", "skills", "experience", "projects", "education")),
    _t("functional_skills_first", "Functional Skills-First", R, "Career switchers and gaps",
       _FOREST, header="center", heading="caps_rule", skills="bullets", size=10.5, margin=15, lh=1.32,
       order=_o("summary", "skills", "achievements", "projects", "experience")),
    _t("hybrid_impact", "Hybrid Impact", R, "Experienced hires: skills plus track record",
       _BURG, layout="sidebar_right", header="split", heading="short", skills="grouped", side_w=0.30,
       side=["skills", "certifications", "languages", "interests"], margin=13, lh=1.28,
       order=_o("summary", "achievements", "experience", "projects", "education", "leadership", "custom")),
    _t("intern_entry_compact", "Intern & Entry Compact", R, "Internship applications: one tight page",
       _INDIGO, header="split", heading="caps_rule", size=9.5, dates="inline", skills="inline", margin=11,
       lh=1.22, density="compact", order=_o("education", "skills", "projects", "experience", "achievements")),
    _t("campus_placement", "Campus Placement One-Pager", R, "College placement drives and mass hiring",
       _NAVY, header="boxed", heading="band", dates="inline", skills="table", size=9.5, margin=12, lh=1.24,
       density="compact", order=_o("education", "skills", "projects", "experience", "achievements"),
       tags=["fresher", "college"]),
    _t("engineering_fresher_grid", "Engineering Fresher Grid", R, "B.Tech / B.E. freshers with projects",
       _INDIGO, layout="top_grid", header="center", heading="caps_rule", skills="grouped",
       side=["education", "skills", "certifications"], margin=13, lh=1.27,
       order=_o("summary", "projects", "experience", "achievements", "leadership"), tags=["fresher"]),
    _t("teaching_faculty_cv", "Teaching & Faculty CV", R, "Lecturers, teaching assistants and faculty posts",
       _CHAR, header="right", heading="side_label", font="serif", name_font="serif", dates="gutter",
       skills="inline", margin=15, lh=1.3, density="airy",
       order=_o("summary", "education", "experience", "custom", "achievements"), tags=["teacher", "academic"]),
    _t("core_mechanical_civil", "Core Mechanical & Civil", R, "Site, design and plant engineering roles",
       _SLATE, header="monogram", heading="numbered", skills="columns", margin=14, lh=1.28,
       order=_o("summary", "skills", "projects", "experience", "education"), tags=["mechanical", "civil"]),
    _t("internship_starter", "Internship Starter", R, "Students applying for their first internship",
       _FOREST, layout="sidebar_left", side_fill="tint", header="left", heading="rule_after", dates="below",
       skills="bullets", side=["skills", "languages", "interests", "certifications"], side_w=0.28, margin=13,
       lh=1.28, order=_o("education", "projects", "experience", "achievements", "leadership"),
       tags=["student", "fresher"]),
]

BY_ID: Dict[str, Template] = {t.id: t for t in TEMPLATES}
DEFAULT_ID = "classic_chronological"


def get(template_id: str) -> Template:
    return BY_ID.get(template_id) or BY_ID[DEFAULT_ID]


def in_category(category: str) -> List[Template]:
    return [t for t in TEMPLATES if t.category == category]


def search(query: str = "", category: str = "") -> List[Template]:
    """Templates in a category ("" or "All" = every category) whose name / use / tags contain every query word."""
    words = [w for w in (query or "").lower().split() if w]
    out = []
    for t in TEMPLATES:
        if category and category != "All" and t.category != category:
            continue
        hay = t.searchable()
        if all(w in hay for w in words):
            out.append(t)
    return out


def accent_for(template: Template, accent: str = "") -> str:
    """The accent hex: a preset name ("Navy"), a hex, or "" for the template's own."""
    if accent in ACCENTS:
        return ACCENTS[accent]
    if isinstance(accent, str) and len(accent) == 7 and accent.startswith("#"):
        return accent
    return template.accent


def arrange(template: Template, keys: List[str], order: Optional[Sequence[str]] = None
            ) -> Tuple[List[str], List[str]]:
    """(main column keys, side / grid keys) for the non-empty section keys, in the template's order, or in `order`
    (the editor's section order) when given.

    Custom sections (custom_0, custom_1, ...) go where the template's order says "custom"; a key the order does
    not name is appended to the main column, so no section is ever lost. A custom `order` re-orders sections within
    their column (a sidebar template keeps its sidebar sections in the sidebar). A top grid holds at most 3
    sections and needs at least 2 (otherwise everything goes in one column)."""
    present = list(keys)
    customs = [k for k in present if k.startswith("custom_")]
    ordered: List[str] = []
    for key in template.order:
        if key == "custom":
            ordered += customs
        elif key in present:
            ordered.append(key)
    ordered += [k for k in present if k not in ordered]
    if order:
        rank = {k: i for i, k in enumerate(order)}
        base = {k: i for i, k in enumerate(ordered)}
        ordered.sort(key=lambda k: (rank.get(k, len(rank)), base[k]))
    if template.grid:
        grid = ([k for k in ordered if k in template.side] if order else
                [k for k in template.side if k in present])[:3]
        if len(grid) < 2:
            return ordered, []
        return [k for k in ordered if k not in grid], grid
    if not template.two_column:
        return ordered, []
    side = [k for k in ordered if k in template.side]
    main = [k for k in ordered if k not in side]
    if not main:  # nothing but side sections: use one column
        return side, []
    return main, side


@dataclass(frozen=True)
class Metrics:
    """Page spacing shared by the HTML preview, the PDF and the DOCX, so all three agree."""
    margin: float       # mm, every side
    lh: float           # line height (multiple of the font size)
    gap: float          # multiplier for the space between sections and entries
    size: float         # body font size, pt


def metrics(template: Template, compact: bool = False) -> Metrics:
    """The template's spacing; `compact` ("Compact 1-Page A4 Fit") gently tightens margins, line height and the
    gaps between sections, never the font size, so text stays readable and ATS-safe."""
    lk = look(template, None, "", compact)
    return Metrics(lk.margin, lk.lh, lk.gap, lk.size)


# --------------------------------------------------------------------------------------------------------
# Live-editor styling: page sizes, margins, fonts, colours. `look()` merges a template with the user's StyleConfig
# into the one set of numbers the HTML preview, the PDF and the DOCX all draw with.
# --------------------------------------------------------------------------------------------------------

# key -> (label, short name for the page-fit estimate, width mm, height mm)
PAGE_SIZES: Dict[str, Tuple[str, str, float, float]] = {
    "A4": ("A4 (210 × 297 mm)", "A4", 210.0, 297.0),
    "Letter": ("US Letter (8.5 × 11 in)", "US Letter", 215.9, 279.4),
    "Legal": ("US Legal (8.5 × 14 in)", "US Legal", 215.9, 355.6),
    "Executive": ("Executive (7.25 × 10.5 in)", "Executive", 184.15, 266.7),
}
MARGIN_PRESETS: Dict[str, float] = {"Narrow": 10.0, "Balanced": 13.0, "Spacious": 17.0}
BODY_PT_RANGE = (8.5, 12.0)
HEADING_SCALE_RANGE = (1.0, 1.45)
LINE_HEIGHT_RANGE = (1.15, 1.50)
SECTION_GAP_RANGE = (4.0, 20.0)     # pt
SECTION_GAP_MM = 3.6                # the PDF's gap between sections at density 1.0 (the rhythm unit)
PT_MM = 0.3528
INK, MUTED = "#1F2328", "#555D66"


@dataclass(frozen=True)
class FontSpec:
    """One typeface as each output names it: CSS stack, PDF family (a core font, or a bundled OFL TTF in
    ui/static/fonts) and the Word font (a standard Office font the TTF is metric-compatible with)."""
    key: str
    css: str
    pdf: str            # Helvetica | Times | Courier | Carlito | Gelasio | Caladea
    docx: str
    ttf: bool = False   # True: the PDF embeds ui/static/fonts/<pdf>-<Style>.ttf


FONTS_BY_KEY: Dict[str, FontSpec] = {
    "helvetica": FontSpec("helvetica", "Helvetica, Arial, 'Liberation Sans', sans-serif", "Helvetica", "Arial"),
    "times": FontSpec("times", "'Times New Roman', Times, 'Liberation Serif', serif", "Times", "Times New Roman"),
    "courier": FontSpec("courier", "'Courier New', Courier, 'Liberation Mono', monospace", "Courier", "Courier New"),
    "carlito": FontSpec("carlito", "Carlito, Calibri, sans-serif", "Carlito", "Calibri", True),
    "gelasio": FontSpec("gelasio", "Gelasio, Georgia, serif", "Gelasio", "Georgia", True),
    "caladea": FontSpec("caladea", "Caladea, Cambria, serif", "Caladea", "Cambria", True),
}
TEMPLATE_FONTS = {"sans": "helvetica", "serif": "times"}

# Editor choices: key -> (label, body font, name font, heading font)
FONT_FAMILIES: Dict[str, Tuple[str, str, str, str]] = {
    "clean_sans": ("Helvetica / Clean Sans", "helvetica", "helvetica", "helvetica"),
    "classic_serif": ("Times / Classic Serif", "times", "times", "times"),
    "modern_sans": ("Calibri / Modern Sans", "carlito", "carlito", "carlito"),
    "editorial_serif": ("Georgia / Editorial Serif", "gelasio", "gelasio", "gelasio"),
    "executive_serif": ("Cambria / Executive Serif", "caladea", "caladea", "caladea"),
    "editorial_mix": ("Georgia headings + Calibri body", "carlito", "gelasio", "gelasio"),
    "mono_accent": ("Courier / Mono Accent", "helvetica", "courier", "courier"),
}


def _hex(value: str) -> str:
    value = (value or "").strip()
    if value in ACCENTS:
        return ACCENTS[value]
    if len(value) == 7 and value.startswith("#"):
        try:
            int(value[1:], 16)
            return value.upper()
        except ValueError:
            return ""
    return ""


def mix(a: str, b: str, amount: float) -> str:
    """Colour `a` moved `amount` (0-1) of the way to colour `b`."""
    ra, ga, ba = (int(a[i:i + 2], 16) for i in (1, 3, 5))
    rb, gb, bb = (int(b[i:i + 2], 16) for i in (1, 3, 5))
    return "#{:02X}{:02X}{:02X}".format(*(round(x + (y - x) * amount) for x, y in ((ra, rb), (ga, gb), (ba, bb))))


def contrast(a: str, b: str) -> float:
    """WCAG contrast ratio of two #RRGGBB colours (1-21)."""
    def lum(c: str) -> float:
        out = []
        for i in (1, 3, 5):
            v = int(c[i:i + 2], 16) / 255
            out.append(v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4)
        return 0.2126 * out[0] + 0.7152 * out[1] + 0.0722 * out[2]
    la, lb = sorted((lum(a), lum(b)), reverse=True)
    return round((la + 0.05) / (lb + 0.05), 2)


@dataclass(frozen=True)
class Look:
    """Everything a renderer needs to draw one resume, after the template and the StyleConfig are merged."""
    template: Template
    page: str
    page_w: float
    page_h: float
    margin: float
    size: float
    lh: float
    gap: float              # rhythm multiplier (sections and entries)
    heading_scale: float
    body: FontSpec
    name: FontSpec
    heading: FontSpec
    accent: str
    heading_color: str      # "" = each heading style's own colour (accent or ink)
    ink: str
    muted: str
    tint: str
    tint2: str
    order: Tuple[str, ...]
    hidden: Tuple[str, ...]
    compact: bool
    fit: int = 0            # page-fit level applied (0 = the user's own spacing)

    @property
    def page_name(self) -> str:
        return PAGE_SIZES[self.page][1]

    @property
    def section_gap_pt(self) -> float:
        return round(SECTION_GAP_MM * self.gap / PT_MM, 1)


def template_section_gap_pt(template: Template) -> float:
    return round(SECTION_GAP_MM * DENSITY[template.density] / PT_MM, 1)


# Page-fit levels (render_pdf.paginate): each step tightens a little more, never below readable floors.
# (gap multiplier, line-height reduction, margin reduction mm, body size reduction pt)
FIT_STEPS: Tuple[Tuple[float, float, float, float], ...] = (
    (1.0, 0.0, 0.0, 0.0),
    (0.8, 0.04, 1.0, 0.0),
    (0.65, 0.08, 2.0, 0.0),
    (0.5, 0.12, 3.0, 0.5),
)
FIT_FLOOR_MARGIN, FIT_FLOOR_PT = 10.0, 9.0


def look(template: Template, style: Any = None, accent: str = "", compact: bool = False, fit: int = 0) -> Look:
    """Merge a template with a StyleConfig (or None) into a Look. `accent` / `compact` are the older arguments of
    the renderers and still work; the StyleConfig wins where it sets a value. `fit` (0-3, chosen by
    render_pdf.paginate) tightens gaps, line height, margins and, at the last step only, the text by 0.5 pt, so a
    resume can drop a nearly empty last page or meet the page count the user asked for. It tightens only the values
    the StyleConfig leaves on the template's own (a size, line height, margin or gap the user set stays exact)."""
    t = template
    s = style
    page = getattr(s, "page_size", "A4") if s else "A4"
    page = page if page in PAGE_SIZES else "A4"
    compact = bool(compact or (s and s.compact_fit))
    margin = float(s.margin_mm) if s and s.margin_mm else t.margin
    lh = float(s.line_height) if s and s.line_height else t.lh
    size = float(s.body_pt) if s and s.body_pt else t.size
    gap = (float(s.section_gap_pt) * PT_MM / SECTION_GAP_MM) if s and s.section_gap_pt else DENSITY[t.density]
    if compact:  # never touches the font size, so text stays readable and ATS-safe
        floor = LINE_HEIGHT_RANGE[0] if (s and s.line_height) else 1.18   # a template's own spacing stays >= 1.18
        margin, lh, gap = max(10.0, margin - 2.5), max(floor, round(lh - 0.05, 2)), gap * 0.6
    fit = max(0, min(len(FIT_STEPS) - 1, int(fit or 0)))
    if fit:   # only what the user left on the template's own value: an explicit choice is never overridden
        g_mul, lh_cut, m_cut, pt_cut = FIT_STEPS[fit]
        if not (s and s.section_gap_pt):
            gap *= g_mul
        if not (s and s.line_height):
            lh = max(min(lh, LINE_HEIGHT_RANGE[0]), round(lh - lh_cut, 2))
        if not (s and s.margin_mm):
            margin = max(min(margin, FIT_FLOOR_MARGIN), margin - m_cut)
        if not (s and s.body_pt):
            size = max(min(size, FIT_FLOOR_PT), size - pt_cut)
    family =FONT_FAMILIES.get(getattr(s, "font_family", "") or "")
    if family:
        body, name, heading = (FONTS_BY_KEY[k] for k in family[1:])
    else:
        body = FONTS_BY_KEY[TEMPLATE_FONTS[t.font]]
        name, heading = FONTS_BY_KEY[TEMPLATE_FONTS[t.name_font]], body
    acc = _hex(getattr(s, "accent_color", "") if s else "") or accent_for(t, accent)
    ink = _hex(s.body_color) if s else ""
    tint = _hex(s.tint_color) if s else ""
    scale = float(s.heading_scale) if s and s.heading_scale else 1.0
    return Look(
        template=t, page=page, page_w=PAGE_SIZES[page][2], page_h=PAGE_SIZES[page][3],
        margin=round(margin, 2), size=size, lh=lh, gap=gap,
        heading_scale=max(HEADING_SCALE_RANGE[0], min(HEADING_SCALE_RANGE[1], scale)),
        body=body, name=name, heading=heading, accent=acc,
        heading_color=(_hex(s.heading_color) if s else ""),
        ink=ink or INK, muted=mix(ink, "#FFFFFF", 0.32) if ink else MUTED,
        tint=tint or mix(acc, "#FFFFFF", 0.9), tint2=mix(tint, acc, 0.3) if tint else mix(acc, "#FFFFFF", 0.7),
        order=tuple(getattr(s, "section_order", []) or []), hidden=tuple(getattr(s, "hidden_sections", []) or []),
        compact=compact, fit=fit)


def pieces(sec: Any, template: Template, narrow: bool = False) -> List[Any]:
    """The pieces of a section that a page break may fall between: each entry, each list item, each skill group
    (a pair of groups in the two-column skills layout), or the whole section (a paragraph, a chip cloud, one-line
    skills). The PDF records the page each piece starts on, and the HTML preview and the DOCX put the same pieces on
    the same pages, so all three break in the same places."""
    if sec.kind == "entries":
        return list(sec.entries)
    if sec.kind == "list":
        return list(sec.items)
    if sec.kind == "skills":
        style = template.skills
        groups = list(sec.groups)
        if style in ("compact", "inline") or not groups:
            return [groups]
        if style == "columns" and not narrow:
            return [groups[i:i + 2] for i in range(0, len(groups), 2)]
        return [[g] for g in groups]
    return [None]   # text, chips: one piece


def sub_section(sec: Any, chosen: Sequence[Any]) -> Any:
    """A copy of `sec` holding only the `chosen` pieces (from `pieces()`), drawn by the usual section code."""
    out = copy.copy(sec)
    if sec.kind == "entries":
        out.entries = list(chosen)
    elif sec.kind == "list":
        out.items = list(chosen)
    elif sec.kind == "skills":
        out.groups = [g for piece in chosen for g in piece]
    return out


def readability_warnings(lk: Look) -> List[str]:
    """Plain-language warnings for colour choices that would be hard to read or print."""
    t, out = lk.template, []
    white = "#FFFFFF"
    if contrast(lk.ink, white) < 4.5:
        out.append(f"Body text is hard to read on white paper (contrast {contrast(lk.ink, white)}:1, aim for 4.5:1).")
    heading = lk.heading_color or lk.accent
    if contrast(heading, white) < 3:
        out.append(f"Headings are hard to read on white paper (contrast {contrast(heading, white)}:1, aim for 3:1).")
    uses_tint = (t.header == "tint" or t.side_fill == "tint" or t.heading == "band" or t.side_heading == "band"
                 or t.skills == "chips")
    if uses_tint and contrast(lk.ink, lk.tint) < 4.5:
        out.append(f"Text on the tinted areas is hard to read (contrast {contrast(lk.ink, lk.tint)}:1). Pick a "
                   "lighter tint or a darker body colour.")
    uses_solid = (t.header in ("band", "monogram") or t.side_fill == "solid" or "tag" in (t.heading, t.side_heading))
    if uses_solid and contrast(white, lk.accent) < 4.5:
        out.append(f"White text on the accent colour is hard to read (contrast {contrast(white, lk.accent)}:1). "
                   "Pick a darker accent.")
    return out


def initials(name: str) -> str:
    parts = [p for p in (name or "").replace(".", " ").split() if p[:1].isalpha()]
    return ((parts[0][0] + (parts[-1][0] if len(parts) > 1 else "")) if parts else "").upper()


def layout_of(template: Template, side_keys: List[str]) -> str:
    """The layout actually used for a resume (a sidebar / grid template with nothing to put there is single)."""
    return template.layout if side_keys else "single"


# --------------------------------------------------------------------------------------------------------
# Sample profile ("Load sample profile"): fictional, so every template can be tried in one click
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
    # Sized like a typical one-page fresher resume (it fits one page in the templates; see
    # tests/test_resume_grill_editor.py). Leadership and custom sections are left for the user to add.
    "leadership": [],
    "languages": "English, Hindi, Tamil",
    "interests": "Open source, Chess, Trekking",
    "custom_sections": [],
}

# --------------------------------------------------------------------------------------------------------
# Dummy preview profile: shown in every template BEFORE the user fills the form ("Dummy Preview - your data
# replaces this"). Fictional person, fictional companies, example.com contacts; it is never written to the form.
# --------------------------------------------------------------------------------------------------------

DEMO_LABEL = "Dummy Preview — Your data replaces this"

DEMO_PROFILE: Dict = {
    "personal": {
        "full_name": "Ishita Rao",
        "title": "Data & Software Engineer",
        "email": "ishita.rao@example.com",
        "phone": "+91 90000 12345",
        "location": "Hyderabad, India",
        "linkedin": "linkedin.com/in/ishita-rao-example",
        "github": "github.com/ishita-example",
        "website": "",
    },
    "summary": ("Engineer who builds data products end to end: clean pipelines, well-tested Python services and "
                "dashboards people actually use. Enjoys turning messy requirements into simple, reliable systems "
                "and explaining them clearly to non-technical teams."),
    "education": [
        {"degree": "B.E. in Information Technology", "institute": "State Engineering College", "location":
         "Hyderabad", "start": "2020", "end": "2024", "score": "CGPA 8.9/10",
         "coursework": "Algorithms, Databases, Distributed Systems, Statistics, Machine Learning"},
        {"degree": "Class XII", "institute": "Greenfield Junior College", "location": "Hyderabad", "start": "",
         "end": "2020", "score": "94%", "coursework": ""},
    ],
    "skills": {
        "languages": "Python, SQL, TypeScript, Go",
        "frameworks": "Pandas, FastAPI, Airflow, React, scikit-learn",
        "tools": "Docker, Git, Terraform, GitHub Actions, Linux",
        "databases": "PostgreSQL, BigQuery, Redis",
        "concepts": "Data Modelling, ETL, REST APIs, A/B Testing, CI/CD",
        "soft": "Stakeholder communication, Mentoring",
    },
    "projects": [
        {"title": "TrailMetrics: fitness analytics dashboard", "tech": "Python, FastAPI, PostgreSQL, React",
         "link": "github.com/ishita-example/trailmetrics", "start": "Feb 2024", "end": "May 2024",
         "bullets": ["Designed a star-schema warehouse for workout events and built daily aggregate tables",
                     "Wrote a FastAPI service with typed models and pagination for the dashboard",
                     "Added data-quality checks that block bad loads before they reach the charts"]},
        {"title": "ShelfSense: library demand forecasting", "tech": "Pandas, scikit-learn, Airflow",
         "link": "", "start": "Aug 2023", "end": "Dec 2023",
         "bullets": ["Built a weekly forecasting pipeline scheduled in Airflow with retries and alerts",
                     "Compared baseline and gradient-boosting models with time-based cross-validation"]},
    ],
    "experience": [
        {"role": "Data Engineering Intern", "company": "Kestrel Logistics (fictional)", "location": "Hyderabad",
         "start": "Jan 2024", "end": "Jun 2024",
         "bullets": ["Migrated nightly CSV imports to an Airflow DAG with idempotent, re-runnable loads",
                     "Wrote SQL models for the delivery-delay report used by the operations team",
                     "Set up GitHub Actions checks for the data repository"]},
        {"role": "Software Intern", "company": "Brightlane Studio (fictional)", "location": "Remote",
         "start": "May 2023", "end": "Jul 2023",
         "bullets": ["Built React components for the booking flow and fixed accessibility issues",
                     "Wrote API integration tests for the booking service"]},
    ],
    "certifications": [
        {"name": "Google Data Analytics Certificate", "issuer": "Coursera", "date": "2023", "link": ""},
        {"name": "Terraform Associate (practice track)", "issuer": "Self-study", "date": "2024", "link": ""},
    ],
    "achievements": [
        {"title": "Winner, college data hackathon", "detail": "Built a bus-arrival predictor for the campus shuttle",
         "date": "2023"},
        {"title": "Merit scholarship", "detail": "Awarded for academic performance", "date": "2022"},
    ],
    "leadership": [],     # one page in the templates, like the sample profile
    "languages": "English, Telugu, Hindi",
    "interests": "Running, Board games, Open data",
    "custom_sections": [],
}
