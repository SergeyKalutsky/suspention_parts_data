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
REVIEWED = "Reviewed catalogue"
GS_ORIGINS = (*FACTORY, MANUAL, MATCHED, REVIEWED)
GS_IDS = f"""
    SELECT claim_id FROM evidence WHERE source_id IN
        (SELECT id FROM source WHERE origin IN ({','.join('?' for _ in GS_ORIGINS)}))
    EXCEPT SELECT json_extract(raw,'$.replaces') FROM evidence
    WHERE source_id IN (SELECT id FROM source WHERE origin='GS edit')
      AND json_extract(raw,'$.replaces') IS NOT NULL
"""


def gs_ids(db, *, show_linked_for=None):
    ids = {r[0] for r in db.execute(GS_IDS, GS_ORIGINS)}
    for child, key, parent in assemblies.routes(db):
        rows = db.execute("""SELECT c.id,c.gs_code FROM claim c JOIN original_cross_reference x
            ON x.claim_id=c.id WHERE c.kind='oe' AND x.search_key=? AND c.gs_code IN (?,?)
            ORDER BY c.id""", (key,parent,child)).fetchall()
        children = [r["id"] for r in rows if r["gs_code"] == child]
        if child == show_linked_for and children:
            # Display one current source record per routed number, even for
            # supplier-only references. The stored OE still belongs to the pump.
            chosen = max(ids.intersection(children), default=children[0])
            ids.difference_update(children)
            ids.add(chosen)
        else:
            ids.difference_update(children)
        parents = [r["id"] for r in rows if r["gs_code"] == parent]
        if parents and ids.isdisjoint(parents):
            ids.add(parents[0])
    return ids


def supplier_sources(db, code=None):
    """Original supplier evidence by GS article and normalized OE, independent of edits."""
    routes = assemblies.routes(db)
    codes = {code} | {child for child, _, parent in routes if parent == code}
    sources = defaultdict(list)
    query = """SELECT c.gs_code,x.search_key,e.claim_id,s.origin,s.location,s.revision,e.locator,e.raw
               FROM original_cross_reference x JOIN claim c ON c.id=x.claim_id
               JOIN evidence e ON c.id=e.claim_id JOIN source s ON s.id=e.source_id
               WHERE c.kind='oe' AND s.origin IN (?,?,?)"""
    params = FACTORY
    if code:
        query += " AND c.gs_code IN (" + ",".join("?" for _ in codes) + ")"
        params += tuple(codes)
    for row in db.execute(query, params):
        sources[row["gs_code"], row["search_key"]].append(row)
    for child, key, parent in routes:
        if (child, key) in sources:
            sources[parent, key].extend(sources[child, key])
    return sources


