"""Read-only JSON reports for an existing GS catalogue."""
import argparse
from collections import defaultdict
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys

import assemblies
import matching
import web
import workflow
from catalog import DATABASE, compact, connect, is_kit_quotation


def rows(db, sql, args=()):
    return [dict(row) for row in db.execute(sql, args)]


def article(db, code, full=False):
    data = web.article_detail(db, code)
    if data is None:
        raise ValueError(f"Unknown article {code}")
    if full:
        data["assemblies"] = assemblies.links(db, code)
        data["reviews"] = rows(db, """SELECT r.* FROM review r JOIN claim c ON c.id=r.claim_id
                                     WHERE c.gs_code=? ORDER BY r.id""", (code,))
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='repair_kit_cell'").fetchone():
            data["audit_cells"] = rows(db, """SELECT k.*,s.location FROM repair_kit_cell k
                JOIN source s ON s.id=k.source_id WHERE gs_code=?""", (code,))
        return data

    workflow.gs_only(db, data)
    result = {k: data[k] for k in ("code", "category", "notes", "checked")}
    result["oe"] = [
        dict(id=c["id"], number=c["number"], brand=c["brand"], status=c["status"],
             suppliers=c["suppliers"], annotation=c.get("annotation"))
        for group in data["original_cross_references"] for c in group if c["kind"] == "oe"
    ]
    result["aftermarket"] = [
        dict(id=c["id"], brand=c["brand"], number=c["number"], status=c["status"],
             matching_oes=c["matching_oes"], archived=c["archived"])
        for group in data["aftermarket_cross_references"] for c in group
    ]
    result["links"] = [{k: pair[k] for k in ("parent", "child", "status", "numbers")}
                       for pair in data["assemblies"]]
    return result


def lookup(db, numbers):
    keys = [compact(n) for n in numbers]
    if not keys or not all(keys):
        raise ValueError("Supply at least one OE. Each must contain letters or digits.")
    index, _ = matching.references(db)
    visible = workflow.gs_ids(db)
    hits = defaultdict(list)
    routes = defaultdict(list)
    for child, key, parent in sorted(assemblies.routes(db)):
        routes[key].append(dict(child=child, parent=parent))
    # Scan once regardless of batch size. Include historical hits for audit.
    wanted = set(keys)
    for row in db.execute("""SELECT id,gs_code,search_key,label AS brand,value AS number,status
                             FROM catalog_claim WHERE kind='oe' ORDER BY gs_code,id"""):
        key = row["search_key"]
        if key in wanted:
            origins = db.execute("""SELECT DISTINCT s.origin FROM evidence e JOIN source s
                                    ON s.id=e.source_id WHERE e.claim_id=? ORDER BY s.origin""",
                                 (row["id"],))
            hits[key].append(dict(row, in_gs=row["id"] in visible, origins=[r[0] for r in origins]))
    return [dict(input=n, key=k, match_codes=sorted(index.get(k, {})), claims=hits[k], routes=routes[k])
            for n, k in zip(numbers, keys)]


def candidates(db, code):
    if not db.execute("SELECT 1 FROM article WHERE code=?", (code,)).fetchone():
        raise ValueError(f"Unknown article {code}")
    current = {(p, c): facts for p, c, facts in assemblies.discover(db) if code in (p, c)}
    saved = {(r["parent"], r["child"]): r for r in assemblies.links(db, code)}
    pairs = []
    for p, c in sorted(current.keys() | saved.keys()):
        link = saved.get((p, c), {})
        pairs.append(dict(parent=p, child=c, current=current.get((p, c)),
                          status=link.get("status"), linked=link.get("numbers", []),
                          reviewer=link.get("reviewer"), note=link.get("note")))
    linked = {(c, k) for c, k, _ in assemblies.routes(db)}
    unlinked = [dict(r) for r in assemblies.classified(db, code)
                if (code, r["search_key"]) not in linked]
    return dict(code=code, pairs=pairs, unlinked=unlinked)


def check(db):
    errors = [dict(issue="foreign_key", **dict(r)) for r in db.execute("PRAGMA foreign_key_check")]
    for source in db.execute("SELECT id,location FROM source"):
        path = Path(source["location"])
        if path.suffix.lower() == ".xlsx" and is_kit_quotation(path):
            errors.extend(dict(issue="kit_oe_evidence", **dict(r)) for r in db.execute("""
                SELECT DISTINCT c.gs_code,c.id FROM evidence e JOIN claim c ON c.id=e.claim_id
                WHERE e.source_id=? AND c.kind IN ('oe','oe_text')""", (source["id"],)))
    visible = workflow.gs_ids(db)
    gs = {(code, key) for cid, code, key in db.execute("""
        SELECT id,gs_code,search_key FROM catalog_claim WHERE kind='oe' AND status!='rejected'
    """) if cid in visible}
    parents = defaultdict(list)
    for child, key, parent in sorted(assemblies.routes(db)):
        parents[child, key].append(parent)
        if (parent, key) not in gs:
            errors.append(dict(issue="missing_parent_oe", child=child, key=key, parent=parent))
    for (child, key), codes in parents.items():
        if len(codes) > 1:
            errors.append(dict(issue="multiple_parents", child=child, key=key, parents=codes))
        if (child, key) in gs:
            errors.append(dict(issue="linked_on_child", child=child, key=key))
    unlinked = {(c, k) for c, k, *_ in assemblies.classified(db)} - parents.keys()
    for child, key in sorted(unlinked - gs):
        errors.append(dict(issue="missing_unlinked_oe", child=child, key=key))
    return dict(linked=len(parents), unlinked=len(unlinked), errors=errors)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DATABASE)
    commands = parser.add_subparsers(dest="command", required=True)
    detail = commands.add_parser("article", help="GS summary or complete source claims")
    detail.add_argument("code", type=str.upper)
    detail.add_argument("--full", action="store_true", help="Include raw evidence and claim reviews")
    oe = commands.add_parser("oe", help="Exact normalized OE lookup, one or more numbers")
    oe.add_argument("numbers", nargs="*")
    oe.add_argument("--file", type=Path, help="UTF-8 text, one OE per line")
    commands.add_parser("assemblies", help="Compare live candidates and saved links").add_argument(
        "code", type=str.upper)
    commands.add_parser("check", help="Validate evidence and GS routing, exit 1 on findings")
    args = parser.parse_args(argv)
    try:
        with closing(connect(args.db, read_only=True)) as db:
            db.execute("BEGIN")
            if args.command == "article":
                report = article(db, args.code, args.full)
            elif args.command == "oe":
                if args.file:
                    lines = args.file.read_text(encoding="utf-8-sig").splitlines()
                    args.numbers.extend(line.strip() for line in lines if line.strip())
                report = lookup(db, args.numbers)
            elif args.command == "assemblies":
                report = candidates(db, args.code)
            else:
                report = check(db)
    except (OSError, sqlite3.Error, ValueError) as exc:
        parser.error(str(exc))
    json.dump(report, sys.stdout, indent=2)
    print()
    return int(args.command == "check" and bool(report["errors"]))


if __name__ == "__main__":
    sys.exit(main())
