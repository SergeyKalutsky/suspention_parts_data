from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
from urllib.parse import parse_qs, urlsplit

from catalog import ARTICLE_KINDS, CATEGORIES, GS_CODE, compact, connect, normalize


WEB = Path(__file__).with_name("web")
STATIC = {
    "/": ("index.html", "text/html"),
    "/style.css": ("style.css", "text/css"),
    "/app.js": ("app.js", "text/javascript"),
    "/article.js": ("article.js", "text/javascript"),
}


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


def article_list(db, query):
    term = normalize(query.get("q", [""])[0])
    category = query.get("category", [""])[0]
    gap = query.get("gap", [""])[0]
    articles = {
        row["code"]: dict(row, application="", position="", original_crosses=[],
                         matches=set(), applications=0, manufacturer_codes=0)
        for row in db.execute("SELECT * FROM article ORDER BY order_row")
    }
    compact_term = compact(term)
    for row in db.execute("SELECT * FROM catalog_claim WHERE status <> 'rejected' ORDER BY id"):
        article = articles[row["gs_code"]]
        kind = row["kind"]
        if kind == "application":
            article["applications"] += 1
            if not article["application"] or row["label"] == "Factory application":
                article["application"] = row["value"]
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

    results = []
    for article in articles.values():
        if category and article["code"][:3] != category:
            continue
        if term and not article["matches"] and not (
            term in normalize(article["category"]) or compact_term and compact_term in compact(article["code"])
        ):
            continue
        crosses = cross_groups(article.pop("original_crosses"))
        article["oe_count"] = len(crosses)
        article["confirmed_oe"] = sum(any(record["status"] == "confirmed" for record in group) for group in crosses)
        if gap and article.get(gap) != 0:
            continue
        article["matches"] = sorted(article["matches"])[:4]
        results.append(article)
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
    return dict(article, **tables, photos=photos)


def serve_catalog(db_path, port):
    class CatalogHandler(BaseHTTPRequestHandler):
        def respond(self, status, body, content_type):
            self.send_response(status)
            encoding = "" if content_type.startswith("image/") else "; charset=utf-8"
            self.send_header("Content-Type", content_type + encoding)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy",
                             "default-src 'self'; img-src 'self' data:; base-uri 'none'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(body)

        def send_json(self, status, payload):
            self.respond(status, json.dumps(payload, ensure_ascii=False).encode("utf-8"), "application/json")

        def do_GET(self):
            route = urlsplit(self.path)
            if route.path in STATIC:
                filename, content_type = STATIC[route.path]
                self.respond(200, (WEB / filename).read_bytes(), content_type)
                return
            article_page = route.path.removeprefix("/articles/")
            if route.path.startswith("/articles/") and GS_CODE.fullmatch(article_page):
                self.respond(200, (WEB / "article.html").read_bytes(), "text/html")
                return
            photo_id = route.path.removeprefix("/photos/")
            if route.path.startswith("/photos/") and re.fullmatch(r"[a-f0-9]{64}", photo_id):
                with closing(connect(db_path, read_only=True)) as db:
                    photo = db.execute("SELECT content_type, content FROM photo WHERE id = ?", (photo_id,)).fetchone()
                if photo:
                    self.respond(200, photo["content"], photo["content_type"])
                    return
            gs_code = route.path.removeprefix("/api/articles/")
            if route.path == "/api/articles":
                with closing(connect(db_path, read_only=True)) as db:
                    self.send_json(200, article_list(db, parse_qs(route.query)))
            elif route.path.startswith("/api/articles/") and GS_CODE.fullmatch(gs_code):
                with closing(connect(db_path, read_only=True)) as db:
                    article = article_detail(db, gs_code)
                if article:
                    self.send_json(200, article)
                else:
                    self.send_json(404, {"error": "Article not found"})
            else:
                self.send_json(404, {"error": "Not found"})

    with ThreadingHTTPServer(("127.0.0.1", port), CatalogHandler) as server:
        print(f"GS catalog: http://127.0.0.1:{server.server_port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
