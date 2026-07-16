#!/usr/bin/env python3
"""Capture the *data* behind the TCEB DataHub dashboards (Power BI publish-to-web).

`scrape.py` only gets dashboard metadata + embedSrc, because the visuals are a
Power BI report embedded from Power BI cloud. This script (method A) loads each
dashboard page in a headless browser and records the `querydata` calls the
visuals fire — the responses ("DSR") hold the real numbers.

Unlike scrape.py this needs a browser:
    pip install playwright
    playwright install chromium

    python scrape_dashboards_data.py [output_dir]   # default: ./output (must already
                                                     # contain dashboards/_list.json)
    python scrape_dashboards_data.py --selftest      # offline, no browser/network

Per dashboard we write output/dashboards/data/<slug>.json — a list of
{visualId, entity, columns, dsr} records. `columns` are the human-readable field
names from the query; `dsr` is Power BI's raw result.

NOT done here: flattening DSR to tidy CSV. Real visuals are pivot-shaped matrices
(region x city x measures) with value dictionaries and R/Ø/I compression;
converting that correctly is a separate task, and a naive flatten silently drops
axes. The labeled raw above is lossless — flatten per-dashboard when needed.
"""
import json
import os
import sys

DASH_URL = "https://datahub.tceb.or.th/dashboard/{slug}"
WAIT_MS = 12_000       # ponytail: fixed wait for visuals to fire; raise if some miss
QUERYDATA = "querydata"


def label_records(req_body, resp_body):
    """Pair a querydata request's queries with its response results, tagging each
    DSR with visual id + entity + human-readable column names. Pure / offline.

    A single querydata POST batches N visual queries; the response's results[] are
    in the same order, so we zip by index.
    """
    queries = (req_body or {}).get("queries", [])
    results = (resp_body or {}).get("results", [])
    out = []
    for i, r in enumerate(results):
        q = queries[i] if i < len(queries) else {}
        src = ((q.get("ApplicationContext", {}).get("Sources") or [{}])[0])
        cmd = (((q.get("Query") or {}).get("Commands") or [{}])[0]
               .get("SemanticQueryDataShapeCommand", {}))
        sem = cmd.get("Query", {})
        entity = ",".join(f.get("Entity", "") for f in sem.get("From", []))
        try:
            data = r["result"]["data"]
            dsr = data["dsr"]
            # keep DSR key ("G0"/"M0"...) alongside the human name so a flattener
            # can map compressed columns back to real field names
            columns = [{"key": s.get("Value", ""), "name": s.get("Name", "")}
                       for s in data["descriptor"]["Select"]]
        except (KeyError, TypeError):
            dsr, columns = None, []
        out.append({"visualId": src.get("VisualId", ""), "entity": entity,
                    "columns": columns, "dsr": dsr})
    return out


def _capture_dashboard(browser, slug):
    """Load one dashboard, return all captured (request, response) querydata pairs."""
    page = browser.new_page()
    responses = []
    page.on("response", lambda r: responses.append(r) if QUERYDATA in r.url else None)
    try:
        page.goto(DASH_URL.format(slug=slug), timeout=60_000)
        page.wait_for_timeout(WAIT_MS)
    except Exception as e:  # a single dashboard failing shouldn't kill the run
        print(f"    ! {slug}: {e}")
    pairs = []
    for r in responses:
        try:
            req = r.request.post_data
            pairs.append((json.loads(req) if req else {}, r.json()))
        except Exception:
            pass
    page.close()
    return pairs


def scrape(out):
    from playwright.sync_api import sync_playwright  # imported lazily so --selftest
    list_path = f"{out}/dashboards/_list.json"       # runs without playwright installed
    if not os.path.isfile(list_path):
        raise SystemExit(f"ไม่พบ {list_path} — รัน `python scrape.py` ก่อน")
    slugs = [it["urlSlug"] for it in json.load(open(list_path, encoding="utf-8"))
             .get("items", []) if it.get("urlSlug")]
    print(f"Dashboards data ({len(slugs)} boards, Power BI querydata)...")
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for slug in slugs:
            print(f"  {slug} ...")
            pairs = _capture_dashboard(browser, slug)
            records = [rec for req, resp in pairs for rec in label_records(req, resp)]
            path = f"{out}/dashboards/data/{slug}.json"
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(records, f, ensure_ascii=False, indent=2)
            print(f"    saved {len(records)} visual results -> {path}")
        browser.close()
    print("Done ->", os.path.abspath(f"{out}/dashboards/data"))


def selftest():
    # A faithful (trimmed) querydata request+response pair, same shape as the real
    # province dashboard: one visual, grouped by city with three measures.
    req = {"queries": [{
        "Query": {"Commands": [{"SemanticQueryDataShapeCommand": {"Query": {
            "From": [{"Name": "f", "Entity": "fact_tourism", "Type": 0},
                     {"Name": "d", "Entity": "dim_city", "Type": 0}]}}}]},
        "ApplicationContext": {"Sources": [{"VisualId": "abc123"}]}}]}
    resp = {"results": [{"result": {"data": {
        "descriptor": {"Select": [{"Value": "G0", "Name": "dim_city.city_name_th_custom"},
                                   {"Value": "M0", "Name": "Sum(fact_tourism.no_of_visitor_ty)"}]},
        "dsr": {"DS": [{"PH": [{"DM0": [{"G0": "เชียงใหม่", "X": [{"C": [11955249]}]}]}]}]}}}}]}
    recs = label_records(req, resp)
    assert len(recs) == 1, recs
    r = recs[0]
    assert r["visualId"] == "abc123", r
    assert r["entity"] == "fact_tourism,dim_city", r
    assert r["columns"] == [{"key": "G0", "name": "dim_city.city_name_th_custom"},
                            {"key": "M0", "name": "Sum(fact_tourism.no_of_visitor_ty)"}], r
    assert r["dsr"]["DS"][0]["PH"][0]["DM0"][0]["G0"] == "เชียงใหม่"
    # empty / malformed responses must degrade, not crash
    assert label_records({}, {}) == []
    assert label_records(None, None) == []
    bad = label_records(req, {"results": [{"result": {}}]})
    assert bad[0]["dsr"] is None and bad[0]["visualId"] == "abc123", bad
    print("selftest OK")


def main():
    args = sys.argv[1:]
    if "--selftest" in args:
        selftest()
        return
    out = next((a for a in args if not a.startswith("-")), "output")
    scrape(out)


if __name__ == "__main__":
    main()
