from contextlib import closing
from pathlib import Path
from tempfile import NamedTemporaryFile
import unittest

from catalog import add_claim, add_source, connect
from web import create_app


class WorkspaceTests(unittest.TestCase):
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
        self.assertIn('data-status="confirmed"', html)
        self.assertIn("Неверно &lt;OE&gt;", html)
        self.assertIn("Проверено", html)
        self.assertIn('aria-label="Reopen 11111"', html)
        self.assertEqual(self.post(action="oe", claim=ids[0], status="needs_review").status_code, 303)
        self.assertIn('aria-label="Approve 11111"', page())
        with closing(connect(self.path)) as db:
            notes = db.execute("SELECT note FROM review WHERE claim_id=? ORDER BY id", (ids[0],))
            self.assertEqual([r[0] for r in notes], ["Неверно <OE>", ""])

    def test_scoped_comparison_and_independent_reviews(self):
        with closing(connect(self.path)) as db, db:
            cross = db.execute("SELECT id FROM claim WHERE gs_code='ASC0002'").fetchone()[0]
            from catalog import encode
            db.execute("UPDATE evidence SET raw=? WHERE claim_id=?",
                       (encode({"oe_numbers":{"AUDI":["100-200", "300-400"],"VAG":["100200"]}}), cross))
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
        url = "/api/articles/ASC0002"
        initial = self.client.get(url).json
        self.assertEqual([x["value"] for x in initial["tech_info"]], ["Factory weight"])
        self.assertFalse(initial["original_cross_references"])
        html = self.client.get(f"/articles/ASC0002?cross={cross}").data
        self.assertIn(b"Product weight", html)
        self.assertNotIn(b"Other weight", html)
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
