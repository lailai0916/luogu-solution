from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from luogu_client import LuoguClient, LuoguError
from withdraw import withdraw_live


class WithdrawTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.before = dict(lid="abcdefgh", title="题解", content="完整正文\n", contentFull=True,
                           solutionFor={"pid": "P1001"}, category=2, status=2, top=2,
                           time=123, promoteStatus=2)
        self.client = Mock()

    def run_withdraw(self, after):
        self.client.get_article.side_effect = [self.before, after]
        return withdraw_live("P1001", "abcdefgh", client=self.client, audit_root=self.root)

    def test_pending_and_accepted_preserve_article(self):
        for status in (1, 2):
            self.before["promoteStatus"] = status
            result = self.run_withdraw({**self.before, "promoteStatus": 0})
            self.assertTrue(result["changed"])
            self.assertEqual(json.loads(Path(result["receipt"]).read_text())["state"], "verified")
        self.client.update_article.assert_not_called()
        self.client.create_article.assert_not_called()
        self.client.request_solution_review.assert_not_called()

    def test_noop_is_idempotent(self):
        for status in (0, 3):
            self.before["promoteStatus"] = status
            self.assertFalse(self.run_withdraw(self.before)["changed"])
        self.client.withdraw_solution_review.assert_not_called()

    def test_binding_and_partial_body_block_before_write(self):
        for key, value in (("lid", "otherlid"), ("solutionFor", "P1002"), ("contentFull", False),
                           ("promoteStatus", None), ("contentFull", None), ("time", None)):
            with self.subTest(key=key):
                self.client.get_article.side_effect = [{**self.before, key: value}]
                with self.assertRaises(LuoguError):
                    withdraw_live("P1001", "abcdefgh", client=self.client, audit_root=self.root)
        self.client.withdraw_solution_review.assert_not_called()

    def test_readback_checks_body_and_all_preserved_fields(self):
        for key, value in (("title", "变了"), ("content", "完整正文"), ("status", 1),
                           ("category", 3), ("top", 0), ("time", 124), ("promoteStatus", 2)):
            with self.subTest(key=key), self.assertRaises(LuoguError):
                self.run_withdraw({**self.before, "promoteStatus": 0, key: value})

    def test_network_error_does_not_retry(self):
        self.client.withdraw_solution_review.side_effect = LuoguError("429")
        with self.assertRaises(LuoguError):
            self.run_withdraw(self.before)
        self.client.withdraw_solution_review.assert_called_once()
        self.assertEqual(json.loads(next(self.root.glob("*.json")).read_text())["state"], "unconfirmed")

    def test_endpoint_is_only_withdraw_promotion(self):
        client = LuoguClient(cookie="_uid=1")
        client.get_csrf_token = Mock(return_value="token")
        client._post_json = Mock(return_value={"data": {"article": {"lid": "abcdefgh"}}})
        client.withdraw_solution_review("abcdefgh")
        client._post_json.assert_called_once_with(
            "https://www.luogu.com.cn/article/abcdefgh/withdrawPromotion", {}, csrf="token",
            referer="https://www.luogu.com.cn/article/abcdefgh/edit")


if __name__ == "__main__":
    unittest.main()
