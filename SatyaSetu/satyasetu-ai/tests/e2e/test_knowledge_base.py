"""Real-browser checks for the Personal Knowledge Base (ui/app_pages/knowledge_base.py).

A signed-in account uploads its own throwaway PDF to "My Personal Knowledge Base", sees it listed with a Delete
button, confirms the delete and sees it gone everywhere (row, counts, the server's PDF folder) with an honest toast.
Two accounts never see each other's documents, even with the same file name, and deleting one copy leaves the other.
The shared sample documents are "Shared (read-only)" for a member (Delete disabled) and deletable only by the admin
(never deleted here). A Guest sees only the shared documents, read-only, with the sign-in note. And with only the
Knowledge base tool on (web search off), a question the documents don't cover gets the honest "not in your Knowledge
Base" reply through the real pipeline, never a General AI or web answer. The server's PDF folders are temp folders
(tests/e2e/conftest.py: RAW_PDF_DIR, USER_PDF_DIR), so nothing in data/ is touched.
"""

from __future__ import annotations

import re
import secrets
from pathlib import Path
from typing import Dict, List, Sequence

import pytest
from playwright.sync_api import Page, expect

from test_quota import fits, guest_with_pool
from test_ui import (DESKTOP, MOBILE, TIMEOUT, assert_no_sideways_scroll, go_to, no_errors, open_tools_menu, settle,
                     sign_in, tool_box)

MAIN = "[data-testid='stMain']"
INDEX_TIMEOUT = 180_000  # ms: embedding a PDF on CPU
ROWS = f"{MAIN} [class*='st-key-kb_doc_']"
POPOVER = "[data-testid='stPopoverButton']"


def doc_rows(page: Page):
    return page.locator(ROWS)


def doc_row(page: Page, name: str):
    """The row of one document, found by its file name (its key also holds the owner, which a test can't see)."""
    return doc_rows(page).filter(has_text=name)


def documents_count(page: Page) -> int:
    metric = page.locator(f"{MAIN} [data-testid='stMetric']").filter(has_text="Documents").first
    return int(metric.locator("[data-testid='stMetricValue']").inner_text().strip())


def personal_count(page: Page) -> int:
    """The "N documents" badge beside the "My Personal Knowledge Base" heading."""
    head = page.locator(f"{MAIN} .st-key-kb_personal_head")
    expect(head).to_contain_text("My Personal Knowledge Base", timeout=TIMEOUT)
    match = re.search(r"(\d+) documents?", head.inner_text())
    assert match, f"no document count beside the heading: {head.inner_text()!r}"
    return int(match.group(1))


def shared_section(page: Page):
    return page.locator(f"{MAIN} [data-testid='stExpander']").filter(has_text="Shared sample documents (read-only)")


def open_shared(page: Page):
    """Expand the shared section (collapsed once the account has documents of its own); return its rows."""
    section = shared_section(page)
    expect(section).to_have_count(1, timeout=TIMEOUT)
    rows = section.locator("[class*='st-key-kb_doc_']")
    if not rows.first.is_visible():
        section.locator("summary").click()
    expect(rows.first).to_be_visible(timeout=TIMEOUT)
    page.wait_for_timeout(400)  # the expander's open animation
    return rows


def personal_files(e2e_tmp: Path, name: str) -> List[Path]:
    """Every copy of a file in the server's personal folders (USER_PDF_DIR/<user id>/<name>)."""
    return sorted((e2e_tmp / "user_pdfs").glob(f"*/{name}"))


def make_pdf(folder: Path, name: str, lines: Sequence[str] = ()) -> Path:
    from fpdf import FPDF

    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", size=12)
    for line in ("SatyaSetu E2E throwaway document.", *lines,
                 "Visitors must sign in at the front desk before entering the building."):
        pdf.cell(0, 10, line, new_x="LMARGIN", new_y="NEXT")
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    pdf.output(str(path))
    return path


def upload_and_index(page: Page, e2e_tmp: Path, name: str, *lines: str):
    upload = make_pdf(e2e_tmp / "uploads" / secrets.token_hex(4), name, lines)
    page.locator(f"{MAIN} [data-testid='stFileUploader'] input[type='file']").set_input_files(str(upload))
    index = page.locator(MAIN).get_by_role("button", name=re.compile("Index documents"))
    expect(index).to_be_enabled(timeout=TIMEOUT)
    index.click()
    row = doc_row(page, name)
    expect(row).to_be_visible(timeout=INDEX_TIMEOUT)
    settle(page)
    expect(row).to_have_count(1)
    expect(row).to_contain_text(re.compile(r"\d+ chunks?"))
    return row


