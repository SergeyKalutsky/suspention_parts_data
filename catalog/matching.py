"""Join every saved supplier article to eligible GS OEs and retain former matches."""
from collections import Counter, defaultdict
from hashlib import sha256
import json
import zlib
import assemblies

from catalog import ROOT, add_claim, add_source, compact, encode, normalize, original_numbers, spaced_oe, tidy
from import_collection import FOLDERS, TYPES, prepare, utility_matches
from specialists import SPECIALISTS, add_article, brand_family, matching_articles
from workflow import gs_ids, supplier_sources


def initialize(db):
    # Keep unmatched captures available for later GS edits, without re-reading files on each edit.
    db.execute("""CREATE TABLE IF NOT EXISTS supplier_offer (
        signature TEXT PRIMARY KEY, source_id INTEGER NOT NULL REFERENCES source(id),
        brand TEXT, number TEXT, prefix TEXT, position TEXT, refs TEXT, payload BLOB)""")
    db.execute("""CREATE TABLE IF NOT EXISTS aftermarket_oe (
        claim_id INTEGER REFERENCES claim(id), search_key TEXT, number TEXT,
        source_id INTEGER REFERENCES source(id), basis TEXT, active INTEGER,
        PRIMARY KEY(claim_id,search_key,source_id,basis))""")
    for row in db.execute("""SELECT c.id,x.number AS value FROM claim c
                             JOIN original_cross_reference x ON c.id=x.claim_id
                             WHERE c.kind='oe_text'""").fetchall():
        if spaced_oe(row["value"]):
            db.execute("UPDATE claim SET kind='oe' WHERE id=?", (row["id"],))


def saved_captures():
    roots = [SPECIALISTS, *sorted((ROOT / "data").glob("weekend-*/data-collection"))]
    for root in roots:
        for folder, brand in FOLDERS.items():
            directory = root / ("aic" if brand == "AIC" else brand) / folder.split("/")[1]
            for path in sorted(directory.glob("*.json")):
                data = path.read_bytes()
                record = json.loads(data)
                for item in record["articles"] if path.parent.name == "results" else [record]:
                    yield brand, path, sha256(data).hexdigest(), item


def register(db, captures):
    seen = {r[0] for r in db.execute("SELECT signature FROM supplier_offer")}
    for brand, path, digest, item in captures:
        product = prepare(brand, item)
        prefix = TYPES.get(normalize(product))
        number = tidy(item["article"])
        if not prefix or not number or normalize(item.get("brand", brand)) != normalize(brand):
            continue
        position = tidy(item["criteria"].get("Fitting Position"))
        refs = {k: item[k] for k in ("oe_numbers", "utility_numbers") if k in item}
        signature = sha256(encode([brand, compact(number), prefix, position, refs]).encode()).hexdigest()
        if signature in seen:
            continue
        seen.add(signature)
        source = add_source(db, brand + " catalog", path.relative_to(ROOT).as_posix(), digest)
        item["product_type"] = product
        db.execute("INSERT INTO supplier_offer VALUES (?,?,?,?,?,?,?,?)",
                   (signature, source, brand, number, prefix, position, encode(refs),
                    zlib.compress(encode(item).encode())))


def references(db, target=None):
    visible = gs_ids(db)
    suppliers = supplier_sources(db, target)
    index = defaultdict(lambda: defaultdict(set))
    numbers = {}
    query = """
        SELECT c.id,c.gs_code,c.search_key,c.label,c.value FROM catalog_claim c
        WHERE c.kind='oe' AND c.status!='rejected'"""
    if target:
        query += " AND c.gs_code=?"
    for cid, code, key, brand, number in db.execute(query + " ORDER BY c.id", (target,) if target else ()):
        if cid not in visible or not key or (code, key) not in suppliers:
            continue
        index[key][code].add(brand_family(brand))
        numbers[code, key] = number
    # Keep assembly numbers in the valve lookup index without giving the valve
    # a direct OE. matching_articles still enforces product type and brand.
    for code, key, number, brand, _, _ in assemblies.classified(db, target):
        index[key][code].add(brand_family(brand))
        numbers[code, key] = number
    for child, key, parent in assemblies.routes(db):
        if target and child != target:
            continue
        rows = db.execute("""SELECT label,value FROM catalog_claim WHERE gs_code=?
            AND kind='oe' AND search_key=? AND status!='rejected'""", (child,key)).fetchall()
        for brand, number in rows:
            index[key][child].add(brand_family(brand))
            numbers[child,key] = number
    return index, numbers


