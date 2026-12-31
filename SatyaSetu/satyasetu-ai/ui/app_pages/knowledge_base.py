"""Knowledge base: the user's own Personal Knowledge Base (add / delete), the shared sample documents (read-only;
admins may manage them), a retrieval playground and a chunk explorer. Everything on this page is limited to this
user's owner scope (their documents + the shared ones): another user's document never appears here."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pandas as pd
import streamlit as st

import satya_ui as ui
from src.config import VectorStoreLockedError, get_settings

settings = get_settings()


def run_index_job(job, *args):
    """Run an indexing call, turning a locked vector store into a clear notice."""
    try:
        return job(*args)
    except VectorStoreLockedError as exc:
        st.session_state.kb_error = str(exc)
        return None


@st.dialog("Reset the knowledge base?", icon=":material/warning:")
def confirm_reset() -> None:
    st.markdown(
        "This deletes every vector in Qdrant and the BM25 index. Your PDF files are kept (on disk, and in the "
        "document backup when one is configured), so you can rebuild the index afterwards."
    )
    with st.container(horizontal=True, horizontal_alignment="right"):
        if st.button("Cancel", type="tertiary"):
            st.rerun()
        if st.button("Delete index", type="primary", icon=":material/delete:"):
            from src.ingestion.indexer import reset_index

            run_index_job(reset_index)
            if "kb_error" not in st.session_state:
                st.session_state.kb_notice = ("Index deleted.", ":material/delete:")
            st.cache_data.clear()
            st.rerun()


def delete_doc(name: str, owner: str) -> None:
    """Delete button (after its confirmation): remove the document from every layer, then report what happened."""
    try:
        report = ui.delete_document(name, owner)
    except PermissionError as exc:
        st.session_state.kb_delete_error = str(exc)
        return
    except VectorStoreLockedError as exc:
        st.session_state.kb_error = str(exc)
        return
    except Exception as exc:  # the index could not be changed: nothing was deleted
        st.session_state.kb_delete_error = (f"{name} was not deleted: the index could not be changed "
                                            f"({exc.__class__.__name__}). Nothing was removed; try again.")
        return
    st.session_state.kb_notice = (f"Deleted {name} ({ui.plural(report['chunks'], 'chunk')} removed).",
                                  ":material/delete:")
    if report.get("errors"):
        st.session_state.kb_delete_warning = (f"{name} is out of the knowledge base and no longer searchable, but "
                                              + "; ".join(report["errors"]) + ".")


def doc_key(owner: str, name: str) -> str:
    """A widget key per document (owner + name) that does not shift when another document is deleted."""
    return hashlib.sha1(f"{owner}/{name}".encode("utf-8")).hexdigest()[:12]


def doc_row(row, shared: bool) -> None:
    """One document: name, its numbers, and a Delete button with a short confirmation (disabled without the
    right to delete it)."""
    name, owner = str(row.document), str(row.owner)
    key = doc_key(owner, name)
    facts = [ui.plural(int(row.pages), "page"), ui.plural(int(row.chunks), "chunk")]
    if row.size_kb == row.size_kb and row.size_kb is not None:  # NaN when the PDF is not on this disk
        facts.append(f"{row.size_kb:,.1f} KB")
    may_delete = ui.can_delete_document(owner)
    with st.container(horizontal=True, vertical_alignment="center", gap="small", key=f"kb_doc_{key}"):
        with st.container(gap=None, width="stretch"):
            st.markdown(f":material/description: **{ui.escape_md(name)}**")
            if shared:
                facts.insert(0, "Shared" if may_delete else "Shared (read-only)")
            st.caption(" · ".join(facts))
        if may_delete:
            with st.popover("Delete", icon=":material/delete:", type="tertiary", key=f"kb_del_{key}",
                            help=f"Delete {name}" + (" for everyone (shared document)" if shared else "")):
                st.markdown(f"Delete **{ui.escape_md(name)}**?")
                st.caption(f"Removes its {ui.plural(int(row.chunks), 'chunk')} from search, the PDF file and its "
                           "backup copy, so it won't come back after a restart. "
                           + ("Every user loses this shared document. " if shared else "")
                           + "This can't be undone.")
                st.button("Delete document", type="primary", icon=":material/delete:", key=f"kb_del_ok_{key}",
                          on_click=delete_doc, args=(name, owner), width="stretch")
        else:
            st.button("Delete", icon=":material/delete:", type="tertiary", disabled=True, key=f"kb_del_{key}",
                      help="Sign in to create your personal Knowledge Base" if ui.is_guest()
                      else f"Shared (read-only). {ui.admin_hint()}")


def kb_action() -> None:
    action = st.session_state.get("kb_menu")
    if action == "Rebuild index from disk":
        from src.ingestion.indexer import index_directory

        if summary := run_index_job(index_directory):
            st.session_state.kb_notice = (f"Re-indexed {summary['chunks']} chunks from {len(summary['files'])} files.", ":material/sync:")
            if (summary.get("storage") or {}).get("error"):
                st.session_state.kb_storage_error = summary["storage"]["error"]
    elif action == "Restore sample documents":
        if summary := run_index_job(ui.build_sample_corpus):
            st.session_state.kb_notice = (f"Sample corpus indexed: {summary['chunks']} chunks.", ":material/inventory_2:")
    elif action == "Reset index":
        st.session_state.kb_confirm_reset = True
    st.cache_data.clear()


# A long file name with no spaces wraps inside its row instead of pushing the page sideways on a phone.
st.html('<style>[class*="st-key-kb_doc_"] > div { min-width: 0; } '
        '[class*="st-key-kb_doc_"] [data-testid="stMarkdownContainer"] { overflow-wrap: anywhere; }</style>')

# --- Header --------------------------------------------------------------------
with st.container(horizontal=True, vertical_alignment="center"):
    st.title("Knowledge base", icon=":material/library_books:", anchor=False)
    if ui.is_admin():  # destructive maintenance is admin-only; every member can add documents
        st.menu_button(
            ":material/more_vert:",
            ["Rebuild index from disk", "Restore sample documents", "Reset index"],
            key="kb_menu",
            on_click=kb_action,
            type="tertiary",
            help="Index maintenance (admin)",
        )
st.caption("Your Personal Study KB: add your notes, syllabus and project reports as PDFs, then ask about them and get "
           "answers that cite the page. Private to your account. Hybrid index: Qdrant dense vectors "
           f"(bge-small-en-v1.5) + BM25 sparse index, chunked at {settings.chunk_size} characters with "
           f"{settings.chunk_overlap} overlap.")

if notice := st.session_state.pop("kb_notice", None):
    st.toast(notice[0], icon=notice[1])
if error := st.session_state.pop("kb_error", None):
    st.error(error, icon=":material/lock:", title="Vector store is busy")
if storage_error := st.session_state.pop("kb_storage_error", None):
    st.warning(f"The documents are indexed and searchable, but their backup copy failed, so they may need to be "
               f"uploaded again after a server restart. {storage_error}", icon=":material/cloud_off:",
               title="Document backup failed")
if delete_error := st.session_state.pop("kb_delete_error", None):
    st.error(delete_error, icon=":material/error:", title="Could not delete the document")
if delete_warning := st.session_state.pop("kb_delete_warning", None):
    st.warning(delete_warning, icon=":material/cloud_off:", title="Deleted, with a problem")
if st.session_state.pop("kb_confirm_reset", False):
    confirm_reset()

docs = ui.documents_frame()
chunks = ui.chunks_frame()

with st.grid(4, gap="medium", min_column_width=140):  # 2 columns on a phone
    st.metric("Documents", len(docs), border=True, height="stretch", icon=":material/description:")
    st.metric("Pages indexed", int(docs["pages"].sum()) if len(docs) else 0, border=True, height="stretch", icon=":material/menu_book:")
    st.metric("Chunks", f"{len(chunks):,}", border=True, height="stretch", icon=":material/segment:")
    st.metric(
        "Avg chunk size",
        f"{chunks['chars'].mean():.0f} chars" if len(chunks) else "-",
        border=True,
        height="stretch",
        icon=":material/straighten:",
    )

docs_tab, playground_tab, explorer_tab = st.tabs(
    [":material/folder_open: Documents", ":material/science: Retrieval playground", ":material/view_list: Chunk explorer"]
)

# --- Documents -----------------------------------------------------------------
with docs_tab:
    library_col, ingest_col = st.columns([3, 2], gap="medium")
    personal = docs[~docs["shared"]] if len(docs) else docs
    shared = docs[docs["shared"]] if len(docs) else docs
    with library_col.container(border=True, height="stretch"):
        with st.container(horizontal=True, vertical_alignment="center", gap="small", key="kb_personal_head"):
            st.markdown("**My Personal Knowledge Base**", width="content")
            if not ui.is_guest():
                st.badge(ui.plural(len(personal), "document"), icon=":material/lock:", color="violet",
                         help="Only you can see, search and delete your personal documents.")
        if ui.is_guest():
            st.caption(":material/lock: Sign in to create your personal Knowledge Base. As a guest you can read "
                       "the shared sample documents below.")
        elif personal.empty:
            st.caption("No personal documents yet. Upload PDFs: only you can see, search and delete them.")
        for row in personal.itertuples(index=False):
            doc_row(row, shared=False)
        if not shared.empty:
            with st.expander(f"Shared sample documents (read-only) · {len(shared)}", icon=":material/groups:",
                             expanded=ui.is_guest() or personal.empty):
                st.caption("Readable by everyone. " + ("As an admin you can delete them." if ui.is_admin()
                                                       else "Guests can't delete them." if ui.is_guest()
                                                       else ui.admin_hint()))
                for row in shared.itertuples(index=False):
                    doc_row(row, shared=True)
        elif docs.empty and ui.is_admin():
            st.caption("No shared documents. Restore the sample documents from the ⋮ menu.")

    with ingest_col.container(border=True, height="stretch"):
        st.markdown("**Add documents**")
        if ui.is_guest():  # guests never write anything: no personal Knowledge Base, no shared changes
            st.info("Sign in to create your personal Knowledge Base. To ask about your own PDF as a guest, attach it "
                    "in the Ask box: it is read for that answer only and never stored.", icon=":material/timer:")
            st.page_link("app_pages/assistant.py", label="Open Ask", icon=":material/attach_file:")
        else:
            st.caption("Added to your personal Knowledge Base: only you can see and search it. PDFs are parsed page "
                       "by page, so every answer can cite an exact page.")
            uploads = st.file_uploader("Upload PDF files", type=["pdf"], accept_multiple_files=True, label_visibility="collapsed")
            if st.button("Index documents", type="primary", icon=":material/upload:", width="stretch", disabled=not uploads):
                from src.ingestion.indexer import doc_dir, index_files

                owner = ui.kb_owner()
                folder = doc_dir(owner)  # <USER_PDF_DIR>/<your id>/: another user's same-named file is elsewhere
                folder.mkdir(parents=True, exist_ok=True)
                paths = []
                for up in uploads or []:
                    target = folder / Path(up.name).name
                    target.write_bytes(up.getbuffer())
                    paths.append(target)
                with st.spinner(f"Embedding and indexing {ui.plural(len(paths), 'file')}..."):
                    summary = run_index_job(index_files, paths, owner)
                st.cache_data.clear()
                if summary is None:
                    st.rerun()
                elif summary["chunks"]:
                    st.session_state.kb_notice = (f"Indexed {ui.plural(summary['chunks'], 'chunk')} from {ui.plural(len(summary['files']), 'file')}.",":material/check_circle:")
                    if (summary.get("storage") or {}).get("error"):
                        st.session_state.kb_storage_error = summary["storage"]["error"]
                    st.rerun()
                else:
                    st.error("No extractable text found. Scanned PDFs need OCR first.", icon=":material/error:")

# --- Retrieval playground -------------------------------------------------------
with playground_tab:
    st.caption("Run a query through every retrieval stage and see how each one ranks the passages (your documents and "
               "the shared ones). No LLM calls are made.")
    with st.form("playground", border=False):
        with st.container(horizontal=True, vertical_alignment="bottom"):
            query = st.text_input(
                "Search query",
                placeholder="e.g. how fast must access be revoked for leavers",
                key="pg_query",
            )
            submitted = st.form_submit_button("Run retrieval", type="primary", icon=":material/play_arrow:")

    if submitted and query.strip():
        from src.retrieval.hybrid_retriever import get_retriever

        retriever = get_retriever()
        with st.spinner("Running dense, sparse, fusion and rerank stages..."):
            ui.warm_models()
            try:
                dense = retriever.dense_search(query, retriever.candidate_k, owners=ui.kb_scope())
            except VectorStoreLockedError as exc:
                st.error(str(exc), icon=":material/lock:", title="Vector store is busy")
                st.stop()
            sparse = retriever.sparse_search(query, retriever.candidate_k, owners=ui.kb_scope())
            fused = retriever.reciprocal_rank_fusion([dense, sparse], settings.fusion_top_k)
            reranked = retriever.rerank(query, [dict(d, scores=dict(d["scores"])) for d in fused], len(fused))
        dense_rank = {d["id"]: i for i, d in enumerate(dense, 1)}
        sparse_rank = {d["id"]: i for i, d in enumerate(sparse, 1)}
        fused_rank = {d["id"]: i for i, d in enumerate(fused, 1)}
        table = pd.DataFrame(
            [
                {
                    "final": i,
                    "passage": f"{d['metadata']['source']} · p.{d['metadata']['page']}",
                    "selected": i <= settings.rerank_top_k,
                    "rerank": d["scores"].get("rerank"),
                    "rrf_rank": fused_rank.get(d["id"]),
                    "dense_rank": dense_rank.get(d["id"]),
                    "bm25_rank": sparse_rank.get(d["id"]),
                    "text": d["content"],
                }
                for i, d in enumerate(reranked, 1)
            ]
        )
        st.session_state.pg_result = (query, table, len(dense), len(sparse))

    if result := st.session_state.get("pg_result"):
        q, table, n_dense, n_sparse = result
        with st.grid(4, gap="medium", min_column_width=140):  # 2 columns on a phone
            st.metric("Dense hits", n_dense, border=True, height="stretch", icon=":material/hub:",
                      help="Nearest neighbours from Qdrant (bge-small embeddings)")
            st.metric("BM25 hits", n_sparse, border=True, height="stretch", icon=":material/text_fields:",
                      help="Passages sharing keywords with the query")
            st.metric("After RRF fusion", len(table), border=True, height="stretch", icon=":material/merge:",
                      help="Reciprocal Rank Fusion of both lists, cut to the fusion depth")
            st.metric("Sent to agents", int(table["selected"].sum()), border=True, height="stretch", icon=":material/send:",
                      help="Top passages after cross-encoder reranking")

        chart_col, table_col = st.columns([2, 3], gap="medium")
        with chart_col.container(border=True, height="stretch"):
            st.markdown("**Cross-encoder relevance**")
            st.caption("Higher is more relevant. The top passages go to the grader agent.")
            plot = table.assign(label=[f"#{r} {p}" for r, p in zip(table["final"], table["passage"])])[["label", "rerank"]][::-1]
            st.echarts_chart(
                {
                    "tooltip": {"trigger": "axis", "valueFormatter": "%.2f"},
                    "grid": {"left": 8, "right": 16, "top": 8, "bottom": 8, "containLabel": True},
                    "dataset": {"source": plot},
                    "xAxis": {"type": "value"},
                    "yAxis": {"type": "category", "axisLabel": {"width": 170, "overflow": "truncate"}},
                    "series": [{"type": "bar", "name": "Cross-encoder score", "encode": {"x": "rerank", "y": "label"}}],
                },
                height=60 + 22 * len(plot),
                key="pg_chart",
                alt=f"Cross-encoder scores for the query '{q}', highest for {table.iloc[0]['passage']}",
            )
        with table_col.container(border=True, height="stretch"):
            st.markdown("**Rank at every stage**")
            st.dataframe(
                table,
                hide_index=True,
                column_config={
                    "final": st.column_config.NumberColumn("Final", width="small"),
                    "passage": st.column_config.TextColumn("Passage"),
                    "selected": st.column_config.CheckboxColumn("To agents", width="small"),
                    "rerank": st.column_config.NumberColumn("Rerank score", format="%.2f"),
                    "rrf_rank": st.column_config.NumberColumn("RRF rank", width="small"),
                    "dense_rank": st.column_config.NumberColumn("Dense rank", width="small"),
                    "bm25_rank": st.column_config.NumberColumn("BM25 rank", width="small"),
                    "text": st.column_config.TextColumn("Text", width="large"),
                },
                alt="Passages with their rank at the dense, BM25, fusion and rerank stages",
            )

# --- Chunk explorer -------------------------------------------------------------
with explorer_tab:
    if chunks.empty:
        st.caption("The index is empty.")
    else:
        with st.container(horizontal=True, vertical_alignment="bottom"):
            sources = st.multiselect("Documents", sorted(chunks["source"].unique()), placeholder="All documents", key="ce_sources")
            needle = st.text_input("Contains text", placeholder="Filter chunks by keyword", key="ce_needle")
        view = chunks
        if sources:
            view = view[view["source"].isin(sources)]
        if needle.strip():
            view = view[view["text"].str.contains(needle.strip(), case=False, regex=False)]
        st.caption(f"Showing {len(view):,} of {len(chunks):,} chunks")
        view = view.assign(owner=["Shared" if o == "shared" else "Mine" for o in view["owner"]])  # never an id
        st.dataframe(
            view,
            hide_index=True,
            column_config={
                "source": st.column_config.TextColumn("Document"),
                "owner": st.column_config.TextColumn("Knowledge base", width="small"),
                "page": st.column_config.NumberColumn("Page", width="small"),
                "chunk": st.column_config.NumberColumn("Chunk #", width="small"),
                "chars": st.column_config.NumberColumn("Chars", width="small"),
                "text": st.column_config.TextColumn("Text", width="large"),
            },
            height=480,
            alt="Indexed chunks with document, page and text",
        )