def delete_row(page: Page, row, name: str) -> None:
    """Delete one document through its button and the short confirmation; check the toast and the row."""
    row.locator(POPOVER).filter(visible=True).first.click()
    body = page.locator("[data-testid='stPopoverBody']").filter(visible=True)
    confirm = body.get_by_role("button", name=re.compile("Delete document"))
    expect(confirm).to_be_visible(timeout=TIMEOUT)
    expect(body).to_contain_text("can't be undone")
    expect(body).not_to_contain_text("Every user loses")  # a personal document: only its owner loses it
    assert_no_sideways_scroll(page)
    confirm.click()
    settle(page)
    toast = page.locator("[data-testid='stToast']").filter(has_text=f"Deleted {name}")
    expect(toast).to_be_visible(timeout=TIMEOUT)
    expect(toast).to_contain_text(re.compile(r"\(\d+ chunks? removed\)"))
    expect(doc_row(page, name)).to_have_count(0)
    expect(page.locator(MAIN).get_by_text("Could not delete the document")).to_have_count(0)


@pytest.mark.parametrize("viewport", [DESKTOP, MOBILE], ids=["laptop-1366", "phone-390"])
def test_add_then_delete_a_document(page: Page, app_server: str, e2e_account: Dict[str, str], e2e_tmp: Path,
                                    shots: Path, console_errors: List[str], viewport) -> None:
    page.set_viewport_size(viewport)
    name = f"e2e_delete_me_{viewport['width']}.pdf"
    sign_in(page, app_server, e2e_account)
    go_to(page, "knowledge_base")
    before, mine = documents_count(page), personal_count(page)
    assert before >= mine + 1, "the shared sample documents are indexed"

    # Add: upload and index a small PDF to the admin's personal Knowledge Base.
    row = upload_and_index(page, e2e_tmp, name, "The office canteen opens at 8:30 every weekday.")
    expect(row).not_to_contain_text("Shared")
    assert documents_count(page) == before + 1
    assert personal_count(page) == mine + 1
    assert len(personal_files(e2e_tmp, name)) == 1, "the PDF is in the account's own folder"
    assert not (e2e_tmp / "raw_pdfs" / name).exists(), "never in the shared folder"

    # Every personal document has its own Delete button, at least 40 px tall on phones (assert_fits too).
    personal_rows = page.locator(f"{MAIN} [class*='st-key-kb_doc_']:not([data-testid='stExpander'] *)")
    expect(personal_rows).to_have_count(mine + 1)
    expect(personal_rows.locator(POPOVER).filter(visible=True)).to_have_count(mine + 1)
    delete = row.locator(POPOVER).filter(visible=True).first
    box = delete.bounding_box()
    assert box, "the Delete button is on screen"
    if viewport["width"] < 1024:
        assert box["height"] >= 39.5 and box["width"] >= 39.5, box
    # The admin may delete the shared documents too (this test never does): labelled "Shared", with a Delete button.
    shared_rows = open_shared(page)
    expect(shared_rows.first).to_contain_text("Shared")
    expect(shared_rows.first).not_to_contain_text("read-only")
    expect(shared_rows.locator(POPOVER).filter(visible=True)).to_have_count(shared_rows.count())
    fits(page, f"knowledge base with an uploaded document {viewport['width']}")
    page.screenshot(path=str(shots / f"kb_delete_before_{viewport['width']}.png"), full_page=True)

    # Delete with a short confirmation.
    delete_row(page, row, name)
    assert documents_count(page) == before, "the document count refreshes at once"
    assert personal_count(page) == mine
    assert personal_files(e2e_tmp, name) == [], "the PDF is deleted from the server's folder"
    fits(page, f"knowledge base after the delete {viewport['width']}")
    page.screenshot(path=str(shots / f"kb_delete_after_{viewport['width']}.png"), full_page=True)
    no_errors(console_errors)


@pytest.mark.parametrize("viewport", [DESKTOP, MOBILE], ids=["laptop-1366", "phone-390"])
def test_personal_documents_stay_private(page: Page, app_server: str, e2e_account: Dict[str, str],
                                         e2e_member: Dict[str, str], e2e_tmp: Path, shots: Path,
                                         console_errors: List[str], viewport) -> None:
    """The admin's private PDF is invisible to another member (name, count, chunks), the member's same-named PDF
    is a separate document, and deleting it leaves the admin's copy."""
    page.set_viewport_size(viewport)
    name = f"e2e_private_notes_{viewport['width']}.pdf"

    # The admin adds a private document.
    sign_in(page, app_server, e2e_account)
    go_to(page, "knowledge_base")
    upload_and_index(page, e2e_tmp, name, "Project Kestrel launches on the third Monday of March.")
    assert len(personal_files(e2e_tmp, name)) == 1

    # Another member: an empty personal Knowledge Base, only the shared documents, nothing of the admin's.
    sign_in(page, app_server, e2e_member)
    go_to(page, "knowledge_base")
    assert personal_count(page) == 0
    expect(page.locator(MAIN).get_by_text("No personal documents yet")).to_be_visible()
    expect(page.locator(MAIN).get_by_text(name)).to_have_count(0)
    shared_rows = open_shared(page)  # expanded by itself while the member has no documents
    assert documents_count(page) == shared_rows.count(), "the counts include no other user's document"
    expect(shared_rows.first).to_contain_text("Shared (read-only)")
    expect(shared_rows.locator(POPOVER)).to_have_count(0)  # no delete confirmation on a shared document
    expect(shared_rows.locator("button:disabled").filter(visible=True)).to_have_count(shared_rows.count())
    page.get_by_role("tab", name=re.compile("Chunk explorer")).click()
    settle(page)
    grid = page.locator(f"{MAIN} [data-testid='stDataFrame']").first
    expect(grid).to_be_attached(timeout=TIMEOUT)
    expect(grid.locator("[role='gridcell']").filter(has_text=name)).to_have_count(0)
    page.get_by_role("tab", name=re.compile("Documents")).click()
    settle(page)
    fits(page, f"member's knowledge base {viewport['width']}")
    page.screenshot(path=str(shots / f"kb_member_{viewport['width']}.png"), full_page=True)

    # The member adds a PDF with the same name: a separate document in their own folder.
    row = upload_and_index(page, e2e_tmp, name, "The member's own notes: the library closes at 9 pm.")
    assert personal_count(page) == 1
    assert len(personal_files(e2e_tmp, name)) == 2, "two owners, two separate files"
    expect(row.locator(POPOVER).filter(visible=True)).to_have_count(1)
    delete_row(page, row, name)
    assert personal_count(page) == 0
    assert len(personal_files(e2e_tmp, name)) == 1, "the admin's same-named file is untouched"

    # The admin still has theirs; clean it up.
    sign_in(page, app_server, e2e_account)
    go_to(page, "knowledge_base")
    row = doc_row(page, name)
    expect(row).to_have_count(1, timeout=TIMEOUT)
    delete_row(page, row, name)
    assert personal_files(e2e_tmp, name) == []
    no_errors(console_errors)


