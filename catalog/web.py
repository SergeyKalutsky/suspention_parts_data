from collections import defaultdict
from contextlib import closing
from ipaddress import ip_address
from threading import Lock
import json
from pathlib import Path
import re
import sqlite3

from flask import Flask, Response, abort, g, jsonify, redirect, render_template, request, url_for
from workflow import comparison, gs_ids, gs_only, match, match_archived, prepare_offers, review_cross, save_field
import assemblies
import corporate_brands
import matching
import oe_brands
from workflow import add_aftermarket, approve_linked, assign_assembly_oes, queue_utilities, review_selected, set_brands

from catalog import ARTICLE_KINDS, CATEGORIES, DATABASE, GS_CODE, compact, connect, normalize, original_numbers


def cross_groups(records):
    numbers = {}
    for record in records:
        # Ignore common display separators while preserving suffixes and unparsed text.
        number = normalize(record["number"])
        if record["kind"] != "oe_text":
            number = re.sub(r"[ .-]+", "", number)
        numbers.setdefault((record["kind"], number), []).append(record)

    groups = []
    for matching in numbers.values():
        brands = {normalize(row["brand"]) for row in matching if row["brand"].strip()}
        by_brand = {}
        for row in matching:
            brand = normalize(row["brand"])
            if not brand and len(brands) == 1:
                brand = next(iter(brands))
            by_brand.setdefault(brand, []).append(row)
        groups.extend(by_brand.values())
    return groups


FILTERS = ("q", "category", "gap", "checked")


