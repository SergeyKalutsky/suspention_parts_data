from contextlib import closing
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
import unittest
from unittest.mock import patch

from catalog import add_claim, add_source, connect
from web import article_view, create_app


class WorkspaceTests(unittest.TestCase):
    def test_oe_order_by_status_group_then_factory_then_unique_aftermarket_count(self):
        def oe(number, suppliers, articles, status="confirmed"):
            refs = [{"article": a} for a in articles]
            return [dict(kind="oe", number=number, suppliers=suppliers, evidence=[],
                         status=status, added_from=refs[:1], cross_sources=refs)]

        rows = article_view(dict(
            original_cross_references=[
                oe("E", [], ["One"], "rejected"),
                oe("F", ["YOUKEY"], [], "rejected"),
                oe("G", [], ["One", "Two"], "rejected"),
                oe("H", ["YOUKEY"], ["One", "Two"], "rejected"),
                oe("I", [], ["One"], "needs_review"),
                oe("J", ["YOUKEY"], [], "candidate"),
                oe("K", [], ["One", "Two"], "candidate"),
                oe("L", ["YOUKEY"], ["One"], "needs_review"),
                oe("A", [], ["One", "ONE"]),
                oe("B", ["YOUKEY"], []),
                oe("C", [], ["One", "Two"]),
                oe("D", ["YOUKEY"], ["One"]),
            ],
            aftermarket_cross_references=[], tech_info=[], applications=[], photos=[], assemblies=[],
        ))["oe"]
        self.assertEqual([row["value"] for row in rows],
                         ["D", "B", "C", "A", "L", "J", "K", "I", "H", "F", "G", "E"])

    def setUp(self):
        with NamedTemporaryFile(suffix=".sqlite3", delete=False) as file:
            self.path = Path(file.name)
        self.addCleanup(self.path.unlink, missing_ok=True)
        with closing(connect(self.path)) as db, db:
            db.executescript(Path(__file__).with_name("schema.sql").read_text(encoding="utf-8"))
            db.executemany("INSERT INTO article VALUES (?, ?, ?)",
                           [("ASC0001", "Compressors", 1), ("ASC0002", "Compressors", 2),
                            ("AVB0001", "Valve blocks", 3)])
            for code, brand, origin in [("ASC0001", "KRAUF", "Voltage catalog"),
                                        ("ASC0001", "WABCO", "Voltage catalog"),
                                        ("ASC0002", "Miessler", "Miessler Automotive catalog")]:
                add_claim(db, code, "aftermarket", "123-45", label=brand,
                          source_id=add_source(db, origin, "file"), locator="row", raw="<test>")
        app = create_app(self.path)
        app.testing = True
        self.client = app.test_client()

    def test_corporate_brands_preserve_the_original_claims_and_editor(self):
        with closing(connect(self.path)) as db, db:
            source = add_source(db, "YOUKEY", "catalogue")
            add_claim(db, "ASC0001", "oe", "558103M000", label="HUYNDAI",
                      source_id=source, locator="test", raw="HUYNDAI")
            add_claim(db, "ASC0001", "oe", "558103M001",
                      source_id=source, locator="blank", raw="")
        url = "/api/articles/ASC0001"
        before = self.client.get(url).json
        with closing(connect(self.path)) as db, db:
            source = add_source(db, "Corporate brands", "brands")
            db.executemany("INSERT INTO corporate_brand VALUES (?,?,?)",
                           [("Hyundai-Kia", source, "A5"), ("Krauf", source, "A6")])
        after = self.client.get(url).json
        for table, expected in [("original_cross_references", {"HUYNDAI": "Hyundai-Kia", "": None}),
                                ("aftermarket_cross_references", {"KRAUF": "Krauf", "WABCO": None})]:
            for group in before[table]:
                for claim in group:
                    self.assertIsNone(claim.pop("corporate_brand"))
            self.assertEqual({c["brand"]: c.pop("corporate_brand") for group in after[table] for c in group},
                             expected)
        self.assertEqual(before, after)
        self.assertNotIn(b"Hyundai-Kia", self.client.get("/articles/ASC0001?tab=oe").data)

    def test_shared_catalogue_is_restricted_and_read_only(self):
        client = create_app(self.path, share_address="192.168.1.10", allow_client="192.168.1.11").test_client()
        url = "http://192.168.1.10:8766/articles/AVB0001"
        remote = {"REMOTE_ADDR":"192.168.1.11"}
        self.assertEqual(client.get(url, headers={"X-Forwarded-For":remote["REMOTE_ADDR"]}).status_code,403)
        self.assertEqual(client.get(url, environ_overrides=remote, headers={"Host":"localhost"}).status_code,400)
        page = client.get(url+"?tab=oe", environ_overrides=remote)
        self.assertEqual(page.status_code,200)
        self.assertIn(b"Read only",page.data)
        self.assertNotIn(b"+ Add OE number",page.data)
        self.assertEqual(client.post(url+"/review", environ_overrides=remote,
                                     headers={"Origin":"http://192.168.1.10:8766"},
                                     data={"action":"check","checked":"1"}).status_code,403)
        self.assertEqual(self.client.get(url).status_code,400)

    def test_lan_viewing(self):
        from ipaddress import ip_network
        client = create_app(self.path, share_address="192.168.1.10",
                            view_network=ip_network("192.168.1.0/24")).test_client()
        url = "http://192.168.1.10:8766/articles/AVB0001"
        remote = {"REMOTE_ADDR": "192.168.1.11"}
        self.assertIn(b"Read only", client.get(url, environ_overrides=remote).data)
        self.assertEqual(client.post(url + "/review", environ_overrides=remote).status_code, 403)
        self.assertEqual(client.get(url, environ_overrides={"REMOTE_ADDR": "192.168.2.1"}).status_code, 403)

    def test_lan_editing(self):
        from ipaddress import ip_network
        client = create_app(self.path, share_address="192.168.1.10",
                            edit_network=ip_network("192.168.1.0/24")).test_client()
        origin = "http://192.168.1.10:8766"
        url = origin + "/articles/AVB0001"
        self.assertEqual(client.get(url, environ_overrides={"REMOTE_ADDR":"192.168.2.1"}).status_code,403)
        remote = {"REMOTE_ADDR":"192.168.1.11"}
        self.assertIn(b'class="article-check"',client.get(url,environ_overrides=remote).data)
        for source, status in (("http://example.org",403),(origin,303)):
            self.assertEqual(client.post(url+"/review", environ_overrides=remote,
                                         headers={"Origin":source}, data={"action":"check","checked":"1"}).status_code,status)

    def test_filters(self):
        for gap, code in [("single_brand", "ASC0002"), ("voltage_only", "ASC0001"),
                          ("aftermarket", "AVB0001")]:
            payload = self.client.get("/api/articles", query_string={"gap": gap}).json
            self.assertEqual([a["code"] for a in payload["articles"]], [code])
        self.assertEqual(len(self.client.get("/api/articles?q=12345").json["articles"]), 2)

    def test_wal_review_refreshes_one_article_and_detects_external_edit(self):
        from web import article_list
        with closing(connect(self.path)) as observer, closing(connect(self.path)) as other:
            self.assertEqual(observer.execute("PRAGMA journal_mode").fetchone()[0], "wal")
            client = create_app(self.path, observer=observer).test_client()
            cross = other.execute("SELECT id FROM claim WHERE gs_code='ASC0002'").fetchone()[0]
            def codes():
                return [a["code"] for a in client.get("/api/articles?gap=aftermarket").json["articles"]]

            self.assertEqual(codes(), ["AVB0001"])
            other.execute("BEGIN")
            count = other.execute("SELECT count(*) FROM review").fetchone()[0]
            with patch("web.article_list", wraps=article_list) as listing:
                for status, expected in [("rejected", ["ASC0002", "AVB0001"]), ("needs_review", ["AVB0001"])]:
                    response = client.post("/articles/ASC0002/review?gap=aftermarket",
                                           data=dict(action="aftermarket", claim=cross, status=status),
                                           headers={"Origin": "http://localhost"})
                    self.assertEqual(response.status_code, 303)
                    self.assertEqual(codes(), expected)
                    self.assertEqual(listing.call_args.kwargs["target"], "ASC0002")
                self.assertEqual(other.execute("SELECT count(*) FROM review").fetchone()[0], count)
                other.rollback()
                with other:
                    other.execute("INSERT INTO checked_article VALUES ('AVB0001')")
                self.assertTrue(client.get("/api/articles?gap=aftermarket").json["articles"][0]["checked"])
                self.assertIsNone(listing.call_args.kwargs["target"])

    def test_checked_articles(self):
        def codes(query):
            return [a["code"] for a in self.client.get("/api/articles?" + query).json["articles"]]

        self.assertEqual(codes("checked=1"), [])
        self.assertEqual(self.post(action="check", checked="invalid").status_code, 400)
        self.assertEqual(self.post(action="check", checked="1").status_code, 303)
        self.assertEqual(codes("checked=1"), ["ASC0002"])
        self.assertEqual(codes("checked=0"), ["ASC0001", "AVB0001"])
        self.assertEqual(codes("checked=1&category=ASC&q=12345&gap=single_brand"), ["ASC0002"])
        self.assertEqual(codes("checked=1&category=AVB"), [])
        self.client = create_app(self.path).test_client()
        page = self.client.get("/?checked=1").data
        self.assertIn("1 / 3 · 1 checked".encode(), page)
        self.assertIn("2 / 3 · 0 checked".encode(), self.client.get("/?checked=0").data)
        self.assertIn("3 / 3 · 1 checked".encode(), self.client.get("/").data)
        self.assertIn(b'aria-checked="true"', page)
        self.assertIn(b'class="checked-mark"', page)
        self.assertIn(b'tab=oe&amp;checked=1', page)
        self.assertNotIn(b'href="/assemblies"', page)
        self.assertEqual(self.post(action="check", checked="0").status_code, 303)
        self.assertFalse(self.client.get("/api/articles/ASC0002").json["checked"])
        self.assertEqual(codes("checked=1"), [])

    def test_aftermarket_notes(self):
        def part(code="ASC0002"):
            return self.client.get("/api/articles/" + code).json["aftermarket_cross_references"][0][0]

        cross = part()["id"]
        form = dict(action="aftermarket_notes", claim=cross, tab="aftermarket", notes="Check\n<fit>")
        self.assertEqual(self.post(**dict(form, claim=part("ASC0001")["id"])).status_code, 400)
        self.assertEqual(self.post(**form).status_code, 303)
        self.client = create_app(self.path).test_client()
        self.assertEqual(part()["notes"], form["notes"])
        self.assertEqual(part()["status"], "candidate")
        for suffix in ("?tab=aftermarket", f"?cross={cross}"):
            page = self.client.get("/articles/ASC0002" + suffix)
            self.assertIn(b'Notes for Miessler 123-45', page.data)
            self.assertIn(b'Check\n&lt;fit&gt;</small>', page.data)
        self.assertEqual(self.post(action="aftermarket", claim=cross, status="rejected", note="Reason").status_code, 303)
        self.assertEqual(self.post(**dict(form, notes="Edited")).status_code, 303)
        self.assertEqual(part()["notes"], "Edited")
        self.assertEqual(part()["note"], "Reason")
        self.assertEqual(self.post(**dict(form, notes=" ")).status_code, 303)
        self.assertEqual(part()["notes"], "")
        self.assertEqual(part()["status"], "rejected")

    def test_article_notes(self):
        url = "/articles/ASC0002/review?category=ASC&checked=0"
        data = {"action": "notes", "notes": "Check fitting\n<details>", "tab": "oe"}
        self.assertEqual(self.client.post(url, data=data).status_code, 403)
        page = self.client.post(url, data=data, headers={"Origin": "http://localhost"},
                                follow_redirects=True)
        self.assertEqual(page.request.args.to_dict(), {"tab": "oe", "category": "ASC", "checked": "0"})
        self.assertIn(b"Check fitting\n&lt;details&gt;</textarea>", page.data)
        self.assertIn(b'<b class="match">Notes</b>', page.data)
        self.client = create_app(self.path).test_client()
        self.assertEqual(self.client.get("/api/articles/ASC0002").json["notes"], data["notes"])
        self.assertEqual(self.client.get("/api/articles/ASC0001").json["notes"], "")
        self.post(action="notes", notes="Updated")
        self.assertEqual(self.client.get("/api/articles/ASC0002").json["notes"], "Updated")
        self.assertEqual(self.post(action="notes").status_code, 400)
        self.post(action="notes", notes="  ")
        self.assertEqual(self.client.get("/api/articles/ASC0002").json["notes"], "")
        self.assertNotIn(b'<b class="match">Notes</b>', self.client.get("/").data)

    def test_check_advances_in_filtered_list(self):
        for query in ("", "?checked=1"):
            self.assertIn(b'id="unchecked-only"> Unchecked only', self.client.get("/"+query).data)
        for code, expected in [("ASC0001", b"<h1>ASC0002</h1>"), ("ASC0002", b"No matching articles")]:
            page = self.client.post(f"/articles/{code}/review?checked=0&category=ASC",
                                    data={"action": "check", "checked": "1", "tab": "oe"},
                                    headers={"Origin": "http://localhost", "HX-Request": "true"},
                                    follow_redirects=True)
            self.assertIn(expected, page.data)
            self.assertIn(b'id="unchecked-only" checked> Unchecked only', page.data)
            self.assertIn(b'data-tab="oe"', page.data)
            self.assertEqual(page.request.args["checked"], "0")

    def test_article_counts_with_only_oem_numbers(self):
        with closing(connect(self.path)) as db, db:
            source = add_source(db, "YOUKEY", "example")
            for number in ("123456", "123457", "123458"):
                add_claim(db, "AVB0001", "oe", number, source_id=source, locator=number, raw=number)
        page = self.client.get("/articles/AVB0001").get_data(as_text=True)
        self.assertIn('class="count">0 aftermarket · 3 OEM</small>', page)
        self.assertIn('class="count">2 aftermarket · 0 OEM</small>', page)
        editor = self.client.get("/articles/AVB0001?tab=oe").get_data(as_text=True)
        self.assertEqual(editor.count('<dialog class="editor"'), 1)
        self.assertEqual(editor.count('data-editor='), 4)
        self.assertEqual(editor.count('name="oe_designation"'), 1)
        self.assertNotIn('name="gs_designation"', editor)
        self.assertNotIn('name="fragment"', editor)
        self.assertIn('>Direct</option>', editor)
        self.assertIn('>Part of</option>', editor)
        # Listen for dropdown changes bubbling within the filters form only.
        self.assertIn('change target:select', editor)
        self.assertNotIn('change from:select', editor)

    def test_tabs_and_evidence(self):
        page = self.client.get("/articles/ASC0001?category=ASC&tab=oe")
        self.assertIn(b"/articles/ASC0002?tab=oe&amp;category=ASC", page.data)
        fragment = self.client.get("/articles/ASC0001", headers={"HX-Request": "true"})
        self.assertNotIn(b"<html", fragment.data)
        self.assertIn(b"WABCO", fragment.data)
        self.assertNotIn(b"<test>", fragment.data)
        self.assertEqual(self.client.get("/api/articles/ASC0001").json["code"], "ASC0001")

    def test_read_only_and_missing(self):
        self.assertEqual(self.client.post("/articles/ASC0001").status_code, 405)
        self.assertEqual(self.client.get("/articles/ASC9999").status_code, 404)
        self.assertEqual(self.client.get("/photos/invalid").status_code, 404)
        self.assertIn(b"No matching articles", self.client.get("/?q=absent").data)


    def post(self, **data):
        return self.client.post("/articles/ASC0002/review", data=data,
                                headers={"Origin": "http://localhost"})

    def test_bulk_brand_edits_preserve_sources_and_decisions(self):
        with closing(connect(self.path)) as db, db:
            src = add_source(db, "YOUKEY", "batch")
            for kind in ("oe", "aftermarket"):
                for number in ("8880001", "8880002"):
                    add_claim(db, "ASC0002", kind, number, source_id=src, locator=number, raw=number)
        for kind in ("oe", "aftermarket"):
            with closing(connect(self.path)) as db:
                ids = [r[0] for r in db.execute("SELECT id FROM catalog_claim WHERE kind=? AND value LIKE '888%'", (kind,))]
            self.assertEqual(len(ids), 2)
            self.assertEqual(self.post(action=kind, claim=ids[0], status="confirmed").status_code, 303)
            form = dict(action="brand", kind=kind, label="BMW" if kind=="oe" else "New maker")
            self.assertEqual(self.post(**form, rows=ids+[99999]).status_code, 400)
            self.assertEqual(self.post(**form, rows=ids).status_code, 303)
            page = self.client.get("/articles/ASC0002?tab="+kind).get_data(as_text=True)
            self.assertIn('data-select-all', page)
            for cid in ids:
                self.assertIn(f'name="rows" value="{cid}"', page)
            with closing(connect(self.path)) as db:
                for cid in ids:
                    row = db.execute("SELECT label,status FROM catalog_claim WHERE id=?", (cid,)).fetchone()
                    self.assertEqual(row["label"], form["label"])
                    self.assertEqual(row["status"], "confirmed" if cid==ids[0] else "candidate")
                    self.assertEqual(db.execute("SELECT label FROM claim_value WHERE claim_id=?", (cid,)).fetchone()[0], "")
                    self.assertEqual(db.execute("SELECT count(*) FROM brand_edit WHERE claim_id=?", (cid,)).fetchone()[0], 1)

    def test_brand_rename_merges_existing_and_selected_rows(self):
        for kind, field in (("oe", "original_cross_references"), ("aftermarket", "aftermarket_cross_references")):
            with closing(connect(self.path)) as db, db:
                ids = [add_claim(db, "ASC0002", kind, "37220151015", label=brand,
                                 source_id=add_source(db, "YOUKEY", brand), locator=brand, raw=brand)
                       for brand in ("MERCEDES BENZ", "BMW", "Other")]
            self.assertEqual(self.post(action=kind, claim=ids[0], status="confirmed").status_code, 303)
            if kind == "aftermarket":
                for cid in ids[:2]:
                    self.post(action="aftermarket_notes", claim=cid, notes=str(cid))
            form = dict(action="brand", kind=kind, label="BMW")
            self.assertEqual(self.post(**form, rows=[ids[0], ids[2]]).status_code, 303)
            groups = self.client.get("/api/articles/ASC0002").json[field]
            merged = next(g for g in groups if any(c["id"] == ids[0] for c in g))
            self.assertEqual({c["id"] for c in merged}, set(ids))
            self.assertEqual({c["brand"] for c in merged}, {"BMW"})
            self.assertEqual({c["status"] for c in merged}, {"confirmed", "candidate"})
            if kind == "aftermarket":
                self.assertEqual(merged[0]["notes"], f"{ids[0]}\n\n{ids[1]}")
            page = self.client.get("/articles/ASC0002?tab=" + kind).data
            self.assertEqual(page.count(b'aria-label="Select BMW 37220151015"'), 1)
            if kind == "oe":
                row = page.split(b'aria-label="Select BMW 37220151015"')[1].split(b"</tr>")[0]
                for marker in (b'class="factory-badge"', b'class="pencil"', b'class="badge confirmed"',
                               b'<strong>YOUKEY</strong>', b'class="review"'):
                    self.assertEqual(row.count(marker), 1, marker)
                self.assertNotIn(b'aria-label="Approve ', row)
                self.assertEqual(self.post(action="oe", claim=ids[0], status="needs_review").status_code, 303)
                self.assertEqual(self.post(action="save", kind="oe", old=ids[0], label="MINI",
                                           value="37220151015").status_code, 303)
                groups = self.client.get("/api/articles/ASC0002").json[field]
                merged = next(g for g in groups if any(c["id"] == ids[0] for c in g))
                self.assertEqual({c["id"] for c in merged}, set(ids))
                self.assertEqual({(c["brand"], c["status"]) for c in merged}, {("MINI", "needs_review")})

    def test_delete_unparsed_oe(self):
        with closing(connect(self.path)) as db, db:
            source = add_source(db, "YOUKEY", "file")
            def add(code, kind, value):
                return add_claim(db, code, kind, value, source_id=source, locator="29", raw=value)
            fragment = add("ASC0002", "oe_text", "Fit pump# 123")
            other = add("ASC0001", "oe_text", "B")
            number = add("ASC0002", "oe", "12345678")
        page = self.client.get("/articles/ASC0002?tab=oe").data
        self.assertEqual(page.count(b'value="delete_oe_text"'), 1)
        for invalid in (other, number):
            self.assertEqual(self.post(action="delete_oe_text", claim=invalid).status_code, 400)
        response = self.post(action="delete_oe_text", claim=fragment)
        self.assertEqual(response.status_code, 303)
        self.assertIn("tab=oe", response.location)
        self.assertNotIn(b'Unparsed', self.client.get(response.location).data)
        groups = self.client.get("/api/articles/ASC0002").json["original_cross_references"]
        self.assertEqual([c["id"] for group in groups for c in group], [number])
        with closing(connect(self.path)) as db:
            self.assertIsNotNone(db.execute("SELECT 1 FROM evidence WHERE claim_id=?", (fragment,)).fetchone())

    def test_shared_oe_brands(self):
        def options():
            page = self.client.get("/articles/ASC0001?tab=oe", headers={"HX-Request": "true"})
            self.assertNotIn(b'list="oe-brands"', page.data)
            self.assertIn(b'class="brand-matches" hidden', page.data)
            return json.loads(page.get_data(as_text=True).split("data-brands='")[1].split("'")[0])

        self.assertIn("VAG", options())
        self.assertIn("TOYOTA", options())
        self.assertIn("GENERAL MOTORS", options())
        for number, name in [("111", " New   Make "), ("222", "new make"), ("333", "toyota"), ("444", "")]:
            self.assertEqual(self.post(action="save", kind="oe", value=number, label=name).status_code, 303)
        self.assertEqual(self.post(action="save", kind="oe", value="1,2", label="Invalid").status_code, 400)
        self.client = create_app(self.path).test_client()
        brands = options()
        self.assertEqual([name.lower() for name in brands].count("new make"), 1)
        self.assertNotIn("Invalid", brands)
        self.assertNotIn("", brands)
        with closing(connect(self.path)) as db:
            rows = db.execute("SELECT brand FROM original_cross_reference ORDER BY number")
            self.assertEqual([r[0] for r in rows], ["New Make", "New Make", "TOYOTA", ""])

    def test_brand_factory_oe_with_duplicate_spellings(self):
        with closing(connect(self.path)) as db, db:
            source = add_source(db, "YOUKEY", "file")
            first, second = [add_claim(db, "ASC0002", "oe", n, source_id=source,
                                       locator=n, raw=n) for n in ("558103M000", "55810-3M000")]
        form = dict(action="save", kind="oe", value="558103M000", label="KIA")
        self.assertEqual(self.post(**form).status_code, 409)
        self.assertEqual(self.post(**form, old=first).status_code, 303)
        self.assertEqual(self.post(**dict(form, old=second, value="55810-3M000")).status_code, 303)
        groups = self.client.get("/api/articles/ASC0002").json["original_cross_references"]
        merged = next(g for g in groups if any(c["id"] == second for c in g))
        self.assertEqual({c["number"] for c in merged}, {"558103M000", "55810-3M000"})

        def rows():
            groups = self.client.get("/api/articles/ASC0002").json["original_cross_references"]
            return {c["number"]: c for group in groups for c in group}

        edited = rows()["558103M000"]
        self.assertEqual(edited["brand"], "KIA")
        self.assertEqual(self.post(action="oe", claim=edited["id"], status="rejected",
                                   note="Duplicate").status_code, 303)
        self.assertEqual(self.post(**dict(form, old=second, value="55810-3M000")).status_code, 303)
        saved = rows()
        self.assertEqual(saved["55810-3M000"]["brand"], "KIA")
        self.assertEqual(saved["558103M000"]["status"], "rejected")
        self.assertEqual(saved["558103M000"]["id"], edited["id"])

    def test_adding_oe_brand_keeps_review_and_annotation(self):
        def current(number):
            groups = self.client.get("/api/articles/ASC0002").json["original_cross_references"]
            return next(c for group in groups for c in group if c["number"] == number)

        for number, status in [("1111111", "confirmed"), ("2222222", "rejected")]:
            with closing(connect(self.path)) as db, db:
                claim = add_claim(db, "ASC0002", "oe", number, source_id=add_source(db, "YOUKEY", "file"),
                                  locator=number, raw=number)
            form = dict(action="save", kind="oe", old=claim, value=number)
            self.assertEqual(self.post(**form, oe_designation="Spring", note="Fitment").status_code, 303)
            self.assertEqual(self.post(action="oe", claim=claim, status=status, note="Reviewed").status_code, 303)
            before = current(number)
            self.assertEqual(self.post(**form, label="BMW").status_code, 303)
            after = current(number)
            self.assertEqual(after["brand"], "BMW")
            self.assertEqual(after["status"], status)
            for key in ("note", "reviewer", "reviewed_at"):
                self.assertEqual(after[key], before[key])
            self.assertEqual(after["annotation"], dict(before["annotation"], claim_id=after["id"]))

        self.assertEqual(self.post(action="save", kind="oe", old=after["id"],
                                   value="3333333", label="BMW").status_code, 303)
        self.assertEqual(current("3333333")["status"], "needs_review")

    def test_oe_annotations_are_independent_of_review(self):
        number = "4F0616005F"
        with closing(connect(self.path)) as db, db:
            claim = add_claim(db, "ASC0002", "oe", number, source_id=add_source(db, "YOUKEY", "file"),
                              locator="row", raw=number)
        url = "/articles/ASC0002?tab=oe"
        form = dict(action="save", kind="oe", old=claim, value=number, label="",
                    oe_designation="насос", scope="fits_assembly",
                    note="Проверить <тип>")
        self.assertEqual(self.post(**form).status_code, 303)
        page = self.client.get(url).get_data(as_text=True)
        for text in ('aria-label="Edit 4F0616005F"', "<small>насос</small>",
                     "Проверить &lt;тип&gt;", "<small>Part of</small>"):
            self.assertIn(text, page)
        def current():
            return self.client.get("/api/articles/ASC0002").json["original_cross_references"][0][0]
        self.assertEqual(current()["status"], "candidate")
        self.assertEqual(self.post(action="oe", claim=claim, status="confirmed").status_code, 303)
        self.assertEqual(self.post(**dict(form, scope="whole")).status_code, 400)
        self.assertEqual(current()["annotation"]["note"], form["note"])
        self.assertEqual(self.post(**dict(form, scope="direct_replacement", note="Обновлено")).status_code, 303)
        self.assertIn("<small>Direct</small>", self.client.get(url).get_data(as_text=True))
        self.assertEqual(current()["status"], "confirmed")
        self.assertEqual(current()["id"], claim)
        self.assertEqual(self.post(action="save", kind="oe", old=claim, value=number,
                                   oe_designation="").status_code, 303)
        self.assertNotIn("annotation", current())

    def test_oe_decision_notes_and_rejected_order(self):
        with closing(connect(self.path)) as db, db:
            ids = [add_claim(db, "ASC0002", "oe", n, source_id=add_source(db, "YOUKEY", "file"),
                             locator=n, raw=n) for n in ("11111", "22222", "33333")]
        def page():
            return self.client.get("/articles/ASC0002?tab=oe").get_data(as_text=True)
        self.assertIn('aria-label="Reject 11111"', page())
        for claim, status, note in zip(ids, ("rejected", "confirmed", "rejected"),
                                       ("Неверно <OE>", "Проверено", "")):
            self.assertEqual(self.post(action="oe", claim=claim, status=status, note=note).status_code, 303)
        html = page().split("<tbody>")[1].split("</tbody>")[0]
        self.assertLess(html.index("22222"), html.index("11111"))
        self.assertEqual(html.count('data-status="rejected"'), 2)
        self.assertEqual(html.count('class="factory-badge" title="YOUKEY"'), 3)
        self.assertIn('data-status="confirmed"', html)
        self.assertIn("Неверно &lt;OE&gt;", html)
        self.assertIn("Проверено", html)
        self.assertIn('aria-label="Reopen 11111"', html)
        self.assertEqual(self.post(action="oe", claim=ids[0], status="needs_review").status_code, 303)
        self.assertIn('aria-label="Approve 11111"', page())
        with closing(connect(self.path)) as db:
            notes = db.execute("SELECT note FROM review WHERE claim_id=? ORDER BY id", (ids[0],))
            self.assertEqual([r[0] for r in notes], ["Неверно <OE>", ""])

    def test_aftermarket_review_notes_and_reopen(self):
        url = "/articles/ASC0002"
        def cross_id(code):
            return self.client.get("/api/articles/" + code).json["aftermarket_cross_references"][0][0]["id"]

        cross = cross_id("ASC0002")
        page = self.client.get(url).get_data(as_text=True)
        self.assertIn('data-review="Miessler 123-45"', page)
        self.assertIn('name="action" value="aftermarket"', page)
        self.assertIn('name="note"', page)
        for action, claim, status, note in [
            ("aftermarket", cross_id("ASC0001"), "confirmed", ""),
            ("oe", cross, "confirmed", ""),
            ("aftermarket", cross, "candidate", ""),
            ("aftermarket", cross, "confirmed", "x" * 4001),
        ]:
            self.assertEqual(self.post(action=action, claim=claim, status=status, note=note).status_code, 400)

        def review(status, note=""):
            response = self.post(action="aftermarket", claim=cross, status=status, note=note)
            self.assertEqual(response.status_code, 303)
            self.assertEqual(response.location, url + "?tab=aftermarket")
            return self.client.get(response.location, headers={"HX-Request": "true"}).get_data(as_text=True)

        comparison_url = f"{url}?tab=oe&cross={cross}"
        comparison = self.client.get(comparison_url).get_data(as_text=True)
        self.assertIn('type="button" value="rejected" data-review="Miessler 123-45"', comparison)
        dialog = comparison.split('class="editor review-dialog"')[1].split('</dialog>')[0]
        self.assertIn('name="action" value="aftermarket"', dialog)
        self.assertIn('textarea name="note"', dialog)
        rejected = review("rejected", " Wrong <part> ")
        self.assertNotIn("Reject match</button>", self.client.get(comparison_url).get_data(as_text=True))
        self.assertIn("Wrong &lt;part&gt;", rejected)
        self.assertIn('data-status="rejected"', rejected)
        self.assertIn('aria-label="Reopen Miessler 123-45"', rejected)
        self.assertEqual(self.post(action="match", claim=cross).status_code, 400)
        self.assertIn('aria-label="Approve Miessler 123-45"', review("needs_review"))
        approved = review("confirmed", "Fits")
        self.assertIn('data-status="confirmed"', approved)
        self.assertIn("Fits", approved)
        self.assertEqual(self.client.get("/api/articles/ASC0002").json["original_cross_references"], [])
        with closing(connect(self.path)) as db:
            notes = db.execute("SELECT note FROM review WHERE claim_id=? ORDER BY id", (cross,))
            self.assertEqual([r[0] for r in notes], ["Wrong <part>", "", "Fits"])

    def test_standardized_review_keeps_supplier_evidence(self):
        from catalog import encode
        from web import article_detail
        from workflow import comparison
        with closing(connect(self.path)) as db, db:
            cross = db.execute("SELECT id FROM claim WHERE gs_code='ASC0002'").fetchone()[0]
            numbers = {"AUDI (FAW)": ["4n0 616 013a"], "VW": ["4N0616013A"],
                       "Hyundai": ["05582-02j00"], "KIA": ["0558202J00"],
                       "BMW": ["0558202J00"], "LandRover": ["lr.001"]}
            db.execute("UPDATE evidence SET raw=? WHERE claim_id=?", (encode({"oe_numbers": numbers}), cross))
            offers = comparison(article_detail(db, "ASC0002"), cross)["offers"]
        self.assertEqual(len(offers), 4)
        url = f"/articles/ASC0002?cross={cross}"
        page = self.client.get(url).get_data(as_text=True)
        self.assertIn("VAG <b>4N0616013A</b>", page)
        self.assertIn("HYUNDAI/KIA <b>0558202J00</b>", page)
        self.assertIn("Supplier: AUDI (FAW) / VW 4n0 616 013a", page)
        self.assertEqual(self.post(action="match", claim=cross, oe=list(offers)).status_code, 303)
        groups = self.client.get("/api/articles/ASC0002").json["original_cross_references"]
        saved = {(c["brand"], c["number"]): c for group in groups for c in group}
        self.assertEqual(set(saved), {("VAG", "4N0616013A"), ("HYUNDAI/KIA", "0558202J00"),
                                      ("BMW", "0558202J00"), ("LAND ROVER", "LR001")})
        raw = saved["VAG", "4N0616013A"]["added_from"][0]
        self.assertEqual(raw["brands"], ["AUDI (FAW)", "VW"])
        self.assertEqual(raw["number"], "4n0 616 013a")
        self.assertNotIn(b'name="oe"', self.client.get(url).data)

    def test_scoped_comparison_and_independent_reviews(self):
        with closing(connect(self.path)) as db, db:
            cross = db.execute("SELECT id FROM claim WHERE gs_code='ASC0002'").fetchone()[0]
            from catalog import encode
            db.execute("UPDATE evidence SET raw=? WHERE claim_id=?",
                       (encode({"oe_numbers":{"AUDI":["100200", "100-200", "300-400"],"VAG":["100200"]}}), cross))
            for origin, value, qualifiers in [("YOUKEY", "Factory weight", {}),
                    ("Miessler Automotive catalog", "Product weight", {"catalogue_article":"Miessler 123-45"}),
                    ("Arnott catalog", "Other weight", {"catalogue_article":"Arnott 55"})]:
                add_claim(db, "ASC0002", "technical", value, label="Weight", source_id=add_source(db, origin, "file"),
                          locator="test", qualifiers=qualifiers, raw=value)
        from web import article_detail
        from workflow import comparison
        with closing(connect(self.path)) as db:
            offers = comparison(article_detail(db, "ASC0002"), cross)["offers"]
        self.assertEqual(len(offers), 2)
        self.assertEqual([o["number"] for o in offers.values()], ["100-200", "300-400"])
        url = "/api/articles/ASC0002"
        initial = self.client.get(url).json
        self.assertEqual([x["value"] for x in initial["tech_info"]], ["Factory weight"])
        self.assertFalse(initial["original_cross_references"])
        html = self.client.get(f"/articles/ASC0002?cross={cross}").data
        self.assertIn(b"Product weight", html)
        self.assertNotIn(b"Other weight", html)
        self.assertIn(b'<input type="checkbox" checked> Select all', html)
        for token in offers:
            self.assertIn(f'name="oe" value="{token}" checked'.encode(), html)
        self.assertEqual(self.post(action="match", claim=cross, oe=["invalid"]).status_code, 400)
        self.assertEqual(self.post(action="match", claim=cross, oe=list(offers)).status_code, 303)
        result = self.client.get(url).json
        self.assertEqual(result["aftermarket_cross_references"][0][0]["status"], "confirmed")
        oe = result["original_cross_references"]
        self.assertEqual([g[0]["status"] for g in oe], ["needs_review", "needs_review"])
        self.assertEqual(oe[0][0]["evidence"][0]["raw"]["article"], "Miessler 123-45")
        self.assertEqual(self.post(action="oe", claim=oe[0][0]["id"], status="confirmed").status_code, 303)
        self.post(action="match", claim=cross, oe=list(offers))
        after = self.client.get(url).json["original_cross_references"]
        self.assertEqual([g[0]["status"] for g in after], ["confirmed", "needs_review"])
        self.assertEqual(len(after[0][0]["evidence"]), 1)
        self.assertNotIn(b'name="oe"', self.client.get(f"/articles/ASC0002?cross={cross}").data)
        self.assertEqual(self.post(action="oe", claim=oe[1][0]["id"], status="rejected").status_code, 303)
        page = self.client.get(f"/articles/ASC0002?cross={cross}").get_data(as_text=True)
        offers_html = page.split('<div class="offers">')[1].split('</form>')[0]
        self.assertIn('100-200</b>', offers_html)
        self.assertIn('class="badge confirmed">Approved', offers_html)
        self.assertIn('300-400</b>', offers_html)
        self.assertIn('class="badge rejected">Rejected', offers_html)
        self.assertNotIn('name="oe"', offers_html)
        self.assertNotIn('class="select-all-oes"', page)
        self.assertEqual(self.post(action="match", claim=cross, oe=list(offers)[1]).status_code, 400)

    def test_last_aftermarket_source_removed_and_restored(self):
        from catalog import encode
        from web import article_detail
        from workflow import comparison
        with closing(connect(self.path)) as db, db:
            cross = db.execute("SELECT id FROM claim WHERE gs_code='ASC0002'").fetchone()[0]
            db.execute("UPDATE evidence SET raw=? WHERE claim_id=?",
                       (encode({"oe_numbers":{"AUDI":["111-111", "222222", "333333"]}}), cross))
            second = add_claim(db, "ASC0002", "aftermarket", "Other", label="AIC",
                               source_id=add_source(db, "AIC catalog", "other"), locator="row",
                               raw={"oe_numbers":{"VW":["333333"]}})
            offers = comparison(article_detail(db, "ASC0002"), cross)["offers"]

        def oes():
            groups = self.client.get("/api/articles/ASC0002").json["original_cross_references"]
            return {c["search_key"]: c for group in groups for c in group}

        def search():
            return self.client.get("/api/articles?q=111111").json["articles"]

        self.assertEqual(self.post(action="match", claim=cross, oe=list(offers)).status_code, 303)
        self.post(action="aftermarket", claim=second, status="confirmed")
        self.post(action="save", kind="oe", old=oes()["111111"]["id"], label="VAG", value="111 111")
        self.post(action="save", kind="oe", label="BMW", value="444444")
        self.post(action="oe", claim=oes()["222222"]["id"], status="confirmed")
        self.assertTrue(search())
        self.post(action="aftermarket", claim=cross, status="rejected")
        remaining = oes()
        self.assertEqual(set(remaining), {"222222", "333333", "444444"})
        self.assertFalse(search())
        self.assertEqual(remaining["222222"]["status"], "confirmed")
        self.assertTrue(remaining["222222"]["missing_source"])
        self.assertEqual(remaining["222222"]["added_from"], [])
        self.assertEqual(remaining["333333"]["added_from"], [])
        self.assertEqual([x["cross_id"] for x in remaining["333333"]["cross_sources"]], [second])
        page = self.client.get("/articles/ASC0002?tab=oe").get_data(as_text=True)
        self.assertEqual(page.count("⚠ No active source"), 1)
        self.post(action="aftermarket", claim=second, status="rejected")
        self.assertNotIn("333333", oes())
        self.post(action="aftermarket", claim=cross, status="needs_review")
        self.assertEqual(self.post(action="match", claim=cross, oe=list(offers)[:1]).status_code, 303)
        self.assertFalse(oes()["222222"].get("missing_source"))
        self.assertEqual(oes()["111111"]["number"], "111 111")
        self.assertEqual(search()[0]["oe_count"], 4)

    def test_manual_aftermarket_listing(self):
        url = "/articles/ASC0002?tab=aftermarket"
        self.assertIn(b"+ Add aftermarket article", self.client.get(url).data)
        response = self.post(action="add_aftermarket", label="wabco", value="415 403 903 2",
                             note="Replacement kit")
        self.assertEqual(response.status_code, 303)
        self.assertIn("tab=aftermarket", response.location)
        self.assertIn(b"Replacement kit", self.client.get(response.location).data)
        data = self.client.get("/api/articles/ASC0002").json
        self.assertFalse(data["original_cross_references"])
        cross, = [c for group in data["aftermarket_cross_references"] for c in group
                  if c["brand"] == "WABCO"]
        self.assertEqual((cross["number"], cross["status"]), ("415 403 903 2", "confirmed"))
        self.assertEqual(cross["evidence"][0]["origin"], "GS edit")
        self.assertFalse(cross["archived"])
        self.assertEqual(self.post(action="add_aftermarket", label="WABCO", value="4154039032").status_code, 409)
        self.assertEqual(self.post(action="add_aftermarket", label="Miessler", value="12345").status_code, 409)
        self.assertEqual(self.post(action="add_aftermarket", label="New Brand", value="12345",
                                   status="needs_review").status_code, 303)
        self.assertIn(b"New Brand", self.client.get(url).data)
        self.assertEqual(self.post(action="aftermarket", claim=cross["id"], status="rejected").status_code, 303)

    def test_manual_aftermarket_invalid_input(self):
        for label, value in [("", "123"), ("Brand", " - "), ("Brand", "1, 2"), ("Brand", "1\n2")]:
            with self.subTest(label=label, value=value):
                self.assertEqual(self.post(action="add_aftermarket", label=label, value=value).status_code, 400)

    def test_manual_edit_history_and_origin(self):
        self.assertEqual(self.client.post("/articles/ASC0002/review").status_code, 403)
        self.post(action="save", kind="application", label="Model", value="Old")
        old = self.client.get("/api/articles/ASC0002").json["applications"][0]["id"]
        self.post(action="save", kind="application", label="Model", value="New", old=old)
        rows = self.client.get("/api/articles/ASC0002").json["applications"]
        self.assertEqual([row["value"] for row in rows], ["New"])
        self.assertEqual(rows[0]["evidence"][0]["raw"]["previous"], "Old")
        self.assertEqual(self.post(action="save", kind="application", label="Model",
                                   value="Stale", old=old).status_code, 409)

    def test_assembly_routing_and_reopen(self):
        import assemblies
        with closing(connect(self.path)) as db, db:
            assemblies.initialize(db)
            for code, origin in [("AVB0001", "YOUKEY"), ("ASC0001", "Voltage catalog")]:
                source = add_source(db, origin, "example")
                add_claim(db, code, "oe", "37206875176", source_id=source, locator="test", raw="BMW")
            add_claim(db, "ASC0001", "technical", "WDB1022", label="Voltage component",
                      source_id=source, locator="part", raw={}, qualifiers={"parent_variant":"BMW 37206875176"})
            add_claim(db, "AVB0001", "identifier", "wdb1022", label="Вольтаж (order field)",
                      source_id=add_source(db, "Factory order", "order"), locator="order", raw={})
            self.assertEqual(assemblies.refresh(db), 1)
            pair, = assemblies.links(db)
            self.assertEqual(pair["parts"], {"WDB1022":["BMW 37206875176"]})
            self.assertEqual(pair["status"], "pending")
        endpoint = "/articles/AVB0001/review"
        headers = {"Origin":"http://localhost"}
        form = dict(action="assembly", parent="ASC0001", child="AVB0001", status="confirmed")
        self.assertEqual(self.client.post(endpoint, headers=headers, data=dict(form, numbers="fake")).status_code, 400)
        form["numbers"] = "37206875176"
        self.assertEqual(self.client.post(endpoint, headers=headers, data=form).status_code, 303)
        with closing(connect(self.path)) as db, db:
            row = db.execute("SELECT id,status FROM catalog_claim WHERE gs_code='AVB0001' AND kind='oe'").fetchone()
            self.assertEqual(row["status"], "confirmed")
            cid = row["id"]
            self.assertEqual(db.execute("SELECT scope FROM oe_annotation WHERE claim_id=?", (cid,)).fetchone()[0], "fits_assembly")
            db.execute("INSERT INTO review(claim_id,status,reviewer,note) VALUES (?,'needs_review','test','legacy')", (cid,))
        for action in ("brand", "approve_linked"):
            response = self.client.post(endpoint+"?oe_view=assembly_oe", headers=headers,
                                        data=dict(action=action, rows=[cid], kind="oe", label="BMW"))
            self.assertEqual(response.status_code, 303)
            self.assertIn("tab=assembly_oe", response.location)
        with closing(connect(self.path)) as db, db:
            self.assertEqual(tuple(db.execute("SELECT label,status FROM catalog_claim WHERE id=?", (cid,)).fetchone()), ("BMW","confirmed"))
            assemblies.refresh(db)
            self.assertEqual(assemblies.links(db)[0]["status"], "confirmed")
        def oe(code):
            return self.client.get("/api/articles/"+code).json["original_cross_references"]
        self.assertFalse(oe("AVB0001"))
        self.assertEqual(oe("ASC0001")[0][0]["number"], "37206875176")
        self.assertEqual([a["code"] for a in self.client.get("/api/articles?q=37206875176").json["articles"]],
                         ["ASC0001","AVB0001"])
        self.assertIn(b"WDB1022", self.client.get("/assemblies").data)
        self.client.post(endpoint, headers=headers, data=dict(form, status="pending"))
        self.assertTrue(oe("AVB0001"))
        self.assertFalse(oe("ASC0001"))

    def test_manual_links_from_either_side_survive_refresh_without_routing(self):
        import assemblies
        with closing(connect(self.path)) as db, db:
            db.executemany("INSERT INTO article VALUES (?,?,?)",
                           [("SHA2001","Springs",4), ("SHS2001","Struts",5)])

        def add(code, other, status="pending"):
            return self.client.post(f"/articles/{code}/review", headers={"Origin":"http://localhost"},
                                    data=dict(action="add_assembly", other=other, status=status,
                                              note="Diagram 21"))

        for invalid in ("ASC0002", "AVB9999", "SHA2001"):
            self.assertEqual(add("ASC0001", invalid).status_code, 400)
        self.assertEqual(add("ASC0001", "AVB0001", "rejected").status_code, 400)
        for parent, child, start, other, status in [
                ("ASC0001","AVB0001","ASC0001","AVB0001","pending"),
                ("ASC0002","AVB0001","AVB0001","ASC0002","confirmed"),
                ("SHS2001","SHA2001","SHA2001","SHS2001","confirmed")]:
            page = self.client.get(f"/articles/{start}?tab=assemblies").get_data(as_text=True)
            self.assertIn(f'<option value="{other}">', page)
            self.assertIn('placeholder="Search ' + ('component' if start == parent else 'parent assembly')
                          + ' by GS code or vehicle"', page)
            response = add(start, other, status)
            self.assertEqual(response.status_code, 303)
            self.assertIn("tab=assemblies", response.location)
            self.assertEqual(add(other, start).status_code, 400)
            with closing(connect(self.path)) as db, db:
                assemblies.refresh(db)
                self.assertFalse(assemblies.routes(db))
                pair, = assemblies.links(db, parent)
                self.assertEqual((pair["child"], pair["status"]), (child, status))
            for code in (parent, child):
                page = self.client.get(f"/articles/{code}?tab=assemblies").get_data(as_text=True)
                self.assertIn(f'id="{parent}-{child}"', page)
                self.assertIn("Manual link", page)
                self.assertIn("Diagram 21", page)

    def test_air_spring_routes_only_shared_assembly_numbers(self):
        import assemblies
        with closing(connect(self.path)) as db, db:
            for code in ("SHA2001", "SHS2001"):
                db.execute("INSERT INTO article VALUES (?,?,?)", (code, code[:3], 4 if code.startswith("SHA") else 5))
            def oe(code, n):
                return add_claim(db, code, "oe", n, source_id=add_source(db,"YOUKEY","file"),
                                 locator=code, raw=n)
            shared, missing = "37106877559", "37106877553"
            oe("SHS2001", shared)
            ids = [oe("SHA2001", n) for n in (shared, missing)]
            self.assertEqual(assemblies.refresh(db), 0)
        url = "/articles/SHA2001"
        def post(**form):
            return self.client.post(url+"/review", headers={"Origin":"http://localhost"}, data=form)
        for cid in ids:
            self.assertEqual(post(action="oe", claim=cid, status="assembly").status_code, 303)
        form = dict(action="assembly", parent="SHS2001", child="SHA2001", status="confirmed")
        self.assertEqual(post(numbers=missing, **form).status_code, 400)
        self.assertEqual(post(numbers=shared, **form).status_code, 303)
        with closing(connect(self.path)) as db, db:
            assemblies.refresh(db)
            self.assertEqual(assemblies.routes(db), {("SHA2001", shared, "SHS2001")})
        self.assertIn(b"Parent struts", self.client.get(url+"?tab=assemblies").data)
        for tab, expected in (("assembly_oe", shared), ("assembly_waiting", missing)):
            body = self.client.get(url+"?tab="+tab).data.split(b"<tbody>")[1].split(b"</tbody>")[0]
            self.assertIn(expected.encode(), body)
        visible = self.client.get("/api/articles/SHA2001").json["original_cross_references"]
        self.assertEqual([r["number"] for r, in visible], [missing])

        # An explicit assignment can extend a confirmed pair even without prior overlap.
        waiting = self.client.get(url+"?tab=assembly_waiting").data
        self.assertIn(b'Parent assembly for 37106877553', waiting)
        self.assertIn(b'<option value="SHS2001">', waiting)
        assign = dict(action="assign_oe", claim=ids[1])
        self.assertEqual(post(parent="SHS2002", **assign).status_code, 409)
        self.assertEqual(post(parent="SHS2001", **assign).status_code, 303)
        self.assertEqual(post(parent="SHS2001", **assign).status_code, 409)
        with closing(connect(self.path)) as db, db:
            assemblies.refresh(db)
            self.assertEqual(assemblies.routes(db), {("SHA2001", n, "SHS2001") for n in (shared, missing)})
        self.assertEqual(self.client.get("/api/articles/SHA2001").json["original_cross_references"], [])
        groups = self.client.get("/api/articles/SHS2001").json["original_cross_references"]
        self.assertEqual([c["status"] for group in groups for c in group if c["number"] == missing],
                         ["confirmed"])

    def test_voltage_order_match_survives_without_oe_overlap(self):
        import matching
        with closing(connect(self.path)) as db, db:
            matching.initialize(db)
            source = add_source(db, "Voltage catalog", "listing")
            add_claim(db, "ASC0001", "identifier", "WAB1000", label="Вольтаж (order field)",
                      source_id=add_source(db, "Factory order", "order"), locator="G1", raw="WAB1000")
            ids = []
            for listing in ("WAB1000", "WAB1001"):
                cid = add_claim(db, "ASC0001", "aftermarket", listing, label="KRAUF",
                                source_id=source, locator="item", raw={"voltage_article":listing})
                db.execute("INSERT INTO aftermarket_oe VALUES (?, '1234567','1234567',?,'OE',0)", (cid, source))
                ids.append(cid)
            self.assertEqual(matching.archived_ids(db), {ids[1]})
        groups = self.client.get("/api/articles/ASC0001").json["aftermarket_cross_references"]
        self.assertEqual({c["id"] for group in groups for c in group if c["archived"]}, {ids[1]})

    def test_air_spring_assembly_button(self):
        with closing(connect(self.path)) as db, db:
            db.execute("INSERT INTO article VALUES ('SHA2001','Air springs',4)")
            cid = add_claim(db, "SHA2001", "oe", "12345678901", source_id=add_source(db,"YOUKEY","file"),
                            locator="spring", raw="12345678901")
        url = "/articles/SHA2001"
        def table(tab):
            return self.client.get(url+"?tab="+tab).data.split(b"<tbody>")[1].split(b"</tbody>")[0]
        self.assertIn(b'value="assembly"', table("oe"))
        for status in ("assembly", "needs_review", "confirmed"):
            result = self.client.post(url+"/review",headers={"Origin":"http://localhost"},
                                      data=dict(action="oe",claim=cid,status=status))
            self.assertEqual(result.status_code,303)
            direct = status == "confirmed"
            self.assertEqual(b"12345678901" in table("oe"), direct)
            self.assertEqual(b"12345678901" in table("assembly_waiting"), not direct)
            rows = self.client.get("/api/articles?gap=assembly_waiting").json["articles"]
            self.assertEqual("SHA2001" in [a["code"] for a in rows], not direct)

    def test_bulk_assign_to_existing_parent(self):
        import assemblies
        url = "/articles/SHA2001"
        numbers = ["37106877551", "37106877552", "37106877553"]
        with closing(connect(self.path)) as db, db:
            for code in ("SHA2001", "SHS2001", "SHS2002"):
                db.execute("INSERT INTO article VALUES (?,?,?)", (code, code[:3], 4 if code.startswith("SHA") else 5))
            src = add_source(db, "YOUKEY", "batch")
            ids = [add_claim(db, "SHA2001", "oe", n, source_id=src, locator=n, raw=n) for n in numbers]
            for parent in ("SHS2001", "SHS2002"):
                assemblies.add_manual(db, "SHA2001", parent, "confirmed")
            rejected = add_claim(db, "SHS2002", "oe", numbers[1], source_id=src, locator="old", raw=numbers[1])
            db.execute("INSERT INTO review(claim_id,status,reviewer,note) VALUES (?,'rejected','test','')", (rejected,))

        def submit(rows, parent="SHS2001", status="assign_oe", view="assembly_waiting"):
            return self.client.post(url+"/review?oe_view="+view, headers={"Origin":"http://localhost"},
                                    data=dict(action="bulk_review", kind="oe", status=status, rows=rows, parent=parent))

        self.assertEqual(submit(ids, status="assembly", view="oe").status_code, 303)
        self.assertEqual(submit(ids[2:], status="needs_review").status_code, 303)
        dialog = self.client.get(url+"?tab=assembly_waiting").data.split(b'id="bulk"')[1].split(b"</form>")[0]
        self.assertIn(b"Link to existing assembly", dialog)
        self.assertIn(b'value="SHS2001"', dialog)
        self.assertEqual(submit(ids).status_code, 409)
        self.assertEqual(submit(ids[:2], "SHS2002").status_code, 409)
        with closing(connect(self.path)) as db:
            self.assertFalse(assemblies.routes(db))
            self.assertEqual(db.execute("SELECT count(*) FROM claim WHERE gs_code LIKE 'SHS%'").fetchone()[0], 1)
        response = submit(ids[:2])
        self.assertEqual(response.status_code, 303)
        self.assertIn("tab=assembly_waiting", response.location)
        self.assertEqual(submit(ids[:2]).status_code, 409)
        with closing(connect(self.path)) as db:
            self.assertEqual(assemblies.routes(db), {("SHA2001", n, "SHS2001") for n in numbers[:2]})
            self.assertEqual(db.execute("SELECT status FROM catalog_claim WHERE id=?", (ids[2],)).fetchone()[0],
                             "needs_review")

    def test_bulk_assembly_review_and_return(self):
        import assemblies
        numbers = ["37206875176", "37206789938", "37206799419"]
        with closing(connect(self.path)) as db, db:
            assemblies.initialize(db)
            src = add_source(db, "YOUKEY", "batch")
            ids = []
            for n in numbers:
                add_claim(db, "ASC0001", "oe", n, source_id=src, locator=n, raw=n)
                ids.append(add_claim(db, "AVB0001", "oe", n, source_id=src, locator=n, raw=n))
            assemblies.refresh(db)
            assemblies.review(db, "ASC0001", "AVB0001", "confirmed", [])

        def apply(view, status, rows, expected=303):
            res = self.client.post("/articles/AVB0001/review?oe_view="+view,
                                   headers={"Origin":"http://localhost"},
                                   data=dict(action="bulk_review", kind="oe", status=status, rows=rows))
            self.assertEqual(res.status_code, expected)

        def linked():
            with closing(connect(self.path)) as db:
                return {n for _, n, _ in assemblies.routes(db)}

        apply("oe", "assembly", ids)
        self.assertEqual(linked(), set(numbers))
        apply("assembly_oe", "needs_review", ids[:2])
        self.assertEqual(linked(), {numbers[2]})
        apply("assembly_oe", "rejected", ids, 409)
        self.assertEqual(linked(), {numbers[2]})
        apply("assembly_waiting", "assembly", ids[:2])
        self.assertEqual(linked(), set(numbers))
        apply("assembly_oe", "rejected", ids[:1])
        apply("assembly_oe", "return_direct", ids[1:2])
        self.assertEqual(linked(), {numbers[2]})
        with closing(connect(self.path)) as db:
            for cid, status, scope in zip(ids, ["rejected","needs_review","confirmed"],
                                          ["fits_assembly","direct_replacement","fits_assembly"]):
                row = db.execute("SELECT status,scope FROM catalog_claim JOIN oe_annotation ON claim_id=id WHERE id=?", (cid,))
                self.assertEqual(tuple(row.fetchone()), (status,scope))
        apply("assembly_waiting", "needs_review", ids[:1])
        apply("assembly_waiting", "assembly", ids[:1])
        self.assertEqual(linked(), {numbers[0], numbers[2]})

    def test_pending_assembly_oe_has_separate_review_table(self):
        url = "/articles/AVB0001"
        def submit(**data):
            return self.client.post(url + "/review?oe_view=assembly_waiting",
                                    headers={"Origin":"http://localhost"}, data=data)
        number = "37106785505"
        response = submit(action="save", kind="oe", value=number, scope="fits_assembly",
                          oe_designation="Air supply system")
        self.assertIn("tab=assembly_waiting", response.location)
        def table(tab):
            page = self.client.get(url+"?tab="+tab).get_data(as_text=True)
            for heading in ("Brand","Article number","Status","Source","Actions"):
                self.assertIn(heading, page.split("<thead>")[1].split("</thead>")[0])
            return page.split("<tbody>")[1].split("</tbody>")[0]
        for tab in ("oe","assembly_oe"):
            self.assertNotIn(number, table(tab))
        waiting = table("assembly_waiting")
        for text in (number, "Pending", "Air supply system", 'value="assembly"', "Unlinked"):
            self.assertIn(text, waiting)
        cid = self.client.get("/api/articles/AVB0001").json["original_cross_references"][0][0]["id"]
        for status, badge in (("assembly","Approved"),("needs_review","Pending")):
            response = submit(action="oe", claim=cid, status=status)
            self.assertIn("tab=assembly_waiting", response.location)
            self.assertIn(badge, table("assembly_waiting"))
            self.assertNotIn(number, table("oe"))
        submit(action="oe",claim=cid,status="confirmed")
        self.assertIn(number, table("oe"))
        self.assertNotIn(number, table("assembly_waiting"))

    def test_valve_assembly_queue_and_later_pump(self):
        import assemblies
        endpoint = "/articles/AVB0001/review"
        def valve(**data):
            return self.client.post(endpoint, headers={"Origin":"http://localhost"}, data=data)
        def detail():
            return self.client.get("/api/articles/AVB0001").json
        number = "37206859714"
        with closing(connect(self.path)) as db, db:
            cross = add_claim(db, "AVB0001", "aftermarket", "VB-2898", label="Arnott",
                              source_id=add_source(db,"Arnott catalog","vb"), locator="vb",
                              raw={"oe_numbers":{"BMW":[number]}})
        self.assertEqual(valve(action="save", kind="oe", value=number).status_code,303)
        cid = detail()["original_cross_references"][0][0]["id"]
        self.assertEqual(valve(action="oe",claim=cid,status="assembly").status_code,303)
        def table(tab):
            return self.client.get("/articles/AVB0001?tab="+tab).get_data(as_text=True).split("<tbody>")[1].split("</tbody>")[0]
        self.assertIn("Unlinked", table("assembly_waiting"))
        self.assertNotIn(number, table("oe"))
        self.assertNotIn(number, table("assembly_oe"))
        self.assertEqual(detail()["aftermarket_cross_references"][0][0]["matching_oes"],[number])
        self.assertEqual(valve(action="match",claim=cross).status_code,303)
        self.assertEqual(self.post(action="save",kind="oe",value=number).status_code,303)
        self.assertEqual(detail()["assemblies"][0]["status"],"pending")
        self.assertIn("Review ASC0002", table("assembly_waiting"))
        form = dict(action="assembly",parent="ASC0002",child="AVB0001",status="confirmed",numbers=number)
        self.assertEqual(valve(**form).status_code,303)
        self.assertFalse(detail()["original_cross_references"])
        linked = table("assembly_oe")
        for value in (number, "ASC0002", "Manage link", "VB-2898"):
            self.assertIn(value, linked)
        self.assertNotIn(number, table("assembly_waiting"))
        self.assertNotIn(number, table("oe"))
        ref = detail()["aftermarket_cross_references"][0][0]
        self.assertEqual(ref["assembly_matches"], {number:"Via ASC0002"})
        page = self.client.get(f"/articles/AVB0001?cross={cross}").get_data(as_text=True)
        offers = page.split('<div class="offers">')[1].split('</form>')[0]
        self.assertIn(number, offers)
        self.assertIn("Via ASC0002", offers)
        self.assertNotIn('name="oe"', offers)
        self.assertNotIn("No OE numbers", offers)
        self.assertEqual(ref["status"],"confirmed")
        self.assertFalse(ref["archived"])
        self.assertIn(b"Via ASC0002", self.client.get("/articles/AVB0001").data)
        self.assertIn(b"Update assembly OEs", self.client.get("/articles/AVB0001?tab=assemblies").data)
        for n in ("37206789938","37206799419"):
            self.post(action="save",kind="oe",value=n)
            if n.endswith("419"):
                with closing(connect(self.path)) as db, db:
                    add_claim(db,"ASC0001","oe",n,source_id=add_source(db,"YOUKEY","file"),locator=n,raw=n)
            valve(action="save",kind="oe",value=n)
            claim = next(g[0] for g in detail()["original_cross_references"] if g[0]["number"]==n)
            self.assertEqual(valve(action="oe",claim=claim["id"],status="assembly").status_code,303)
        with closing(connect(self.path)) as db:
            self.assertEqual(assemblies.routes(db), {("AVB0001",n,"ASC0002") for n in (number,"37206789938")})
        self.assertEqual(detail()["original_cross_references"][0][0]["number"],"37206799419")
        self.assertEqual(valve(**dict(form,numbers=[number,"37206799419"])).status_code,303)
        self.assertEqual(detail()["original_cross_references"][0][0]["number"],"37206789938")
        self.assertEqual(valve(**dict(form,parent="ASC0001",numbers="37206799419")).status_code,400)

    def test_supplier_capture_enriches_manual_cross_once(self):
        import matching
        import zlib
        with closing(connect(self.path)) as db, db:
            matching.initialize(db)
            code = "ASC0002"
            add_claim(db, code, "oe", "1234567", source_id=add_source(db, "YOUKEY", "order"),
                      locator="A1", raw="1234567")
            cid = add_claim(db, code, "aftermarket", "71058", label="AIC", qualifiers={"gs_edit":"manual"},
                            source_id=add_source(db, "GS edit", code), locator="GS editor", raw={})
            sid = add_source(db, "AIC catalog", "71058.json")
            refs = json.dumps({"oe_numbers":{"AUDI":["1234567","7654321"]}})
            item = json.dumps({"criteria":{"Quality":"Original"}, "product_type":"Compressor"})
            db.execute("INSERT INTO supplier_offer VALUES (?,?,?,?,?,?,?,?)",
                       ("capture", sid, "AIC", "71058", "ASC", "", refs, zlib.compress(item.encode())))
            for _ in range(2):
                matching.sync(db, {code})
            self.assertEqual(db.execute("SELECT count(*) FROM evidence WHERE claim_id=?", (cid,)).fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT count(*) FROM catalog_claim WHERE value='71058'").fetchone()[0], 1)
        page = self.client.get(f"/articles/ASC0002?cross={cid}").data
        self.assertIn(b"7654321", page)
        self.assertIn(b"Quality", page)

    def test_utility_candidates_require_brand_and_source_and_preserve_decisions(self):
        with closing(connect(self.path)) as db, db:
            cross = db.execute("SELECT id FROM claim WHERE gs_code='ASC0002'").fetchone()[0]
            raw = {"utility_numbers": ["958-358-503-00", "95835850300", "7P6-503-J", "VB-3265"]}
            db.execute("UPDATE evidence SET raw=? WHERE claim_id=?", (json.dumps(raw), cross))
        url = f"/articles/ASC0002?cross={cross}"
        page = self.client.get(url).get_data(as_text=True)
        self.assertEqual(page.count('name="utility" value="95835850300"'), 1)
        self.assertNotIn('name="utility" value="95835850300" checked', page)

        def queue(numbers, brand="PORSCHE"):
            return self.post(action="utilities", claim=cross, utility=numbers, label=brand)

        self.assertEqual(queue([]).status_code, 400)
        self.assertEqual(queue(["95835850300"], "  ").status_code, 400)
        self.assertEqual(queue(["95835850300", "unknown"]).status_code, 409)
        response = queue(["95835850300", "7p6503j", "95835850300"])
        self.assertEqual(response.status_code, 303)
        self.assertIn("tab=oe", response.location)
        with closing(connect(self.path)) as db:
            rows = db.execute("""SELECT c.value,c.label,c.status,e.raw FROM catalog_claim c
                JOIN evidence e ON c.id=e.claim_id WHERE c.kind='oe' ORDER BY c.value""").fetchall()
            self.assertEqual([tuple(r[:3]) for r in rows],
                             [("7P6503J", "PORSCHE", "needs_review"), ("95835850300", "PORSCHE", "needs_review")])
            self.assertEqual(json.loads(rows[1][3])["basis"], "Utility number")
            self.assertEqual(json.loads(rows[1][3])["cross_id"], cross)
            self.assertEqual(db.execute("SELECT status FROM catalog_claim WHERE id=?", (cross,)).fetchone()[0],
                             "confirmed")
        self.assertEqual(queue(["95835850300"], "VW").status_code, 409)
        self.assertNotIn('name="utility" value="95835850300"', self.client.get(url).get_data(as_text=True))
        self.assertEqual(self.post(action="aftermarket", claim=cross, status="rejected").status_code, 303)
        self.assertEqual(queue(["vb3265"]).status_code, 400)

    def test_all_oe_matches_archive_and_restore(self):
        from matching import sync
        from catalog import encode
        with closing(connect(self.path)) as db, db:
            cross = db.execute("SELECT id FROM claim WHERE gs_code='ASC0002'").fetchone()[0]
            db.execute("UPDATE evidence SET raw=? WHERE claim_id=?",
                       (encode({"utility_numbers":["1234567", "123-4567", "7654321", "VB-3265"]}), cross))
            ids = [add_claim(db, "ASC0002", "oe", n, source_id=add_source(db, origin, "file"),
                             locator=n, raw=n) for origin, n in
                   [("YOUKEY", "1234567"), ("Linyi Tianyi", "7654321")]]
            add_claim(db, "ASC0001", "oe", "1234567", source_id=add_source(db,"YOUKEY","file"),
                      locator="other", raw="1234567")
            self.assertEqual(sum(sync(db).values()), 1)
            self.assertFalse(sync(db))

        def current():
            return self.client.get("/api/articles/ASC0002").json["aftermarket_cross_references"][0][0]

        self.assertEqual(current()["matching_oes"], ["123-4567", "7654321"])
        self.assertEqual(self.post(action="oe", claim=ids[1], status="confirmed").status_code, 303)
        page = self.client.get("/articles/ASC0002").get_data(as_text=True)
        cell = page.split('<td class="oe-links">')[1].split('</td>')[0]
        self.assertLess(cell.index("7654321"), cell.index("123-4567"))
        self.assertEqual(cell.count('class="confirmed-oe"'), 1)
        self.assertEqual(self.post(action="oe", claim=ids[1], status="needs_review").status_code, 303)
        self.assertEqual(self.post(action="oe", claim=ids[0], status="confirmed").status_code, 303)
        html = self.client.get(f"/articles/ASC0002?cross={cross}").data
        self.assertIn(b'class="confirmed-oe" title="Confirmed">123-4567</span>', html)
        self.assertNotIn(b'name="oe"', html)
        self.assertIn(b'Approve match</button>', html)
        self.assertIn(b'Reject match</button>', html)
        self.assertIn(b'123-4567', html)
        def utility_rows():
            page = self.client.get(f"/articles/ASC0002?cross={cross}").get_data(as_text=True)
            return page.split('<div class="offers">')[1].split('</form>')[0]

        rows = utility_rows()
        self.assertEqual(rows.count("Utility number"), 2)
        self.assertIn("123-4567", rows)
        self.assertNotIn("VB-3265", rows)
        self.assertNotIn("1234567", rows)
        self.assertEqual(self.post(action="match", claim=cross).status_code, 303)
        with patch("matching.sync", side_effect=AssertionError("unexpected full rematch")):
            self.assertEqual(self.post(action="oe", claim=ids[0], status="rejected").status_code, 303)
        self.assertIn('class="badge rejected">Rejected', utility_rows())
        self.assertIn('class="factory-badge" title="YOUKEY"', utility_rows())
        self.assertEqual(current()["matching_oes"], ["7654321"])
        self.assertFalse(current()["archived"])
        self.assertEqual(self.post(action="save", kind="oe", old=ids[1], value="9999999").status_code, 303)
        self.assertTrue(current()["archived"])
        self.assertIn('class="badge former">Former', utility_rows())
        self.assertNotIn('name="oe"', utility_rows())
        self.assertEqual(current()["former_oes"], ["123-4567", "7654321"])
        self.assertIn(b'data-status="archived"',self.client.get("/articles/ASC0002").data)
        self.assertEqual(self.post(action="aftermarket", claim=cross, status="rejected").status_code, 400)
        self.assertEqual(self.post(action="match", claim=cross).status_code, 400)
        self.assertNotIn("ASC0002", [a["code"] for a in self.client.get("/api/articles?q=12345").json["articles"]])
        self.assertIn("ASC0002", [a["code"] for a in self.client.get("/api/articles?gap=aftermarket").json["articles"]])
        self.assertEqual(self.post(action="oe", claim=ids[0], status="needs_review").status_code, 303)
        self.assertEqual(current()["id"], cross)
        self.assertEqual(current()["status"], "confirmed")
        self.assertFalse(current()["archived"])

        self.assertEqual(self.post(action="oe", claim=ids[0], status="rejected").status_code, 303)
        for suffix in ("", f"?cross={cross}"):
            self.assertIn(b"Match anyway", self.client.get("/articles/ASC0002" + suffix).data)
        self.assertEqual(self.post(action="match_archived", claim=cross).status_code, 303)
        with closing(connect(self.path)) as db, db:
            sync(db)
        self.assertFalse(current()["archived"])
        self.assertEqual(current()["status"], "confirmed")
        self.assertEqual(current()["matching_oes"], [])
        self.assertEqual(current()["former_oes"], ["123-4567", "7654321"])
        self.assertNotIn("ASC0002", [a["code"] for a in self.client.get("/api/articles?gap=aftermarket").json["articles"]])
        self.assertEqual(self.post(action="match_archived", claim=cross).status_code, 400)
        self.assertEqual(self.post(action="aftermarket", claim=cross, status="needs_review").status_code, 303)
        self.assertTrue(current()["archived"])

    def test_only_supplier_oes_match_saved_captures(self):
        from matching import initialize, register
        from catalog import ROOT
        with closing(connect(self.path)) as db, db:
            initialize(db)
            register(db, [("Arnott", ROOT / "article.json", n,
                           {"article":"P-1234", "description":"Arnott\nCompressor, compressed air system",
                            "criteria":{}, "oe_numbers":{"AUDI":[n]}})
                          for n in ("1111111","2222222")])
        for number in ("1111111","2222222"):
            self.assertEqual(self.post(action="save", kind="oe", value=number).status_code, 303)
        groups = self.client.get("/api/articles/ASC0002").json["aftermarket_cross_references"]
        self.assertFalse(any(c["brand"] == "Arnott" for g in groups for c in g))
        with closing(connect(self.path)) as db, db:
            from matching import sync
            add_claim(db, "ASC0001", "oe", "1111111", source_id=add_source(db, "YOUKEY", "file"),
                      locator="row", raw="1111111")
            sync(db)
        groups = self.client.get("/api/articles/ASC0001").json["aftermarket_cross_references"]
        self.assertEqual([c["matching_oes"] for g in groups for c in g if c["brand"]=="Arnott"], [["1111111"]])

    def test_supplier_edit_and_corroborating_articles(self):
        from catalog import encode
        from matching import sync
        with closing(connect(self.path)) as db, db:
            cross = db.execute("SELECT id FROM claim WHERE gs_code='ASC0002'").fetchone()[0]
            raw = {"oe_numbers": {"AUDI": ["1111111", "222-2222"], "PORSCHE": ["1111111"],
                                  "LAMBO": ["1111111"], "LAMBORGHINI": ["1111111"], "VAG": ["1111111"]}}
            db.execute("UPDATE evidence SET raw=? WHERE claim_id=?", (encode(raw), cross))
            arnott = add_claim(db, "ASC0002", "aftermarket", "VB-1", label="Arnott", raw=raw,
                      source_id=add_source(db, "Arnott catalog", "file"), locator="row")
            root = add_claim(db, "ASC0002", "oe", "1111111", source_id=add_source(db, "YOUKEY", "file"),
                             locator="row", raw="1111111")
            sync(db)
        self.assertEqual(self.post(action="save", kind="oe", old=root, label="VAG", value="111-1111").status_code, 303)
        import re
        html = self.client.get(f"/articles/ASC0002?cross={cross}").get_data(as_text=True)
        token, = re.findall('name="oe" value="([^"]+)"', html)
        self.assertEqual(self.post(action="match", claim=cross, oe=token).status_code, 303)
        url = "/api/articles/ASC0002"
        def oes():
            return {c["search_key"]: c for c, in self.client.get(url).json["original_cross_references"]}
        self.assertEqual(oes()["1111111"]["suppliers"], ["YOUKEY"])
        table = self.client.get("/articles/ASC0002?tab=aftermarket").get_data(as_text=True)
        self.assertNotIn('class="factory-badge"', table)
        self.assertIn('title="OE reported by YOUKEY">1111111</span>', table)
        extra = oes()["2222222"]
        self.assertEqual(self.post(action="oe", claim=extra["id"], status="confirmed").status_code, 303)
        self.assertEqual([s["article"] for s in oes()["2222222"]["cross_sources"]], ["Miessler 123-45"])
        page = self.client.get("/articles/ASC0002?tab=oe").get_data(as_text=True)
        self.assertIn("1 aftermarket article</summary>", page)
        self.assertNotIn("Arnott VB-1", page.split("<tbody>", 1)[1].split("</tbody>", 1)[0])
        for c, in self.client.get(url).json["aftermarket_cross_references"]:
            self.assertEqual(c["matching_oes"], ["1111111"])
            self.assertEqual(c["former_oes"], [])
        self.assertEqual(self.post(action="aftermarket", claim=arnott, status="confirmed").status_code, 303)
        self.assertEqual({s["article"] for s in oes()["2222222"]["cross_sources"]}, {"Arnott VB-1", "Miessler 123-45"})
        for tab in ("oe", "sources"):
            page = self.client.get("/articles/ASC0002?tab=" + tab).get_data(as_text=True)
            self.assertRegex(page, r'<details class="cross-sources">\s*<summary>2 aftermarket articles</summary>\s*<small>Added from')
            self.assertIn("Arnott VB-1", page)
            self.assertIn("Added from", page)
            self.assertIn("via 1111111", page)
        self.assertEqual(self.post(action="aftermarket", claim=cross, status="needs_review").status_code, 303)
        reopened = oes()["2222222"]
        self.assertEqual(reopened["added_from"], [])
        self.assertEqual([s["article"] for s in reopened["cross_sources"]], ["Arnott VB-1"])
        self.assertEqual(self.post(action="aftermarket", claim=arnott, status="rejected").status_code, 303)
        self.assertEqual(oes()["2222222"]["cross_sources"], [])
