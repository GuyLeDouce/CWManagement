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
            self.assertEqual(len(doc), 5)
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
