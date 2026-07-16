"""Load the scraped TCEB MICE data (../output) and build grounding context for the
chat assistant. Pure standard library — no extra deps.

Retrieval is deliberately simple (character 3-gram overlap): the corpus is tiny
(9 datasets, 18 dashboards, 5 reports) so a vector DB / embeddings would be
over-engineering. 3-grams are language-agnostic, which matters because queries
and data are Thai (no word boundaries to tokenize on).
"""
import glob
import html
import json
import os
import re

# how much dataset row text (CSV) to inject at most, in characters
# ponytail: ~60k chars ≈ 20k tokens; bump / switch to embeddings if corpus grows
MAX_ROW_CHARS = 60_000
TOP_K_DATASETS = 3


def find_data_dir():
    """Locate the scraper's output/ dir (must contain a data/ subfolder)."""
    here = os.path.dirname(os.path.abspath(__file__))
    candidates = [
        os.environ.get("MICE_DATA_DIR"),
        "output",
        os.path.join("..", "output"),
        os.path.join(here, "..", "output"),
    ]
    for c in candidates:
        if c and os.path.isdir(os.path.join(c, "data")):
            return c
    raise SystemExit(
        "ไม่พบข้อมูล: ต้องมีโฟลเดอร์ output/ (ที่มี data/ อยู่ข้างใน)\n"
        "รัน `python scrape.py` ก่อน หรือชี้ path ด้วย env MICE_DATA_DIR"
    )


def data_signature(data_dir=None):
    """Change-detection key: mtimes of the files a scrape rewrites. The app keys
    its Knowledge cache on this, so a fresh scrape is picked up without restart."""
    d = data_dir or find_data_dir()
    files = ["catalog/datasets.json", "dashboards/_list.json",
             "insight-reports/_list.json", "trade-associations.json"]
    def mt(p):
        try:
            return os.path.getmtime(os.path.join(d, p))
        except OSError:
            return 0.0
    return tuple(mt(p) for p in files)


def _strip_html(s):
    return html.unescape(re.sub(r"<[^>]+>", " ", s or "")).strip()


def _clean(s):
    """lowercase + drop whitespace — for language-agnostic 3-gram matching."""
    return re.sub(r"\s+", "", (s or "").lower())


def _grams(text, n=3):
    c = _clean(text)
    if len(c) < n:
        return {c} if c else set()
    return {c[i:i + n] for i in range(len(c) - n + 1)}


def _load_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return None


def _items(resp):
    if isinstance(resp, dict):
        return resp.get("items", [])
    return resp if isinstance(resp, list) else []