def queues(db):
    _, numbers = references(db)
    for folder in ("Arnott", "Miessler Automotive", "FEBI", "aic", "Bilstein", "SACHS"):
        eligible = {key.upper() for code, key in numbers
                    if not (folder == "SACHS" and not code.startswith("SHS"))
                    and not (folder == "Bilstein" and code.startswith("AVB"))}
        path = SPECIALISTS / folder / "oems.txt"
        previous = path.read_text(encoding="utf-8-sig").splitlines() if path.exists() else []
        keys = list(dict.fromkeys(n for n in previous if n in eligible))
        keys.extend(sorted(eligible.difference(keys)))
        path.write_text("".join(k + "\n" for k in keys), encoding="utf-8")
        print(folder, len(keys), "unique OEs")


def offers(db, prefixes=None):
    # Use original listing OEs even when the order-code mapping belongs to another GS.
    voltage = defaultdict(lambda: defaultdict(list))
    for sid, listing, brand, number in db.execute("""
        SELECT DISTINCT e.source_id,json_extract(e.raw,'$.voltage_article'),x.brand,x.number FROM original_cross_reference x
        JOIN evidence e ON e.claim_id=x.claim_id JOIN source s ON s.id=e.source_id
        WHERE s.origin='Voltage catalog'"""):
        voltage[sid, listing][brand].append(number)
    query = """
        SELECT c.id,c.gs_code,x.brand,x.number,e.source_id,s.origin,e.raw FROM claim c
        JOIN aftermarket_cross_reference x ON c.id=x.claim_id
        JOIN evidence e ON c.id=e.claim_id JOIN source s ON s.id=e.source_id"""
    if prefixes:
        query += " WHERE substr(c.gs_code,1,3) IN (SELECT value FROM json_each(?))"
    params = (encode(sorted(prefixes)),) if prefixes else ()
    for cid, code, brand, number, sid, origin, raw in db.execute(query + " ORDER BY c.id", params):
        data = json.loads(raw)
        if not isinstance(data, dict):
            continue
        if origin == "Voltage catalog":
            if data.get("voltage_listing"):
                continue
            data = {"oe_numbers": voltage[sid, data.get("voltage_article")], "voltage_listing": True}
        if data.get("oe_numbers") or data.get("utility_numbers") or data.get("matched_oe"):
            yield brand, number, code[:3], data.get("fitting_position", ""), sid, data, None, (cid, code)
    for signature, sid, brand, number, prefix, position, refs in db.execute("""
            SELECT signature,source_id,brand,number,prefix,position,refs FROM supplier_offer"""):
        if not prefixes or prefix in prefixes:
            yield brand, number, prefix, position, sid, json.loads(refs), signature, None


def attach(db, code, brand, number, sid, refs, signature, matched, *, cross_id=None):
    locator = f"Article {number}"
    raw = dict(refs, article=number, matched_oe=[
        dict(brand=b, number=n, basis=basis) for _, b, n, basis in sorted(matched)])
    if not signature:
        return add_claim(db, code, "aftermarket", number, label=brand, relationship="unspecified",
                         source_id=sid, locator=locator, raw=raw, qualifiers={"catalogue_article": f"{brand} {number}"})
    payload = db.execute("SELECT payload FROM supplier_offer WHERE signature=?", (signature,)).fetchone()[0]
    item = json.loads(zlib.decompress(payload))
    position = tidy(item["criteria"].get("Fitting Position"))
    raw.update({k: item[k] for k in ("source_url","image","images","description","product_type") if k in item},
               fitting_position=position)
    root = SPECIALISTS / ("aic" if brand == "AIC" else brand)
    if brand == "FEBI":
        root /= "results"
    return add_article(db, code, sid, locator, raw, item, brand, number, item["product_type"],
                       position, image_root=root, cross_id=cross_id)[0]


