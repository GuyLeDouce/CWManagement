import unittest, re, io
import test_workflow as w
from portal import supply as s
from portal.domain import entries, insert, entry
from portal.db import database
from portal.source_data import source
from flask import g


class SupplyChecks(unittest.TestCase):
    def setUp(self):
        self.h = w.PortalWorkflow()
        self.h.setUp()
        tag = "s" + s.uid()[:8]
        self.owner, self.path, self.pid, self.users = self.h.build_trial(tag)
        self.url = self.path + "/supply"
        self.tag = tag
        self.clients = {"owner": self.owner}

    def user(self, role):
        if role not in self.clients:
            email = self.tag + role + "@example.test"
            if role not in self.users:
                u = s.uid()
                self.users[role] = u
                with database(write=True) as db:
                    db.run(
                        "INSERT INTO users(id,email,name,role,password) VALUES(?,?,?,?,?)",
                        (u, email, role, role, w.generate_password_hash("member-test-password")),
                    )
                    db.run("INSERT INTO members VALUES(?,?)", (self.pid, u))
            self.clients[role] = self.h.login(email)
        return self.clients[role]

    def go(self, tab, action, role="finance", expected=302, **data):
        return self.h.build_post(self.user(role), self.url + "?tab=" + tab, action, expected, **data)

    def state(self):
        with database() as db:
            return source(db, "supply.v1")

    def bill(self):
        self.go("Bills", "new", "trade", ref=self.tag, amount="15000", notes="Lumber")
        key = next(k for k, b in self.state()["bills"].items() if b["pid"] == self.pid)
        self.go("Bills", "lines" + key, "pm", row_amount="15000", invoice_project=self.pid,
                row_code="Framing", row_line="Lumber", row_rate="", row_quantity="",
                row_po="", row_material="", intent="confirm")
        return key

    def test_email_invoice_lines(self):
        from reportlab.pdfgen.canvas import Canvas
        from email.message import EmailMessage

        pdf = io.BytesIO()
        sheet = Canvas(pdf)
        for j, line in enumerate(
            [
                "Invoice: HT-012",
                "Rebar tie wire 2 10.00 20.00",
                "Delivery 5.00",
                "Subtotal 25.00",
                "HST 3.25",
                "Total: $28.25",
            ]
        ):
            sheet.drawString(40, 700 - j * 25, line)
        sheet.save()
        msg = EmailMessage()
        msg.set_content("Forwarded invoice")
        msg.add_attachment(pdf.getvalue(), maintype="application", subtype="pdf", filename="HT.pdf")
        self.go(
            "Bills",
            "new",
            "admin",
            vendor=self.tag,
            channel="Forwarded email",
            file=(io.BytesIO(msg.as_bytes()), "bill.eml"),
        )
        k, b = next((k, b) for k, b in self.state()["bills"].items() if b["pid"] == self.pid)
        self.assertEqual(b["ref"], "HT-012")
        self.assertEqual([r["amount"] for r in b["drafts"]], [2000, 500])
        self.assertEqual((b["amount"],b["qb_tax"]),(2825,325))
        self.assertFalse(b["alloc"])
        action = "lines" + k
        fields = dict(
            row_line=["Wire", "Delivery"],
            row_amount=["20", "5"], qb_tax="3.25",
            invoice_project=self.pid,
            row_rate=["10", ""],
            row_quantity=["2", ""],
            row_code=["0400 Foundation", "Delivery"],
            row_material=["Rebar tie wire · ROLL", ""],
            row_po=[""] * 2,
            intent="confirm",
        )
        self.go("Bills", action, "admin", 403, **fields)
        for invalid in ("0", "-1", "28.25", "3.24"):
            self.go("Bills", action, "pm", 400, **(fields | dict(qb_tax=invalid)))
        self.go("Bills", action, "pm", 400, **(fields | dict(row_line=["Wire","HST"])))
        self.go("Bills", action, "pm", 400, **fields, row_pid=[self.pid, "another", self.pid])
        self.go("Bills", action, "pm", 400, **(fields | dict(invoice_project="unassigned")))
        self.go("Bills", action, "pm", 400, **(fields | dict(invoice_project=[self.pid,self.pid])))
        self.go("Bills", action, "pm", 400, **(fields | dict(row_amount=["19", "5"])))
        self.go("Bills", action, "pm", 400, **(fields | dict(row_code=["", "Delivery"])))
        self.go("Bills", action, "pm", **(fields | dict(intent="save")))
        self.assertFalse(self.state()["bills"][k]["alloc"])
        self.go("Bills", "approve" + k, "finance", 403, choice="Full override", reason="testing")
        self.go("Bills", action, "pm", **fields)
        self.assertEqual(self.state()["bills"][k]["alloc"][0]["catalog_id"], "mi:wire")
        self.go("Bills", "approve" + k, choice="Approve verified portion")
        self.go("Bills", action, "pm", 403, **fields)
        self.go("Bills", "post" + k, qb=self.tag)
        self.assertEqual(self.state()["bills"][k]["approved"],2825)
        self.go("Payments","paid"+k,amount="28.25",qb=self.tag)
        self.assertEqual(self.state()["bills"][k]["paid"],2825)
        with database() as db:
            posted = entries(db, self.pid, "bill")
            self.assertEqual(sum(r["data"]["amount"] for r in posted), 2500)
            self.assertIn("mi:wire", [r["data"]["catalog_id"] for r in posted])

    def test_move_whole_bill(self):
        key = self.bill()
        _, path, dest, _ = self.h.build_trial("move" + self.tag)
        with database(write=True) as db:
            db.run("INSERT INTO members VALUES(?,?)",(dest,self.users["pm"]))
        payload = dict(invoice_project=dest,row_line=["Boards","Freight"],row_rate=["",""],
                       row_quantity=["",""],row_code=["Framing","Delivery"],row_po=["",""],
                       row_material=["",""],row_amount=["14500","500"],intent="confirm")
        page = self.user("pm").get(self.url).text
        self.assertEqual(page.count('name="invoice_project"'),1)
        self.assertNotIn('name="row_pid"',page)
        response=self.go("Bills","lines"+key,"pm",**payload)
        self.assertIn(dest,response.location)
        bill=self.state()["bills"][key]
        self.assertEqual(bill["pid"],dest)
        self.assertEqual([x["pid"] for x in bill["alloc"]],[dest,dest])
        self.assertNotIn("bill-"+key,self.user("pm").get(self.url).text)
        self.assertIn("bill-"+key,self.user("pm").get(path+"/supply").text)

    def test_tabs(self):
        for role in (
            "owner",
            "finance",
            "shop",
            "field",
            "trade",
            "vendor",
            "pm",
            "operations",
            "admin",
            "architecture",
            "interior",
            "client",
        ):
            for tab, allowed in s.TABS.items():
                with self.subTest(role=role, tab=tab):
                    r = self.user(role).get(self.url + "?tab=" + tab)
                    self.assertEqual(r.status_code, 200 if role in allowed else 403)

    def test_dispute(self):
        k = self.bill()
        self.go("Bills", "new", "trade", 409, ref=self.tag, amount="15000")
        self.go("Bills", "verify" + k, reason="Count sheets")
        self.go("Bills", "approve" + k, expected=400, choice="Approve verified portion")
        self.go("Bills", "approve" + k, expected=400, choice="Full override")
        self.go(
            "Bills", "reply" + k, "pm", response="Partially verified", disputed="3000", reason="Short shipment"
        )
        self.go("Bills", "approve" + k, choice="Approve verified portion")
        self.go("Payments", "schedule" + k, when="2026-12-31", batch="Weekly")
        self.go("Payments", "paid" + k, expected=400, amount="15000", qb="q1")
        self.go("Payments", "paid" + k, amount="12000", qb="q1")
        self.assertIn("3,000.00", self.user("finance").get(self.url + "?tab=Payments").text)
        self.go("Bills", "approve" + k, choice="Full override", reason="Balance received")
        self.go("Payments", "paid" + k, expected=400, amount="3000", qb="q1")
        self.go("Bills", "post" + k, qb="bill1")
        self.go("Payments", "credit" + k, qb="memo", amount=3000, pid=self.pid, code="Wrong")
        self.go("Payments", "applymemo", index="0")
        self.assertTrue(self.state()["credits"]["memo"]["hold"])
        self.go("Payments", "resyncmemo", pid=self.pid, code="Framing", reason="QB verified")
        self.go("Payments", "applymemo", index="0")
        self.assertEqual(self.state()["bills"][k]["credited"], 300000)

    def test_forwarded(self):
        self.go(
            "Mappings",
            "map",
            "admin",
            vendor="Mill",
            contact="office@example.test",
            labels="No,Date,Subtotal,HST,Total",
        )
        self.go("Mappings", "approvemill", "admin", 403)
        self.go("Mappings", "approvemill", qb="Mill Ltd", terms=15, repeat="No")
        self.go(
            "Bills",
            "new",
            "admin",
            vendor="Mill",
            channel="Forwarded email",
            file=(io.BytesIO(b"From: admin@example.test\n\nNo: M45\nTotal: $123.45\n"), "m.eml"),
        )
        b = next(x for x in self.state()["bills"].values() if x["pid"] == self.pid)
        self.assertEqual((b["amount"], b["ref"]), (12345, "M45"))

    def test_inventory(self):
        for i, amt in enumerate([8, 12]):
            self.go(
                "Stock",
                "receive",
                "shop",
                item="Stud",
                unit="ea",
                amount=amt,
                qty=6,
                ref="lot" + str(i),
                location="A",
                condition="OK",
                target="general",
                category="Lumber",
            )
        self.go("Stock", "issueStud", "shop", qty=10, batch="fifo", code="Framing", stage="Issued")
        k = next(iter(self.state()["issues"]))
        self.go("Stock", "confirm" + k, "pm", 403, code="Framing")
        self.go("Prices", "rateStud", amount=10, vendor="Mill", date="2025-10-01", reason="Quote")
        self.go("Stock", "confirm" + k, code="Framing")
        self.go("Stock", "return" + k + "1", "pm", qty=2, reason="Extra")
        with database() as db:
            self.assertEqual(sum(r["data"]["stock_cost"] for r in entries(db, self.pid, "inventory")), 8400)

    def test_estimate(self):
        c = self.owner
        pid = self.pid
        group = self.h.add(
            c,
            pid,
            "estimate",
            "Framing",
            category="Shell",
            lines="Timber",
            lines_quantity="100",
            lines_price="1500",
            pricing="Markup",
            rate="10",
        )
        self.go("Takeoff", "lock" + group, "owner", line="0", mode="Price", reason="Negotiated")

        def token(path, key="version"):
            return re.search('name="' + key + '" value="([^"]+)"', c.get(path).text)[1]

        url = self.path + "/ofc"
        draft = self.h.post(c, url, dict(version=token(url), title="Trial OFC", include=group)).location
        self.h.act(c, pid, draft.split("/")[-1], "issue", review_stamp=token(draft, "review_stamp"))
        self.h.act(self.user("client"), pid, draft.split("/")[-1], "sign", confirm_signature="yes")
        tab = "Bid packages"
        html = c.get(self.url + "?tab=" + tab).text
        action = re.search('value="(pack[a-z0-9]+)"', html)[1]
        self.go(
            tab,
            action,
            "owner",
            title="Shell",
            scope="Timber",
            reason="Extension",
            **{"q" + group + "-0": "110"}
        )
        k = next(iter(self.state()["packages"]))
        out = c.get(self.url + "?tab=" + tab + "&pack=" + k).data
        self.assertIn(b"Timber", out)
        self.assertNotIn(b"1500", out)
        self.go(
            tab,
            "Lump" + k,
            "owner",
            partner=self.users["trade"],
            method="Proportional",
            amount=155000,
            notes="All",
        )
        qid = next(iter(self.state()["packages"][k]["quotes"]))
        self.go(tab, "win" + qid, "owner")
        self.go(tab, "po" + k, "owner")
        with database() as db:
            self.assertEqual(entries(db, pid, "po")[0]["status"], "Draft")
        self.go(
            "Takeoff",
            "sample",
            "owner",
            id=group + "-0",
            method="Timber",
            used=108,
            actual=1550,
            reason="Verified",
        )

    def test_forecast(self):
        for d, x in [("2026-01-02", 20000), ("2026-01-09", 23000), ("2026-01-16", 26000)]:
            self.go("Forecast&scope=company", "payroll", when=d, gross=x, extra=100)
        self.assertEqual(s.payroll(self.state()), 2310000)
        self.go(
            "Forecast",
            "expense",
            name="Insurance",
            category="Fixed",
            amount=500,
            when=str(s.today()),
            freq="Monthly",
            method="Fixed",
            threshold=100,
            percent=15,
        )
        self.assertIn("500.00", self.owner.get(self.url + "?tab=Forecast").text)