def gs_only(db, article, *, ids=None, removed=None, show_linked=False):
    if ids is None:
        ids = gs_ids(db, show_linked_for=article["code"] if show_linked else None)
    article["assemblies"] = assemblies.links(db, article["code"])
    classified = {r["id"] for r in assemblies.classified(db, article["code"])}
    routed = {compact(n) for a in article["assemblies"] if a["parent"] == article["code"]
              and a["status"] == "confirmed" for n in a["numbers"]}
    if show_linked:
        routed.update(compact(n) for a in article["assemblies"] for n in a["numbers"])
    def keep(c):
        if c["kind"] == "oe_text" and c["status"] == "rejected":
            return False
        if c["id"] not in ids or (c["kind"] == "identifier" and c["field"] not in FACTORY):
            return False
        if c["kind"] != "oe" or c["search_key"] not in routed:
            c["evidence"] = [e for e in c["evidence"] if e["origin"] in GS_ORIGINS]
        return True

    # Read shared listing references before projecting the article onto GS fields.
    approved = {c["id"] for group in article["aftermarket_cross_references"]
                for c in group if c["status"] == "confirmed" and not c["archived"]}
    products = [comparison(article, cross_id) for cross_id in sorted(approved)]
    original = {c["id"]: c for group in article["original_cross_references"] for c in group}
    for key in ("tech_info", "applications"):
        article[key] = [c for c in article[key] if keep(c)]
    article["photos"] = [p for p in article["photos"] if p["origin"] in FACTORY]
    article["original_cross_references"] = [[c] for group in article["original_cross_references"]
                                            for c in group if keep(c)]
    for c, in article["original_cross_references"]:
        prior = c
        while prior["qualifiers"].get("gs_edit"):
            previous = next((e["raw"].get("replaces") for e in prior["evidence"] if e["origin"] == MANUAL), None)
            previous = original.get(previous)
            if not previous or previous["search_key"] != c["search_key"] or previous["id"] >= prior["id"]:
                break
            prior = previous
            c["evidence"].extend(e for e in prior["evidence"] if e["origin"] in (MATCHED, REVIEWED))
        if c["kind"] == "oe":
            c["from_aftermarket"] = bool(prior["qualifiers"].get("gs_proposal"))
            c["evidence"] = [e for e in c["evidence"]
                             if e["origin"] != MATCHED or e["raw"].get("cross_id") in approved]
    link_sources(article, products)
    # Keep historical claims for audit and relinking, never as active pending OEs.
    retained = []
    for c, in article["original_cross_references"]:
        if c.get("from_aftermarket") and c["search_key"] not in routed and not (c["suppliers"] or c["added_from"] or c["cross_sources"]):
            if c["status"] in ("candidate", "needs_review") and c["id"] not in classified:
                if removed is not None:
                    removed.append(c)
                continue
            if c["status"] == "confirmed":
                c["missing_source"] = True
        retained.append([c])
    article["original_cross_references"] = retained
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='oe_annotation'").fetchone():
        notes = {r["claim_id"]: dict(r) for r in db.execute("""
            SELECT a.* FROM oe_annotation a JOIN claim c ON c.id=a.claim_id WHERE c.gs_code=?
        """, (article["code"],))}
        for c, in article["original_cross_references"]:
            if c["id"] in notes:
                c["annotation"] = notes[c["id"]]
    # Merge display rows only. Each source keeps its own review and annotation.
    groups = {}
    for c, in retained:
        key = c["id"]
        if c["kind"] == "oe" and c["brand"]:
            assembly = c.get("annotation", {}).get("scope") == "fits_assembly"
            key = (normalize(c["brand"]), c["search_key"], assembly)
        groups.setdefault(key, []).append(c)
    article["original_cross_references"] = list(groups.values())
    return article


def link_sources(article, products):
    """List corroborating articles separately from the evidence that created a GS claim."""
    by_key = defaultdict(list)
    for c, in article["original_cross_references"]:
        if c["kind"] == "oe":
            by_key[c["search_key"]].append(c)
            c["cross_sources"] = []
            c["added_from"] = [e["raw"] for e in c["evidence"] if e["origin"] == MATCHED]
    for product in products:
        cross = product["cross"]
        refs = {compact(n): [] for n in product["utilities"]}
        for o in product["offers"].values():
            refs.setdefault(compact(o["number"]), []).append(o)
        for key, offers in refs.items():
            for c in by_key.get(key, []):
                offer = next((o for o in offers if compatible_make(c["brand"], o["brand"])), None)
                if offers and not offer:
                    continue
                c["cross_sources"].append(dict(
                    cross_id=cross["id"], article=product["scope"], matching_oes=cross["matching_oes"],
                    basis=offer["basis"] if offer else "Utility number",
                    status=cross["status"]))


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
        offers[token] = dict(brand=brand, brands=[brand], number=number, basis=basis, evidence=evidence,
                             gs_brand=oe_brands.review_brand(brand), gs_number=key.upper())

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
    return db.execute("INSERT INTO review(claim_id,status,reviewer,note) VALUES (?,?,?,?)",
                      (claim_id, status, getuser(), note)).lastrowid


