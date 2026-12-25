"""Fail-closed FastAPI service for the public agent catalog and local metering ledger.

The service never charges payment cards or pays developers. Customer credits and
80/20 attribution are recorded in a local SQLite database only.
"""
from __future__ import annotations

import hmac
import json
import os
import secrets
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, File, Header, HTTPException, UploadFile
from pydantic import BaseModel, ConfigDict, Field, field_validator
from dotenv import load_dotenv
from core import llm_provider
from core.monetization.api_key_manager import APIKeyManager
from core.monetization.developer_registry import discover_manifests, validate_manifest
from core.monetization.metering_engine import MeteringEngine
from core.tools import code_executor_tool, file_analyzer_tool
from templates.agent_template import AgentTemplate

load_dotenv(override=False)

_API_PROVIDERS = frozenset({"demo", "auto", "openai", "gemini", "anthropic", "ollama"})
_API_TOOLS = frozenset({"search_web", "execute_python", "github_issues", "github_pull_requests"})
_CATALOG_PATH = Path(__file__).resolve().parent / "agents" / "catalog.json"
_MANIFEST_ROOT = Path(__file__).resolve().parent / "agents"


def _read_catalog() -> dict[str, dict[str, Any]]:
    """Load and validate the small static public catalog; never load registry.json."""
    with _CATALOG_PATH.open("r", encoding="utf-8") as catalog_file:
        raw = json.load(catalog_file)
    if not isinstance(raw, dict) or raw.get("schema_version") != "1.0":
        raise RuntimeError("invalid public catalog")
    cards = raw.get("agents")
    if not isinstance(cards, list):
        raise RuntimeError("invalid public catalog")
    catalog: dict[str, dict[str, Any]] = {}
    required = {"id", "name", "category", "description", "allowed_providers", "allowed_tools"}
    for card in cards:
        if not isinstance(card, dict) or set(card) != required:
            raise RuntimeError("invalid public catalog")
        agent_id, providers, tools = card.get("id"), card.get("allowed_providers"), card.get("allowed_tools")
        if (
            not isinstance(agent_id, str) or not agent_id or agent_id in catalog
            or not all(isinstance(card.get(key), str) and card[key].strip() for key in ("name", "category", "description"))
            or not isinstance(providers, list) or not providers
            or any(not isinstance(item, str) or item not in _API_PROVIDERS for item in providers)
            or len(providers) != len(set(providers))
            or not isinstance(tools, list)
            or any(not isinstance(item, str) or item not in _API_TOOLS for item in tools)
            or len(tools) != len(set(tools))
        ):
            raise RuntimeError("invalid public catalog")
        catalog[agent_id] = {
            "id": agent_id, "name": card["name"], "category": card["category"],
            "description": card["description"], "allowed_providers": tuple(providers),
            "allowed_tools": tuple(tools),
        }
    return catalog


CATALOG = _read_catalog()


@lru_cache(maxsize=4)
def _stores(db_path: str | None) -> tuple[APIKeyManager, MeteringEngine]:
    return APIKeyManager(db_path), MeteringEngine(db_path)


def _db_path() -> str | None:
    return os.environ.get("MONETIZATION_DB_PATH") or None


def _keys() -> APIKeyManager:
    return _stores(_db_path())[0]


def _meter() -> MeteringEngine:
    return _stores(_db_path())[1]


def _run_credit_cost() -> int:
    raw = os.environ.get("CREDITS_PER_RUN", "1")
    try:
        value = int(raw)
    except (TypeError, ValueError):
        raise HTTPException(status_code=503, detail="CREDITS_PER_RUN is misconfigured.") from None
    if value < 1 or value > 1000:
        raise HTTPException(status_code=503, detail="CREDITS_PER_RUN is misconfigured.")
    return value


class AgentRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)
    prompt: str = Field(min_length=1, max_length=8_000)
    provider: Literal["demo", "auto", "openai", "gemini", "anthropic", "ollama"] = "demo"
    selected_tools: list[str] = Field(default_factory=list, max_length=len(_API_TOOLS))
    tool_inputs: dict[str, dict[str, Any]] = Field(default_factory=dict)

    @field_validator("prompt")
    @classmethod
    def prompt_must_contain_non_whitespace(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("prompt must contain non-whitespace characters")
        return value

    @field_validator("selected_tools")
    @classmethod
    def selected_tools_must_be_unique(cls, value: list[str]) -> list[str]:
        if len(value) != len(set(value)):
            raise ValueError("selected_tools must not contain duplicates")
        return value


class ClientCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    client_id: str = Field(min_length=2, max_length=100, pattern=r"^[a-z0-9][a-z0-9-]*$")
    display_name: str = Field(min_length=1, max_length=120)


class IssueKeyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str = Field(default="default", min_length=1, max_length=80)


class CreditGrantRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    credits: int = Field(ge=1, le=10_000_000)
    reason: str = Field(min_length=1, max_length=200)
    reference: str = Field(min_length=1, max_length=128)


class ManifestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    agent_id: str = Field(min_length=2, max_length=63, pattern=r"^[a-z0-9][a-z0-9-]*$")
    developer_id: str = Field(min_length=2, max_length=63, pattern=r"^[a-z0-9][a-z0-9-]*$")
    name: str = Field(min_length=2, max_length=100)
    description: str = Field(min_length=8, max_length=2000)
    category: str = Field(min_length=2, max_length=32)
    developer_share_percent: int
    platform_share_percent: int
    status: Literal["draft", "pending_review", "approved", "suspended"] = "pending_review"
    version: str = Field(default="1.0.0", max_length=32)


class AgentStatusRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["pending_review", "approved", "suspended"]


def _require_admin(admin_key: str | None) -> None:
    expected = os.environ.get("HUB_ADMIN_KEY", "")
    if len(expected) < 32:
        raise HTTPException(status_code=503, detail="Admin endpoints are not configured.")
    candidate = admin_key.encode("utf-8") if isinstance(admin_key, str) else b""
    if not hmac.compare_digest(candidate, expected.encode("utf-8")):
        raise HTTPException(status_code=401, detail="A valid X-Admin-Key is required.",
                            headers={"WWW-Authenticate": "ApiKey"})


def _require_customer(api_key: str | None) -> dict[str, str]:
    if not api_key:
        raise HTTPException(status_code=401, detail="A customer X-API-Key is required.",
                            headers={"WWW-Authenticate": "ApiKey"})
    try:
        customer = _keys().authenticate(api_key)
    except Exception:
        raise HTTPException(status_code=503, detail="Customer key service is unavailable.") from None
    if customer is None:
        raise HTTPException(status_code=401, detail="Invalid or revoked API key.",
                            headers={"WWW-Authenticate": "ApiKey"})
    return customer


def _reserve(client_id: str, agent_id: str, request_id: str) -> dict[str, Any]:
    try:
        return _meter().reserve_usage(client_id, agent_id, _run_credit_cost(), request_id)
    except ValueError as exc:
        message = str(exc)
        if "insufficient credits" in message:
            raise HTTPException(status_code=402, detail="Insufficient credits.") from exc
        if "approved" in message:
            raise HTTPException(status_code=409, detail="Agent is not approved for metered runs.") from exc
        raise HTTPException(status_code=503, detail="Metering service is unavailable.") from None
    except Exception:
        raise HTTPException(status_code=503, detail="Metering service is unavailable.") from None


def _finalize(request_id: str, successful: bool) -> dict[str, Any]:
    try:
        return _meter().finalize_usage(request_id, successful)
    except Exception:
        # A reservation remains visible to administrators for reconciliation.
        raise HTTPException(status_code=503, detail="Usage settlement is pending reconciliation.") from None


def _rootless_executor_ready() -> bool:
    try:
        return bool(code_executor_tool._docker_is_rootless() and code_executor_tool._image_is_present())
    except Exception:
        return False


def _public_card(card: dict[str, Any]) -> dict[str, Any]:
    return {**card, "allowed_providers": list(card["allowed_providers"]),
            "allowed_tools": list(card["allowed_tools"])}


app = FastAPI(
    title="Universe AI Agents Hub API",
    description="Public demo catalog with customer API keys and local 80/20 usage metering.",
    version="1.1.0",
)


@app.get("/health", tags=["public"])
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/providers", tags=["public"])
def providers() -> list[dict[str, Any]]:
    try:
        return llm_provider.get_provider_statuses()
    except Exception:
        raise HTTPException(status_code=503, detail="Provider status is unavailable.") from None


@app.get("/agents", tags=["public"])
def agents() -> list[dict[str, Any]]:
    return [_public_card(card) for card in CATALOG.values()]


@app.get("/agents/{agent_id}", tags=["public"])
def get_agent(agent_id: str) -> dict[str, Any]:
    card = CATALOG.get(agent_id)
    if card is None:
        raise HTTPException(status_code=404, detail="Agent not found.")
    return _public_card(card)


@app.post("/agents/{agent_id}/run", tags=["runs"])
def run_agent(
    agent_id: str,
    request: AgentRunRequest,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
) -> dict[str, Any]:
    """Run demo for free; any real provider/tool run needs a customer key and credits."""
    card = CATALOG.get(agent_id)
    if card is None:
        raise HTTPException(status_code=404, detail="Agent not found.")
    if request.provider not in card["allowed_providers"]:
        raise HTTPException(status_code=422, detail="Provider is not allowed for this agent.")
    if any(tool not in card["allowed_tools"] for tool in request.selected_tools):
        raise HTTPException(status_code=422, detail="One or more tools are not allowed for this agent.")
    if any(tool not in _API_TOOLS for tool in request.selected_tools):
        raise HTTPException(status_code=422, detail="One or more tools are not available through this API.")
    if "execute_python" in request.selected_tools and not _rootless_executor_ready():
        raise HTTPException(status_code=503, detail="The rootless code sandbox is unavailable.")

    billed = request.provider != "demo" or bool(request.selected_tools)
    customer: dict[str, str] | None = None
    reservation: dict[str, Any] | None = None
    request_id = secrets.token_hex(16)
    if billed:
        customer = _require_customer(x_api_key)
        reservation = _reserve(customer["client_id"], agent_id, request_id)

    try:
        runner = AgentTemplate(id=card["id"], name=card["name"], description=card["description"],
                               available_tools=card["allowed_tools"])
        result = runner.run(request.prompt, provider=request.provider,
                            selected_tools=request.selected_tools, tool_inputs=request.tool_inputs)
    except ValueError as exc:
        if reservation:
            _finalize(request_id, successful=False)
        raise HTTPException(status_code=422, detail="Invalid agent run request.") from exc
    except Exception:
        if reservation:
            _finalize(request_id, successful=False)
        raise HTTPException(status_code=502, detail="Agent run failed; reserved credits were returned.") from None

    if reservation and customer:
        generation = result.get("generation", {})
        tool_results = result.get("tool_results", {})
        tool_work_succeeded = any(
            isinstance(entry, dict) and entry.get("ok") is True for entry in tool_results.values()
        )
        completed_billable_work = (
            isinstance(generation, dict) and generation.get("demo") is not True
        ) or tool_work_succeeded
        settled = _finalize(request_id, successful=completed_billable_work)
        result["billing"] = {
            "status": settled["status"],
            "credits_charged": settled["credits_charged"] if settled["status"] == "charged" else 0,
            "balance": _meter().get_client_balance(customer["client_id"]),
            "request_id": request_id,
            "note": "Local credit ledger only; no payment or payout was made.",
        }
    return result


@app.post("/tools/analyze", tags=["tools"])
async def analyze_uploaded_file(
    file: UploadFile = File(...),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
) -> dict[str, Any]:
    """Analyze an uploaded file in memory; paths are never accepted or persisted."""
    customer = _require_customer(x_api_key)
    request_id = secrets.token_hex(16)
    _reserve(customer["client_id"], "file-analyzer", request_id)
    filename = Path(file.filename or "upload.txt").name
    try:
        content = await file.read(file_analyzer_tool.MAX_BYTES + 1)
        if len(content) > file_analyzer_tool.MAX_BYTES:
            _finalize(request_id, successful=False)
            raise HTTPException(status_code=413, detail="File exceeds the 2 MB limit.")
        try:
            result = file_analyzer_tool.analyze_bytes(filename, content)
        except ValueError:
            _finalize(request_id, successful=False)
            raise HTTPException(status_code=415, detail="Unsupported or invalid file.") from None
        settled = _finalize(request_id, successful=True)
        result["billing"] = {
            "status": settled["status"], "credits_charged": settled["credits_charged"],
            "balance": _meter().get_client_balance(customer["client_id"]),
            "request_id": request_id, "note": "Local credit ledger only; no payment or payout was made.",
        }
        return result
    except HTTPException:
        raise
    except Exception:
        _finalize(request_id, successful=False)
        raise HTTPException(status_code=422, detail="File analysis failed; reserved credits were returned.") from None
    finally:
        await file.close()


@app.get("/admin/monetization/summary", tags=["admin"])
def monetization_summary(x_admin_key: str | None = Header(default=None, alias="X-Admin-Key")) -> dict[str, Any]:
    _require_admin(x_admin_key)
    return _meter().platform_summary()


@app.get("/admin/developers/{developer_id}/summary", tags=["admin"])
def developer_summary(developer_id: str, x_admin_key: str | None = Header(default=None, alias="X-Admin-Key")) -> dict[str, Any]:
    _require_admin(x_admin_key)
    return _meter().developer_summary(developer_id)


@app.get("/admin/agents", tags=["admin"])
def list_registered_agents(x_admin_key: str | None = Header(default=None, alias="X-Admin-Key")) -> list[dict[str, Any]]:
    _require_admin(x_admin_key)
    return _meter().list_agents()


@app.post("/admin/agents/sync-manifests", tags=["admin"])
def sync_manifests(x_admin_key: str | None = Header(default=None, alias="X-Admin-Key")) -> dict[str, Any]:
    """Read safe manifests beneath agents/; every new/changed entry stays pending review."""
    _require_admin(x_admin_key)
    try:
        manifests = discover_manifests(_MANIFEST_ROOT)
        registered = [_meter().register_agent(manifest) for manifest in manifests]
        return {"count": len(registered), "agents": registered,
                "note": "New or changed agents require explicit admin approval before metered use."}
    except (OSError, ValueError, json.JSONDecodeError):
        raise HTTPException(status_code=422, detail="One or more agent manifests are invalid.") from None


@app.post("/admin/agents/register", tags=["admin"])
def register_manifest(manifest: ManifestRequest, x_admin_key: str | None = Header(default=None, alias="X-Admin-Key")) -> dict[str, Any]:
    _require_admin(x_admin_key)
    data = manifest.model_dump()
    errors = validate_manifest(data)
    if errors:
        raise HTTPException(status_code=422, detail="Invalid manifest; split must be exactly 80/20 and secrets are forbidden.")
    try:
        return _meter().register_agent(data)
    except ValueError:
        raise HTTPException(status_code=422, detail="Invalid agent manifest.") from None


@app.post("/admin/agents/{agent_id}/status", tags=["admin"])
def set_agent_status(agent_id: str, request: AgentStatusRequest,
                     x_admin_key: str | None = Header(default=None, alias="X-Admin-Key")) -> dict[str, str]:
    _require_admin(x_admin_key)
    if not _meter().set_agent_status(agent_id, request.status):
        raise HTTPException(status_code=404, detail="Registered agent not found.")
    return {"agent_id": agent_id, "status": request.status}


@app.post("/admin/clients", status_code=201, tags=["admin"])
def create_client(request: ClientCreateRequest,
                  x_admin_key: str | None = Header(default=None, alias="X-Admin-Key")) -> dict[str, Any]:
    _require_admin(x_admin_key)
    try:
        return _keys().create_client(request.client_id, request.display_name)
    except Exception:
        raise HTTPException(status_code=409, detail="Client could not be created.") from None


@app.post("/admin/clients/{client_id}/keys", status_code=201, tags=["admin"])
def issue_client_key(client_id: str, request: IssueKeyRequest,
                     x_admin_key: str | None = Header(default=None, alias="X-Admin-Key")) -> dict[str, str]:
    _require_admin(x_admin_key)
    try:
        return _keys().issue_key(client_id, request.label)
    except ValueError:
        raise HTTPException(status_code=404, detail="Client not found.") from None
    except Exception:
        raise HTTPException(status_code=409, detail="API key could not be issued.") from None


@app.post("/admin/clients/{client_id}/credits", tags=["admin"])
def grant_client_credits(client_id: str, request: CreditGrantRequest,
                         x_admin_key: str | None = Header(default=None, alias="X-Admin-Key")) -> dict[str, Any]:
    _require_admin(x_admin_key)
    try:
        return _keys().grant_credits(client_id, request.credits, request.reason, request.reference)
    except ValueError:
        raise HTTPException(status_code=404, detail="Client not found or credit grant invalid.") from None
    except Exception:
        raise HTTPException(status_code=503, detail="Credit ledger is unavailable.") from None


@app.get("/admin/clients/{client_id}", tags=["admin"])
def get_client(client_id: str, x_admin_key: str | None = Header(default=None, alias="X-Admin-Key")) -> dict[str, Any]:
    _require_admin(x_admin_key)
    try:
        balance = _keys().get_balance(client_id)
        return {"client_id": client_id, "credits_balance": balance,
                "keys": _keys().list_keys(client_id)}
    except ValueError:
        raise HTTPException(status_code=404, detail="Client not found.") from None


@app.delete("/admin/keys/{key_id}", tags=["admin"])
def revoke_client_key(key_id: str, x_admin_key: str | None = Header(default=None, alias="X-Admin-Key")) -> dict[str, Any]:
    _require_admin(x_admin_key)
    if not _keys().revoke_key(key_id):
        raise HTTPException(status_code=404, detail="Active API key not found.")
    return {"key_id": key_id, "revoked": True}


__all__ = ["app", "AgentRunRequest", "CATALOG"]
