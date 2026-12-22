import unittest
import test_supply as fixtures
from portal.operations import state
from portal.db import database
from portal.domain import insert, entry


class Operations(unittest.TestCase):
    def setUp(self):
        self.x = fixtures.SupplyChecks()
        self.x.setUp()
        self.url = self.x.path + "/operations?tab="
        self.pid = self.x.pid

    def go(self, tab, key, actor="owner", expect=302, **data):
        return self.x.h.build_post(
            self.x.user(actor), self.url + tab, key, expect, **data
        )

    def saved(self):
        with database() as db:
            return state(db, self.pid)

    def new(self, kind, **kw):
        with database(write=True) as db:
            return insert(db, self.pid, kind, "Sample", self.x.users["trade"], **kw)

    def read(self, k):
        with database() as db:
            return entry(db, k, self.pid)

    def test_service(self):
        def step(key, *args, **kw):
            self.go("Service", key + k, *args, **kw)

        client = self.x.user("client")

        def rendered():
            return client.get(self.url + "Service").text

        budget = self.new("estimate", data={"amount": 234500})
        original = self.read(budget)
        self.go(
            "Service", "request", "client", title="Kitchen", asset="none", note="Tap"
        )
        k = next(iter(self.saved()["work"]))
        step("classify", kind="Billable service")
        step("estimate", amount="200", note="Replace tap")
        step("start", "pm", 403)
        step("accept", "pm", 403)
        step("accept", "client")
        step("start", "pm")
        step("cost", kind="Materials", amount="101", note="private price")
        step("cost", kind="Supplier recovery", amount="40", note="credit")
        step("invoice", "pm", 400, amount="201", note="excess")
        step("invoice", "pm", amount="189", note="fixture charge")
        step("publish", "pm", 403)
        self.assertNotIn("fixture charge", rendered())
        step("publish", "finance")
        self.assertIn("fixture charge", rendered())
        self.assertNotIn("private price", rendered())
        step("finish", note="Repaired")
        self.assertIn("Repaired", rendered())
        self.assertEqual(self.read(budget), original)
        self.assertFalse(
            [r for r in self.saved()["work"].values() if r["stage"] != "Resolved"]
        )
        with database() as db:
            self.assertFalse(
                db.one(
                    "SELECT id FROM entries WHERE project=? AND kind='invoice'",
                    (self.pid,),
                )
            )

    def test_guest(self):
        c = self.x.user("client")
        user = self.x.users["client"]
        self.go("Access", "authority", user=user, role="Guest")
        self.assertNotIn('name="action"', c.get(self.url + "Service").text)
        self.x.h.post(c, self.url + "Service", dict(action="request"), 403)
        self.x.h.post(c, self.x.path + "/r/123/action", dict(action="accept"), 403)
        self.go("Access", "authority", user=user, role="Remove access")
        self.assertEqual(c.get(self.url + "Home").status_code, 404)

    def test_field(self):
        self.go("Crew", "crew", title="Roof", status="Tentative", day="2027-01-02")
        self.go(
            "Field",
            "report",
            "field",
            title="Roof",
            type="Client request",
            note="Change colour",
        )
        k = next(iter(self.saved()["issues"]))
        self.go("Field", "change" + k, "pm", category="0400", note="Assess")
        change = self.saved()["issues"][k]["change"]
        self.assertEqual(self.read(change)["status"], "Draft")
        self.assertEqual(
            self.x.owner.get(self.x.path + "/r/" + change).status_code, 200
        )
        self.go("Field", "daily", "pm", day="2026-01-02", note="Working")
        self.go("Field", "daily", "pm", day="2026-01-02", note="Updated")
        self.assertEqual(len(self.saved()["daily"]), 1)
        self.assertEqual(self.x.user("field").get(self.url + "Orders").status_code, 403)

    def test_weekly(self):
        self.go(
            "Updates", "draft", title="2026-12-22", note="Hidden update", photo="none"
        )
        k = next(iter(self.saved()["updates"]))
        c = self.x.user("client")
        self.assertNotIn("Hidden update", c.get(self.url + "Updates").text)
        self.go("Updates", "publish" + k, "pm")
        self.assertIn("Hidden update", c.get(self.url + "Updates").text)

    def test_orders(self):
        k = self.new(
            "po",
            status="Issued",
            partner=self.x.users["trade"],
            audience="assigned",
            data=dict(amount=50000, category="0500"),
        )
        self.go("Orders", "confirm" + k, "trade", mode="Confirmed", note="OK")
        self.go("Orders", "revise" + k, "pm", amount="560", reason="Freight")
        self.assertEqual(self.read(k)["data"]["amount"], 50000)
        self.go("Orders", "approve" + k)
        self.assertEqual(self.read(k)["data"]["amount"], 56000)
        self.go("Orders", "close" + k, "finance", 403, note="too early")
        self.go("Orders", "receive" + k, "pm")
        self.go("Orders", "close" + k, "finance", note="all posted")
        self.assertEqual(self.read(k)["status"], "Closed")
        self.go("Orders", "reopen" + k, "finance", reason="Credit")
        self.assertEqual(self.read(k)["status"], "Issued")

    def test_shared(self):
        other = fixtures.SupplyChecks()
        other.setUp()
        with database(write=True) as db:
            db.run("INSERT INTO members VALUES(?,?)", (self.pid, other.users["client"]))
        self.go("Access", "required", number="2")
        k = self.new(
            "change",
            status="Issued",
            audience="client",
            data=dict(total=5000, estimate_amount=5000, source="Client Requests"),
        )
        path = self.x.path + "/r/" + k + "/action"
        self.x.h.post(self.x.user("client"), path, dict(action="accept"))
        self.assertEqual(self.read(k)["status"], "Issued")
        self.x.h.post(self.x.user("client"), path, dict(action="accept"), 403)
        self.x.h.post(other.user("client"), path, dict(action="accept"))
        self.assertEqual(self.read(k)["status"], "Accepted")

    def test_access_and_offline_report(self):
        f = self.x.user("field")
        with database(write=True) as db:
            db.run(
                "UPDATE projects SET phase='Construction',construction_authorized='2026-12-22' WHERE id=?",
                (self.pid,),
            )
            db.run(
                "DELETE FROM members WHERE project=? AND uid=?",
                (self.pid, self.x.users["field"]),
            )
        self.assertEqual(f.get(self.x.path).status_code, 200)
        for _ in range(2):
            self.x.h.post(
                f,
                self.x.path + "/exchange",
                dict(
                    author=self.x.users["field"],
                    action="note",
                    body="Missing material",
                    kind="Report an issue",
                    key="a" * 36,
                ),
                200,
            )
        self.assertEqual(len(self.saved()["issues"]), 1)
        self.go("Access", "field_access", mode="Members only")
        self.assertEqual(f.get(self.x.path).status_code, 404)
        self.assertEqual(f.get(self.url + "Field").status_code, 404)

    def test_plans(self):
        first = self.new("plan", status="Published", audience="internal")
        new = self.new("plan", status="Draft", audience="internal")
        self.x.h.post(
            self.x.owner, self.x.path + "/r/" + new + "/action", dict(action="publish")
        )
        self.assertEqual(self.read(first)["status"], "Superseded")
        self.assertEqual(self.read(new)["status"], "Published")