def review_oe(db, article, claim_id, status):
    """Rejecting the last spelling of an OE can only remove matches for that key."""
    code = article["code"]
    claims = [c for group in article["original_cross_references"] for c in group if c["kind"] == "oe"]
    key = next(c["search_key"] for c in claims if c["id"] == claim_id)
    if status == "rejected" and available(db) and not any(
            c["id"] != claim_id and c["search_key"] == key and c["status"] != "rejected" for c in claims):
        db.execute("""UPDATE aftermarket_oe SET active=0 WHERE active=1 AND search_key=?
                      AND claim_id IN (SELECT id FROM claim WHERE gs_code=?)""", (key, code))
    else:
        # A remaining brand variant or a restored OE requires checking supplier eligibility.
        sync(db, {code})


def sync(db, codes=None):
    initialize(db)
    if not codes and assemblies.available(db):
        assemblies.refresh(db)
    target = next(iter(codes)) if codes and len(codes) == 1 else None
    index, numbers = references(db, target)
    positions = dict(db.execute("""SELECT c.gs_code,t.value FROM claim c
        JOIN tech_info t ON c.id=t.claim_id JOIN evidence e ON c.id=e.claim_id
        JOIN source s ON s.id=e.source_id WHERE t.field='Fitting position'
        AND s.origin='Factory order' ORDER BY c.id"""))
    pairs = defaultdict(list)
    manual = {}
    query = """SELECT c.id,x.brand,x.search_key,c.gs_code,x.number,json_extract(c.qualifiers,'$.gs_edit') FROM claim c
               JOIN aftermarket_cross_reference x ON x.claim_id=c.id"""
    if target:
        query += " WHERE c.gs_code=?"
    for cid, brand, key, code, number, edit in db.execute(query, (target,) if target else ()):
        pairs[compact(brand), key, code].append(cid)
        if edit:
            manual[cid] = (brand, number)
    history = {}
    new = Counter()
    # Prefer full captures for photos and technical fields. Older DB-only evidence
    # still contributes references even when a product is already linked.
    prefixes = {code[:3] for code in codes} if codes else None
    products = sorted(offers(db, prefixes), key=lambda row: row[-1] is not None)
    for brand, number, prefix, pos, sid, refs, signature, previous in products:
        if previous and (not codes or previous[1] in codes):
            for ref in refs.get("matched_oe", []):
                n = ref["number"]
                history.setdefault((previous[0], compact(n), sid, ref["basis"]), (n, 0))
        matches = matching_articles({"oe_numbers": refs.get("oe_numbers", {})}, prefix, pos, index, positions)
        if refs.get("utility_numbers"):
            for code, values in utility_matches(refs, prefix, pos, index, positions).items():
                matches[code].update(values)
        for code, matched in matches.items():
            if codes and code not in codes:
                continue
            ids = pairs[compact(brand), compact(number), code]
            if not ids:
                ids.append(attach(db, code, brand, number, sid, refs, signature, matched))
                new[brand] += 1
            for cid in ids:
                # Retain the manual cross and its reviews when a full supplier
                # capture becomes available after the cross was created.
                if (signature and manual.get(cid) == (brand, number)
                        and not db.execute("SELECT 1 FROM evidence WHERE claim_id=? AND source_id=?",
                                           (cid, sid)).fetchone()):
                    attach(db, code, brand, number, sid, refs, signature, matched, cross_id=cid)
                for key, _, _, basis in matched:
                    if refs.get("voltage_listing"):
                        basis = "Voltage listing"
                    history[cid, key, sid, basis] = numbers[code, key], 1
    if codes:
        db.executemany("""UPDATE aftermarket_oe SET active=0 WHERE claim_id IN
                          (SELECT id FROM claim WHERE gs_code=?)""", [(code,) for code in codes])
    else:
        db.execute("UPDATE aftermarket_oe SET active=0")
    db.executemany("""INSERT INTO aftermarket_oe(claim_id,search_key,source_id,basis,number,active)
                      VALUES (?,?,?,?,?,?) ON CONFLICT DO UPDATE SET active=excluded.active,
                      number=excluded.number""", [(*key, *value) for key, value in history.items()])
    return new


