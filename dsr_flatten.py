#!/usr/bin/env python3
"""Flatten Power BI DSR results (output of scrape_dashboards_data.py) into CSV.

Handles:
  - scalar cards        rows like {"S":[{"N":"M0"}], "M0": <value>}
  - flat row tables     first row has an "S" descriptor, each row an ordered "C"
                        array, with R (repeat-previous) / Ø (null) bitmask
                        compression and DN value-dictionary indirection.
  - simple matrices     DS has "SH" (single-level column axis); each PH row has
                        nested "X" cells, "I" = absolute column index (absent =
                        previous+1, from 0). Emitted LONG format: one CSV row
                        per non-empty cell (row, column, measures...).

Deliberately NOT flattened (raw DSR kept, reason logged):
  - virtualized tables   DS has "RT" (only the on-screen window is returned)
  - multi-level matrices / any X-cell shape not proven above (refused, not guessed)
A naive flatten of those silently drops an axis or most rows — worse than raw.

    python dsr_flatten.py output/dashboards/data/import-export-statistics.json
    python dsr_flatten.py <file.json> <out_dir>
    python dsr_flatten.py --selftest        # offline logic check
"""
import csv
import json
import os
import re
import sys

NULL_KEY = "Ø"  # "Ø" — DSR null bitmask key


class _Refuse(Exception):
    """Shape not proven — flatten_dsr turns this into None (raw kept)."""


def _decode(v, dn, dicts):
    """A DN-tagged column stores an int index into ValueDicts[dn]."""
    if dn and isinstance(v, int):
        d = dicts.get(dn)
        if isinstance(v, bool) or not isinstance(d, list) or not 0 <= v < len(d):
            raise _Refuse(f"DN index {v!r} not in ValueDicts[{dn}]")
        return d[v]
    return v


def _sig(s):
    """(name, DN) signature of an S descriptor — what determines output meaning."""
    sig = [(c["N"], c.get("DN")) for c in s]
    if len({n for n, _ in sig}) != len(sig):           # duplicate names fan out
        raise _Refuse("duplicate column names in descriptor")
    return sig


def _matrix(ds):
    """SH column axis + PH rows with nested X cells -> long format, one row per
    non-empty cell. Returns None on any shape not proven (multi-level axes,
    compressed headers, ambiguous cell position) rather than guessing."""
    dicts = ds.get("ValueDicts", {})
    sh, ph = ds.get("SH") or [], ds.get("PH") or []
    if len(sh) != 1 or len(sh[0]) != 1:                # multi-level column axis
        return None
    if len(ph) != 1 or len(ph[0]) != 1:                # multi-level row axis
        return None
    shraw = sh[0][next(iter(sh[0]))]
    cdesc = shraw[0].get("S") if shraw else None
    if not cdesc or len(cdesc) != 1:                   # multi-level column axis
        return None
    cname, cdn = cdesc[0]["N"], cdesc[0].get("DN")
    colvals = []
    for h in shraw:
        if "S" in h and _sig(h["S"]) != [(cname, cdn)]:  # descriptor redefined
            return None
        if set(h) - {"S", cname} or cname not in h:    # sparse/compressed header
            return None
        colvals.append(_decode(h[cname], cdn, dicts))
    raw = ph[0][next(iter(ph[0]))]
    rdesc = raw[0].get("S") if raw else None
    if not rdesc or len(rdesc) != 1:                   # multi-level row axis
        return None
    rname, rdn = rdesc[0]["N"], rdesc[0].get("DN")
    measures, out = None, []
    for r in raw:
        if "S" in r and _sig(r["S"]) != [(rname, rdn)]:  # descriptor redefined
            return None
        if set(r) - {"S", rname, "X"} or rname not in r or "X" not in r:
            return None                                # compressed/unknown row keys
        rval = _decode(r[rname], rdn, dicts)
        idx, blind = 0, False
        for cell in r["X"]:
            if "S" in cell:
                newm = _sig(cell["S"])
                if measures is not None and newm != measures:  # redefined mid-stream
                    return None
                measures = newm
            if measures is None:                       # data before descriptor
                return None
            allowed = {"S", "I"} | {m for m, _ in measures}
            if any(k not in allowed for k in cell):    # R/Ø/… inside a cell
                return None
            if "I" in cell:
                i = cell["I"]
                if not isinstance(i, int) or isinstance(i, bool) or i < idx:
                    return None                        # backward I = duplicate cell
                idx, blind = i, False
            present = [m in cell for m, _ in measures]
            if not any(present):
                if "S" not in cell or "I" in cell:     # valueless non-descriptor
                    return None
                blind = True     # descriptor-only entry: next cell must carry I
                continue
            if not all(present):                       # null vs compressed: unknown
                return None
            if blind or not 0 <= idx < len(colvals):
                return None
            out.append([rval, colvals[idx]]
                       + [_decode(cell[m], dn, dicts) for m, dn in measures])
            idx += 1
    if measures is None:
        return None
    return [rname, cname] + [m for m, _ in measures], out