def match_archived(db, article, claim_id):
    cross = next((c for group in article["aftermarket_cross_references"]
                  for c in group if c["id"] == claim_id), None)
    if not cross or not cross["archived"] or cross["status"] == "rejected":
        raise BadRequest("Only automatically archived matches can be restored.")
    # Tie the override to this review so reopening it restores automatic matching.
    db.execute("""CREATE TABLE IF NOT EXISTS manual_aftermarket_match (
        review_id INTEGER PRIMARY KEY REFERENCES review(id) ON DELETE CASCADE)""")
    review_id = decision(db, claim_id, "confirmed", "Manually matched without an active OE")
    db.execute("INSERT INTO manual_aftermarket_match VALUES (?)", (review_id,))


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


def set_brands(db, article, kind, selected, label):
    """Keep supplier identities and claim IDs intact, including routed component OEs."""
    label = " ".join(label.split())
    if kind not in {"oe", "aftermarket"} or not selected or not compact(label) or len(label) > 160:
        raise BadRequest("Select rows and enter a brand.")
    if kind == "oe":
        label = oe_brands.register(db, label)
    groups = article["original_cross_references" if kind == "oe" else "aftermarket_cross_references"]
    remaining = set(selected)
    updates = []
    for group in groups:
        if group[0]["kind"] != kind:
            continue
        owner = min(c["id"] for c in group)
        if owner in selected:
            remaining.remove(owner)
            updates.extend((c["id"], label, getuser()) for c in group if c["brand"] != label)
    if remaining:
        raise BadRequest("Invalid selection. Reload the article.")
    db.executemany("INSERT INTO brand_edit(claim_id,brand,editor) VALUES (?,?,?)", updates)


def review_selected(db, article, kind, selected, status, view, note):
    component = kind == "oe" and article["code"].startswith(assemblies.COMPONENT_PREFIXES)
    if not component:
        view = None
    if kind not in {"oe", "aftermarket"} or not selected:
        raise BadRequest("Select cross-references to review.")
    allowed = {"rejected", "needs_review"}
    if component:
        allowed.add("assembly")
        if view in {"assembly_oe", "assembly_waiting"}:
            allowed.add("return_direct")
        else:
            allowed.add("confirmed")
    else:
        allowed.add("confirmed")
    if status not in allowed:
        raise BadRequest("Invalid review action.")
    groups = article["original_cross_references" if kind == "oe" else "aftermarket_cross_references"]
    rows = {min(c["id"] for c in group): group for group in groups if group[0]["kind"] == kind}
    if not selected <= rows.keys():
        raise BadRequest("Invalid selection. Reload the article.")
    claims = [c for i in sorted(selected) for c in rows[i] if not c.get("archived")]
    if any(all(c.get("archived") for c in rows[i]) for i in selected):
        raise Conflict("Restore archived rows before reviewing them.")
    if component:
        keys = {c["search_key"] for c in claims}
        linked = {compact(n) for pair in article["assemblies"] for n in pair["numbers"]}
        for c in claims:
            current = ("assembly_oe" if c["search_key"] in linked else
                       "assembly_waiting" if c.get("annotation", {}).get("scope") == "fits_assembly" else "oe")
            if current != (view or "oe"):
                raise Conflict("OE relationships changed. Reload the article.")
        if view == "assembly_oe" and status != "assembly":
            for pair in article["assemblies"]:
                remaining = [n for n in pair["numbers"] if compact(n) not in keys]
                if remaining != pair["numbers"]:
                    assemblies.review(db, pair["parent"], article["code"], "confirmed", remaining,
                                      "Removed selected assembly OEs: " + status)
    for c in claims:
        if status == "return_direct" or (view == "assembly_oe" and status != "assembly"):
            scope = "direct_replacement" if status == "return_direct" else "fits_assembly"
            save_annotation(db, c["id"], dict(c.get("annotation", {}), scope=scope))
            c.setdefault("annotation", {})["scope"] = scope
        review_cross(db, article, kind, c["id"], "needs_review" if status == "return_direct" else status, note)
    return {c["id"] for c in claims} if status == "assembly" else set()