def test_guest_sees_the_list_read_only(page: Page, app_server: str, e2e_tmp: Path,
                                       console_errors: List[str]) -> None:
    page.set_viewport_size(MOBILE)
    guest_with_pool(page, app_server, "green")
    go_to(page, "knowledge_base")
    main = page.locator(MAIN)
    expect(main.get_by_text("Sign in to create your personal Knowledge Base").first).to_be_visible(timeout=TIMEOUT)
    expect(main.locator(".st-key-kb_personal_head")).not_to_contain_text("document")  # no personal count
    rows = open_shared(page)
    expect(doc_rows(page)).to_have_count(rows.count())  # shared documents only
    expect(rows.first).to_contain_text("Shared (read-only)")
    # A disabled Delete button on every row, no confirmation popover, no uploader.
    expect(page.locator(f"{ROWS} button:disabled").filter(visible=True)).to_have_count(rows.count())
    expect(page.locator(f"{ROWS} {POPOVER}")).to_have_count(0)
    expect(main.locator("[data-testid='stFileUploader']")).to_have_count(0)
    fits(page, "knowledge base as a guest 390")
    assert not (e2e_tmp / "user_pdfs").exists() or not any(
        p.name.startswith("guest-") for p in (e2e_tmp / "user_pdfs").iterdir()), "a guest never gets a folder"
    no_errors(console_errors)


@pytest.mark.parametrize("viewport", [DESKTOP, MOBILE], ids=["laptop-1366", "phone-390"])
def test_knowledge_base_only_never_falls_back(page: Page, app_server: str, e2e_account: Dict[str, str], shots: Path,
                                              console_errors: List[str], viewport) -> None:
    """Assistant ⌄ with only Knowledge base ticked = strict Knowledge Base only. The weather is in no sample PDF,
    so the real pipeline (retrieval, 2 query rewrites) ends in the fixed reply: 0 sources, no General AI."""
    page.set_viewport_size(viewport)
    sign_in(page, app_server, e2e_account)
    def tools():  # a tick reruns the page, which can close the dropdown (it does on phones): open it again
        menu = page.locator("[data-testid='stPopoverBody']").filter(visible=True)
        return menu if menu.count() else open_tools_menu(page)

    menu = tools()
    if tool_box(menu, "Web search").is_checked():
        menu.get_by_text("Web search").click()
        settle(page)
    menu = tools()
    if not tool_box(menu, "Knowledge base").is_checked():
        menu.get_by_text("Knowledge base").click()
        settle(page)
    menu = tools()
    expect(tool_box(menu, "Web search")).not_to_be_checked()
    expect(tool_box(menu, "Knowledge base")).to_be_checked()
    page.keyboard.press("Escape")

    box = page.locator("[data-testid='stChatInputTextArea']").filter(visible=True).first
    box.fill("What is today's weather in Delhi?")
    box.press("Enter")
    main = page.locator(MAIN)
    reply = main.get_by_text("I could not find this information in your Knowledge Base.", exact=False)
    expect(reply.first).to_be_visible(timeout=INDEX_TIMEOUT)
    settle(page)
    trust = main.locator("[class*='st-key-trust_']").last
    expect(trust).to_contain_text("Not in your Knowledge Base")
    for wrong in ("General AI", "Web Search", "Verified grounded"):
        expect(trust).not_to_contain_text(wrong)
    expect(main.get_by_role("tab").filter(has_text=re.compile(r"Sources · 0$")).last).to_be_visible()
    fits(page, f"knowledge base only answer {viewport['width']}")
    page.screenshot(path=str(shots / f"kb_only_answer_{viewport['width']}.png"), full_page=True)
    no_errors(console_errors)
