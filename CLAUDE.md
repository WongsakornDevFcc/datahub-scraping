# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

Two small Python pieces (docs/comments are mostly Thai):

1. **`scrape.py`** — scraper for the TCEB MICE DataHub (https://datahub.tceb.or.th). Pure standard library, no dependencies. Hits the site's own JSON backend at `/core-api/...` directly (the site is a React SPA), so no HTML parsing. Writes everything under `./output/`.
2. **`assistant/`** — Streamlit chat app (Azure OpenAI) that answers questions grounded on the scraped data in `../output`.

## Commands

```bash
# Scraper (Python 3.8+, no pip install needed)
python scrape.py              # scrape everything into ./output
python scrape.py my_dir       # custom output dir
python scrape.py --selftest   # offline logic check, no network

# Dashboard data — Power BI numbers (needs a browser; NOT stdlib-only)
pip install playwright && playwright install chromium   # one-time
python scrape_dashboards_data.py            # capture querydata for all dashboards
python scrape_dashboards_data.py --selftest # offline logic check (runs w/o playwright)
python scrape.py --with-dashboard-data      # or run it appended to the main scrape

# Flatten captured Power BI DSR -> CSV (stdlib only)
python dsr_flatten.py output/dashboards/data/<slug>.json   # one CSV per flat visual
python dsr_flatten.py --selftest

# Assistant
cd assistant
pip install -r requirements.txt
cp .env.example .env          # fill in real Azure OpenAI values
python -m streamlit run app.py
python knowledge.py           # offline self-check of loading/retrieval (no Azure needed)
```

Use `python -m streamlit ...` (not `streamlit ...`) — Microsoft Store Python doesn't put `Scripts` on PATH.

Tests are the `--selftest` flag and `knowledge.py`'s `_demo()` — assert-based self-checks, no test framework.

## Scraper architecture (`scrape.py`)

- Base URL `https://datahub.tceb.or.th/core-api`. The site is behind Cloudflare: a browser User-Agent is **required** (default urllib UA gets 403). No login needed.
- `_request()` = GET with 3 retries + 0.5s polite delay after every request. `fetch()`/`get_json()` wrap it; `items_of()` unwraps both `{items: [...]}` and bare-list responses.
- Four scrape phases, one per site section: datasets (catalog metadata + actual rows as `.json` and `.csv`), dashboards (metadata + `embedSrc` only — see below), insight reports (detail + attached PDF files), and reference/trade-association lookups. The full endpoint map is in `README.md`.
- Insight-report filenames: the JSON's `insightReportFileRawName` is corrupted server-side; the real Thai filename must come from the download response's `Content-Disposition` header (`filename_from_headers()` handles both RFC 5987 and plain `+`-encoded forms).
- Scope constraint: **public data only** (`IsActivated=true`). The registered-token Open API `/api/v1/...` is intentionally not used — keep it that way. Respect the site's ToS; keep the request delay.

## Dashboard data scraper (`scrape_dashboards_data.py`)

- Separate from `scrape.py` and **not stdlib-only** — it needs `playwright` (hence opt-in via `--with-dashboard-data`, imported lazily so `--selftest` runs without it).
- Dashboards are **Power BI publish-to-web**: `embedSrc` decodes to `{k:reportKey, t:tenant, c:cluster}` and embeds an iframe from Power BI cloud. The numbers are NOT on `/core-api` — visuals POST to Power BI's `.../public/reports/querydata`, authed only by header `x-powerbi-resourcekey: <k>` (fully public). Direct hits to `report-datahub.tceb.or.th/view` 403 (referer-gated); load `datahub.tceb.or.th/dashboard/<slug>` so the iframe loads legitimately.
- Method: headless browser loads each dashboard, captures every `querydata` request/response, and `label_records()` pairs each response result with its visual id + entity + column names, saving `output/dashboards/data/<slug>.json`.
- **Output is raw DSR** (Power BI's compressed pivot result — value dicts + `R`/`Ø`/`I` encoding, multi-level matrices). `dsr_flatten.py` (stdlib) converts to CSV: scalar cards, `C`-array tables (handles `R`/`Ø` compression + `DN` value-dict indirection), and simple matrices (`SH` single-level column axis + nested `X` cells, `I` = absolute 0-based column index, absent = previous+1 — emitted in long format, one row per non-empty cell). It **refuses** virtualized (`RT`) visuals and any unproven shape (multi-level axes, compressed matrix cells) rather than emit wrong numbers (logs them, raw kept). Verified against `import-export-statistics` (27 CSVs, 1 skipped; matrix column sums match the transport-totals visual exactly).
- Note: MICE-performance dashboards visualize the same datasets already in `output/data/*.csv` (their `dashboardDataSources` ids match catalog dataset ids), so the genuinely new data is the TPSO/trade dashboards.

## Assistant architecture (`assistant/`)

- `knowledge.py` (stdlib only) loads `../output` into an in-memory index. Data dir is found via `MICE_DATA_DIR` env var or `../output`; the assistant fails at startup if the scraper hasn't been run.
- Retrieval is deliberately simple: **character 3-gram overlap** ranking, top-3 datasets. Chosen because the corpus is tiny (~9 datasets) and 3-grams work for Thai text, which has no word boundaries. Don't replace with embeddings/vector DB unless the corpus actually grows.
- Per query, `build_context()` injects the full catalog summary + CSV rows of matched datasets (capped at `MAX_ROW_CHARS` ≈ 60k chars) into the system prompt; the model is instructed to answer only from that data.
- `app.py` streams replies via `AzureOpenAI` chat completions. Azure quirks baked in: no `temperature` param (gpt-5/o-series reasoning deployments reject non-default values), `max_completion_tokens` instead of `max_tokens`, optional `reasoning_effort` only for reasoning deployments. Config comes from `.env` (see `assistant/README.md` for the variable table); `assistant/.env` exists locally and must never be committed.

## Output layout (`output/`)

`catalog/` (dataset metadata + per-dataset field definitions), `data/` (the actual rows, `.json` + `.csv` per slug), `dashboards/`, `insight-reports/` (+ `files/` for PDFs), `reference/`, `trade-associations.json`. Each folder has its own README describing the contents. This directory is scraped artifacts — regenerate with `scrape.py` rather than hand-editing.