class Knowledge:
    """In-memory index of the scraped data + context builder."""

    def __init__(self, data_dir=None):
        self.dir = data_dir or find_data_dir()
        self.datasets = self._load_datasets()
        self.dashboards = self._catalog(f"{self.dir}/dashboards/_list.json")
        self.reports = self._catalog(f"{self.dir}/insight-reports/_list.json")
        self.assoc_groups = _load_json(f"{self.dir}/trade-associations.json") or []

    # ---- loading -------------------------------------------------------
    def _load_datasets(self):
        out = []
        for it in _items(_load_json(f"{self.dir}/catalog/datasets.json")):
            slug = it.get("urlSlug")
            if not slug:
                continue
            fields = [
                f"{m.get('fieldNameEN')} / {m.get('fieldNameTH')} ({m.get('dataSourceFieldName')})"
                for m in it.get("dataSourceMetaDatas", [])
            ]
            tags = [t.get("tagName") for t in it.get("dataSourceTags", [])]
            ds = {
                "slug": slug,
                "name": it.get("name", slug),
                "desc": _strip_html(it.get("description")),
                "fields": fields,
                "tags": tags,
                "updated": it.get("formattedUpdatedDate") or it.get("formattedPublicDate"),
            }
            searchable = " ".join([ds["name"], ds["desc"], slug, " ".join(tags),
                                   " ".join(fields)])
            ds["grams"] = _grams(searchable)
            out.append(ds)
        return out

    def _catalog(self, list_path):
        out = []
        for it in _items(_load_json(list_path)):
            out.append({
                "name": it.get("name", ""),
                "desc": _strip_html(it.get("shortDescription")),
                "slug": it.get("urlSlug", ""),
                "tags": [t.get("tagName") for t in
                         (it.get("dashboardTags") or it.get("insightReportTags") or [])],
            })
        return out

    def _csv_text(self, slug):
        path = f"{self.dir}/data/{slug}.csv"
        try:
            with open(path, encoding="utf-8-sig") as f:  # strip BOM
                return f.read()
        except OSError:
            return ""

    # ---- retrieval -----------------------------------------------------
    def rank_datasets(self, query):
        qg = _grams(query)
        scored = [(len(qg & d["grams"]), d) for d in self.datasets]
        scored = [(s, d) for s, d in scored if s > 0]
        scored.sort(key=lambda x: x[0], reverse=True)
        return [d for _, d in scored[:TOP_K_DATASETS]]

    # ---- context -------------------------------------------------------
    def catalog_summary(self):
        lines = [f"ชุดข้อมูล (Datasets) ทั้งหมด {len(self.datasets)} ชุด:"]
        for d in self.datasets:
            lines.append(f"- {d['name']} [{d['slug']}] — {d['desc']} "
                         f"(คอลัมน์: {', '.join(m.split(' / ')[0] for m in d['fields'])})")
        lines.append(f"\nแดชบอร์ด (Dashboards) {len(self.dashboards)} ตัว:")
        lines += [f"- {x['name']} — {x['desc']}" for x in self.dashboards]
        lines.append(f"\nรายงานวิเคราะห์ (Insight reports) {len(self.reports)} ชิ้น:")
        lines += [f"- {x['name']} — {x['desc']}" for x in self.reports]
        lines.append(f"\nสมาคมการค้า (Trade associations) {len(self.assoc_groups)} กลุ่ม:")
        for g in self.assoc_groups:
            n = len(g.get("contacts", []))
            lines.append(f"- {g.get('groupTitle', '')} ({n} ราย)")
        return "\n".join(lines)

    def build_context(self, query):
        """System-prompt grounding: full catalog + rows of the most relevant datasets."""
        parts = ["## สารบัญข้อมูลทั้งหมด\n" + self.catalog_summary()]
        budget = MAX_ROW_CHARS
        matched = self.rank_datasets(query)
        if matched:
            parts.append("\n## ข้อมูลที่เกี่ยวข้องกับคำถาม (ตารางจริง)")
        for d in matched:
            csv = self._csv_text(d["slug"])
            header = f"\n### {d['name']} [{d['slug']}]  (อัปเดต {d['updated']})"
            if len(csv) > budget:
                csv = csv[:budget] + "\n...(ตัดข้อมูลเพราะยาวเกิน — ถามให้เจาะจงขึ้นเพื่อดูครบ)"
                budget = 0
            else:
                budget -= len(csv)
            parts.append(header + "\n```csv\n" + csv + "\n```")
            if budget <= 0:
                break
        return "\n".join(parts)


def _demo():
    """Offline self-check against the real scraped data. Run: python knowledge.py"""
    sig = data_signature()
    assert isinstance(sig, tuple) and sig[0] > 0, f"bad data signature {sig}"
    assert data_signature() == sig, "signature not stable between calls"
    kb = Knowledge()
    assert len(kb.datasets) >= 1, "no datasets loaded"
    assert all(d["grams"] for d in kb.datasets), "empty gram index"
    # a Thai revenue query should surface the revenue dataset
    ranked = kb.rank_datasets("รายได้จากการจัดงานไมซ์ปีปฏิทิน")
    assert ranked, "retrieval returned nothing for a known query"
    top = ranked[0]["slug"]
    assert "revenue" in top, f"expected a revenue dataset on top, got {top}"
    ctx = kb.build_context("รายได้ไมซ์ 2567")
    assert "csv" in ctx and "สารบัญ" in ctx
    print(f"OK datasets={len(kb.datasets)} dashboards={len(kb.dashboards)} "
          f"reports={len(kb.reports)} assoc={len(kb.assoc_groups)} "
          f"top_for_revenue_query={top} context_chars={len(ctx)}")


if __name__ == "__main__":
    _demo()
