from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from luogu_client import LuoguClient
from publish import main, publish_live
from review_authorization import require_review_authorization


class ReviewAuthorizationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.file = self.root / "review-authorization.json"
        mock_home = patch("review_authorization.config_home", return_value=self.root)
        mock_home.start()
        self.addCleanup(mock_home.stop)
        now = datetime.now(timezone.utc)
        self.permit = dict(lid="abcdefgh", pid="P1001", user_instruction="提交 P1001 此版本的题解审核",
                           issued_at=(now - timedelta(minutes=1)).isoformat(),
                           expires_at=(now + timedelta(minutes=10)).isoformat(),
                           content_sha256=hashlib.sha256(b"body").hexdigest())
        self.policy = dict(version=1, mode="scoped", uid="12345", permits=[self.permit])

    def save(self):
        self.file.write_text(json.dumps(self.policy))

    def require(self):
        require_review_authorization("abcdefgh", uid="12345", pid="P1001", content="body")

    def test_missing_corrupt_blocked_policy_fails_closed(self):
        with self.assertRaises(ValueError):
            self.require()
        for text in ("broken", "[]", "null", '{"version": 1, "mode": "blocked"}'):
            self.file.write_text(text)
            with self.subTest(text=text), self.assertRaises(ValueError):
                self.require()

    def test_scoped_permit_requires_account_article_pid_and_version(self):
        self.save()
        self.require()
        for lid, uid, pid, content in ((None, "12345", "P1001", "body"),
                                       ("otherlid", "12345", "P1001", "body"),
                                       ("abcdefgh", "9", "P1001", "body"),
                                       ("abcdefgh", "12345", "P1002", "body"),
                                       ("abcdefgh", "12345", "P1001", "body\n")):
            with self.subTest(lid=lid, uid=uid, pid=pid, content=content), self.assertRaises(ValueError):
                require_review_authorization(lid, uid=uid, pid=pid, content=content)

    def test_expired_future_unbounded_and_malformed_permits_fail(self):
        now = datetime.now(timezone.utc)
        for key, value in (("expires_at", (now - timedelta(seconds=1)).isoformat()),
                           ("expires_at", (now + timedelta(days=3)).isoformat()),
                           ("issued_at", (now + timedelta(seconds=1)).isoformat()),
                           ("expires_at", "invalid"), ("expires_at", "2026-09-10T12:00:00"),
                           ("user_instruction", ""), ("content_sha256", "bad")):
            self.policy['permits'] = [{**self.permit, key: value}]
            self.save()
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                self.require()

    def test_duplicate_permits_fail(self):
        self.policy['permits'] = [self.permit, self.permit]
        self.save()
        with self.assertRaises(ValueError):
            self.require()

    def test_utc_z_timestamps_work_on_all_supported_python_versions(self):
        for key in ('issued_at', 'expires_at'):
            self.permit[key] = self.permit[key].replace('+00:00', 'Z')
        self.save()
        self.require()

    def test_revocation_is_read_again_without_cache(self):
        self.save()
        self.require()
        self.policy['mode'] = 'blocked'
        self.save()
        with self.assertRaises(ValueError):
            self.require()

    def test_publisher_blocks_before_client_or_other_gates(self):
        with patch('publish.LuoguClient') as client, patch('publish.require_originality_audit') as originality:
            with self.assertRaises(ValueError):
                publish_live(dict(pid='P1001', lid='abcdefgh', content='body'), submit_review=True, policy_checked=True)
            client.assert_not_called()
            originality.assert_not_called()

    def test_direct_client_call_cannot_bypass_lock(self):
        c = LuoguClient(cookie='_uid=12345')
        c.get_article = Mock()
        c.get_csrf_token = Mock()
        c._post_json = Mock()
        with self.assertRaises(ValueError):
            c.request_solution_review('abcdefgh', csrf='existing-token')
        c.get_article.assert_not_called()
        c.get_csrf_token.assert_not_called()
        c._post_json.assert_not_called()

    def test_legacy_confirmation_flags_cannot_override_lock(self):
        source = dict(pid='P1001', lid='abcdefgh', content='body')
        with patch('publish.load_source', return_value=source), patch('publish.LuoguClient') as client:
            result = main(['publish.py', 'P1001', '--lid', 'abcdefgh', '--live', '--submit-review',
                           '--eligibility', 'agent-generated', '--confirm-account-exception',
                           '--confirm-current-policy'])
        self.assertEqual(result, 1)
        client.assert_not_called()

    def test_valid_scoped_client_request_uses_live_body(self):
        self.save()
        c = LuoguClient(cookie='_uid=12345')
        c.get_article = Mock(return_value=dict(solutionFor='P1001', content='body', contentFull=True))
        c.get_csrf_token = Mock(return_value='token')
        c._post_json = Mock(return_value={'data': {'article': {'promoteStatus': 1}}})
        self.assertEqual(c.request_solution_review('abcdefgh')['promoteStatus'], 1)
        c.get_article.assert_called_once_with('abcdefgh')
        c._post_json.assert_called_once()

    def test_client_rechecks_after_csrf_before_post(self):
        self.save()
        c = LuoguClient(cookie='_uid=12345')
        c.get_article = Mock(return_value=dict(solutionFor='P1001', content='body', contentFull=True))
        c._post_json = Mock()
        def revoke(*args):
            self.policy['mode'] = 'blocked'
            self.save()
            return 'token'
        c.get_csrf_token = Mock(side_effect=revoke)
        with self.assertRaises(ValueError):
            c.request_solution_review('abcdefgh')
        c._post_json.assert_not_called()

    def test_client_rejects_changed_remote_body(self):
        self.save()
        c = LuoguClient(cookie='_uid=12345')
        c.get_article = Mock(return_value=dict(solutionFor='P1001', content='changed', contentFull=True))
        c._post_json = Mock()
        with self.assertRaises(ValueError):
            c.request_solution_review('abcdefgh', csrf='token')
        c._post_json.assert_not_called()


if __name__ == '__main__':
    unittest.main()
