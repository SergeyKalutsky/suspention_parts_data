from contextlib import closing
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
import unittest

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

    def test_filters(self):
        for gap, code in [("single_brand", "ASC0002"), ("voltage_only", "ASC0001"),
                          ("aftermarket", "AVB0001")]:
            payload = self.client.get("/api/articles", query_string={"gap": gap}).json
            self.assertEqual([a["code"] for a in payload["articles"]], [code])
        self.assertEqual(len(self.client.get("/api/articles?q=12345").json["articles"]), 2)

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
        for code, expected in [("ASC0001", b"<h1>ASC0002</h1>"), ("ASC0002", b"No matching articles")]:
            page = self.client.post(f"/articles/{code}/review?checked=0&category=ASC",
                                    data={"action": "check", "checked": "1", "tab": "oe"},
                                    headers={"Origin": "http://localhost", "HX-Request": "true"},
                                    follow_redirects=True)
            self.assertIn(expected, page.data)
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

    def test_shared_oe_brands(self):
        def options():
            page = self.client.get("/articles/ASC0001?tab=oe", headers={"HX-Request": "true"})
            self.assertNotIn(b'list="oe-brands"', page.data)
            self.assertIn(b'class="brand-matches" hidden', page.data)
            return json.loads(page.get_data(as_text=True).split("data-brands='")[1].split("'")[0])

        self.assertIn("VAG", options())
        self.assertIn("TOYOTA", options())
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
        self.assertEqual(self.post(**dict(form, old=second, value="55810-3M000")).status_code, 409)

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
            raw = {"oe_numbers": {"AUDI": ["1111111", "222-2222"]}}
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