def article_list(db, query, *, target=None, previous=None):
    term = normalize(query.get("q", [""])[0])
    category = query.get("category", [""])[0]
    gap = query.get("gap", [""])[0]
    checked = query.get("checked", [""])[0]
    marked = {row[0] for row in db.execute("SELECT gs_code FROM checked_article")}
    annotated = {row[0] for row in db.execute("SELECT gs_code FROM article_notes")}
    articles = {
        row["code"]: dict(row, application="", position="", original_crosses=[],
                         matches=set(), applications=0, manufacturer_codes=0, brands=set(), aftermarket=0)
        for row in db.execute("SELECT * FROM article ORDER BY order_row")
        if target is None or row["code"] == target
    }
    archived = matching.archived_ids(db)
    aftermarket = dict(db.execute("""
        SELECT x.claim_id, EXISTS (
            SELECT 1 FROM evidence e JOIN source s ON s.id=e.source_id
            WHERE e.claim_id=x.claim_id AND s.origin <> 'Voltage catalog'
        ) FROM aftermarket_cross_reference x
        WHERE ? IS NULL OR x.claim_id IN (SELECT id FROM claim WHERE gs_code=?)""", (target, target)))
    independent = set()
    compact_term = compact(term)
    visible = gs_ids(db)
    if target:
        visible.intersection_update(r[0] for r in db.execute("SELECT id FROM claim WHERE gs_code=?", (target,)))
    # Only articles with a lost match need the full multi-source check.
    affected = {code for code, cross_id, status in db.execute("""
        SELECT DISTINCT c.gs_code, json_extract(e.raw,'$.cross_id'),
            (SELECT status FROM review WHERE claim_id=json_extract(e.raw,'$.cross_id')
             ORDER BY id DESC LIMIT 1)
        FROM evidence e JOIN claim c ON c.id=e.claim_id
        WHERE e.source_id IN (SELECT id FROM source WHERE origin='Matched aftermarket')
          AND c.kind='oe'
    """) if code in articles and (status != "confirmed" or cross_id in archived)}
    for code in affected:
        removed = []
        gs_only(db, article_detail(db, code), ids=visible, removed=removed)
        visible.difference_update(c["id"] for c in removed)
    # Avoid loading tens of thousands of supplier-only applications and technical fields.
    visible.update(aftermarket)
    visible.difference_update(archived)
    for row in db.execute("""SELECT * FROM catalog_claim
            WHERE id IN (SELECT value FROM json_each(?)) AND status <> 'rejected' ORDER BY id""",
            (json.dumps(sorted(visible)),)):
        if row["kind"] == "identifier" and row["label"] not in {"YOUKEY", "Linyi Tianyi"}:
            continue
        article = articles[row["gs_code"]]
        kind = row["kind"]
        if kind == "application":
            article["applications"] += 1
            if not article["application"] or row["label"] == "Factory application":
                article["application"] = row["value"]
        elif kind == "aftermarket":
            if aftermarket[row["id"]]:
                independent.add(row["gs_code"])
            article["aftermarket"] += 1
            if row["label"]:
                article["brands"].add(row["label"])
        elif kind == "oe":
            article["original_crosses"].append(dict(row, brand=row["label"], number=row["value"]))
        elif kind == "identifier" and row["label"] in {"YOUKEY", "Linyi Tianyi"}:
            article["manufacturer_codes"] += 1
        elif kind == "technical" and row["label"] == "Fitting position" and not article["position"]:
            article["position"] = row["value"]
        if term and (
            term in normalize(f"{row['label']} {row['value']} {row['qualifiers']}")
            or (compact_term and kind in ARTICLE_KINDS and compact_term in row["search_key"])
        ):
            article["matches"].add(row["value"])

    exact_assemblies = set()
    assembly_keys = defaultdict(set)
    waiting = defaultdict(set)
    for child, key, *_ in assemblies.classified(db, target):
        assembly_keys[child].add(key)
        waiting[child].add(key)
    for pair in assemblies.links(db):
        if pair["status"] == "rejected":
            continue
        for code in (pair["child"], pair["parent"]):
            if code in articles:
                articles[code].setdefault("links", []).append(pair["status"])
        for number in pair["numbers"]:
            assembly_keys[pair["child"]].add(compact(number))
            waiting[pair["child"]].discard(compact(number))
            if compact_term == compact(number):
                exact_assemblies.add(pair["parent"])
            if pair["child"] in articles and compact_term and compact_term in compact(number):
                articles[pair["child"]]["matches"].add(f'{number} → {pair["parent"]}')

    results = []
    for article in articles.values():
        article["checked"] = article["code"] in marked
        article["has_notes"] = article["code"] in annotated
        if checked in ("0", "1") and article["checked"] != (checked == "1"):
            continue
        if category and article["code"][:3] != category:
            continue
        if term and not article["matches"] and not (
            term in normalize(article["category"]) or compact_term and compact_term in compact(article["code"])
        ):
            continue
        keys = assembly_keys[article["code"]]
        article["assembly_oe_count"] = len(keys)
        crosses = [[c] for c in article.pop("original_crosses") if c["search_key"] not in keys]
        article["oe_count"] = len(crosses)
        article["confirmed_oe"] = sum(any(record["status"] == "confirmed" for record in group) for group in crosses)
        article["brands"] = sorted(article["brands"])
        article["voltage_only"] = bool(article["aftermarket"] and article["code"] not in independent)
        if gap == "assembly_waiting":
            if not waiting[article["code"]]:
                continue
        elif gap == "assembly_pending":
            if "pending" not in article.get("links", []):
                continue
        elif gap == "single_brand":
            if len(article["brands"]) != 1:
                continue
        elif gap == "voltage_only":
            if not article["voltage_only"]:
                continue
        elif gap and article.get(gap) != 0:
            continue
        article["matches"] = sorted(article["matches"])[:4]
        results.append(article)
    if target:
        results.extend(row for row in previous["articles"] if row["code"] != target)
        results.sort(key=lambda row: row["order_row"])
    if exact_assemblies:
        results.sort(key=lambda r: r["code"] not in exact_assemblies)
    if target:
        return dict(previous, articles=results)
    return {
        "articles": results,
        "total": len(articles),
        "categories": [
            {"id": key, "label": label, "count": sum(code.startswith(key) for code in articles)}
            for key, label in CATEGORIES.items()
        ],
    }


