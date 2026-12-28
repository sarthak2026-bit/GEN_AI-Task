"""Resume upload extraction (PDF / DOCX / TXT) and heuristic section detection. Works on bytes in memory only:
nothing is written to disk, so Guest Mode stays disk-free.

    text = extract_text(data, "resume.pdf")       # raises ResumeParseError with a user-friendly message
    parsed = parse_resume(text)                     # name, sections {canonical: text}, found labels
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass, field
from typing import Dict, List

MAX_BYTES = 5 * 1024 * 1024      # 5 MB is plenty for a resume
MAX_CHARS = 40_000               # longer text is cut (a resume is 1-3 pages)
MIN_CHARS = 80                   # below this the file is treated as empty / scanned


class ResumeParseError(ValueError):
    """A resume could not be read; the message is safe to show to the user."""


def _clean(text: str) -> str:
    text = text.replace(" ", " ").replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    text = re.sub(r"[ \t\f\v]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _pdf_text(data: bytes) -> str:
    try:
        import pymupdf as fitz  # PyMuPDF >= 1.24
    except ImportError:  # pragma: no cover - older PyMuPDF
        import fitz
    try:
        doc = fitz.open(stream=data, filetype="pdf")
    except Exception as exc:
        raise ResumeParseError("This PDF could not be opened. It may be damaged; try exporting it again, or upload "
                               "a DOCX / TXT version.") from exc
    with doc:
        if doc.needs_pass:
            raise ResumeParseError("This PDF is password-protected. Remove the password and upload it again.")
        pages = []
        for page in doc:
            # "blocks" keeps multi-column layouts readable (one block per text box, in reading order).
            blocks = page.get_text("blocks", sort=True)
            pages.append("\n".join(b[4] for b in blocks if len(b) > 4 and str(b[4]).strip()))
    return "\n\n".join(pages)


def _docx_text(data: bytes) -> str:
    try:
        from docx import Document
    except ImportError as exc:  # pragma: no cover
        raise ResumeParseError("Word files need the python-docx package; upload a PDF or TXT instead.") from exc
    try:
        doc = Document(io.BytesIO(data))
    except Exception as exc:
        raise ResumeParseError("This Word file could not be opened. Save it again as .docx (not .doc) or upload "
                               "a PDF.") from exc
    parts: List[str] = [p.text for p in doc.paragraphs]
    for table in doc.tables:  # two-column resumes are often tables
        for row in table.rows:
            seen = set()
            for cell in row.cells:
                if id(cell._tc) in seen:
                    continue
                seen.add(id(cell._tc))
                parts.extend(p.text for p in cell.paragraphs)
    for section in doc.sections:  # contact details sometimes live in the header
        try:
            parts = [p.text for p in section.header.paragraphs] + parts
        except Exception:
            pass
    return "\n".join(parts)


def _txt_text(data: bytes) -> str:
    for enc in ("utf-8-sig", "utf-16", "cp1252", "latin-1"):
        try:
            text = data.decode(enc)
            if enc == "utf-16" and not data[:2] in (b"\xff\xfe", b"\xfe\xff"):
                continue
            return text
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def extract_text(data: bytes, filename: str = "") -> str:
    """Plain text of a PDF, DOCX or TXT resume. Raises ResumeParseError with a clear message on failure."""
    if not data:
        raise ResumeParseError("The file is empty. Choose your resume file again.")
    if len(data) > MAX_BYTES:
        raise ResumeParseError(f"The file is larger than {MAX_BYTES // (1024 * 1024)} MB. Upload a smaller PDF, "
                               "DOCX or TXT.")
    name = (filename or "").lower()
    if data[:5] == b"%PDF-" or name.endswith(".pdf"):
        text = _pdf_text(data)
        kind = "pdf"
    elif data[:2] == b"PK" or name.endswith(".docx"):
        text = _docx_text(data)
        kind = "docx"
    elif name.endswith(".doc"):
        raise ResumeParseError("Old .doc files are not supported. Save it as .docx or PDF and upload it again.")
    else:
        if b"\x00" in data[:2000] and not data[:2] in (b"\xff\xfe", b"\xfe\xff"):
            raise ResumeParseError("This file does not look like a PDF, DOCX or text resume.")
        text = _txt_text(data)
        kind = "txt"
    text = _clean(text)
    if len(text) < MIN_CHARS:
        if kind == "pdf":
            raise ResumeParseError("No readable text was found in this PDF. It is probably a scanned image. Upload "
                                   "the original (text) PDF or DOCX, or paste your resume text instead.")
        raise ResumeParseError("The file has almost no text. Check it is your resume, or paste the text instead.")
    return text[:MAX_CHARS]


# --------------------------------------------------------------------------------------------------------
# Section detection
# --------------------------------------------------------------------------------------------------------

# canonical section -> heading words (matched against a whole short line, case-insensitive)
HEADINGS: Dict[str, List[str]] = {
    "summary": ["summary", "professional summary", "profile", "objective", "career objective", "about me",
                "about", "professional profile", "career summary"],
    "skills": ["skills", "technical skills", "key skills", "core skills", "skills & tools", "skills and tools",
               "technologies", "tech stack", "core competencies", "competencies", "tools", "expertise",
               "technical proficiency", "skills summary"],
    "projects": ["projects", "academic projects", "personal projects", "key projects", "project experience",
                 "selected projects", "project work"],
    "experience": ["experience", "work experience", "professional experience", "internships", "internship",
                   "employment", "employment history", "work history", "career history",
                   "internship experience", "industry experience", "relevant experience"],
    "education": ["education", "academic background", "academics", "educational qualifications",
                  "qualifications", "academic qualifications", "education & training"],
    "certifications": ["certifications", "certificates", "courses", "certifications & courses", "licenses",
                       "training", "certifications and courses"],
    "achievements": ["achievements", "awards", "honors", "honours", "accomplishments", "awards & achievements",
                     "achievements & awards", "hackathons", "competitions", "scholarships"],
    "leadership": ["leadership", "extracurricular", "extracurricular activities", "extra-curricular activities",
                   "positions of responsibility", "activities", "volunteering", "volunteer work",
                   "leadership & activities"],
    "publications": ["publications", "research", "papers", "patents", "research experience"],
    # "Languages" is deliberately not a heading: it is also the first label inside most skills sections.
    "other": ["interests", "hobbies", "open source", "references", "declaration", "personal details",
              "languages known", "spoken languages"],
}
LABELS = {
    "summary": "Summary", "skills": "Skills", "projects": "Projects", "experience": "Experience / Internships",
    "education": "Education", "certifications": "Certifications", "achievements": "Achievements",
    "leadership": "Leadership & Activities", "publications": "Publications / Research", "other": "Other",
}
_HEADING_INDEX = {h: key for key, words in HEADINGS.items() for h in words}


def _heading_key(line: str) -> str:
    raw = line.strip()
    if not raw or len(raw) > 48:
        return ""
    norm = re.sub(r"[:\-–—_|#*=]+$", "", raw).strip()
    norm = re.sub(r"^[#*=\-•\d.)\s]+", "", norm).strip().lower()
    norm = re.sub(r"\s+", " ", norm.replace(" and ", " & "))
    if norm in _HEADING_INDEX:
        return _HEADING_INDEX[norm]
    alt = norm.replace("&", "and")
    return _HEADING_INDEX.get(alt, "")


@dataclass
class ParsedResume:
    text: str
    name: str = ""
    sections: Dict[str, str] = field(default_factory=dict)   # canonical key -> section text
    preamble: str = ""

    @property
    def found(self) -> List[str]:
        return [LABELS[k] for k in HEADINGS if k in self.sections and k != "other"]

    def has(self, key: str) -> bool:
        return bool(self.sections.get(key, "").strip())


_CONTACT = re.compile(r"@|https?://|www\.|linkedin|github|\+?\d[\d\s().-]{7,}\d", re.I)


def detect_name(text: str) -> str:
    """The candidate's name: the first short line of words near the top that is not a contact or a heading."""
    for line in text.splitlines()[:8]:
        line = line.strip(" \t|•-")
        if not line or _CONTACT.search(line) or _heading_key(line):
            continue
        first = re.split(r"\s[|•·,]\s|\s{2,}", line)[0].strip()
        words = first.split()
        if 1 < len(words) <= 5 and all(re.match(r"^[^\W\d_][\w.'\-]*$", w) for w in words):
            return first.title() if first.isupper() else first
    return ""


