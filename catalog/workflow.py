"""Projection of supplier evidence onto the GS record and reviewed cross links."""
from collections import defaultdict
from getpass import getuser
from hashlib import sha256
from uuid import uuid4

from werkzeug.exceptions import BadRequest, Conflict, NotFound

from catalog import add_claim, add_source, compact, encode, normalize, original_numbers
from specialists import brand_family
import assemblies
import oe_brands

FACTORY = ("Factory order", "YOUKEY", "Linyi Tianyi")
MANUAL = "GS edit"
MATCHED = "Matched aftermarket"
GS_ORIGINS = (*FACTORY, MANUAL, MATCHED)
GS_IDS = """
    SELECT DISTINCT e.claim_id FROM evidence e JOIN source s ON s.id=e.source_id
    WHERE s.origin IN (?,?,?,?,?)
    EXCEPT SELECT json_extract(e.raw,'$.replaces') FROM evidence e JOIN source s ON s.id=e.source_id
    WHERE s.origin='GS edit' AND json_extract(e.raw,'$.replaces') IS NOT NULL
"""


def gs_ids(db):
    ids = {r[0] for r in db.execute(GS_IDS, GS_ORIGINS)}
    for child, key, parent in assemblies.routes(db):
        rows = db.execute("""SELECT c.id,c.gs_code FROM claim c JOIN original_cross_reference x
            ON x.claim_id=c.id WHERE c.kind='oe' AND x.search_key=? AND c.gs_code IN (?,?)
            ORDER BY c.id""", (key,parent,child)).fetchall()
        ids.difference_update(r["id"] for r in rows if r["gs_code"] == child)
        parents = [r["id"] for r in rows if r["gs_code"] == parent]
        if parents and ids.isdisjoint(parents):
            ids.add(parents[0])
    return ids


def gs_only(db, article):
    ids = gs_ids(db)
    article["assemblies"] = assemblies.links(db, article["code"])
    routed = {compact(n) for a in article["assemblies"] if a["parent"] == article["code"]
              and a["status"] == "confirmed" for n in a["numbers"]}
    def keep(c):
        if c["id"] not in ids or (c["kind"] == "identifier" and c["field"] not in FACTORY):
            return False
        if c["kind"] != "oe" or c["search_key"] not in routed:
            c["evidence"] = [e for e in c["evidence"] if e["origin"] in GS_ORIGINS]
        return True

    for key in ("tech_info", "applications"):
        article[key] = [c for c in article[key] if keep(c)]
    article["photos"] = [p for p in article["photos"] if p["origin"] in FACTORY]
    article["original_cross_references"] = [[c] for group in article["original_cross_references"]
                                            for c in group if keep(c)]
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='oe_annotation'").fetchone():
        notes = {r["claim_id"]: dict(r) for r in db.execute("""
            SELECT a.* FROM oe_annotation a JOIN claim c ON c.id=a.claim_id WHERE c.gs_code=?
        """, (article["code"],))}
        for c, in article["original_cross_references"]:
            if c["id"] in notes:
                c["annotation"] = notes[c["id"]]
    return article


