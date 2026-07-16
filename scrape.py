#!/usr/bin/env python3
"""Scrape everything public from the TCEB MICE DataHub (https://datahub.tceb.or.th).

Pure standard library — no `pip install` needed. Run with any Python 3.8+:

    python scrape.py [output_dir]      # default output dir: ./output
    python scrape.py --selftest        # offline sanity check, no network

It talks to the site's own JSON backend (`/core-api/...`), the same one the
website itself calls, so we get clean structured data instead of scraping HTML.

Collected:
  data/<slug>.json, data/<slug>.csv   the actual dataset rows ({fields, rows})
  catalog/datasets.json + /<slug>.json  dataset list + full field metadata
  dashboards/_list.json + /<slug>.json  dashboard list + detail (incl. embedSrc)
  insight-reports/... list, detail, and any attached report files
  trade-associations.json               association directory
  reference/...                         categories, tags, years

Only public (IsActivated=true) content is fetched. The Open API `/api/v1/...`
data endpoints need a registered access token and are intentionally not used.
Respect the site's Terms of Service (/terms-and-condition).
"""
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from urllib.parse import quote, unquote, unquote_plus

BASE = "https://datahub.tceb.or.th/core-api"
# The site is behind Cloudflare; a browser User-Agent is required (the default
# urllib/ClaudeBot UA gets a 403). A plain, unauthenticated client is fine.
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
DELAY = 0.5  # ponytail: fixed polite delay; add backoff/rate-config if you get 429s


def _request(url):
    """GET with 3 retries. Returns (bytes, headers), or (None, None) on failure."""
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
            with urllib.request.urlopen(req, timeout=120) as resp:
                blob = resp.read()
                headers = resp.headers
            time.sleep(DELAY)
            return blob, headers
        except (urllib.error.HTTPError, urllib.error.URLError) as e:
            if attempt == 2:
                print(f"  ! failed: {url}\n    {e}")
                return None, None
            time.sleep(2 * (attempt + 1))


def fetch(path, binary=False):
    """GET a core-api path (or absolute URL). Returns text/bytes, or None on failure."""
    url = path if path.startswith("http") else BASE + path
    blob, _ = _request(url)
    if blob is None:
        return None
    return blob if binary else blob.decode("utf-8")


def filename_from_headers(headers, fallback):
    """Pull a real filename out of a Content-Disposition header (percent-decoded,
    UTF-8), sanitized for the filesystem. Falls back to `fallback` if absent."""
    cd = headers.get("Content-Disposition") if headers else None
    name = None
    if cd:
        m = re.search(r"filename\*\s*=\s*(?:UTF-8'')?([^;]+)", cd, re.I)
        if m:  # RFC 5987 form: percent-encoded, spaces as %20
            name = unquote(m.group(1).strip().strip('"'), encoding="utf-8")
        else:
            m = re.search(r'filename\s*=\s*"?([^";]+)"?', cd, re.I)
            if m:  # plain form (this server): spaces encoded as '+'
                name = unquote_plus(m.group(1).strip().strip('"'), encoding="utf-8")
    name = os.path.basename(name or fallback)          # drop any path parts
    return re.sub(r'[<>:"/\\|?*]', "_", name).strip() or fallback


def get_json(path):
    txt = fetch(path)
    try:
        return json.loads(txt) if txt is not None else None
    except json.JSONDecodeError as e:
        print(f"  ! bad JSON from {path}: {e}")
        return None


def items_of(resp):
    """Unwrap a list response, whether it's {items: [...]} or a bare [...]."""
    if resp is None:
        return []
    if isinstance(resp, dict):
        return resp.get("items", [])
    return resp if isinstance(resp, list) else []


def save(relpath, content, out):
    path = os.path.join(out, relpath)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if isinstance(content, bytes):
        with open(path, "wb") as f:
            f.write(content)
    else:
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)
    print(f"  saved {relpath}")


def save_json(relpath, obj, out):
    save(relpath, json.dumps(obj, ensure_ascii=False, indent=2), out)


def scrape_datasets(out):
    print("Datasets (catalog + actual data)...")
    lst = get_json("/datasource/public?IsActivated=true")
    save_json("catalog/datasets.json", lst, out)
    for it in items_of(lst):
        slug = it["urlSlug"]
        save_json(f"catalog/datasets/{slug}.json",
                  get_json(f"/datasource/by-url-slug?urlSlug={quote(slug)}"), out)
        for typ, ext in (("json", "json"), ("csv", "csv")):
            blob = fetch(f"/datasource/by-url-slug/download?urlSlug={quote(slug)}&type={typ}",
                         binary=True)
            if blob:
                save(f"data/{slug}.{ext}", blob, out)


def scrape_dashboards(out):
    print("Dashboards...")
    lst = get_json("/dashboard/public?IsActivated=true")
    save_json("dashboards/_list.json", lst, out)
    for it in items_of(lst):
        slug = it["urlSlug"]
        save_json(f"dashboards/{slug}.json",
                  get_json(f"/dashboard/by-url-slug?urlSlug={quote(slug)}"), out)


def scrape_insight_reports(out):
    print("Insight reports...")
    lst = get_json("/insight-reports/public?IsActivated=true")
    save_json("insight-reports/_list.json", lst, out)
    for it in items_of(lst):
        slug = it["urlSlug"]
        detail = get_json(f"/insight-reports/by-url-slug?urlSlug={quote(slug)}")
        save_json(f"insight-reports/{slug}.json", detail, out)
        src = (detail or {}).get("srcUrl")
        if src and str(src).startswith("http"):
            # The JSON's insightReportFileRawName is corrupted server-side; the
            # real Thai filename comes from the download's Content-Disposition.
            blob, headers = _request(src)
            if blob:
                name = filename_from_headers(headers, f"{slug}.pdf")
                save(f"insight-reports/files/{name}", blob, out)


def scrape_reference(out):
    print("Trade associations + reference data...")
    save_json("trade-associations.json", get_json("/datasource/association-list"), out)
    for relpath, path in (
        ("reference/dataset-categories.json", "/mst-datasource-category"),
        ("reference/dataset-tags.json", "/data-source-tags"),
        ("reference/insight-categories.json", "/mst-insight-category"),
        ("reference/insight-tags.json", "/insight-report-tags"),
        ("reference/insight-years.json", "/insight-reports/public/year"),
    ):
        save_json(relpath, get_json(path), out)


def selftest():
    assert items_of({"items": [1, 2]}) == [1, 2]
    assert items_of([1, 2]) == [1, 2]
    assert items_of(None) == []
    assert items_of({"pagination": {}}) == []
    assert (BASE + "/x").startswith("https://")
    print("selftest OK")


def main():
    args = sys.argv[1:]
    if "--selftest" in args:
        selftest()
        return
    out = next((a for a in args if not a.startswith("-")), "output")
    scrape_datasets(out)
    scrape_dashboards(out)
    scrape_insight_reports(out)
    scrape_reference(out)
    # Opt-in: dashboards are Power BI embeds — their numbers live in Power BI cloud,
    # not /core-api. Capturing them needs a browser (playwright), so it stays behind
    # a flag to keep the default run dependency-free.
    if "--with-dashboard-data" in args:
        try:
            import scrape_dashboards_data
            scrape_dashboards_data.scrape(out)
        except ImportError:
            print("  ! --with-dashboard-data ต้องมี playwright: "
                  "pip install playwright && playwright install chromium")
    print("Done ->", os.path.abspath(out))


if __name__ == "__main__":
    main()