def assign_assembly_oes(db, article, parent, claims):
    """Extend one confirmed link without changing other routing decisions."""
    child = article["code"]
    pair = next((p for p in article["assemblies"] if p["child"] == child
                 and p["parent"] == parent and p["status"] == "confirmed"), None)
    if not pair or not claims or any(not c or c["status"] != "confirmed" for c in claims):
        raise Conflict("Choose an approved unlinked assembly OE and a confirmed parent.")
    numbers = set(pair["numbers"])
    for claim in claims:
        ensure_parent_oe(db, parent, child, claim)
        numbers.add(claim["search_key"].upper())
    assemblies.refresh(db, auto_link=False)
    note = f"Assigned {', '.join(c['number'] for c in claims)} from {child} to {parent}"
    try:
        assemblies.review(db, parent, child, "confirmed", numbers, note)
    except ValueError as exc:
        raise Conflict(str(exc)) from exc


def ensure_parent_oe(db, parent, child, claim):
    key = claim["search_key"]
    existing = db.execute("""SELECT label,status FROM catalog_claim c
        WHERE gs_code=? AND kind='oe' AND search_key=? AND NOT EXISTS (
            SELECT 1 FROM evidence e JOIN source s ON s.id=e.source_id
            WHERE s.origin='GS edit' AND json_extract(e.raw,'$.replaces')=c.id)""",
        (parent, key)).fetchall()
    note = f"Assigned {claim['number']} from {child} to {parent}"
    if existing:
        if not any(status != "rejected" and compatible_make(label, claim["brand"])
                   for label, status in existing):
            raise Conflict("Check the rejected OE or conflicting brand on the parent first.")
    else:
        cid = add_claim(db, parent, "oe", claim["number"], label=claim["brand"],
                        source_id=add_source(db, MANUAL, parent), locator="Assembly assignment",
                        raw=dict(editor=getuser(), child=child, child_claim=claim["id"]),
                        qualifiers={"gs_edit": uuid4().hex})
        decision(db, cid, "confirmed", note)


def approve_linked(db, article, selected):
    linked = {compact(n) for pair in article["assemblies"] if pair["child"] == article["code"]
              and pair["status"] == "confirmed" for n in pair["numbers"]}
    claims = {c["id"]: c for group in article["original_cross_references"] for c in group
              if c["kind"] == "oe" and c["search_key"] in linked}
    if not selected or not selected <= claims.keys():
        raise BadRequest("Select linked assembly OEs.")
    for cid in selected:
        if claims[cid]["status"] == "rejected":
            raise Conflict("Reopen rejected OEs before linking them.")
        review_cross(db, article, "oe", cid, "assembly")


def add_aftermarket(db, article, form):
    """Record a direct listing without importing any supplier OEs."""
    brand = " ".join(form.get("label", "").split())
    number = form.get("value", "").strip()
    note = form.get("note", "").strip()
    status = form.get("status", "confirmed")
    if not compact(brand) or len(brand) > 160:
        raise BadRequest("Enter an aftermarket brand.")
    if not compact(number) or len(number) > 100 or any(c in number for c in ",;\r\n"):
        raise BadRequest("Enter one aftermarket article number.")
    if status not in {"confirmed", "needs_review"} or len(note) > 4000:
        raise BadRequest("Choose Approved or Pending and use at most 4000 characters for the note.")
    brand_key, key = normalize(brand), compact(number)
    for group in article["aftermarket_cross_references"]:
        for cross in group:
            if normalize(cross["brand"]) == brand_key and cross["search_key"] == key:
                raise Conflict("This aftermarket article is already listed. Review the existing row.")
    brand = next((b for b in oe_brands.aftermarket_choices(db) if normalize(b) == brand_key), brand)
    code = article["code"]
    claim_id = add_claim(db, code, "aftermarket", number, label=brand,
                         source_id=add_source(db, MANUAL, code), locator="GS editor",
                         raw=dict(brand=brand, number=number, editor=getuser(), note=note),
                         qualifiers={"gs_edit": uuid4().hex})
    decision(db, claim_id, status, note)


def save_field(db, article, form):
    old_id = form.get("old", type=int)
    if old_id and form.get("kind") == "oe":
        group = next((g for g in article["original_cross_references"]
                      if any(c["id"] == old_id for c in g)), [])
        if len(group) > 1:
            label = form.get("label", "").strip()
            if label and compact(form.get("value", "")) == group[0]["search_key"]:
                set_brands(db, article, "oe", {min(c["id"] for c in group)}, label)
                if "oe_designation" in form:
                    for c in group:
                        save_annotation(db, c["id"], form)
            else:
                for c in group:
                    save_claim(db, article, form, c["id"])
            return
    save_claim(db, article, form, old_id)


