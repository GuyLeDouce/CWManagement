"""Run only in a fresh interpreter, without inherited service configuration."""

import os, re, json

if __name__ != "__main__" or set(os.environ) - {
    "LC_CTYPE",
    "PYTHONPATH",
    "PYTHONDONTWRITEBYTECODE",
}:
    raise RuntimeError("Use the isolated design walkthrough")
import test_design_program as tests
from portal.db import URL, LOCAL_PATH
from test_workflow import temp

if URL or LOCAL_PATH != temp.name + "/portal.sqlite3":
    raise RuntimeError("A disposable database is required")

pages = []


class Tour(tests.Program):
    def capture(self, user, title, path=None):
        r = user.get(path or self.steps)
        self.assertEqual(r.status_code, 200)
        html = re.sub(
            r'<script\b.*?</script>|<input[^>]*type="hidden"[^>]*>',
            "",
            r.text,
            flags=re.S | re.I,
        )
        html = re.sub(r"<body\b", "<body inert", html)
        html = re.sub(
            r'src="/design-covers/cedar[^"]*"', 'src="/static/cedar.webp"', html
        )
        if user is self.c:
            self.assertNotIn("INTERNAL ONLY", html)
            self.assertNotIn("internal only", html)
            self.assertNotIn("Staff preview", html)
            self.assertNotIn("Preliminary design approved", html)
            self.assertNotIn("{{", html)
        pages.append(["Client" if user is self.c else "Cedar Winds", title, html])

    def ready_for_design(self):
        # Continue the same paid project, without resetting to a waived trial.
        self.assertEqual(len(self.invoices()), 2)

    def sign(self, **kw):
        if kw:
            return super().sign(**kw)
        h = self.x.h
        url = h.post(self.o, self.url, self.data).location.split("?")[0]
        self.rid = url.split("/")[-1]
        self.capture(self.o, "Review the draft", url)
        self.assertIn("Staff preview", self.o.get(url).text)
        h.act(self.o, self.pid, self.rid, "issue")
        self.assertIn("Your Design-Build Journey", self.c.get(url).text)
        self.capture(self.c, "Review and sign the proposal", url)
        with tests.pdf.PdfDocument(self.c.get(url + "/download").data) as doc:
            self.assertEqual(len(doc), 7)
        h.act(self.c, self.pid, self.rid, "sign", confirm_signature="yes")
        self.capture(self.o, "Await the site visit payment")
        return url

    def step(self, user, action, expected=302, **fields):
        if expected == 302 and action in ("complete", "brief"):
            from datetime import date, timedelta

            visit = action == "complete"
            slot = (
                date.today() + timedelta(days=7 if visit else 14)
            ).isoformat() + "T10:00"
            super().step(self.o, "offer", slot=slot)
            self.capture(
                self.c, "Book the site visit" if visit else "Book the design meeting"
            )
            super().step(self.c, "book", slot=slot)
            self.assertEqual(self.flow()["visit" if visit else "meeting"], slot)
        result = super().step(user, action, expected, **fields)
        if expected == 302:
            if action == "complete" and fields.get("notes") == "internal only":
                self.capture(self.o, "Prepare the property findings")
            if (
                action == "publish"
                and fields.get("fee") == "8500"
                and not hasattr(self, "shown")
            ):
                self.shown = True
                self.capture(self.c, "Decide whether to proceed")
            if action == "Proceed" and hasattr(self, "shown"):
                self.capture(self.c, "Confirm the decision and next step")
            if action == "present":
                self.capture(
                    self.c,
                    (
                        "Review revised drawings and updated range"
                        if hasattr(self, "revised")
                        else "Review the drawings and budget range"
                    ),
                )
            if action == "range" and fields.get("scope") == "Two windows":
                self.capture(self.c, "Approve the expected range before revisions")
            if action == "range_approve" and not hasattr(self, "revised"):
                self.revised = True
                self.capture(self.o, "Proceed with the approved revision")
            if action == "sign_request":
                self.capture(self.c, "Review final sign-off")
            if action == "sign_design":
                self.capture(self.o, "Verify final approval")
                self.capture(self.c, "Confirm the signed version")
        return result


t = Tour()
t.setUp()
with tests.database(write=True) as db:
    db.run(
        "UPDATE projects SET name=?,address=? WHERE id=?",
        ("Lakehouse · Example", "Sample waterfront property", t.pid),
    )
    db.run("UPDATE users SET name=? WHERE id=?", ("Alex Morgan", t.x.users["client"]))
t.offer.update(
    summary="Sample review of access, setbacks and shoreline constraints. Confirm the shoreline boundary before siting the cottage.",
    scope=t.data["sections"],
    terms=t.data["conditions"],
)
t.test_full_program()
t.test_signoff_revision_and_withdrawal()
for method in (
    "test_waiver_decline",
    "test_multiple_approvals",
    "test_additional_service",
    "test_edit_and_bill_fixed_extra",
):
    t = tests.Program(method)
    t.setUp()
    getattr(t, method)()
print(json.dumps(pages))