def article_detail(db, gs_code):
    article = db.execute("SELECT * FROM article WHERE code = ?", (gs_code,)).fetchone()
    if article is None:
        return None
    claims = {row["id"]: dict(row, evidence=[], qualifiers=json.loads(row["qualifiers"]))
              for row in db.execute("SELECT * FROM catalog_claim WHERE gs_code = ? ORDER BY id", (gs_code,))}
    for row in db.execute(
        """SELECT e.claim_id, s.origin, s.location, s.revision, e.locator, e.raw
           FROM claim c JOIN evidence e ON c.id = e.claim_id JOIN source s ON s.id = e.source_id
           WHERE c.gs_code = ? ORDER BY s.id, e.locator""",
        (gs_code,),
    ):
        claims[row["claim_id"]]["evidence"].append(dict(row, raw=json.loads(row["raw"])))
    matching.annotate(db, gs_code, claims)
    tables = {"tech_info": [], "original_cross_references": [], "aftermarket_cross_references": [],
              "applications": []}
    for claim in claims.values():
        kind = claim["kind"]
        if kind in {"oe", "oe_text", "aftermarket"}:
            claim["brand"] = claim.pop("label")
            claim["number"] = claim.pop("value")
            group = "aftermarket_cross_references" if kind == "aftermarket" else "original_cross_references"
        else:
            claim["field"] = claim.pop("label")
            group = "applications" if kind == "application" else "tech_info"
        tables[group].append(claim)
    photos = [dict(row) for row in db.execute(
        """SELECT ap.photo_id, ap.locator, ap.scope, s.origin, s.location
           FROM article_photo ap JOIN source s ON s.id = ap.source_id
           WHERE gs_code = ?
           ORDER BY (ap.scope = 'Repair kit quotation'), s.id, ap.locator, ap.photo_id""",
        (gs_code,),
    )]
    for name in ("original_cross_references", "aftermarket_cross_references"):
        tables[name] = cross_groups(tables[name])
    cross_notes = dict(db.execute("""SELECT n.claim_id, n.notes FROM aftermarket_notes n
                                     JOIN claim c ON c.id=n.claim_id WHERE c.gs_code=?""", (gs_code,)))
    for group in tables["aftermarket_cross_references"]:
        # A brand change can combine rows that each have notes.
        notes = "\n\n".join(cross_notes[i] for i in sorted(c["id"] for c in group) if i in cross_notes)
        for claim in group:
            claim["notes"] = notes
    checked = db.execute("SELECT 1 FROM checked_article WHERE gs_code=?", (gs_code,)).fetchone()
    notes = db.execute("SELECT notes FROM article_notes WHERE gs_code=?", (gs_code,)).fetchone()
    return dict(article, **tables, photos=photos, checked=bool(checked), notes=notes[0] if notes else "")



TABS = {
    "aftermarket": "Aftermarket", "oe": "OE numbers", "tech": "Tech info",
    "fitment": "Applications", "assemblies": "Assemblies", "photos": "Photos", "sources": "Sources",
}
GROUPS = {"ASC": "Compressors", "AVB": "Valve blocks", "SHS": "Struts", "SHA": "Air springs"}
GAPS = {
    "assembly_waiting": "Unlinked assembly OEs",
    "assembly_pending": "Assembly review",
    "aftermarket": "No aftermarket crosses", "voltage_only": "Voltage only",
    "single_brand": "One aftermarket brand", "oe_count": "No OE candidates",
    "confirmed_oe": "No confirmed OE", "applications": "No applications",
    "manufacturer_codes": "No supplier code",
}


def aftermarket_count(claims):
    return len({ref["article"].lower() for claim in claims
                for field in ("added_from", "cross_sources") for ref in claim.get(field, ())})


def ordered_matches(numbers, confirmed):
    matches = [(n, compact(n) in confirmed) for n in numbers]
    return sorted(matches, key=lambda match: (not match[1], match[0]))