def save_claim(db, article, form, old_id):
    kind = form.get("kind")
    label = form.get("label", "").strip()
    value = form.get("value", "").strip()
    if (kind not in {"technical", "application", "oe"} or not value or len(value) > 4000
            or len(label) > 160 or (not label and kind != "oe")):
        raise BadRequest("Enter a field and value.")
    claims = gs_claims(article)
    old = claims.get(old_id, {})
    if kind == "oe" and label != old.get("brand"):
        label = oe_brands.register(db, label)
    raw = dict(label=label, value=value, editor=getuser())
    if old_id:
        if not old or old["kind"] != kind:
            raise Conflict("This field has changed. Reload the article.")
        if old.get("field", old.get("brand")) == label and old.get("value", old.get("number")) == value:
            if kind == "oe" and "oe_designation" in form:
                save_annotation(db, old_id, form)
            return
        raw.update(replaces=old_id, previous=old.get("value", old.get("number")))
    if kind == "oe":
        if any(compact(n) in {compact(value), old.get("search_key")}
               for a in article["assemblies"] for n in a["numbers"]):
            raise Conflict("Change assembly routing on the Assemblies tab first.")
        if not compact(value) or len(value) > 100 or any(s in value for s in ",;\n"):
            raise BadRequest("Enter one OE number.")
        key = compact(value)
        branding = bool(label) and old.get("search_key") == key
        if branding and any(c["kind"] == "oe" and c["id"] != old_id and c["search_key"] == key
                            and normalize(c["brand"]) == normalize(label) for c in claims.values()):
            db.execute("INSERT INTO brand_edit(claim_id,brand,editor) VALUES (?,?,?)",
                       (old_id, label, getuser()))
            if "oe_designation" in form:
                save_annotation(db, old_id, form)
            return
        for c in claims.values():
            if c["kind"] != "oe" or c["id"] == old_id or c["search_key"] != key:
                continue
            # Existing unbranded variants and rejected rows do not reserve a brand.
            if branding and (not c["brand"] or c["status"] == "rejected"):
                continue
            if compatible_make(label, c["brand"]):
                raise Conflict("This OE is already listed.")
    if not old_id and any(c["kind"] == kind and c.get("field") == label and c.get("value") == value
                          for c in claims.values()):
        return
    source = add_source(db, MANUAL, article["code"])
    claim_id = add_claim(db, article["code"], kind, value, label=label, source_id=source,
                         locator="GS editor", raw=raw, qualifiers={"gs_edit": uuid4().hex})
    if kind == "oe":
        # Adding a make to the same OE keeps the original decision and its attribution.
        keep_review = branding and compatible_make(label, old["brand"])
        if keep_review:
            db.execute("""INSERT INTO review(claim_id, status, reviewer, note, reviewed_at)
                          SELECT ?, status, reviewer, note, reviewed_at FROM review
                          WHERE claim_id = ? ORDER BY id DESC LIMIT 1""", (claim_id, old_id))
        else:
            decision(db, claim_id, "needs_review", "Manual OE entry")
        if "oe_designation" in form:
            save_annotation(db, claim_id, form)
        elif keep_review and old.get("annotation"):
            save_annotation(db, claim_id, old["annotation"])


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
    # Routed matches belong to the parent. Keep them visible on the cross
    # without offering to queue them again as direct component OEs.
    for number, via in product["cross"]["assembly_matches"].items():
        product["existing"].append(dict(number=number, brands=[], basis=via,
                                        statuses=["linked"], suppliers=[]))
    direct = {compact(o["number"]) for o in product["offers"].values()}
    for token, offer in list(product["offers"].items()):
        key = compact(offer["number"])
        if key in routed:
            del product["offers"][token]
            continue
        compatible = [c for c in known[key] if compatible_make(c["brand"], offer["brand"])]
        if compatible:
            product["existing"].append(dict(offer, statuses=sorted({c["status"] for c in compatible}),
                                            suppliers=compatible[0]["suppliers"]))
            del product["offers"][token]
        else:
            offer["former"] = key in former

    # Keep unbranded utilities separate from preselected supplier OE offers.
    product["utility_choices"] = {}
    matched = {compact(n) for n in product["cross"]["matching_oes"]}
    for number in product["utilities"]:
        key = compact(number)
        if key and key not in direct and key not in routed and not known.get(key):
            product["utility_choices"][key] = number
        if key in direct or key in routed or (key not in matched and key not in former and key not in known):
            continue
        statuses = sorted({c["status"] for c in known[key]})
        product["existing"].append(dict(number=number, brands=[], basis="Utility number",
                                        statuses=statuses or ["former" if key in former else "matched"],
                                        suppliers=known[key][0]["suppliers"] if known[key] else []))