def refresh(db, captures, code=None, dry_run=False):
    with db:
        db.execute("BEGIN IMMEDIATE")
        initialize(db)
        register(db, captures)
        print("New aftermarket candidates", sync(db, {code} if code else None))
        if dry_run:
            db.rollback()


def available(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='aftermarket_oe'").fetchone() is not None


def manual_ids(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='manual_aftermarket_match'").fetchone():
        return set()
    return {r[0] for r in db.execute("""
        SELECT r.claim_id FROM manual_aftermarket_match m JOIN review r ON r.id=m.review_id
        WHERE r.id=(SELECT max(id) FROM review WHERE claim_id=r.claim_id)""")}


def independent_ids(db, code=None):
    """Direct order listings survive loss of their last matching OE."""
    clause = "AND v.gs_code=?" if code else ""
    rows = db.execute(f"""
        SELECT DISTINCT c.id
        FROM claim v JOIN tech_info t ON t.claim_id=v.id
        JOIN claim c ON c.gs_code=v.gs_code AND c.kind='aftermarket'
        JOIN evidence e ON e.claim_id=c.id JOIN source s ON s.id=e.source_id
        WHERE v.kind='identifier' AND t.field='Вольтаж (order field)' {clause}
          AND s.origin='Voltage catalog' AND trim(t.value)<>''
          AND trim(t.value)=trim(json_extract(e.raw,'$.voltage_article')) COLLATE NOCASE
    """, (code,) if code else ())
    return manual_ids(db) | {r[0] for r in rows}


def archived_ids(db):
    if not available(db):
        return set()
    return {r[0] for r in db.execute(
        "SELECT claim_id FROM aftermarket_oe GROUP BY claim_id HAVING max(active)=0")} - independent_ids(db)


def annotate(db, code, claims):
    suppliers = supplier_sources(db, code)
    via = {key: "Assembly OE · unlinked" for _,key,*_ in assemblies.classified(db, code)}
    via.update({key: "Via " + parent for child,key,parent in assemblies.routes(db) if child == code})
    for c in claims.values():
        if c["kind"] == "oe":
            originals = suppliers.get((code, c["search_key"]), [])
            c["suppliers"] = sorted({r["origin"] for r in originals})
            for r in originals:
                if r["claim_id"] != c["id"] and c["qualifiers"].get("gs_edit"):
                    c["evidence"].append(dict(r, raw=json.loads(r["raw"])))
        if c["kind"] == "aftermarket":
            c.update(matching_oes=[], former_oes=[], match_sources={}, assembly_matches={}, archived=False)
    if not available(db):
        return
    spellings = {}
    for cid, key, number, active in db.execute("""
        SELECT m.claim_id,m.search_key,coalesce(max(CASE WHEN active THEN m.number END),max(m.number)),max(active)
        FROM aftermarket_oe m JOIN claim c ON c.id=m.claim_id WHERE c.gs_code=?
        GROUP BY m.claim_id,m.search_key ORDER BY m.search_key""", (code,)):
        if (code, key) not in suppliers and key not in via:
            claims[cid]["archived"] = True
            continue
        # Older match rows contain the GS spelling. Recover supplier text from evidence.
        if cid not in spellings:
            numbers = []
            for evidence in claims[cid]["evidence"]:
                raw = evidence["raw"]
                if isinstance(raw, dict):
                    for values in raw.get("oe_numbers", {}).values():
                        numbers.extend(values)
                    numbers.extend(raw.get("utility_numbers", []))
                    numbers.extend(ref["number"] for ref in raw.get("matched_oe", []))
            spellings[cid] = original_numbers(numbers)
        value = spellings[cid].get(key, number)
        claims[cid]["matching_oes" if active else "former_oes"].append(value)
        if active:
            claims[cid]["match_sources"][value] = sorted({r["origin"] for r in suppliers.get((code, key), [])})
            if key in via:
                claims[cid]["assembly_matches"][value] = via[key]
                claims[cid]["match_sources"][value].append(via[key])
    independent = independent_ids(db, code)
    for c in claims.values():
        if c["kind"] == "aftermarket":
            c["archived"] = (c["id"] not in independent and bool(c["archived"] or c["former_oes"])
                             and not c["matching_oes"])
