"""Identify compressor / valve-block pairs without assuming they are interchangeable."""
from collections import defaultdict
from contextlib import closing
from getpass import getuser
import json
from pathlib import Path

from catalog import connect, DATABASE, compact, encode


def initialize(db):
    ddl = Path(__file__).with_name("assemblies.sql").read_text(encoding="utf-8")
    db.executescript(ddl)


def available(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='assembly_pair'").fetchone() is not None


def discover(db):
    """Keep number overlaps separate from actual component listings."""
    from matching import archived_ids
    from specialists import brand_family
    archived = archived_ids(db)
    series = defaultdict(lambda: defaultdict(set))
    parts = defaultdict(lambda: defaultdict(set))
    extra = defaultdict(lambda: defaultdict(set))
    makes = defaultdict(set)
    classified_keys = {row["search_key"].upper() for row in classified(db)}
    rows = db.execute("""
        SELECT c.gs_code,c.kind,c.label,c.value,c.qualifiers,s.origin,e.raw,c.id
        FROM catalog_claim c JOIN evidence e ON c.id=e.claim_id JOIN source s ON s.id=e.source_id
        WHERE substr(c.gs_code,1,3) IN ('ASC','AVB') AND c.status <> 'rejected'
        AND (c.kind IN ('oe','identifier','aftermarket','oe_text') OR c.label='Voltage component')
        AND c.id NOT IN (SELECT json_extract(ed.raw,'$.replaces') FROM evidence ed
          JOIN source es ON es.id=ed.source_id WHERE es.origin='GS edit'
          AND json_extract(ed.raw,'$.replaces') IS NOT NULL)
    """)
    for code, kind, brand, value, meta, origin, raw, cid in rows:
        if cid in archived:
            continue
        rec = series[code]
        key = compact(value).upper()
        if kind == "oe" and (len(key) >= 7 or key in classified_keys):
            rec["oe"].add(key)
            makes[code,key].add(brand_family(brand))
            if origin in ("YOUKEY", "Linyi Tianyi", "Factory order"):
                rec["factory"].add(key)
        if kind in ("oe","oe_text") and "fit pump" in raw.lower():
            rec["pump"].add(compact(str(json.loads(raw)).lower().split("fit pump")[-1]).upper())
        elif kind == "identifier" and brand == "Вольтаж (order field)":
            rec["voltage"].add(key)
        elif brand == "Voltage component":
            parts[code][key].add(json.loads(meta).get("parent_variant", ""))
        elif kind == "aftermarket":
            rec["am"].add(key)
            capture = json.loads(raw)
            if isinstance(capture, dict):
                for numbers in capture.get("oe_numbers", {}).values():
                    for number in numbers:
                        ref = compact(number).upper()
                        if len(ref) >= 7:
                            extra[code][ref].add(f"{brand} {value}")

    for parent in sorted(c for c in series if c.startswith("ASC")):
        for child in sorted(c for c in series if c.startswith("AVB")):
            a, b = series[parent], series[child]
            direct = set(parts[parent]) & (b["voltage"] | b["am"])
            common = {n for n in a["oe"] & b["oe"]
                      if "" in makes[parent,n] or "" in makes[child,n]
                      or makes[parent,n] & makes[child,n]}
            via = {}
            for code, other in ((parent, b), (child, a)):
                for key in (extra[code].keys() & other["oe"]) - common:
                    via.setdefault(key, set()).update(extra[code][key])
            if not (direct or common or via):
                continue
            yield parent, child, {
                "parts": {k: sorted(parts[parent][k] - {"", "Все комплектующие"}) for k in direct},
                "shared": sorted(common), "factory": sorted(common & a["factory"] & b["factory"]),
                "pump": sorted(a["oe"] & b["pump"]),
                "aftermarket": sorted(a["am"] & b["oe"]),
                "indirect": {k: sorted(v) for k,v in sorted(via.items())},
            }


def classified(db, code=None):
    """Active valve OEs explicitly marked as assembly references, including manual entries."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='oe_annotation'").fetchone():
        return []
    return db.execute("""
        SELECT c.gs_code,c.search_key,c.value,c.label,c.status,c.id
        FROM oe_annotation a JOIN catalog_claim c ON c.id=a.claim_id
        WHERE a.scope='fits_assembly' AND c.kind='oe' AND c.gs_code LIKE 'AVB%'
        AND c.status!='rejected' AND (? IS NULL OR c.gs_code=?)
        AND c.id NOT IN (SELECT json_extract(e.raw,'$.replaces') FROM evidence e
            JOIN source s ON s.id=e.source_id WHERE s.origin='GS edit'
            AND json_extract(e.raw,'$.replaces') IS NOT NULL)
    """, (code, code)).fetchall()


def refresh(db, approved=None):
    previous = {(p["parent"],p["child"],n) for p in links(db) for n in p["shared"]}
    found = list(discover(db))
    db.execute("UPDATE assembly_pair SET active=0")
    for parent, child, facts in found:
        db.execute("""INSERT INTO assembly_pair(parent,child,facts,active) VALUES (?,?,?,1)
                      ON CONFLICT(parent,child) DO UPDATE SET facts=excluded.facts,active=1""",
                   (parent, child, encode(facts)))
    # A new shared number can extend an already confirmed pair. Never choose
    # between competing pumps or silently restore an explicitly unchecked OE.
    candidates = defaultdict(list)
    routed = set()
    for pair in links(db):
        if pair["status"] != "rejected":
            for n in pair["shared"]:
                candidates[pair["child"], n].append(pair)
        routed.update((pair["child"], n) for n in pair["numbers"])
    updates = {}
    for child, key, _, _, status, cid in classified(db):
        n = key.upper()
        choices = candidates[child,n]
        if status != "confirmed" or len(choices) != 1 or (child,n) in routed:
            continue
        pair = choices[0]
        parent = pair["parent"]
        if pair["status"] != "confirmed" or (cid != approved and (parent,child,n) in previous):
            continue
        updates.setdefault((parent,child), set(pair["numbers"])).add(n)
    for (parent,child), numbers in updates.items():
        review(db,parent,child,"confirmed",numbers,"Linked assembly OE to the only confirmed compressor")
    return len(found)


def links(db, code=None):
    if not available(db):
        return []
    query = """SELECT p.parent,p.child,p.facts,coalesce(r.status,'pending') status,
                      coalesce(r.numbers,'[]') numbers,r.reviewer,r.note
               FROM assembly_pair p LEFT JOIN assembly_review r ON r.id=(
                 SELECT max(id) FROM assembly_review WHERE parent=p.parent AND child=p.child)
               WHERE (p.active=1 OR r.status='confirmed')"""
    if code:
        query += " AND (p.parent=? OR p.child=?)"
    return [dict(row, numbers=json.loads(row["numbers"]), **json.loads(row["facts"]))
            for row in db.execute(query+" ORDER BY p.parent,p.child", (code,code) if code else ())]


def routes(db):
    return {(r["child"], compact(n), r["parent"]) for r in links(db)
            if r["status"] == "confirmed" for n in r["numbers"]}


def review(db, parent, child, status, numbers, note="", reviewer=None):
    pair = next((r for r in links(db, parent) if r["parent"] == parent and r["child"] == child), None)
    if not pair or status not in {"confirmed","rejected","pending"}:
        raise ValueError("Unknown assembly or decision")
    selected = sorted(set(numbers)) if status == "confirmed" else []
    if not set(selected).issubset(set(pair["shared"]) | set(pair["numbers"])):
        raise ValueError("Choose only OE numbers reported for both articles")
    for other in links(db, child):
        if other["parent"] != parent and set(selected).intersection(other["numbers"]):
            raise ValueError("Unlink this OE from the other compressor first")
    db.execute("""INSERT INTO assembly_review(parent,child,status,numbers,reviewer,note)
                  VALUES (?,?,?,?,?,?)""", (parent,child,status,encode(selected),reviewer or getuser(),note))


if __name__ == "__main__":
    with closing(connect(DATABASE)) as db:
        initialize(db)
        with db:
            print(refresh(db), "assembly pairs")