def queue_utilities(db, article, product, selected, label, removed=()):
    cross = product["cross"]
    label = " ".join(label.split())
    if cross.get("archived") or cross["status"] == "rejected" or not selected or not compact(label) or len(label) > 160:
        raise BadRequest("Select utility numbers and enter an OE brand.")
    if not selected <= product["utility_choices"].keys():
        raise Conflict("Utility selection changed. Reload the article.")
    brand = oe_brands.register(db, label)
    offers = {}
    for evidence in cross["evidence"]:
        raw = evidence["raw"]
        if not isinstance(raw, dict):
            continue
        for number in raw.get("utility_numbers", []):
            key = compact(number)
            if key in selected and key not in offers:
                offers[key] = dict(brand=brand, brands=[], number=number, basis="Utility number",
                                   evidence=evidence, gs_brand=brand, gs_number=key.upper())
    if offers.keys() != selected:
        raise Conflict("Utility evidence changed. Reload the article.")
    match(db, article, dict(product, offers=offers), selected, removed)


def match(db, article, product, selected, removed=()):
    cross = product["cross"]
    if cross.get("archived") or cross["status"] == "rejected" or not selected <= product["offers"].keys():
        raise BadRequest("Invalid selection.")
    if cross["status"] != "confirmed":
        decision(db, cross["id"], "confirmed", "Matched aftermarket article " + product["scope"])
    known = defaultdict(list)
    for c in gs_claims(article).values():
        if c["kind"] == "oe":
            known[c["search_key"]].append(c)
    for c in removed:
        known[c["search_key"]].append(c)
    for token, offer in product["offers"].items():
        if token not in selected:
            continue
        make, number, evidence = offer["gs_brand"], offer["gs_number"], offer["evidence"]
        key = compact(number)
        if any(a["child"] == article["code"] and key in map(compact, a["numbers"])
               for a in article["assemblies"]):
            raise Conflict("This OE belongs to the compressor assembly.")
        current = next((c for c in known[key] if compatible_make(make, c["brand"])), None)
        source = add_source(db, MATCHED, evidence["location"], evidence["revision"])
        raw = dict(cross_id=cross["id"], article=product["scope"], brand=offer["brand"], number=offer["number"],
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
    if claim and kind == claim["kind"] == "oe" and article["code"].startswith(assemblies.COMPONENT_PREFIXES):
        annotation = claim.get("annotation", {})
        if status in {"assembly", "confirmed", "needs_review"}:
            scope = {"assembly":"fits_assembly", "confirmed":"direct_replacement",
                     "needs_review":annotation.get("scope", "")}[status]
            save_annotation(db, claim_id, dict(annotation, scope=scope))
            if status == "assembly":
                status = "confirmed"
                note = "Classified as assembly OE"
    if (not claim or claim["kind"] != kind or claim.get("archived")
            or status not in {"confirmed", "rejected", "needs_review"}):
        raise BadRequest("Invalid cross-reference review.")
    note = note.strip()
    if len(note) > 4000:
        raise BadRequest("Review note must be at most 4000 characters.")
    if claim["status"] != status:
        decision(db, claim_id, status, note)

