# ResumeGrill resume fonts

Free fonts (SIL Open Font License 1.1, see the `OFL-*.txt` files) that ResumeGrill embeds in exported PDFs and serves
to the live preview (`/app/static/fonts/...`, enabled by `server.enableStaticServing` in `.streamlit/config.toml`).
Each one is metric-compatible with a standard Office font, so the PDF, the HTML preview and the Word file (which
names the Office font) lay out the same:

| File family | Metric-compatible with | Source |
|---|---|---|
| Carlito | Calibri | google/fonts `ofl/carlito` |
| Gelasio | Georgia | google/fonts `ofl/gelasio` (static 400 / 700 instances of the variable font) |
| Caladea | Cambria | google/fonts `ofl/caladea` |

All files are subset to Latin-1 / Windows-1252 plus a few punctuation marks (what `render_pdf.safe()` can emit), with
the original name tables kept. Helvetica, Times and Courier need no files (PDF core fonts).
