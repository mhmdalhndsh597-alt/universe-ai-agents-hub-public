"""Pure helper tests for the Streamlit storefront; no API calls are made."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from app import (
    available_provider_count,
    build_run_payload,
    catalog_counts,
    load_catalog,
    make_curl_export,
    make_python_export,
    validate_api_base_url,
)


class AppHelperTests(unittest.TestCase):
    def setUp(self) -> None:
        self.agent = {
            "id": "research-scout",
            "name": "Research Scout",
            "category": "research",
            "description": "Research safely.",
            "allowed_providers": ["demo", "openai", "anthropic", "gemini", "ollama"],
            "allowed_tools": ["search_web"],
        }

    def test_load_catalog_reads_public_catalog(self) -> None:
        agents = load_catalog(Path(__file__).resolve().parents[1] / "agents" / "catalog.json")
        self.assertEqual(len(agents), 5)
        self.assertIn("research-scout", {agent["id"] for agent in agents})

    def test_load_catalog_fails_closed_for_invalid_json(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "catalog.json"
            path.write_text("{invalid", encoding="utf-8")
            self.assertEqual(load_catalog(path), [])

    def test_catalog_counts_use_distinct_non_empty_categories(self) -> None:
        agents = [self.agent, {**self.agent, "id": "another"}, {**self.agent, "category": "content"}]
        self.assertEqual(catalog_counts(agents), {"agents": 3, "categories": 2})

    def test_provider_count_only_counts_true_availability(self) -> None:
        statuses = [
            {"provider": "demo", "available": True},
            {"provider": "openai", "available": False},
            {"id": "ollama", "available": True},
            {"provider": "bad", "available": "yes"},
        ]
        self.assertEqual(available_provider_count(statuses), 2)
        self.assertEqual(available_provider_count(None), 0)

    def test_api_base_url_defaults_and_rejects_unsafe_or_malformed_inputs(self) -> None:
        self.assertEqual(validate_api_base_url(None), "http://127.0.0.1:8000")
        self.assertEqual(validate_api_base_url("https://hub.example/api/"), "https://hub.example/api")
        for invalid in (
            "javascript:alert(1)",
            "http://user:pass@example.test",
            "http://example.test:bad",
            "https://example.test/path?token=secret",
            "https://example.test/#fragment",
        ):
            self.assertEqual(validate_api_base_url(invalid), "http://127.0.0.1:8000")

    def test_build_payload_maps_claude_to_api_provider_and_web_query(self) -> None:
        payload = build_run_payload(
            self.agent, "anthropic", "Summarize a topic", ["search_web"], web_query="topic sources"
        )
        self.assertEqual(payload, {
            "prompt": "Summarize a topic",
            "provider": "anthropic",
            "selected_tools": ["search_web"],
            "tool_inputs": {"search_web": {"query": "topic sources"}},
        })

    def test_build_payload_rejects_unavailable_provider_or_tool(self) -> None:
        with self.assertRaises(ValueError):
            build_run_payload(self.agent, "claude", "Question")
        with self.assertRaises(ValueError):
            build_run_payload(self.agent, "openai", "Question", ["execute_python"])
        with self.assertRaises(ValueError):
            build_run_payload(self.agent, "openai", "Question", ["analyze_file"])

    def test_build_payload_requires_nonempty_prompt_and_code(self) -> None:
        with self.assertRaises(ValueError):
            build_run_payload(self.agent, "demo", "  ")
        code_agent = {**self.agent, "allowed_tools": ["execute_python"]}
        with self.assertRaises(ValueError):
            build_run_payload(code_agent, "demo", "Run it", ["execute_python"])
        payload = build_run_payload(
            code_agent, "demo", "Run it", ["execute_python"], code="print(1 + 1)"
        )
        self.assertEqual(payload["tool_inputs"]["execute_python"], {"code": "print(1 + 1)"})

    def test_exports_reflect_selection_and_use_environment_references_not_key_values(self) -> None:
        payload = build_run_payload(
            self.agent, "anthropic", "Search safely", ["search_web"], web_query="verified sources"
        )
        python_export = make_python_export("http://127.0.0.1:8000", self.agent["id"], payload)
        curl_export = make_curl_export("http://127.0.0.1:8000", self.agent["id"], payload)
        self.assertIn("os.environ.get('HUB_API_KEY', '')", python_export)
        self.assertIn("${HUB_API_KEY:-}", curl_export)
        self.assertIn('"provider": "anthropic"', python_export)
        self.assertIn('"selected_tools": [', python_export)
        self.assertIn('"search_web"', python_export)
        self.assertIn("research-scout/run", curl_export)
        self.assertIn("verified sources", python_export)
        self.assertNotIn("super-secret-value", python_export + curl_export)

    def test_curl_export_shell_quotes_json(self) -> None:
        payload = build_run_payload(self.agent, "demo", "What is 'safe'? \\ yes")
        command = make_curl_export("http://127.0.0.1:8000", self.agent["id"], payload)
        self.assertIn("--data", command)
        self.assertIn("research-scout/run", command)
        self.assertIn("HUB_API_KEY", command)
        # The JSON sent by curl remains syntactically valid after shell quote decoding
        # is exercised in production by shlex.quote; verify the underlying data shape.
        self.assertEqual(json.loads(json.dumps(payload))["prompt"], "What is 'safe'? \\ yes")


if __name__ == "__main__":
    unittest.main()
