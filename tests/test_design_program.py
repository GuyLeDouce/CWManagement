import unittest, re, io
import test_supply as fixtures
from portal.design_program import DEFAULTS, MASTER
from portal.domain import entry, entries, finance_view
from portal.db import database
from portal import records
from PIL import Image
import pypdfium2 as pdf


class Program(unittest.TestCase):
    def setUp(self):
        x = self.x = fixtures.SupplyChecks()
        x.setUp()
        self.o = x.owner
        self.c = x.user("client")
        self.pid = x.pid
        self.url = x.path + "/t/proposal/new?space=design"
        self.steps = x.path + "/design-steps"
        self.data = dict(
            DEFAULTS,
            program_editor="1",
            type="Design Services Proposal",
            tax="13",
            hourly="250",
            fee="1500",
            continuation="8500",
        )
        self.offer = dict(
            scope="Design",
            hourly="250",
            included="3",
            tax="13",
            fee="8500",
            summary="Site reviewed",
            reviewed="yes",
        )

    def step(self, user, action, expected=302, **fields):
        version = re.search('data-version="(.*?)"', user.get(self.steps).text)[1]
        return self.x.h.post(
            user, self.steps, dict(version=version, action=action, **fields), expected
        )

    def invoices(self):
        with database() as db:
            return entries(db, self.pid, "invoice", space="design")

    def sign(self, **kw):
        x = self.x
        url = x.h.post(self.o, self.url, dict(self.data, **kw)).location.split("?")[0]
        self.rid = url.split("/")[-1]
        x.h.act(self.o, self.pid, self.rid, "issue")
        self.assertIn("Your Design-Build Journey", self.c.get(url).text)
        self.assertNotIn("Staff preview", self.c.get(url).text)
        self.assertIn("Staff preview", self.o.get(url).text)
        x.h.act(self.c, self.pid, self.rid, "sign", confirm_signature="yes")
        return url

    def test_pdf_without_creating_record(self):
        with self.o.session_transaction() as session:
            token = session["csrf"]
        r = self.o.post(self.url, data=dict(self.data, preview="pdf", _csrf=token))
        self.assertEqual(r.mimetype, "application/pdf")
        with pdf.PdfDocument(r.data) as doc:
            self.assertEqual(len(doc), 7)
        with database() as db:
            self.assertFalse(entries(db, self.pid, "proposal", space="design"))

    def test_full_program(self):
        self.sign()
        (first,) = self.invoices()
        self.assertEqual((first["status"], first["data"]["total"]), ("Draft", 169500))
        self.step(self.o, "complete", 403, notes="not paid")
        self.x.h.post_invoice(self.pid, first["id"], 1695)
        self.step(self.o, "complete", notes="internal only")
        self.step(self.o, "publish", 400, **dict(self.offer, reviewed=""))
        self.step(self.o, "publish", 400, **dict(self.offer, fee="8000"))
        self.step(self.o, "publish", **self.offer)
        for page in [
            self.x.path,
            self.x.path + "/t/spec?space=design",
            self.x.path + "/operations?tab=Updates",
        ]:
            self.assertIn("first-selection", self.c.get(page).text)
        self.assertNotIn("internal only", self.c.get(self.steps).text)
        self.step(self.c, "Discussion", response="Changes?")
        self.assertEqual(len(self.invoices()), 1)
        self.step(self.o, "publish", **self.offer)
        self.step(self.o, "Proceed", 403, confirm_design="yes")
        self.step(self.c, "Proceed", 400)
        self.step(self.c, "Proceed", confirm_design="yes")
        self.step(self.c, "Proceed", 403, confirm_design="yes")
        self.assertNotIn("first-selection", self.c.get(self.x.path).text)
        self.assertEqual(len(self.invoices()), 2)
        second = next(r for r in self.invoices() if r["data"].get("preliminary"))
        self.assertEqual((second["status"], second["data"]["total"]), ("Draft", 960500))
        with database() as db:
            self.assertEqual(finance_view(db, self.pid, "design")[1]["ofc"], 1130000)
            self.assertEqual(finance_view(db, self.pid, "build")[1]["ofc"], 0)
            self.assertFalse(entries(db, self.pid, "change", space="all"))
        self.step(self.o, "brief", 403)
        self.x.h.post_invoice(self.pid, second["id"], 9605)
        self.step(self.o, "brief", building="Lakehouse")

    def test_waiver_decline(self):
        self.sign(waive_visit="yes", continuation="7900")
        self.step(self.o, "complete", notes="private")
        self.step(self.o, "publish", **dict(self.offer, fee="7900"))
        self.step(self.c, "Decline")
        self.assertEqual(self.invoices(), [])
        self.assertNotIn("first-selection", self.c.get(self.x.path).text)

    def test_master_and_cover(self):
        url = "/company/design-program"
        self.assertEqual(self.c.get(url).status_code, 403)
        self.assertEqual(self.o.get(url).status_code, 200)
        image = io.BytesIO()
        Image.new("RGB", (600, 400), "navy").save(image, "PNG")
        image.seek(0)
        self.x.h.post(
            self.o,
            url,
            dict(intent="upload", image=(image, "new.png"), name="Portfolio"),
        )
        with database() as db:
            key = next(
                e["id"]
                for e in entries(db, None, "design_cover")
                if e["title"] == "Portfolio"
            )
        try:
            self.x.h.post(
                self.o,
                url,
                dict(
                    self.data,
                    cover=key,
                    welcome="Your next chapter",
                    version=records.version(DEFAULTS),
                ),
            )
            self.assertIn("Your next chapter", self.o.get(self.url).text)
            path = self.sign(cover=key)
            self.assertEqual(
                self.c.get(
                    "/design-covers/" + key + "?pid=" + self.pid + "&rid=" + self.rid
                ).mimetype,
                "image/jpeg",
            )
            self.assertEqual(self.c.get(path + "/download").mimetype, "application/pdf")
        finally:
            with database(write=True) as db:
                records.save(db, MASTER, DEFAULTS)

    def ready_for_design(self):
        self.sign(waive_visit="yes", continuation="0")
        self.step(self.o, "complete", notes="Office")
        self.step(self.o, "publish", **dict(self.offer, fee="0"))
        self.step(self.c, "Proceed", confirm_design="yes")

    def flow(self):
        from portal import rooms

        with database() as db:
            return rooms.get(db, self.pid)["design_flow"]

    def drawing(self):
        from portal.domain import insert

        with database(write=True) as db:
            ref = insert(
                db,
                self.pid,
                "plan",
                "Lake view",
                self.x.users["client"],
                status="Published",
                audience="client",
            )
            db.run(
                "INSERT INTO assets VALUES(?,?,?,?)",
                (ref, "plan.pdf", "application/pdf", b"test"),
            )
            return ref

    def test_signoff_revision_and_withdrawal(self):
        self.ready_for_design()
        staff, client = self.o, self.c
        self.step(staff, "target", low="1100123", high="1256789", incl="yes")
        self.step(
            staff,
            "suggest",
            base="905100",
            siteLow="15000",
            siteHigh="35000",
            increment="5000",
            basis="INTERNAL ONLY",
        )
        self.assertEqual(self.flow()["suggestion"]["high"], 94500000)
        ref = self.drawing()
        info = dict(drawings=ref, low="920000", high="945000")
        self.step(staff, "present", **info)
        page = client.get(self.steps).text
        self.assertNotIn("INTERNAL ONLY", page)
        self.assertNotIn("1,100,123", page)
        self.assertIn("920,000", page)
        self.step(client, "feedback", feedback="Change window")
        self.step(staff, "present", 400, **info)
        self.step(staff, "clarify", question="One or two?")
        self.step(client, "resolve", feedback="Two")
        self.step(staff, "range", scope="Two windows", low="920000", high="950000")
        self.step(staff, "present", 400, **info)
        self.step(client, "range_approve")
        self.step(staff, "present", **dict(info, high="962000"))
        self.step(staff, "hold")
        self.step(staff, "sign_request", 403)
        self.step(staff, "hold")
        self.step(staff, "reprice", low="928000", high="965000")
        self.assertEqual(self.flow()["rounds"], 1)
        self.step(staff, "sign_request")
        self.step(client, "sign_design", confirm="yes")
        self.assertTrue(self.flow()["signed_design"])
        self.step(client, "feedback", feedback="Add balcony")
        self.x.h.post(staff, self.x.path + "/ofc", {}, 409)
        self.step(client, "withdraw")
        self.assertNotIn("revision", self.flow())
        self.step(client, "feedback", feedback="Change room")
        self.step(
            staff,
            "range",
            scope="Change room",
            low="920000",
            high="950000",
            waive="yes",
        )
        self.step(client, "range_approve")
        self.step(staff, "modified")
        self.step(client, "withdraw", 400)
        self.step(client, "withdraw", confirm="yes")
        self.assertEqual(self.flow()["signed_design"], 3)
        self.step(staff, "release")

    def test_additional_service(self):
        self.sign(waive_visit="yes")
        self.step(
            self.o,
            "extra_new",
            cost="4000",
            markup="25",
            description="New survey",
            milestone="survey receipt",
            allowance="yes",
        )
        self.assertNotIn("New survey", self.c.get(self.steps).text)
        self.step(self.o, "extra_publish", index="0")
        self.assertNotIn("4,000", self.c.get(self.steps).text)
        self.step(self.c, "extra_accept", index="0")
        self.assertFalse(self.invoices())
        self.step(self.o, "extra_cost", index="0", actual="5750")
        self.step(self.o, "extra_complete", 400, index="0")
        self.step(self.c, "extra_consent", index="0")
        self.step(self.o, "extra_complete", index="0")
        self.assertEqual(self.invoices()[0]["data"]["total"], 649750)
        self.step(self.o, "extra_complete", 403, index="0")

    def test_multiple_approvals(self):
        import test_workflow as w
        from portal.domain import uid
        from portal import rooms, design_terms

        user = uid()
        with database(write=True) as db:
            db.run(
                "INSERT INTO users(id,email,name,role,password) VALUES(?,?,?,?,?)",
                (
                    user,
                    user + "@example.test",
                    "Alex",
                    "client",
                    w.generate_password_hash("member-test-password"),
                ),
            )
            db.run("INSERT INTO members VALUES(?,?)", (self.pid, user))
        other = self.x.h.login(user + "@example.test")
        primary = self.x.users["client"]
        self.step(self.o, "primary", primary=primary)
        self.step(
            self.o,
            "roles",
            financial=[primary, user],
            routine=[primary],
            signers=primary,
            unanimous="yes",
        )
        self.sign(waive_visit="yes")
        self.step(self.o, "complete", notes="Internal")
        self.step(self.o, "publish", **self.offer)
        self.step(self.c, "Proceed", confirm_design="yes")
        self.assertFalse(self.invoices())
        self.step(self.c, "Proceed", 403, confirm_design="yes")
        with database(write=True) as db:
            s = rooms.get(db, self.pid)
            s["design_flow"]["until"] = "2020-01-01"
            rooms.store(db, self.pid, s)
        self.step(other, "Proceed", 403, confirm_design="yes")
        self.step(self.o, "extend", until=design_terms.after(8))
        self.step(other, "Proceed", confirm_design="yes")
        self.assertEqual(len(self.invoices()), 1)
        self.assertEqual(len(self.flow()["votes"]), 2)

    def test_standard_terms_and_extension(self):
        from portal.design_terms import after

        path = self.x.h.post(self.o, self.url, self.data).location.split("?")[0]
        rid = path.split("/")[-1]
        self.x.h.act(self.o, self.pid, rid, "issue")
        self.assertIn(after(30), self.c.get(path).text)
        self.x.h.act(self.o, self.pid, rid, "extend_design", extension=after(55))
        self.assertIn(after(55), self.c.get(path).text)
        self.x.h.act(self.c, self.pid, rid, "sign", confirm_signature="yes")
        self.assertIn("no credit toward construction", self.c.get(path).text)
        self.assertIn("does not reserve a place", self.c.get(path).text)
        with pdf.PdfDocument(self.c.get(path + "/download").data) as doc:
            self.assertEqual(len(doc), 7)

    def test_edit_and_bill_fixed_extra(self):
        self.sign(waive_visit="yes")
        self.step(
            self.o,
            "extra_new",
            cost="1800",
            description="Survey fee",
            milestone="survey receipt",
        )
        self.step(
            self.o,
            "extra_edit",
            index="0",
            cost="1850",
            description="Final survey fee",
            milestone="survey receipt",
            management="150",
        )
        self.step(self.o, "extra_publish", index="0")
        self.step(
            self.o,
            "extra_edit",
            400,
            index="0",
            cost="1875",
            description="Survey fee",
            milestone="survey receipt",
        )
        self.step(self.c, "extra_accept", index="0")
        self.step(self.o, "extra_complete", index="0")
        self.assertEqual(self.invoices()[0]["data"]["total"], 226000)
        self.assertEqual(self.o.get(self.x.path + "/ofc").status_code, 200)
