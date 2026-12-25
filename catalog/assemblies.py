"""Discover and review compressor/valve and strut/air spring relationships."""
from collections import defaultdict
from contextlib import closing
from getpass import getuser
import json
from pathlib import Path

from catalog import connect, DATABASE, compact, encode

COMPONENT_PREFIXES = ("AVB", "SHA")
PAIR_TYPES = {"ASC": "AVB", "SHS": "SHA"}
MANUAL_FACTS = dict(manual=True, parts={}, shared=[], factory=[], pump=[], aftermarket=[], indirect={})


def choices(db, code):
    """Offer existing counterparts, including ones with no automatic evidence."""
    prefix = PAIR_TYPES.get(code[:3]) or next(
        (p for p, c in PAIR_TYPES.items() if c == code[:3]), None)
    if not prefix:
        return []
    used = {p[key] for p in links(db, code) for key in ("parent", "child")}
    return [r[0] for r in db.execute("SELECT code FROM article WHERE substr(code,1,3)=? ORDER BY code",
                                     (prefix,)) if r[0] not in used]


def add_manual(db, code, other, status, note=""):
    if status not in ("pending", "confirmed") or other not in choices(db, code):
        raise ValueError("Choose a compatible article without an existing link")
    parent, child = (code, other) if code[:3] in PAIR_TYPES else (other, code)
    db.execute("""INSERT INTO assembly_pair(parent,child,facts) VALUES (?,?,?)
                  ON CONFLICT(parent,child) DO UPDATE SET active=1,facts=excluded.facts""",
               (parent, child, encode(MANUAL_FACTS)))
    review(db, parent, child, status, [], note)
    return parent, child


def initialize(db):
    ddl = Path(__file__).with_name("assemblies.sql").read_text(encoding="utf-8")
    schema = db.execute("SELECT sql FROM sqlite_master WHERE name='assembly_pair'").fetchone()
    if not schema or "'SHS'" in schema[0]:
        db.executescript(ddl)
        return
    # SQLite cannot alter CHECK constraints. Rebuild both sides of the foreign
    # key together, retaining all prior decisions and their original IDs.
    try:
        db.executescript("""
            BEGIN IMMEDIATE;
            ALTER TABLE assembly_review RENAME TO old_assembly_review;
            ALTER TABLE assembly_pair RENAME TO old_assembly_pair;
            DROP INDEX IF EXISTS assembly_decisions;
        """ + ddl + """
            INSERT INTO assembly_pair SELECT * FROM old_assembly_pair;
            INSERT INTO assembly_review SELECT * FROM old_assembly_review;
            DROP TABLE old_assembly_review;
            DROP TABLE old_assembly_pair;
            COMMIT;
        """)
    except Exception:
        db.rollback()
        raise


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
    components = classified(db)
    classified_keys = {row["search_key"].upper() for row in components if row["gs_code"].startswith("AVB")}
    spring_ids = {row["id"] for row in components if row["gs_code"].startswith("SHA")}
    rows = db.execute("""
        SELECT c.gs_code,c.kind,c.label,c.value,c.qualifiers,s.origin,e.raw,c.id
        FROM catalog_claim c JOIN evidence e ON c.id=e.claim_id JOIN source s ON s.id=e.source_id
        WHERE (substr(c.gs_code,1,3) IN ('ASC','AVB')
               OR (substr(c.gs_code,1,3) IN ('SHS','SHA') AND c.kind='oe'))
        AND c.status <> 'rejected'
        AND (c.kind IN ('oe','identifier','aftermarket','oe_text') OR c.label='Voltage component')
        AND c.id NOT IN (SELECT json_extract(ed.raw,'$.replaces') FROM evidence ed
          JOIN source es ON es.id=ed.source_id WHERE es.origin='GS edit'
          AND json_extract(ed.raw,'$.replaces') IS NOT NULL)
    """)
    for code, kind, brand, value, meta, origin, raw, cid in rows:
        if cid in archived or (code.startswith("SHA") and cid not in spring_ids):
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

    for parent in sorted(c for c in series if c.startswith(("ASC","SHS"))):
        prefix = "SHA" if parent.startswith("SHS") else "AVB"
        for child in sorted(c for c in series if c.startswith(prefix)):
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
    """Active component OEs explicitly marked as assembly references, including manual entries."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='oe_annotation'").fetchone():
        return []
    return db.execute("""
        SELECT c.gs_code,c.search_key,c.value,c.label,c.status,c.id
        FROM oe_annotation a JOIN catalog_claim c ON c.id=a.claim_id
        WHERE a.scope='fits_assembly' AND c.kind='oe' AND substr(c.gs_code,1,3) IN (?,?)
        AND c.status!='rejected' AND (? IS NULL OR c.gs_code=?)
        AND c.id NOT IN (SELECT json_extract(e.raw,'$.replaces') FROM evidence e
            JOIN source s ON s.id=e.source_id WHERE s.origin='GS edit'
            AND json_extract(e.raw,'$.replaces') IS NOT NULL)
    """, (*COMPONENT_PREFIXES, code, code)).fetchall()


def refresh(db, approved=(), *, auto_link=True):
    saved = links(db)
    previous = {(p["parent"],p["child"],n) for p in saved for n in p["shared"]}
    found = list(discover(db))
    # Manual links survive rematching, but only current evidence can offer shared OEs.
    manual = {(p["parent"], p["child"]) for p in saved if p.get("manual")}
    db.execute("UPDATE assembly_pair SET active=0")
    db.executemany("UPDATE assembly_pair SET active=1,facts=? WHERE parent=? AND child=?",
                   ((encode(MANUAL_FACTS), p, c) for p, c in manual))
    for parent, child, facts in found:
        if (parent, child) in manual:
            facts["manual"] = True
        db.execute("""INSERT INTO assembly_pair(parent,child,facts,active) VALUES (?,?,?,1)
                      ON CONFLICT(parent,child) DO UPDATE SET facts=excluded.facts,active=1""",
                   (parent, child, encode(facts)))
    if not auto_link:
        return len(found)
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
        if pair["status"] != "confirmed" or (cid not in approved and (parent,child,n) in previous):
            continue
        updates.setdefault((parent,child), set(pair["numbers"])).add(n)
    for (parent,child), numbers in updates.items():
        review(db,parent,child,"confirmed",numbers,"Linked assembly OE to the only confirmed parent")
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
            raise ValueError("Unlink this OE from the other parent first")
    db.execute("""INSERT INTO assembly_review(parent,child,status,numbers,reviewer,note)
                  VALUES (?,?,?,?,?,?)""", (parent,child,status,encode(selected),reviewer or getuser(),note))


if __name__ == "__main__":
    with closing(connect(DATABASE)) as db:
        initialize(db)
        with db:
            print(refresh(db), "assembly pairs")