def oe_summary(claims):
    """Present one editable OE while retaining each claim in the evidence drawer."""
    priority = {"confirmed": 0, "needs_review": 1, "candidate": 2, "rejected": 3}
    primary = min(claims, key=lambda c: priority.get(c["status"], 2))
    if len(claims) == 1:
        return primary
    result = dict(primary)
    result["suppliers"] = sorted({s for c in claims for s in c["suppliers"]})
    for field in ("added_from", "cross_sources"):
        result[field] = list({ref["cross_id"]: ref for c in claims for ref in c[field]}.values())
    if not result.get("annotation"):
        result["annotation"] = next((c["annotation"] for c in claims if c.get("annotation")), {})
    return result


def article_view(article):
    sources = []
    tabs = {"confirmed_oes": {
        compact(c["number"]) for group in article["original_cross_references"]
        for c in group if c["status"] == "confirmed"
    }}
    for key, name in (("aftermarket", "aftermarket_cross_references"), ("oe", "original_cross_references"),
                      ("tech", "tech_info"), ("fitment", "applications")):
        rows = []
        for entry in article[name]:
            claims = entry if isinstance(entry, list) else [entry]
            first = oe_summary(claims) if key == "oe" else next((c for c in claims if c.get("brand")), claims[0])
            origins = set()
            for claim in claims:
                for evidence in claim["evidence"]:
                    origins.add(evidence["origin"])
                    sources.append((claim, evidence))
            rows.append(dict(label=first.get("brand", first.get("field")),
                             value=first.get("number", first.get("value")),
                             claims=[first] if key == "oe" else claims, evidence_claims=claims, origins=sorted(origins)))
        if key == "aftermarket":
            for row in rows:
                row["claims"].sort(key=lambda c: c["archived"])
                row["archived"] = all(c["archived"] for c in row["claims"])
                row["match_sources"] = {n: names for c in row["claims"] for n, names in c["match_sources"].items()}
                row["via"] = sorted({via for c in row["claims"] for via in c["assembly_matches"].values()})
                for field in ("matching_oes", "former_oes"):
                    numbers = original_numbers(n for c in row["claims"] for n in c[field])
                    if field == "former_oes":
                        for active in row["matching_oes"]:
                            numbers.pop(compact(active), None)
                    row[field] = sorted(numbers.values())
                statuses = {c["status"] for c in row["claims"] if not c["archived"]}
                row["status"] = next(iter(statuses)) if len(statuses) == 1 else "mixed"
            rows.sort(key=lambda r: (r["archived"], r["status"] == "rejected", r["label"].casefold(), r["value"]))
        if key == "oe":
            status_order = {"confirmed": 0, "rejected": 2}
            linked = {compact(n): p["parent"] for p in article["assemblies"]
                      if p["child"] == article.get("code") for n in p["numbers"]}
            for row in rows:
                c = row["claims"][0]
                row["parent"] = linked.get(c.get("search_key"))
                if (article.get("code","").startswith(assemblies.COMPONENT_PREFIXES) and not row["parent"]
                        and c.get("annotation", {}).get("scope") == "fits_assembly"):
                    row["parents"] = [p for p in article["assemblies"] if p["status"] != "rejected"
                                      and c["search_key"].upper() in p["shared"]]
            rows.sort(key=lambda r: (
                not r["parent"],
                status_order.get(r["claims"][0]["status"], 1),
                not any(c.get("suppliers") for c in r["claims"] if c["kind"] == "oe"),
                -aftermarket_count(r["claims"]),
                -len(r["origins"]),
            ))
            tabs["assembly_oe"] = [r for r in rows if r["parent"]]
            tabs["assembly_waiting"] = [r for r in rows if "parents" in r]
            tabs["direct_oe"] = [r for r in rows if not r["parent"] and "parents" not in r]
        tabs[key] = rows
    tabs["photos"] = article["photos"]
    tabs["assemblies"] = article["assemblies"]
    tabs["sources"] = sources
    return tabs