def parse_resume(text: str) -> ParsedResume:
    """Split resume text into canonical sections by its headings (lines like "PROJECTS" or "Work Experience")."""
    parsed = ParsedResume(text=text, name=detect_name(text))
    current, buf, pre = "", [], []
    for line in text.splitlines():
        key = _heading_key(line)
        if key:
            if current:
                parsed.sections[current] = (parsed.sections.get(current, "") + "\n" + "\n".join(buf)).strip()
            current, buf = key, []
            continue
        (buf if current else pre).append(line)
    if current:
        parsed.sections[current] = (parsed.sections.get(current, "") + "\n" + "\n".join(buf)).strip()
    parsed.preamble = "\n".join(pre).strip()
    parsed.sections = {k: v for k, v in parsed.sections.items() if v.strip()}
    return parsed


_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_PHONE = re.compile(r"(?<!\w)\+?\d[\d\s().-]{7,}\d(?!\w)")
_URL = re.compile(r"(?:https?://|www\.)\S+|\b(?:linkedin\.com|github\.com)/\S*", re.I)


def _not_a_phone(match: str) -> bool:
    """Year ranges ("2021 - 2025") and short runs like a year next to a score ("2021 · 92.4") are kept: a phone
    number has at least 9 digits (10 in India, more with a country code)."""
    text = match.strip()
    return bool(re.fullmatch(r"(19|20)\d\d\s*[-–]\s*(19|20)\d\d", text)) or sum(ch.isdigit() for ch in text) < 9


def redact(text: str, name: str = "") -> str:
    """Text safe to send to an LLM provider: emails, phone numbers, profile links and the candidate's name removed
    (the questions never need them; see PRIVACY.md)."""
    out = _EMAIL.sub("[email]", text)
    out = _URL.sub("[link]", out)
    out = _PHONE.sub(lambda m: m.group(0) if _not_a_phone(m.group(0)) else "[phone]", out)
    if name:
        out = re.sub(re.escape(name), "[Candidate]", out, flags=re.I)
        for part in name.split():
            if len(part) > 2:
                out = re.sub(rf"\b{re.escape(part)}\b", "[Candidate]", out, flags=re.I)
        out = re.sub(r"(\[Candidate\]\s*){2,}", "[Candidate] ", out)
    return out
