from contextlib import closing
from functools import lru_cache
import json
from pathlib import Path
import re

from flask import Flask, Response, abort, g, jsonify, redirect, render_template, request, url_for
from workflow import comparison, gs_ids, gs_only, match, prepare_offers, review_cross, save_field
import assemblies
import matching
import oe_brands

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


def article_list(db, query):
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
    }
    archived = matching.archived_ids(db)
    independent = {row[0] for row in db.execute("""
        SELECT DISTINCT c.gs_code,c.id FROM claim c JOIN evidence e ON e.claim_id=c.id
        JOIN source s ON s.id=e.source_id JOIN catalog_claim v ON v.id=c.id
        WHERE c.kind='aftermarket' AND s.origin <> 'Voltage catalog' AND v.status <> 'rejected'""") if row[1] not in archived}
    compact_term = compact(term)
    visible = gs_ids(db)
    for row in db.execute("SELECT * FROM catalog_claim WHERE status <> 'rejected' ORDER BY id"):
        if row["id"] in archived:
            continue
        if row["kind"] != "aftermarket" and row["id"] not in visible:
            continue
        if row["kind"] == "identifier" and row["label"] not in {"YOUKEY", "Linyi Tianyi"}:
            continue
        article = articles[row["gs_code"]]
        kind = row["kind"]
        if kind == "application":
            article["applications"] += 1
            if not article["application"] or row["label"] == "Factory application":
                article["application"] = row["value"]
        elif kind == "aftermarket":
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
    for pair in assemblies.links(db):
        if pair["status"] == "rejected":
            continue
        for code in (pair["child"], pair["parent"]):
            articles[code].setdefault("links", []).append(pair["status"])
        for number in pair["numbers"]:
            if compact_term == compact(number):
                exact_assemblies.add(pair["parent"])
            if compact_term and compact_term in compact(number):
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
        crosses = [[c] for c in article.pop("original_crosses")]
        article["oe_count"] = len(crosses)
        article["confirmed_oe"] = sum(any(record["status"] == "confirmed" for record in group) for group in crosses)
        article["brands"] = sorted(article["brands"])
        article["voltage_only"] = bool(article["aftermarket"] and article["code"] not in independent)
        if gap == "assembly_pending":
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
    if exact_assemblies:
        results.sort(key=lambda r: r["code"] not in exact_assemblies)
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
        # Keep the note on the oldest claim regardless of the row's display order.
        notes = cross_notes.get(min(c["id"] for c in group), "")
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
            first = next((c for c in claims if c.get("brand")), claims[0])
            origins = set()
            for claim in claims:
                for evidence in claim["evidence"]:
                    origins.add(evidence["origin"])
                    sources.append((claim, evidence))
            rows.append(dict(label=first.get("brand", first.get("field")),
                             value=first.get("number", first.get("value")),
                             claims=claims, origins=sorted(origins)))
        if key == "aftermarket":
            for row in rows:
                row["claims"].sort(key=lambda c: c["archived"])
                row["archived"] = all(c["archived"] for c in row["claims"])
                row["match_sources"] = {n: names for c in row["claims"] for n, names in c["match_sources"].items()}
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
            rows.sort(key=lambda r: (
                status_order.get(r["claims"][0]["status"], 1),
                not any(c.get("suppliers") for c in r["claims"] if c["kind"] == "oe"),
                -aftermarket_count(r["claims"]),
                -len(r["origins"]),
            ))
        tabs[key] = rows
    tabs["photos"] = article["photos"]
    tabs["assemblies"] = article["assemblies"]
    tabs["sources"] = sources
    return tabs


def create_app(db_path=DATABASE):
    app = Flask(__name__, template_folder="web")
    app.add_template_global(aftermarket_count)
    app.add_template_global(ordered_matches)
    app.config.update(TRUSTED_HOSTS=["127.0.0.1", "localhost"], MAX_CONTENT_LENGTH=262144)
    db_path = Path(db_path).resolve()
    with closing(connect(db_path)) as conn, conn:
        oe_brands.initialize(conn)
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

    @lru_cache(maxsize=12)
    def listing(version, filters):
        return article_list(db(), {key: [value] for key, value in filters})

    def active_filters():
        return {k: request.args[k] for k in FILTERS if request.args.get(k)}

    def results():
        # Include the write-ahead log when a concurrent importer uses WAL mode.
        version = []
        for path in (db_path, Path(str(db_path) + "-wal")):
            try:
                stat = path.stat()
                version.append((stat.st_mtime_ns, stat.st_size))
            except FileNotFoundError:
                version.append(None)
        return listing(tuple(version), tuple(active_filters().items()))

    def detail(code):
        article = article_detail(db(), code) if GS_CODE.fullmatch(code) else None
        return article or abort(404)

    @app.get("/api/articles")
    def api_list():
        return jsonify(results())

    @app.get("/api/articles/<code>")
    def api_article(code):
        return jsonify(gs_only(db(), detail(code)))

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
            full = detail(code)
            product = comparison(full, claim_id) if action == "match" else None
            article = gs_only(conn, full)
            if action in {"notes", "aftermarket_notes"}:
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
            elif action == "assembly":
                parent, child = request.form.get("parent"), request.form.get("child")
                if code not in (parent, child):
                    abort(400)
                try:
                    assemblies.review(conn, parent, child, request.form.get("status"),
                                      request.form.getlist("numbers"), request.form.get("note", "").strip())
                except ValueError as exc:
                    abort(400, str(exc))
                tab = "assemblies"
            elif action == "match":
                prepare_offers(article, product)
                match(conn, article, product, set(request.form.getlist("oe")))
                tab = "oe" if request.form.getlist("oe") else "aftermarket"
            elif action in {"oe", "aftermarket"}:
                review_cross(conn, article, action, claim_id, request.form.get("status"), request.form.get("note", ""))
                tab = action
            elif action == "save":
                save_field(conn, article, request.form)
                tab = {"oe": "oe", "technical": "tech", "application": "fitment"}[request.form["kind"]]
            else:
                abort(400)
            if action == "assembly":
                matching.sync(conn, {parent, child})
            elif action in {"oe", "match"} or request.form.get("kind") == "oe":
                matching.sync(conn, {code})
        listing.cache_clear()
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
        tab = request.args.get("tab", "aftermarket")
        if tab not in TABS:
            tab = "aftermarket"
        codes = [row["code"] for row in rows]
        if code is None and rows:
            code = codes[0]
        full = detail(code) if code else None
        product = comparison(full, request.args.get("cross", type=int)) if full and "cross" in request.args else None
        article = gs_only(db(), full) if full else None
        if article and product:
            prepare_offers(article, product)
        index = codes.index(code) if code in codes else None
        filters = active_filters()

        def link(selected, section=tab, cross=None):
            return url_for("workspace", code=selected, tab=section, cross=cross, **filters)

        partial = request.headers.get("HX-Request") and not request.headers.get("HX-History-Restore-Request")
        return render_template("workspace.html" if partial else "index.html",
                               groups=GROUPS, gaps=GAPS, filters=filters, data=data,
                               article=article, index=index, tab=tab, link=link, tabs=TABS,
                               models=applications() if tab == "assemblies" else {},
                               brands=oe_brands.choices(db()) if tab == "oe" else [],
                               product=product, update_url=url_for("update", code=code, **filters) if code else None,
                               sections=article_view(article) if article else {})

    return app


def serve_catalog(db_path, port):
    from waitress import serve

    print(f"GS catalog: http://127.0.0.1:{port}/", flush=True)
    serve(create_app(db_path), host="127.0.0.1", port=port)
