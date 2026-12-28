"""Knowledge base: documents, ingestion, a retrieval playground and a chunk explorer."""

from __future__ import annotations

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
st.caption("Hybrid index: Qdrant dense vectors (bge-small-en-v1.5) + BM25 sparse index, chunked at "
           f"{settings.chunk_size} characters with {settings.chunk_overlap} overlap.")

if notice := st.session_state.pop("kb_notice", None):
    st.toast(notice[0], icon=notice[1])
if error := st.session_state.pop("kb_error", None):
    st.error(error, icon=":material/lock:", title="Vector store is busy")
if storage_error := st.session_state.pop("kb_storage_error", None):
    st.warning(f"The documents are indexed and searchable, but their backup copy failed, so they may need to be "
               f"uploaded again after a server restart. {storage_error}", icon=":material/cloud_off:",
               title="Document backup failed")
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
    with library_col.container(border=True, height="stretch"):
        st.markdown("**Indexed documents**")
        if docs.empty:
            st.caption("No documents indexed yet. Upload PDFs or restore the sample documents from the ⋮ menu.")
        else:
            st.dataframe(
                docs,
                hide_index=True,
                column_config={
                    "document": st.column_config.TextColumn("Document", width="large"),
                    "pages": st.column_config.NumberColumn("Pages"),
                    "chunks": st.column_config.NumberColumn("Chunks"),
                    "avg_chars": st.column_config.NumberColumn("Avg chars", format="%.0f"),
                    "share": st.column_config.ProgressColumn("Share of index", format="percent", min_value=0, max_value=1),
                    "size_kb": st.column_config.NumberColumn("Size", format="%.1f KB"),
                },
                alt="Indexed documents with page, chunk and size counts",
            )

    with ingest_col.container(border=True, height="stretch"):
        if ui.is_guest():  # the index is shared by every account: guests can search it, not change it
            st.markdown("**Add documents**")
            st.info("Guests can search the sample documents here and in Ask. To ask about your own PDF, attach it "
                    "in the Ask box: it is read for that answer only and never added to the shared knowledge base.",
                    icon=":material/timer:")
            st.page_link("app_pages/assistant.py", label="Open Ask", icon=":material/attach_file:")
        else:
            st.markdown("**Add documents**")
            st.caption("PDFs are parsed page by page, so every answer can cite an exact page.")
            uploads = st.file_uploader("Upload PDF files", type=["pdf"], accept_multiple_files=True, label_visibility="collapsed")
            if st.button("Index documents", type="primary", icon=":material/upload:", width="stretch", disabled=not uploads):
                from src.ingestion.indexer import index_files

                settings.raw_pdf_dir.mkdir(parents=True, exist_ok=True)
                paths = []
                for up in uploads or []:
                    target = settings.raw_pdf_dir / Path(up.name).name
                    target.write_bytes(up.getbuffer())
                    paths.append(target)
                with st.spinner(f"Embedding and indexing {ui.plural(len(paths), 'file')}..."):
                    summary = run_index_job(index_files, paths)
                st.cache_data.clear()
                if summary is None:
                    st.rerun()
                elif summary["chunks"]:
                    st.session_state.kb_notice = (f"Indexed {summary['chunks']} chunks from {ui.plural(len(summary['files']), 'file')}.", ":material/check_circle:")
                    if (summary.get("storage") or {}).get("error"):
                        st.session_state.kb_storage_error = summary["storage"]["error"]
                    st.rerun()
                else:
                    st.error("No extractable text found. Scanned PDFs need OCR first.", icon=":material/error:")

# --- Retrieval playground -------------------------------------------------------
with playground_tab:
    st.caption("Run a query through every retrieval stage and see how each one ranks the passages. No LLM calls are made.")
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
                dense = retriever.dense_search(query, retriever.candidate_k)
            except VectorStoreLockedError as exc:
                st.error(str(exc), icon=":material/lock:", title="Vector store is busy")
                st.stop()
            sparse = retriever.sparse_search(query, retriever.candidate_k)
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
        st.dataframe(
            view,
            hide_index=True,
            column_config={
                "source": st.column_config.TextColumn("Document"),
                "page": st.column_config.NumberColumn("Page", width="small"),
                "chunk": st.column_config.NumberColumn("Chunk #", width="small"),
                "chars": st.column_config.NumberColumn("Chars", width="small"),
                "text": st.column_config.TextColumn("Text", width="large"),
            },
            height=480,
            alt="Indexed chunks with document, page and text",
        )