def flatten_dsr(dsr):
    """Return (headers, rows) of DSR short-names, or None if the shape isn't proven."""
    try:
        return _flatten(dsr)
    except (_Refuse, TypeError, KeyError, IndexError, AttributeError, StopIteration):
        return None                                    # malformed input = unproven


def _flatten(dsr):
    dsl = (dsr or {}).get("DS") or []
    if len(dsl) != 1:                                  # 2nd DS would be dropped
        return None
    ds = dsl[0]
    if "RT" in ds:                                     # virtualized table
        return None
    if "SH" in ds:                                     # matrix: column axis in SH
        return _matrix(ds)
    ph = ds.get("PH") or []
    if len(ph) != 1 or len(ph[0]) != 1:                # multiple/empty row groups
        return None
    raw = ph[0][next(iter(ph[0]))]
    if any(isinstance(r, dict) and "X" in r for r in raw):   # nested 2nd axis
        return None
    dicts = ds.get("ValueDicts", {})
    cols, headers, out, prev = None, [], [], []
    for r in raw:
        if "S" in r:
            newc = _sig(r["S"])
            if cols is not None and newc != cols:      # redefined mid-stream
                return None
            cols = newc
            headers = [c[0] for c in cols]
        if cols is None:
            return None                                # data before descriptor
        if "C" in r:
            if set(r) - {"S", "C", "R", NULL_KEY} or not isinstance(r["C"], list):
                return None                            # unknown row keys / non-list C
            c, rmask, omask = r["C"], r.get("R", 0), r.get(NULL_KEY, 0)
            if rmask & omask:                          # repeat + null on same bit
                return None
            row, ci = [], 0
            for i, (name, dn) in enumerate(cols):
                if omask >> i & 1:
                    row.append(None)
                elif rmask >> i & 1:
                    if i >= len(prev):                 # R-bit on the first row
                        return None
                    row.append(prev[i])
                else:
                    if ci >= len(c):                   # C shorter than descriptor
                        return None
                    row.append(_decode(c[ci], dn, dicts))
                    ci += 1
            if ci != len(c):                           # C longer than descriptor
                return None
        else:                                          # scalar card (values inline)
            names = {n for n, _ in cols}
            if set(r) - ({"S"} | names) or not names <= set(r):
                return None                            # extra/missing inline keys
            row = [_decode(r[n], dn, dicts) for n, dn in cols]
        prev = row
        out.append(row)
    return headers, out


def _rename(headers, columns):
    """Map DSR short keys (G0/M0) to human field names via the record's columns."""
    m = {c["key"]: c["name"] for c in (columns or [])
         if c.get("key") and c.get("name")}
    return [m.get(h, h) for h in headers]


def _safe(s):
    return re.sub(r'[<>:"/\\|?*\s]+', "_", str(s)).strip("_")[:60] or "col"