class Logic(unittest.TestCase):
    def test_tax_labels(self):
        for label in ["HST", "H.S.T.", "GST/HST", "Tax", "Sales tax", "HST (13%)", "PST 7%"]:
            self.assertTrue(s.bill_lines.is_tax(label))
        for label in ["HST registration", "Tax preparation", "Taxable lumber", "Delivery"]:
            self.assertFalse(s.bill_lines.is_tax(label))

    def test_trends(self):
        def stats(data):
            return s.trend([dict(plan=100, used=u, excluded=False) for u in data])

        self.assertIsNone(stats([105, 106, 104]))
        self.assertTrue(stats([105, 106, 95])["mixed"])
        t = stats([106, 109, 118])
        self.assertEqual((t["mean"], t["median"]), (11, 9))

    def test_variances(self):
        for x, y, expected in [
            (50000, 60000, False),
            (100000, 85000, False),
            (50000, 60100, True),
            (0, 10000, False),
            (0, 10001, True),
        ]:
            self.assertEqual(s.variance(y, x, 10000, 1500), expected)
        self.assertEqual(s.bid_delta([dict(qty="500", price=1000)], ["550"], [1100]), (500000, 50000, 55000))

    def test_holidays(self):
        self.assertEqual(str(s.payday(s.day("2026-12-25"), s.initial())), "2026-12-24")

    def test_generic(self):
        line = dict(title="private", amount=100, tax=13, total=113, parts=["private"])
        for kind in ("Draw", "Monthly"):
            result = s.invoice_summary(dict(kind=kind, lines=[line, line]))
            self.assertEqual(result[0]["total"], 226)
            self.assertNotIn("private", str(result))
