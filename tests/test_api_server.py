"""HTTP-level tests for customer API keys, local metering, and guarded agent runs."""
from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

import api_server

ADMIN_KEY = "admin-test-secret-32-chars-long-value"


class FakeRunner:
    calls: list[dict[str, Any]] = []
    result: dict[str, Any] = {
        "success": True,
        "agent": {"id": "test"},
        "generation": {"provider": "openai", "demo": False, "text": "done"},
        "tool_results": {},
        "errors": [],
    }

    def __init__(self, **kwargs: Any) -> None:
        self.agent = kwargs

    def run(self, prompt: str, **kwargs: Any) -> dict[str, Any]:
        self.calls.append({"agent": self.agent, "prompt": prompt, **kwargs})
        return {**self.result, "tool_results": dict(self.result.get("tool_results", {}))}


@pytest.fixture
def client(tmp_path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("MONETIZATION_DB_PATH", str(tmp_path / "test-ledger.sqlite3"))
    monkeypatch.delenv("HUB_ADMIN_KEY", raising=False)
    monkeypatch.delenv("HUB_API_KEY", raising=False)
    monkeypatch.setenv("CREDITS_PER_RUN", "1")
    api_server._stores.cache_clear()
    FakeRunner.calls = []
    FakeRunner.result = {
        "success": True,
        "agent": {"id": "test"},
        "generation": {"provider": "openai", "demo": False, "text": "done"},
        "tool_results": {},
        "errors": [],
    }
    monkeypatch.setattr(api_server, "AgentTemplate", FakeRunner)
    with TestClient(api_server.app) as test_client:
        yield test_client
    api_server._stores.cache_clear()


def admin_headers() -> dict[str, str]:
    return {"X-Admin-Key": ADMIN_KEY}


def provision(client: TestClient, monkeypatch: pytest.MonkeyPatch, credits: int = 5,
              approve: list[str] | None = None) -> str:
    monkeypatch.setenv("HUB_ADMIN_KEY", ADMIN_KEY)
    synced = client.post("/admin/agents/sync-manifests", headers=admin_headers())
    assert synced.status_code == 200
    assert synced.json()["count"] == 6
    for agent_id in approve or []:
        response = client.post(
            f"/admin/agents/{agent_id}/status", headers=admin_headers(), json={"status": "approved"}
        )
        assert response.status_code == 200
    created = client.post(
        "/admin/clients", headers=admin_headers(),
        json={"client_id": "client-one", "display_name": "Client One"},
    )
    assert created.status_code == 201
    key_response = client.post(
        "/admin/clients/client-one/keys", headers=admin_headers(), json={"label": "test"}
    )
    assert key_response.status_code == 201
    raw_key = key_response.json()["api_key"]
    if credits:
        grant = client.post(
            "/admin/clients/client-one/credits", headers=admin_headers(),
            json={"credits": credits, "reason": "test_credit", "reference": "test-ref"},
        )
        assert grant.status_code == 200
    return raw_key


def test_public_health_catalog_and_swagger(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(api_server.llm_provider, "get_provider_statuses", lambda: [{"provider": "demo", "available": True}])
    assert client.get("/health").json() == {"status": "ok"}
    assert client.get("/providers").status_code == 200
    response = client.get("/agents")
    assert response.status_code == 200
    cards = response.json()
    assert len(cards) == 5
    assert {card["category"] for card in cards} == {"programming", "research", "automation", "content", "multi-agent"}
    assert client.get("/agents/programming-helper").status_code == 200
    assert client.get("/agents/missing").status_code == 404
    assert client.get("/docs").status_code == 200


def test_demo_runs_without_customer_key_or_charge(client: TestClient) -> None:
    response = client.post("/agents/content-drafter/run", json={"prompt": "Draft a greeting", "provider": "demo"})
    assert response.status_code == 200
    assert response.json()["generation"]["demo"] is False  # Fake runner response only.
    assert "billing" not in response.json()
    assert FakeRunner.calls[-1]["selected_tools"] == []


def test_paid_run_requires_customer_key(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "not-returned")
    response = client.post("/agents/programming-helper/run", json={"prompt": "Use a model", "provider": "openai"})
    assert response.status_code == 401
    assert FakeRunner.calls == []


def test_admin_routes_fail_closed_without_admin_secret(client: TestClient) -> None:
    assert client.get("/admin/monetization/summary").status_code == 503
    assert client.post("/admin/clients", json={"client_id": "c1", "display_name": "Client"}).status_code == 503


def test_admin_creates_clients_keys_and_manual_credit_ledger(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HUB_ADMIN_KEY", ADMIN_KEY)
    assert client.post("/admin/clients", headers={"X-Admin-Key": "wrong"},
                       json={"client_id": "client-one", "display_name": "Client One"}).status_code == 401
    created = client.post("/admin/clients", headers=admin_headers(),
                          json={"client_id": "client-one", "display_name": "Client One"})
    assert created.status_code == 201
    issued = client.post("/admin/clients/client-one/keys", headers=admin_headers(), json={"label": "one-time"})
    assert issued.status_code == 201
    raw_key = issued.json()["api_key"]
    assert raw_key.startswith("uach_")
    grant = client.post("/admin/clients/client-one/credits", headers=admin_headers(),
                        json={"credits": 9, "reason": "manual_test", "reference": "invoice-test-001"})
    assert grant.json()["balance"] == 9
    profile = client.get("/admin/clients/client-one", headers=admin_headers()).json()
    assert profile["credits_balance"] == 9
    assert raw_key not in str(profile)  # Retrieved key listings never reveal plaintext.
    assert client.delete(f"/admin/keys/{issued.json()['key_id']}", headers=admin_headers()).status_code == 200


def test_manifest_registration_and_explicit_approval(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    key = provision(client, monkeypatch, approve=[])
    response = client.post("/agents/programming-helper/run", headers={"X-API-Key": key},
                           json={"prompt": "Run model", "provider": "openai"})
    assert response.status_code == 409
    assert FakeRunner.calls == []
    agents = client.get("/admin/agents", headers=admin_headers()).json()
    assert all(record["status"] == "pending_review" for record in agents)


def test_paid_run_charges_one_credit_and_records_80_20(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    key = provision(client, monkeypatch, credits=5, approve=["programming-helper"])
    response = client.post("/agents/programming-helper/run", headers={"X-API-Key": key},
                           json={"prompt": "Explain a function", "provider": "openai"})
    assert response.status_code == 200
    assert response.json()["billing"]["status"] == "charged"
    assert response.json()["billing"]["credits_charged"] == 1
    assert response.json()["billing"]["balance"] == 4
    summary = client.get("/admin/monetization/summary", headers=admin_headers()).json()
    assert summary["gross_microusd"] == 10_000
    assert summary["developer_microusd"] == 8_000
    assert summary["platform_microusd"] == 2_000


def test_demo_fallback_refunds_precharged_credit(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    key = provision(client, monkeypatch, credits=5, approve=["programming-helper"])
    FakeRunner.result = {**FakeRunner.result, "generation": {"provider": "demo", "demo": True, "text": "fallback"}}
    response = client.post("/agents/programming-helper/run", headers={"X-API-Key": key},
                           json={"prompt": "Try unavailable provider", "provider": "openai"})
    assert response.status_code == 200
    assert response.json()["billing"]["status"] == "refunded"
    assert response.json()["billing"]["credits_charged"] == 0
    assert response.json()["billing"]["balance"] == 5
    summary = client.get("/admin/monetization/summary", headers=admin_headers()).json()
    assert summary["usage_count"] == 0


def test_insufficient_credits_stop_run_before_provider_call(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    key = provision(client, monkeypatch, credits=0, approve=["programming-helper"])
    response = client.post("/agents/programming-helper/run", headers={"X-API-Key": key},
                           json={"prompt": "Run", "provider": "openai"})
    assert response.status_code == 402
    assert FakeRunner.calls == []


def test_provider_and_tool_allowlists_are_enforced(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    key = provision(client, monkeypatch, approve=["content-drafter"])
    response = client.post("/agents/content-drafter/run", headers={"X-API-Key": key},
                           json={"prompt": "Search", "selected_tools": ["search_web"]})
    assert response.status_code == 422
    assert FakeRunner.calls == []


def test_rootless_code_executor_is_required_and_reservation_refunded(client: TestClient,
                                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    key = provision(client, monkeypatch, approve=["programming-helper"])
    monkeypatch.setattr(api_server.code_executor_tool, "_docker_is_rootless", lambda: False)
    monkeypatch.setattr(api_server.code_executor_tool, "_image_is_present", lambda: True)
    response = client.post(
        "/agents/programming-helper/run", headers={"X-API-Key": key},
        json={"prompt": "Run", "selected_tools": ["execute_python"],
              "tool_inputs": {"execute_python": {"code": "print('safe')"}}},
    )
    assert response.status_code == 503
    assert client.get("/admin/clients/client-one", headers=admin_headers()).json()["credits_balance"] == 5


def test_uploaded_file_analysis_requires_key_approval_and_credits(client: TestClient,
                                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    key = provision(client, monkeypatch, credits=4, approve=["file-analyzer"])
    unauthenticated = client.post("/tools/analyze", files={"file": ("note.txt", b"hello", "text/plain")})
    assert unauthenticated.status_code == 401
    response = client.post("/tools/analyze", headers={"X-API-Key": key},
                           files={"file": ("note.txt", b"hello safe world", "text/plain")})
    assert response.status_code == 200
    assert response.json()["extracted_text"] == "hello safe world"
    assert response.json()["billing"]["credits_charged"] == 1
    assert client.get("/admin/clients/client-one", headers=admin_headers()).json()["credits_balance"] == 3


def test_oversized_file_is_rejected_and_credit_returned(client: TestClient,
                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    key = provision(client, monkeypatch, credits=4, approve=["file-analyzer"])
    response = client.post("/tools/analyze", headers={"X-API-Key": key},
                           files={"file": ("large.txt", b"x" * (2_000_001), "text/plain")})
    assert response.status_code == 413
    assert client.get("/admin/clients/client-one", headers=admin_headers()).json()["credits_balance"] == 4
