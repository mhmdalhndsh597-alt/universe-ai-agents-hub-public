import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from core.monetization.api_key_manager import APIKeyManager
from core.monetization.developer_registry import load_manifest, validate_manifest
from core.monetization.metering_engine import MeteringEngine


class MonetizationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "ledger.sqlite3"
        self.meter = MeteringEngine(self.db_path)
        self.keys = APIKeyManager(self.db_path)
        self.keys.create_client("client-one", "Client One")
        self.keys.grant_credits("client-one", 10, "test_top_up", "test-001")
        self.manifest = {
            "agent_id": "research-agent", "developer_id": "dev-one", "name": "Research Agent",
            "description": "Researches public information for approved use.", "category": "research",
            "developer_share_percent": 80, "platform_share_percent": 20, "status": "approved",
        }
        self.meter.register_agent(self.manifest)
        self.meter.set_agent_status("research-agent", "approved")

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_manifest_requires_exact_80_20_split(self):
        invalid = dict(self.manifest, developer_share_percent=70, platform_share_percent=30)
        self.assertTrue(any("exactly 80" in e for e in validate_manifest(invalid)))
        self.assertTrue(any("exactly 20" in e for e in validate_manifest(invalid)))

    def test_manifest_rejects_secret_fields(self):
        invalid = dict(self.manifest, api_key="do-not-store")
        self.assertTrue(any("unsupported field" in e or "secret-like" in e for e in validate_manifest(invalid)))

    def test_manifest_must_use_expected_filename(self):
        path = Path(self.temp_dir.name) / "manifest.json"
        path.write_text(json.dumps(self.manifest), encoding="utf-8")
        with self.assertRaises(ValueError):
            load_manifest(path)

    def test_manifest_registration_requires_explicit_admin_approval(self):
        draft = dict(self.manifest, agent_id="new-agent", status="approved")
        self.meter.register_agent(draft)
        status = {agent["agent_id"]: agent["status"] for agent in self.meter.list_agents()}
        self.assertEqual(status["new-agent"], "pending_review")
        self.meter.set_agent_status("new-agent", "approved")
        status = {agent["agent_id"]: agent["status"] for agent in self.meter.list_agents()}
        self.assertEqual(status["new-agent"], "approved")

    def test_reservation_debits_before_run_then_settlement_records_80_20(self):
        reserved = self.meter.reserve_usage("client-one", "research-agent", 2, "request-1")
        self.assertEqual(reserved["status"], "reserved")
        self.assertEqual(self.keys.get_balance("client-one"), 8)
        event = self.meter.finalize_usage("request-1", successful=True)
        self.assertEqual(event["status"], "charged")
        self.assertEqual(event["gross_microusd"], 20_000)
        self.assertEqual(event["developer_microusd"], 16_000)
        self.assertEqual(event["platform_microusd"], 4_000)
        self.assertEqual(self.meter.developer_summary("dev-one")["developer_microusd"], 16_000)

    def test_failed_run_refunds_and_is_excluded_from_revenue(self):
        self.meter.reserve_usage("client-one", "research-agent", 2, "request-refund")
        result = self.meter.finalize_usage("request-refund", successful=False)
        self.assertEqual(result["status"], "refunded")
        self.assertEqual(self.keys.get_balance("client-one"), 10)
        self.assertEqual(self.meter.platform_summary()["usage_count"], 0)

    def test_request_id_is_idempotent(self):
        first = self.meter.record_usage("client-one", "research-agent", 2, "request-2")
        second = self.meter.record_usage("client-one", "research-agent", 2, "request-2")
        self.assertEqual(first["request_id"], second["request_id"])
        self.assertEqual(self.keys.get_balance("client-one"), 8)

    def test_insufficient_credits_do_not_create_usage(self):
        with self.assertRaisesRegex(ValueError, "insufficient credits"):
            self.meter.reserve_usage("client-one", "research-agent", 11, "request-3")
        self.assertEqual(self.keys.get_balance("client-one"), 10)
        self.assertEqual(self.meter.platform_summary()["usage_count"], 0)

    def test_unapproved_agent_cannot_be_metered(self):
        draft = dict(self.manifest, agent_id="draft-agent", status="pending_review")
        self.meter.register_agent(draft)
        with self.assertRaisesRegex(ValueError, "approved"):
            self.meter.reserve_usage("client-one", "draft-agent", 1, "request-draft")

    def test_credit_grant_reference_is_idempotent(self):
        first = self.keys.grant_credits("client-one", 4, "manual_test", "unique-ref-001")
        retry = self.keys.grant_credits("client-one", 4, "manual_test", "unique-ref-001")
        self.assertEqual(first["credits_added"], 4)
        self.assertEqual(retry["credits_added"], 0)
        self.assertTrue(retry["idempotent_replay"])
        self.assertEqual(self.keys.get_balance("client-one"), 14)
        with self.assertRaisesRegex(ValueError, "different grant details"):
            self.keys.grant_credits("client-one", 5, "manual_test", "unique-ref-001")

    def test_api_key_is_returned_once_and_only_hash_is_stored(self):
        issued = self.keys.issue_key("client-one", "test key")
        self.assertTrue(issued["api_key"].startswith("uach_"))
        with sqlite3.connect(self.db_path) as db:
            row = db.execute("SELECT key_hash FROM api_keys WHERE key_id=?", (issued["key_id"],)).fetchone()
        self.assertNotEqual(row[0], issued["api_key"])
        self.assertTrue(self.keys.authenticate(issued["api_key"]))
        self.assertIsNone(self.keys.authenticate(issued["api_key"] + "wrong"))

    def test_revoked_key_fails_authentication(self):
        issued = self.keys.issue_key("client-one")
        self.assertTrue(self.keys.revoke_key(issued["key_id"], "client-one"))
        self.assertIsNone(self.keys.authenticate(issued["api_key"]))

    def test_developer_and_platform_summaries_are_separate(self):
        self.meter.record_usage("client-one", "research-agent", 1, "request-4")
        developer = self.meter.developer_summary("dev-one")
        platform = self.meter.platform_summary()
        self.assertEqual(developer["developer_microusd"], 8_000)
        self.assertEqual(platform["platform_microusd"], 2_000)


if __name__ == "__main__":
    unittest.main()