def comparison(article, cross_id):
    cross = next((c for group in article["aftermarket_cross_references"] for c in group
                  if c["id"] == cross_id), None)
    if not cross:
        raise NotFound()
    scope = f"{cross['brand']} {cross['number']}"
    voltage = {e["location"] for e in cross["evidence"] if e["origin"] == "Voltage catalog"}
    offers = {}
    utilities = []

    def offer(brand, number, basis, evidence):
        key = compact(number)
        if not key:
            return
        token = sha256(encode([brand_family(brand), key]).encode()).hexdigest()
        if token in offers:
            existing = offers[token]
            if brand not in existing["brands"]:
                existing["brands"].append(brand)
            if (basis == "Article OE" and existing["basis"] != basis) or (
                    existing["basis"] == basis and existing["number"].isalnum() and not number.isalnum()):
                existing.update(brand=brand, number=number, basis=basis, evidence=evidence)
            return
        offers[token] = dict(brand=brand, brands=[brand], number=number, basis=basis, evidence=evidence)

    for evidence in cross["evidence"]:
        raw = evidence["raw"]
        if not isinstance(raw, dict):
            continue
        for make, numbers in raw.get("oe_numbers", {}).items():
            for n in numbers:
                offer(make, n, "Voltage listing" if raw.get("voltage_listing") else "Article OE", evidence)
        utilities.extend(raw.get("utility_numbers", []))

    def belongs(c):
        return c["qualifiers"].get("catalogue_article") == scope

    def parent(c):
        return any(e["location"] in voltage and e["origin"] == "Voltage catalog" for e in c["evidence"])

    for group in article["original_cross_references"]:
        for c in group:
            if c["kind"] == "oe" and parent(c):
                for e in c["evidence"]:
                    if e["origin"] == "Voltage catalog" and e["location"] in voltage:
                        offer(c["brand"], c["number"], "Voltage listing", e)

    photo_scopes = {normalize(scope + " cross-reference"), normalize("Voltage cross-reference: " + scope)}
    photos = [p for p in article["photos"] if normalize(p["scope"]) in photo_scopes]
    return dict(cross=cross, scope=scope, photos=photos, offers=offers,
                utilities=sorted(original_numbers(utilities).values()),
                tech=[c for c in article["tech_info"] if belongs(c)],
                applications=[c for c in article["applications"] if belongs(c)],
                listing=[c for k in ("tech_info", "applications") for c in article[k] if parent(c)],
                listing_photos=[p for p in article["photos"]
                                if p["location"] in voltage and p["scope"] == "Voltage product"])


def decision(db, claim_id, status, note):
    db.execute("INSERT INTO review(claim_id,status,reviewer,note) VALUES (?,?,?,?)",
               (claim_id, status, getuser(), note))


def gs_claims(article):
    return {c["id"]: c for c in article["tech_info"] + article["applications"] +
            [c for group in article["original_cross_references"] for c in group]}


def save_annotation(db, claim_id, form):
    oe = form.get("oe_designation", "").strip()
    scope = form.get("scope", "")
    note = form.get("note", "").strip()
    if scope not in ("", "direct_replacement", "fits_assembly") or len(oe) > 160 or len(note) > 4000:
        raise BadRequest("Invalid OE annotation.")
    db.execute("""CREATE TABLE IF NOT EXISTS oe_annotation (
        claim_id INTEGER PRIMARY KEY REFERENCES claim(id),
        oe_designation TEXT NOT NULL, scope TEXT NOT NULL, note TEXT NOT NULL)""")
    if oe or scope or note:
        db.execute("""INSERT OR REPLACE INTO oe_annotation
            (claim_id,oe_designation,scope,note) VALUES (?,?,?,?)""",
                   (claim_id, oe, scope, note))
    else:
        db.execute("DELETE FROM oe_annotation WHERE claim_id=?", (claim_id,))


def save_field(db, article, form):
    kind = form.get("kind")
    label = form.get("label", "").strip()
    value = form.get("value", "").strip()
    if (kind not in {"technical", "application", "oe"} or not value or len(value) > 4000
            or len(label) > 160 or (not label and kind != "oe")):
        raise BadRequest("Enter a field and value.")
    claims = gs_claims(article)
    old_id = form.get("old", type=int)
    if kind == "oe" and label != claims.get(old_id, {}).get("brand"):
        label = oe_brands.register(db, label)
    raw = dict(label=label, value=value, editor=getuser())
    if old_id:
        old = claims.get(old_id)
        if not old or old["kind"] != kind:
            raise Conflict("This field has changed. Reload the article.")
        if old.get("field", old.get("brand")) == label and old.get("value", old.get("number")) == value:
            if kind == "oe" and "oe_designation" in form:
                save_annotation(db, old_id, form)
            return
        raw.update(replaces=old_id, previous=old.get("value", old.get("number")))
    if kind == "oe":
        if any(compact(n) in {compact(value), claims.get(old_id, {}).get("search_key")}
               for a in article["assemblies"] for n in a["numbers"]):
            raise Conflict("Change assembly routing on the Assemblies tab first.")
        if not compact(value) or len(value) > 100 or any(s in value for s in ",;\n"):
            raise BadRequest("Enter one OE number.")
        if any(c["kind"] == "oe" and c["id"] != old_id and c["search_key"] == compact(value)
               and compatible_make(label, c["brand"]) for c in claims.values()):
            raise Conflict("This OE is already listed.")
    if not old_id and any(c["kind"] == kind and c.get("field") == label and c.get("value") == value
                          for c in claims.values()):
        return
    source = add_source(db, MANUAL, article["code"])
    claim_id = add_claim(db, article["code"], kind, value, label=label, source_id=source,
                         locator="GS editor", raw=raw, qualifiers={"gs_edit": uuid4().hex})
    if kind == "oe":
        decision(db, claim_id, "needs_review", "Manual OE entry")
        if "oe_designation" in form:
            save_annotation(db, claim_id, form)


