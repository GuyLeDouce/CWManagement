import re
import unittest

import test_supply as fixtures
from portal.catalog import DESIGN_OUTLINE
from portal.db import database
from portal.domain import entry


class DesignOffer(unittest.TestCase):
    def setUp(self):
        self.x = fixtures.SupplyChecks()
        self.x.setUp()
        self.url = self.x.path + "/t/proposal/new?space=design"

    def test_quick_review_and_resume(self):
        owner = self.x.owner
        page = owner.get(self.url).text
        self.assertIn(
            'name="title" required maxlength="180" value="Design Services Proposal"',
            page,
        )
        self.assertNotIn("Review legacy names", page)
        self.assertIn("up to three revisions", page)
        token = re.search('name="design_token" value="(.*?)"', page)[1]
        data = dict(
            title="Design Services Proposal",
            type="Design Services Proposal",
            design_token=token,
            fee="1500",
            continuation="8500",
            sections=DESIGN_OUTLINE,
            body="Design for {{ProjectName}}",
            tax="13",
            signatures="1",
        )
        path = self.x.h.post(owner, self.url, data).location
        self.assertEqual(path, self.x.h.post(owner, self.url, data).location)
        review = owner.get(path).text
        self.assertIn("up to three revisions", review)
        self.assertIn("$1,695.00", review)
        self.assertIn("Resume design draft", owner.get(self.x.path).text)
        self.assertNotIn("{{ProjectName}}", review)
        rid = path.split("?")[0].split("/")[-1]
        with database() as db:
            draft = entry(db, rid, self.x.pid)
            self.assertEqual(draft["status"], "Draft")
            self.assertNotIn("snapshot", draft["data"])
        self.assertNotEqual(self.x.user("client").get(path).status_code, 200)
        self.x.h.act(owner, self.x.pid, rid, "issue")
        with database() as db:
            offer = entry(db, rid, self.x.pid)["data"]["snapshot"]
            self.assertEqual(offer["recipient"], "client")
            self.assertEqual(offer["total"], 169500)
            self.assertEqual(offer["continuation"], 850000)

    def test_final_signoff_is_separate(self):
        page = self.x.owner.get(self.url + "&mode=signoff").text
        self.assertIn('value="Final Design Sign-off"', page)
        self.assertNotIn('name="waive_visit"', page)
        self.assertIn('name="drawing_ids"', page)
