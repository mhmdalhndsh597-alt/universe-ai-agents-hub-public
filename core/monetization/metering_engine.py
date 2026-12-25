"""Local, auditable usage and revenue-share ledger using integer micro-USD."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .database import connect, initialize_database

# One credit is modeled as $0.01 for this local ledger only. No payment processor
# or bank settlement is connected by this package.
MICRO_USD_PER_CREDIT = 10_000


def _dict(row) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


class MeteringEngine:
    def __init__(self, db_path: str | Path | None = None):
        self.db_path = db_path
        initialize_database(db_path)

    def register_agent(self, manifest: dict[str, Any]) -> dict[str, Any]:
        """Persist a manifest for review; a file can never self-approve an agent."""
        from .developer_registry import validate_manifest

        errors = validate_manifest(manifest)
        if errors:
            raise ValueError("Invalid agent manifest: " + "; ".join(errors))
        agent_id = manifest["agent_id"]
        safe_status = "suspended" if manifest["status"] == "suspended" else "pending_review"
        with connect(self.db_path) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                db.execute(
                    "INSERT INTO developers(developer_id, display_name) VALUES (?, ?) "
                    "ON CONFLICT(developer_id) DO NOTHING",
                    (manifest["developer_id"], manifest["developer_id"]),
                )
                existing = db.execute(
                    "SELECT developer_id, name, category, description, status FROM agents WHERE agent_id=?",
                    (agent_id,),
                ).fetchone()
                if existing is None:
                    db.execute(
                        """INSERT INTO agents(
                            agent_id, developer_id, name, category, description, status,
                            developer_share_percent, platform_share_percent
                        ) VALUES (?, ?, ?, ?, ?, ?, 80, 20)""",
                        (agent_id, manifest["developer_id"], manifest["name"], manifest["category"],
                         manifest["description"], safe_status),
                    )
                else:
                    materially_changed = any(
                        existing[field] != manifest[key]
                        for field, key in (("developer_id", "developer_id"), ("name", "name"),
                                           ("category", "category"), ("description", "description"))
                    )
                    next_status = "suspended" if safe_status == "suspended" else (
                        "pending_review" if materially_changed else existing["status"]
                    )
                    db.execute(
                        """UPDATE agents SET developer_id=?, name=?, category=?, description=?, status=?,
                           developer_share_percent=80, platform_share_percent=20 WHERE agent_id=?""",
                        (manifest["developer_id"], manifest["name"], manifest["category"],
                         manifest["description"], next_status, agent_id),
                    )
                db.commit()
            except Exception:
                db.rollback()
                raise
        return {"agent_id": agent_id, "developer_id": manifest["developer_id"],
                "status": safe_status, "developer_share_percent": 80, "platform_share_percent": 20}

    def set_agent_status(self, agent_id: str, status: str) -> bool:
        if status not in {"pending_review", "approved", "suspended"}:
            raise ValueError("invalid agent status")
        with connect(self.db_path) as db:
            changed = db.execute("UPDATE agents SET status=? WHERE agent_id=?", (status, agent_id)).rowcount
            return changed == 1

    def list_agents(self) -> list[dict[str, Any]]:
        with connect(self.db_path) as db:
            rows = db.execute(
                "SELECT agent_id, developer_id, name, category, status, developer_share_percent, "
                "platform_share_percent, created_at FROM agents ORDER BY agent_id"
            ).fetchall()
            return [dict(row) for row in rows]

    def create_client(self, client_id: str, display_name: str) -> dict[str, Any]:
        if not client_id or len(client_id) > 100 or not display_name or len(display_name) > 120:
            raise ValueError("client_id and display_name must be non-empty and bounded")
        with connect(self.db_path) as db:
            db.execute(
                "INSERT INTO clients(client_id, display_name) VALUES (?, ?) "
                "ON CONFLICT(client_id) DO NOTHING",
                (client_id, display_name),
            )
            row = db.execute("SELECT * FROM clients WHERE client_id=?", (client_id,)).fetchone()
            return _dict(row) or {}

    def reserve_usage(self, client_id: str, agent_id: str, credits: int, request_id: str) -> dict[str, Any]:
        """Atomically reserve credits before invoking a paid provider or tool."""
        if type(credits) is not int or credits <= 0 or credits > 1_000_000:
            raise ValueError("credits must be an integer between 1 and 1000000")
        if not request_id or len(request_id) > 128:
            raise ValueError("request_id must be a non-empty string of at most 128 characters")
        gross = credits * MICRO_USD_PER_CREDIT
        developer_share = gross * 80 // 100
        platform_share = gross - developer_share
        with connect(self.db_path) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                existing = db.execute("SELECT * FROM usage_events WHERE request_id=?", (request_id,)).fetchone()
                if existing is not None:
                    event = _dict(existing)
                    if event["client_id"] != client_id or event["agent_id"] != agent_id:
                        raise ValueError("request_id already belongs to a different usage event")
                    db.commit()
                    return event
                agent = db.execute("SELECT status FROM agents WHERE agent_id=?", (agent_id,)).fetchone()
                if agent is None or agent["status"] != "approved":
                    raise ValueError("agent must be approved before paid usage")
                changed = db.execute(
                    "UPDATE clients SET credits_balance=credits_balance-? WHERE client_id=? AND credits_balance>=?",
                    (credits, client_id, credits),
                ).rowcount
                if changed != 1:
                    raise ValueError("client not found or insufficient credits")
                db.execute(
                    """INSERT INTO usage_events(
                        request_id, client_id, agent_id, credits_charged,
                        gross_microusd, developer_microusd, platform_microusd, status
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 'reserved')""",
                    (request_id, client_id, agent_id, credits, gross, developer_share, platform_share),
                )
                db.execute(
                    "INSERT INTO credit_ledger(client_id, delta_credits, reason, reference) VALUES (?, ?, ?, ?)",
                    (client_id, -credits, "usage_reserved", request_id),
                )
                event = db.execute("SELECT * FROM usage_events WHERE request_id=?", (request_id,)).fetchone()
                db.commit()
                return _dict(event) or {}
            except Exception:
                db.rollback()
                raise

    def finalize_usage(self, request_id: str, successful: bool) -> dict[str, Any]:
        """Settle a reservation or refund it in full when no billable work completed."""
        with connect(self.db_path) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                event = db.execute("SELECT * FROM usage_events WHERE request_id=?", (request_id,)).fetchone()
                if event is None:
                    raise ValueError("usage reservation not found")
                if event["status"] == "reserved":
                    if successful:
                        db.execute("UPDATE usage_events SET status='charged' WHERE request_id=?", (request_id,))
                        db.execute(
                            "UPDATE credit_ledger SET reason='usage_charged' WHERE reference=? AND reason='usage_reserved'",
                            (request_id,),
                        )
                    else:
                        db.execute(
                            "UPDATE clients SET credits_balance=credits_balance+? WHERE client_id=?",
                            (event["credits_charged"], event["client_id"]),
                        )
                        db.execute(
                            "INSERT INTO credit_ledger(client_id, delta_credits, reason, reference) VALUES (?, ?, ?, ?)",
                            (event["client_id"], event["credits_charged"], "usage_refund", request_id),
                        )
                        db.execute("UPDATE usage_events SET status='refunded' WHERE request_id=?", (request_id,))
                settled = db.execute("SELECT * FROM usage_events WHERE request_id=?", (request_id,)).fetchone()
                db.commit()
                return _dict(settled) or {}
            except Exception:
                db.rollback()
                raise

    def record_usage(self, client_id: str, agent_id: str, credits: int, request_id: str) -> dict[str, Any]:
        """Convenience wrapper for already-completed billable use."""
        self.reserve_usage(client_id, agent_id, credits, request_id)
        return self.finalize_usage(request_id, successful=True)

    def get_client_balance(self, client_id: str) -> int:
        with connect(self.db_path) as db:
            row = db.execute("SELECT credits_balance FROM clients WHERE client_id=?", (client_id,)).fetchone()
            if row is None:
                raise ValueError("client not found")
            return int(row["credits_balance"])

    def developer_summary(self, developer_id: str) -> dict[str, Any]:
        with connect(self.db_path) as db:
            row = db.execute(
                """SELECT COUNT(u.request_id) AS usage_count,
                          COALESCE(SUM(u.credits_charged), 0) AS credits_charged,
                          COALESCE(SUM(u.gross_microusd), 0) AS gross_microusd,
                          COALESCE(SUM(u.developer_microusd), 0) AS developer_microusd,
                          COALESCE(SUM(u.platform_microusd), 0) AS platform_microusd
                   FROM agents a LEFT JOIN usage_events u ON u.agent_id=a.agent_id AND u.status='charged'
                   WHERE a.developer_id=?""",
                (developer_id,),
            ).fetchone()
            return _dict(row) or {}

    def platform_summary(self) -> dict[str, Any]:
        with connect(self.db_path) as db:
            row = db.execute(
                """SELECT COUNT(*) AS usage_count,
                          COALESCE(SUM(credits_charged), 0) AS credits_charged,
                          COALESCE(SUM(gross_microusd), 0) AS gross_microusd,
                          COALESCE(SUM(developer_microusd), 0) AS developer_microusd,
                          COALESCE(SUM(platform_microusd), 0) AS platform_microusd
                   FROM usage_events WHERE status='charged'"""
            ).fetchone()
            return _dict(row) or {}