def create_app(db_path=DATABASE, *, observer=None, share_address=None, allow_client=None, edit_network=None, view_network=None):
    app = Flask(__name__, template_folder="web")
    app.add_template_global(aftermarket_count)
    app.add_template_global(ordered_matches)
    app.config.update(TRUSTED_HOSTS=["127.0.0.1", "localhost"], MAX_CONTENT_LENGTH=262144)
    if share_address:
        app.config["TRUSTED_HOSTS"] = [str(share_address)]
        @app.before_request
        def restrict_shared_access():
            if edit_network is not None:
                if not request.remote_addr or ip_address(request.remote_addr) not in edit_network:
                    abort(403)
                return
            if request.method not in ("GET", "HEAD"):
                abort(403)
            if view_network is not None:
                if not request.remote_addr or ip_address(request.remote_addr) not in view_network:
                    abort(403)
            elif request.remote_addr != str(allow_client):
                abort(403)

    app.jinja_env.globals["read_only"] = bool(share_address) and edit_network is None
    db_path = Path(db_path).resolve()
    with closing(connect(db_path)) as conn, conn:
        conn.execute("PRAGMA journal_mode=WAL").fetchone()
        assemblies.initialize(conn)
        conn.execute("CREATE INDEX IF NOT EXISTS evidence_by_source ON evidence(source_id,claim_id)")
        oe_brands.initialize(conn)
        corporate_brands.initialize(conn)
        conn.execute("""CREATE TABLE IF NOT EXISTS checked_article (
            gs_code TEXT PRIMARY KEY REFERENCES article(code) ON DELETE CASCADE
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS article_notes (
            gs_code TEXT PRIMARY KEY REFERENCES article(code) ON DELETE CASCADE,
            notes TEXT NOT NULL
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS aftermarket_notes (
            claim_id INTEGER PRIMARY KEY REFERENCES claim(id) ON DELETE CASCADE,
            notes TEXT NOT NULL
        )""")

    def db():
        if "db" not in g:
            g.db = connect(db_path, read_only=request.method != "POST")
        return g.db

    @app.teardown_appcontext
    def close_db(error):
        if "db" in g:
            g.db.close()

    @app.after_request
    def headers(response):
        if request.endpoint != "static":
            response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")
        return response

    listings = {}
    cache_lock = Lock()

    def active_filters():
        return {k: request.args[k] for k in FILTERS if request.args.get(k)}

    def version():
        # Compare data_version only on the same connection, under cache_lock.
        if observer is not None:
            return observer.execute("PRAGMA data_version").fetchone()[0]
        # Include the write-ahead log when a concurrent importer uses WAL mode.
        stamps = []
        for path in (db_path, Path(str(db_path) + "-wal")):
            try:
                stat = path.stat()
                stamps.append((stat.st_mtime_ns, stat.st_size))
            except FileNotFoundError:
                stamps.append(None)
        return tuple(stamps)

    def results():
        filters = tuple(active_filters().items())
        with cache_lock:
            key = version(), filters
            previous, target = listings.get(key, (None, None))
        if previous is not None and not target:
            return previous
        data = article_list(db(), {k: [v] for k, v in filters}, target=target, previous=previous)
        with cache_lock:
            if version() != key[0]:
                return data
            if len(listings) >= 12 and key not in listings:
                listings.pop(next(iter(listings)))
            listings[key] = data, None
        return data

    def detail(code):
        article = article_detail(db(), code) if GS_CODE.fullmatch(code) else None
        return article or abort(404)

    @app.get("/api/articles")
    def api_list():
        return jsonify(results())

    @app.get("/api/articles/<code>")
    def api_article(code):
        article = gs_only(db(), detail(code))
        corporate_brands.BrandMap(db()).annotate(article)
        return jsonify(article)

    @app.get("/assemblies")
    def assembly_index():
        pairs = assemblies.links(db())
        stats = {s:sum(p["status"] == s for p in pairs) for s in ("pending","confirmed","rejected")}
        valves = {r[0] for r in db().execute("SELECT code FROM article WHERE code LIKE 'AVB%'")}
        unmatched = sorted(valves - {p["child"] for p in pairs if p["status"] != "rejected"})
        return render_template("assemblies.html", pairs=pairs, stats=stats, models=applications(),
                               unmatched=unmatched)

    def applications():
        return dict(db().execute("""SELECT gs_code,value FROM catalog_claim WHERE label='Factory application'
                                    AND status <> 'rejected'"""))

    @app.post("/articles/<code>/review")
    def update(code):
        if request.headers.get("Origin") != request.host_url.rstrip("/"):
            abort(403)
        action = request.form.get("action")
        filters = active_filters()
        cross = None
        claim_id = request.form.get("claim", type=int)
        with db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            edited = code
            with cache_lock:
                previous, pending = listings.get((version(), tuple(filters.items())), (None, None))
            before = conn.execute("PRAGMA data_version").fetchone()[0]
            full = detail(code)
            product = comparison(full, claim_id) if action in {"match", "utilities"} else None
            removed = []
            bulk = action in {"brand", "approve_linked", "bulk_review"}
            approved = {claim_id} if action == "oe" else set()
            article = gs_only(conn, full, removed=removed, show_linked=bulk)
            if bulk:
                tab = request.form.get("kind")
                try:
                    selected = {int(i) for i in request.form.getlist("rows")}
                except ValueError:
                    abort(400)
                if action == "brand":
                    set_brands(conn, article, tab, selected, request.form.get("label", ""))
                elif action == "bulk_review" and request.form.get("status") == "assign_oe":
                    if tab != "oe" or request.args.get("oe_view") != "assembly_waiting" or not selected:
                        abort(400)
                    parent, child = request.form.get("parent"), code
                    rows = {min(c["id"] for c in r["evidence_claims"]): r["claims"][0]
                            for r in article_view(article)["assembly_waiting"]}
                    if not selected <= rows.keys():
                        abort(409, "OE selection changed. Reload the article.")
                    assign_assembly_oes(conn, article, parent, [rows[i] for i in sorted(selected)])
                    action = "assembly"
                elif action == "bulk_review":
                    routes_before_review = assemblies.routes(conn)
                    approved = review_selected(conn, article, tab, selected, request.form.get("status"),
                                               request.args.get("oe_view"), request.form.get("note", ""))
                elif tab == "oe":
                    approve_linked(conn, article, selected)
                else:
                    abort(400)
            elif action in {"notes", "aftermarket_notes"}:
                notes = request.form.get("notes")
                if notes is None or len(notes) > 16000:
                    abort(400)
                notes = notes.strip()
                if action == "aftermarket_notes":
                    group = next((g for g in article["aftermarket_cross_references"]
                                  if any(c["id"] == claim_id for c in g)), None)
                    if not group:
                        abort(400)
                    owner = min(c["id"] for c in group)
                    conn.executemany("DELETE FROM aftermarket_notes WHERE claim_id=?",
                                     [(c["id"],) for c in group if c["id"] != owner])
                    if notes:
                        conn.execute("""INSERT INTO aftermarket_notes (claim_id, notes) VALUES (?, ?)
                                        ON CONFLICT(claim_id) DO UPDATE SET notes=excluded.notes""", (owner, notes))
                    else:
                        conn.execute("DELETE FROM aftermarket_notes WHERE claim_id=?", (owner,))
                elif notes:
                    conn.execute("""INSERT INTO article_notes (gs_code, notes) VALUES (?, ?)
                                    ON CONFLICT(gs_code) DO UPDATE SET notes=excluded.notes""", (code, notes))
                else:
                    conn.execute("DELETE FROM article_notes WHERE gs_code=?", (code,))
                tab = request.form.get("tab")
                cross = request.form.get("cross", type=int)
            elif action == "check":
                value = request.form.get("checked")
                advance = filters.get("checked") in ("0", "1") and filters["checked"] != value
                if advance:
                    codes = [row["code"] for row in results()["articles"]]
                    index = codes.index(code) if code in codes else -1
                    next_code = codes[index + 1] if index + 1 < len(codes) else None
                if value == "1":
                    conn.execute("INSERT OR IGNORE INTO checked_article VALUES (?)", (code,))
                elif value == "0":
                    conn.execute("DELETE FROM checked_article WHERE gs_code=?", (code,))
                else:
                    abort(400)
                tab = request.form.get("tab")
                if advance:
                    code = next_code
                else:
                    cross = request.form.get("cross", type=int)
            elif action == "assign_oe":
                parent, child = request.form.get("parent"), code
                claim = next((r["claims"][0] for r in article_view(article)["assembly_waiting"]
                              if r["claims"][0]["id"] == claim_id), None)
                assign_assembly_oes(conn, article, parent, [claim])
                action = "assembly"
                tab = "oe"
            elif action == "add_assembly":
                try:
                    parent, child = assemblies.add_manual(
                        conn, code, request.form.get("other", "").strip().upper(),
                        request.form.get("status"), request.form.get("note", "").strip())
                except ValueError as exc:
                    abort(400, str(exc))
                action = "assembly"
                tab = "assemblies"
            elif action == "assembly":
                parent, child = request.form.get("parent"), request.form.get("child")
                if code not in (parent, child):
                    abort(400)
                try:
                    assemblies.review(conn, parent, child, request.form.get("status"),
                                      request.form.getlist("numbers"), request.form.get("note", "").strip())
                except ValueError as exc:
                    abort(400, str(exc))
                if request.form.get("status") == "confirmed" and request.form.getlist("numbers"):
                    component = gs_only(conn, detail(child), show_linked=True)
                    keys = {compact(n) for n in request.form.getlist("numbers")}
                    chosen = {c["id"] for group in component["original_cross_references"] for c in group
                              if c["kind"] == "oe" and c["search_key"] in keys}
                    approve_linked(conn, component, chosen)
                tab = "assemblies"
            elif action == "add_aftermarket":
                add_aftermarket(conn, article, request.form)
                tab = "aftermarket"
            elif action == "match_archived":
                match_archived(conn, article, claim_id)
                tab = "aftermarket"
            elif action == "utilities":
                prepare_offers(article, product)
                queue_utilities(conn, article, product, set(request.form.getlist("utility")),
                                request.form.get("label", ""), removed)
                tab = "oe"
            elif action == "match":
                prepare_offers(article, product)
                match(conn, article, product, set(request.form.getlist("oe")), removed)
                tab = "oe" if request.form.getlist("oe") else "aftermarket"
            elif action == "delete_oe_text":
                review_cross(conn, article, "oe_text", claim_id, "rejected", "Deleted unparsed OE text")
                tab = "oe"
            elif action in {"oe", "aftermarket"}:
                if action == "oe":
                    approved = next(({c["id"] for c in group} for group in article["original_cross_references"]
                                     if any(c["id"] == claim_id for c in group)), {claim_id})
                for cid in sorted(approved) if action == "oe" else [claim_id]:
                    review_cross(conn, article, action, cid, request.form.get("status"), request.form.get("note", ""))
                tab = action
            elif action == "save":
                save_field(conn, article, request.form)
                tab = {"oe": "oe", "technical": "tech", "application": "fitment"}[request.form["kind"]]
            else:
                abort(400)
            reconcile = (edited.startswith(("AVB","ASC","SHA","SHS")) and
                         (action in {"oe", "brand", "approve_linked"} or action in {"save", "bulk_review"} and request.form.get("kind") == "oe"
                          or action == "utilities" or action == "match" and request.form.getlist("oe")))
            changed = set()
            if reconcile:
                before_routes = routes_before_review if action == "bulk_review" else assemblies.routes(conn)
                assemblies.refresh(conn, approved)
                for valve, _, pump in before_routes ^ assemblies.routes(conn):
                    changed.update((valve,pump))
            if changed:
                matching.sync(conn, changed | {code})
            elif action == "assembly":
                matching.sync(conn, {parent, child})
            elif action == "oe":
                matching.review_oe(conn, article, claim_id, request.form.get("status"))
            elif action in {"match", "utilities"} or request.form.get("kind") == "oe":
                matching.sync(conn, {code})
        # Carry over only the current filter and only for a single-article edit.
        # If another writer committed in between, let the next GET reload everything.
        with cache_lock:
            stamp = version()
            listings.clear()
            if (previous is not None and pending in (None, edited) and action != "assembly" and not reconcile
                    and conn.execute("PRAGMA data_version").fetchone()[0] == before):
                listings[stamp, tuple(filters.items())] = previous, edited
        if tab == "oe" and request.args.get("oe_view") in ("assembly_oe", "assembly_waiting"):
            tab = request.args["oe_view"]
        return redirect(url_for("workspace", code=code, tab=tab, cross=cross, **filters), code=303)

    @app.get("/photos/<photo_id>")
    def photo(photo_id):
        if not re.fullmatch("[a-f0-9]{64}", photo_id):
            abort(404)
        row = db().execute("SELECT content_type, content FROM photo WHERE id=?", (photo_id,)).fetchone()
        if not row:
            abort(404)
        return Response(row["content"], mimetype=row["content_type"])

    @app.get("/")
    @app.get("/articles/<code>")
    def workspace(code=None):
        data = results()
        rows = data["articles"]
        requested = request.args.get("tab", "assembly_waiting" if request.args.get("gap") == "assembly_waiting" else "aftermarket")
        tab = "oe" if requested in ("assembly_oe","assembly_waiting") else requested
        if tab not in TABS:
            tab = "aftermarket"
        codes = [row["code"] for row in rows]
        if code is None and rows:
            code = codes[0]
        full = detail(code) if code else None
        product = comparison(full, request.args.get("cross", type=int)) if full and "cross" in request.args else None
        component_oe = bool(code and code.startswith(assemblies.COMPONENT_PREFIXES) and tab == "oe" and not product)
        active_tab = requested if component_oe else tab
        article = gs_only(db(), full, show_linked=component_oe) if full else None
        parents = {}
        if article and active_tab == "assembly_waiting":
            for pair in article["assemblies"]:
                if pair["child"] == code and pair["status"] == "confirmed":
                    parent = pair["parent"]
                    position = db().execute("""SELECT c.value FROM catalog_claim c
                        JOIN evidence e ON c.id=e.claim_id JOIN source s ON s.id=e.source_id
                        WHERE c.gs_code=? AND c.label='Fitting position' AND s.origin='Factory order'
                        AND c.status!='rejected' ORDER BY c.id DESC LIMIT 1""", (parent,)).fetchone()
                    parents[parent] = position[0] if position else ""
        if article and product:
            prepare_offers(article, product)
        index = codes.index(code) if code in codes else None
        filters = active_filters()

        def link(selected, section=active_tab, cross=None):
            return url_for("workspace", code=selected, tab=section, cross=cross, **filters)

        partial = request.headers.get("HX-Request") and not request.headers.get("HX-History-Restore-Request")
        return render_template("workspace.html" if partial else "index.html",
                               groups=GROUPS, gaps=GAPS, filters=filters, data=data,
                               article=article, index=index, tab=tab, link=link, tabs=TABS,
                               active_tab=active_tab, component_oe=component_oe, oe_parents=parents,
                               models=applications() if tab == "assemblies" else {},
                               counterparts=assemblies.choices(db(), code) if code and tab == "assemblies" else [],
                               brands=oe_brands.choices(db()) if tab == "oe" or product else
                                      oe_brands.aftermarket_choices(db()) if tab == "aftermarket" else [],
                               product=product, update_url=url_for("update", code=code,
                                   oe_view=active_tab if active_tab != tab else None, **filters) if code else None,
                               sections=article_view(article) if article else {})

    return app


def serve_catalog(db_path, port, share_address=None, allow_client=None, *, edit_network=None, view_network=None):
    from waitress import serve

    host = str(share_address or "127.0.0.1")
    print(f"GS catalog: http://{host}:{port}/", flush=True)
    # Keep WAL open between requests instead of checkpointing on every disconnect.
    with closing(sqlite3.connect(db_path, check_same_thread=False)) as observer:
        app = create_app(db_path, observer=observer, share_address=share_address,
                         allow_client=allow_client, edit_network=edit_network, view_network=view_network)
        serve(app, host=host, port=port)