def flatten_file(path, out_dir=None):
    slug = os.path.splitext(os.path.basename(path))[0]
    out_dir = out_dir or os.path.join(os.path.dirname(path), slug)
    records = json.load(open(path, encoding="utf-8"))
    os.makedirs(out_dir, exist_ok=True)
    made, skipped = 0, 0
    for i, rec in enumerate(records):
        try:
            res = flatten_dsr(rec.get("dsr"))
        except Exception as e:                         # one bad record ≠ dead run
            res, err = None, f" ({e!r})"
        else:
            err = ""
        if res is None:
            skipped += 1
            print(f"  skip [{i:02d}] {rec.get('entity','?')} — RT/unproven shape{err} (raw kept)")
            continue
        headers, rows = res
        headers = _rename(headers, rec.get("columns"))
        hint = _safe(next((c["name"].split(".")[-1] for c in rec.get("columns", [])
                           if c.get("key", "").startswith("G") and c.get("name")),
                          rec.get("entity", "")))
        fn = os.path.join(out_dir, f"{i:02d}_{hint}.csv")
        with open(fn, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(headers)
            w.writerows(rows)
        made += 1
        print(f"  csv  [{i:02d}] {len(rows):>4} rows x {len(headers)} cols -> {os.path.basename(fn)}")
    print(f"Done: {made} CSV, {skipped} skipped -> {out_dir}")
    return made, skipped


def selftest():
    dicts = {"D0": ["January", "Febuary", "March"]}
    # flat table with a value-dict column, a repeat, and a null
    dsr = {"DS": [{"ValueDicts": dicts, "PH": [{"DM0": [
        {"S": [{"N": "G0", "T": 1, "DN": "D0"}, {"N": "M0", "T": 3}, {"N": "M1", "T": 3}],
         "C": [0, "100", "9"]},
        {"C": [1, "200"], "R": 0b100},               # M1 repeats -> 9 (not in C)
        {"C": [2, "300"], NULL_KEY: 0b100},          # M1 null (omitted from C)
    ]}]}]}
    headers, rows = flatten_dsr(dsr)
    assert headers == ["G0", "M0", "M1"], headers
    assert rows == [["January", "100", "9"],
                    ["Febuary", "200", "9"],
                    ["March", "300", None]], rows
    # scalar card
    card = {"DS": [{"PH": [{"DM0": [{"S": [{"N": "M0", "T": 1}], "M0": "ทุกประเทศ"}]}]}]}
    assert flatten_dsr(card) == (["M0"], [["ทุกประเทศ"]])
    # matrix: SH column axis + nested X cells -> long format, one row per cell
    mat = {"DS": [{"SH": [{"DM1": [
        {"S": [{"N": "G1", "T": 1}], "G1": "plane"}, {"G1": "ship"}, {"G1": "car"}]}],
        "PH": [{"DM0": [
            {"S": [{"N": "G0", "T": 1}], "G0": "portA",     # descriptor-only 1st cell
             "X": [{"S": [{"N": "M0", "T": 3}]}, {"I": 1, "M0": "11"}]},
            {"G0": "portB",                                 # implicit 0, jump, seq
             "X": [{"M0": "1"}, {"I": 1, "M0": "2"}, {"M0": "3"}]},
        ]}]}]}
    assert flatten_dsr(mat) == (["G0", "G1", "M0"],
                                [["portA", "ship", "11"],
                                 ["portB", "plane", "1"],
                                 ["portB", "ship", "2"],
                                 ["portB", "car", "3"]]), flatten_dsr(mat)
    # descriptor-only cell followed by I-less cell = ambiguous position -> refused
    bad = {"DS": [{"SH": [{"DM1": [{"S": [{"N": "G1"}], "G1": "a"}]}],
                   "PH": [{"DM0": [{"S": [{"N": "G0"}], "G0": "p",
                                    "X": [{"S": [{"N": "M0"}]}, {"M0": "1"}]}]}]}]}
    assert flatten_dsr(bad) is None
    # empty-SH / RT / nested-X-without-SH must be refused
    assert flatten_dsr({"DS": [{"SH": [], "PH": [{"DM0": []}]}]}) is None
    assert flatten_dsr({"DS": [{"RT": [], "PH": [{"DM0": []}]}]}) is None
    assert flatten_dsr({"DS": [{"PH": [{"DM0": [{"G0": "x", "X": [{"C": [1]}]}]}]}]}) is None
    # unproven shapes must refuse, never emit wrong numbers
    def variant(**kw):
        d = {k: json.loads(json.dumps(v)) for k, v in mat["DS"][0].items()}
        d.update(kw)
        return {"DS": [d]}
    mat_sh, mat_ph = mat["DS"][0]["SH"], mat["DS"][0]["PH"]
    assert flatten_dsr(variant(SH=mat_sh + [{"DM2": [{"S": [{"N": "G2"}], "G2": "y"}]}])) is None
    assert flatten_dsr(variant(PH=mat_ph + [{"DM2": []}])) is None      # 2nd row group
    neg = variant(PH=[{"DM0": [{"S": [{"N": "G0"}], "G0": "p",
                                "X": [{"S": [{"N": "M0"}]}, {"I": -1, "M0": "9"}]}]}])
    assert flatten_dsr(neg) is None                                     # negative I
    masked = variant(PH=[{"DM0": [{"S": [{"N": "G0"}], "G0": "p",
                                   "X": [{"S": [{"N": "M0"}, {"N": "M1"}], "M0": "1", "M1": "2"},
                                         {"R": 1, "M1": "3"}]}]}])      # R-mask in cell
    assert flatten_dsr(masked) is None
    assert flatten_dsr({"DS": [{"PH": [{}]}]}) is None                  # empty row group
    assert flatten_dsr({"DS": [{"PH": [{"DM0": []}, {"DM1": []}]}]}) is None  # flat, 2 groups
    # DN index outside its ValueDict = guaranteed-wrong value -> refused
    assert flatten_dsr({"DS": [{"ValueDicts": {"D0": ["a"]}, "PH": [{"DM0": [
        {"S": [{"N": "G0", "DN": "D0"}, {"N": "M0"}], "C": [9, "1"]}]}]}]}) is None
    # backward/duplicate I revisits an emitted column -> refused
    dup = variant(PH=[{"DM0": [{"S": [{"N": "G0"}], "G0": "p",
                                "X": [{"S": [{"N": "M0"}], "M0": "1"}, {"I": 0, "M0": "2"}]}]}])
    assert flatten_dsr(dup) is None
    # descriptor redefined mid-stream (matrix cell / flat row) -> refused
    redef = variant(PH=[{"DM0": [{"S": [{"N": "G0"}], "G0": "p",
                                  "X": [{"S": [{"N": "M0"}], "M0": "7"},
                                        {"S": [{"N": "M1"}], "M1": "8"}]}]}])
    assert flatten_dsr(redef) is None
    assert flatten_dsr({"DS": [{"PH": [{"DM0": [
        {"S": [{"N": "G0"}, {"N": "M0"}], "C": ["a", "7"]},
        {"S": [{"N": "G0"}, {"N": "M1"}], "C": ["b", "8"]}]}]}]}) is None
    # valued cell missing one declared measure: null vs compressed unknown -> refused
    part = variant(PH=[{"DM0": [{"S": [{"N": "G0"}], "G0": "p",
                                 "X": [{"S": [{"N": "M0"}, {"N": "M1"}],
                                        "M0": "1", "M1": "2"}, {"M0": "3"}]}]}])
    assert flatten_dsr(part) is None
    # malformed input returns None, never raises
    assert flatten_dsr(variant(PH=[{"DM0": [{"S": [{"N": "G0"}], "G0": "p",
        "X": [{"S": [{"N": "M0"}]}, {"I": "1", "M0": "2"}]}]}])) is None  # non-int I
    assert flatten_dsr({"DS": [{"PH": [{"DM0": [
        {"S": [{"N": "G0"}, {"N": "M0"}], "C": ["a"]}]}]}]}) is None      # short C
    assert flatten_dsr({"DS": [{"PH": [{"DM0": [
        {"S": [{"N": "G0"}, {"N": "M0"}], "C": ["a", "1", "x"]}]}]}]}) is None  # long C
    assert flatten_dsr({"DS": [{"PH": [{"DM0": [
        {"S": [{"N": "G0"}, {"N": "M0"}], "C": ["a", "1"], "R": 0b01}]}]}]}) is None  # R on 1st row
    assert flatten_dsr({"DS": [{"PH": [{"DM0": "notalist"}]}]}) is None
    assert flatten_dsr({"DS": [dsr["DS"][0], dsr["DS"][0]]}) is None      # 2nd DS dropped
    # ValueDicts entry that is not a list -> character indexing, refused
    assert flatten_dsr({"DS": [{"ValueDicts": {"D0": "abc"}, "PH": [{"DM0": [
        {"S": [{"N": "G0", "DN": "D0"}, {"N": "M0"}], "C": [1, "9"]}]}]}]}) is None
    # SH header with extra key (sparse I) or a redefined descriptor -> refused
    assert flatten_dsr(variant(SH=[{"DM1": [{"S": [{"N": "G1"}], "G1": "a"},
                                            {"I": 2, "G1": "b"}]}])) is None
    assert flatten_dsr({"DS": [{"ValueDicts": {"D0": ["ca"], "D1": ["cb"]},
        "SH": [{"DM1": [{"S": [{"N": "G1", "DN": "D0"}], "G1": 0},
                        {"S": [{"N": "G1", "DN": "D1"}], "G1": 0}]}],
        "PH": mat_ph}]}) is None
    # PH matrix row with redefined descriptor or unknown keys -> refused
    assert flatten_dsr(variant(PH=[{"DM0": [
        {"S": [{"N": "G0", "DN": None}], "G0": "p",
         "X": [{"S": [{"N": "M0"}], "M0": "1"}]},
        {"S": [{"N": "G0", "DN": "D9"}], "G0": "q", "X": [{"M0": "2"}]}]}])) is None
    assert flatten_dsr(variant(PH=[{"DM0": [
        {"S": [{"N": "G0"}], "G0": "p", "R": 1,
         "X": [{"S": [{"N": "M0"}], "M0": "1"}]}]}])) is None
    # inline row: extra key (R/Ø) or missing declared measure -> refused
    assert flatten_dsr({"DS": [{"PH": [{"DM0": [
        {"S": [{"N": "M0"}], "M0": "7"}, {"R": 1}]}]}]}) is None
    assert flatten_dsr({"DS": [{"PH": [{"DM0": [
        {"S": [{"N": "M0"}, {"N": "M1"}], "M0": "7"}]}]}]}) is None
    # flat C-row: unknown key, or R and Ø claiming the same column -> refused
    assert flatten_dsr({"DS": [{"PH": [{"DM0": [
        {"S": [{"N": "G0"}, {"N": "M0"}], "C": ["a", "1"]},
        {"I": 5, "C": ["b"], "R": 0b10}]}]}]}) is None
    assert flatten_dsr({"DS": [{"PH": [{"DM0": [
        {"S": [{"N": "G0"}, {"N": "M0"}], "C": ["a", "1"]},
        {"C": ["b"], "R": 0b10, NULL_KEY: 0b10}]}]}]}) is None
    # malformed columns metadata must not crash renaming
    assert _rename(["G0"], [{"key": "G0"}]) == ["G0"]
    # duplicate descriptor names / non-list C / bool-as-int -> refused
    assert flatten_dsr({"DS": [{"ValueDicts": {"D0": ["x"], "D1": ["y"]}, "PH": [{"DM0": [
        {"S": [{"N": "M0", "DN": "D0"}, {"N": "M0", "DN": "D1"}], "M0": 0}]}]}]}) is None
    assert flatten_dsr({"DS": [{"PH": [{"DM0": [
        {"S": [{"N": "G0"}, {"N": "M0"}], "C": "ab"}]}]}]}) is None
    assert flatten_dsr({"DS": [{"ValueDicts": {"D0": ["a", "b"]}, "PH": [{"DM0": [
        {"S": [{"N": "G0", "DN": "D0"}, {"N": "M0"}], "C": [True, "1"]}]}]}]}) is None
    assert flatten_dsr(variant(PH=[{"DM0": [{"S": [{"N": "G0"}], "G0": "p",
        "X": [{"S": [{"N": "M0"}]}, {"I": True, "M0": "9"}]}]}])) is None
    # rename via columns
    assert _rename(["G0", "M0"], [{"key": "G0", "name": "DIM.country"},
                                  {"key": "M0", "name": "val"}]) == ["DIM.country", "val"]
    print("selftest OK")


def main():
    args = sys.argv[1:]
    if "--selftest" in args or not args:
        selftest() if "--selftest" in args else print(__doc__)
        return
    flatten_file(args[0], args[1] if len(args) > 1 else None)


if __name__ == "__main__":
    main()