def compatible_make(a, b):
    return not a or not b or brand_family(a) == brand_family(b)


def prepare_offers(article, product):
    routed = {compact(n) for a in article["assemblies"] if a["child"] == article["code"] for n in a["numbers"]}
    former = {compact(n) for n in product["cross"]["former_oes"]}
    known = defaultdict(list)
    for group in article["original_cross_references"]:
        for c in group:
            if c["kind"] == "oe":
                known[c["search_key"]].append(c)
    product["existing"] = []
    for token, offer in list(product["offers"].items()):
        key = compact(offer["number"])
        if key in routed:
            del product["offers"][token]
            continue
        statuses = {c["status"] for c in known[key] if compatible_make(c["brand"], offer["brand"])}
        if statuses:
            product["existing"].append(dict(offer, statuses=sorted(statuses)))
            del product["offers"][token]
        else:
            offer["former"] = key in former


def match(db, article, product, selected):
    cross = product["cross"]
    if cross.get("archived") or cross["status"] == "rejected" or not selected <= product["offers"].keys():
        raise BadRequest("Invalid selection.")
    if cross["status"] != "confirmed":
        decision(db, cross["id"], "confirmed", "Matched aftermarket article " + product["scope"])
    known = defaultdict(list)
    for c in gs_claims(article).values():
        if c["kind"] == "oe":
            known[c["search_key"]].append(c)
    for token, offer in product["offers"].items():
        if token not in selected:
            continue
        make, number, evidence = offer["brand"], offer["number"], offer["evidence"]
        key = compact(number)
        if any(a["child"] == article["code"] and key in map(compact, a["numbers"])
               for a in article["assemblies"]):
            raise Conflict("This OE belongs to the compressor assembly.")
        current = next((c for c in known[key] if compatible_make(make, c["brand"])), None)
        source = add_source(db, MATCHED, evidence["location"], evidence["revision"])
        raw = dict(cross_id=cross["id"], article=product["scope"], brand=make, number=number,
                   brands=offer["brands"], basis=offer["basis"], origin=evidence["origin"], locator=evidence["locator"])
        locator = f"{product['scope']} · {offer['basis']}"
        if current:
            db.execute("INSERT OR IGNORE INTO evidence VALUES (?,?,?,?)",
                       (current["id"], source, locator, encode(raw)))
            if current["status"] == "candidate":
                decision(db, current["id"], "needs_review", "OE awaiting separate approval")
                current["status"] = "needs_review"
        else:
            claim_id = add_claim(db, article["code"], "oe", number, label=make, source_id=source,
                                 locator=locator, raw=raw, qualifiers={"gs_proposal": True})
            decision(db, claim_id, "needs_review", "OE awaiting separate approval")
            known[key].append(dict(id=claim_id, brand=make, status="needs_review"))


def review_cross(db, article, kind, claim_id, status, note=""):
    groups = article["aftermarket_cross_references" if kind == "aftermarket" else "original_cross_references"]
    claim = next((c for group in groups for c in group if c["id"] == claim_id), None)
    if (not claim or claim["kind"] != kind or claim.get("archived")
            or status not in {"confirmed", "rejected", "needs_review"}):
        raise BadRequest("Invalid cross-reference review.")
    note = note.strip()
    if len(note) > 4000:
        raise BadRequest("Review note must be at most 4000 characters.")
    if claim["status"] != status:
        decision(db, claim_id, status, note)

