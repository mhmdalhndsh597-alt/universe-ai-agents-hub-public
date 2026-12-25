"""Hashed API-key lifecycle and local customer credit ledger."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from pathlib import Path
from typing import Any

from .database import connect, initialize_database

KEY_PREFIX = "uach"


class APIKeyManager:
    def __init__(self, db_path: str | Path | None = None):
        self.db_path = db_path
        initialize_database(db_path)

    def create_client(self, client_id: str, display_name: str) -> dict[str, Any]:
        if not client_id or len(client_id) > 100 or not display_name or len(display_name) > 120:
            raise ValueError("client_id and display_name must be non-empty and bounded")
        with connect(self.db_path) as db:
            db.execute(
                "INSERT INTO clients(client_id, display_name) VALUES (?, ?) "
                "ON CONFLICT(client_id) DO NOTHING",
                (client_id, display_name),
            )
            row = db.execute(
                "SELECT client_id, display_name, credits_balance, created_at FROM clients WHERE client_id=?",
                (client_id,),
            ).fetchone()
            return dict(row)

    def grant_credits(self, client_id: str, credits: int, reason: str, reference: str | None = None) -> dict[str, Any]:
        if type(credits) is not int or credits <= 0 or credits > 10_000_000:
            raise ValueError("credits must be a positive integer no greater than 10000000")
        reason = reason.strip() if isinstance(reason, str) else ""
        if not reason or len(reason) > 200:
            raise ValueError("reason must be a non-empty string of at most 200 characters")
        if reference is not None and (not isinstance(reference, str) or not reference or len(reference) > 128):
            raise ValueError("reference must be at most 128 characters")
        with connect(self.db_path) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                client = db.execute("SELECT credits_balance FROM clients WHERE client_id=?", (client_id,)).fetchone()
                if client is None:
                    raise ValueError("client not found")
                if reference is not None:
                    prior = db.execute(
                        "SELECT entry_id, delta_credits, reason FROM credit_ledger "
                        "WHERE client_id=? AND reference=? ORDER BY entry_id LIMIT 1",
                        (client_id, reference),
                    ).fetchone()
                    if prior is not None:
                        if int(prior["delta_credits"]) != credits or prior["reason"] != reason:
                            raise ValueError("reference already used with different grant details")
                        db.commit()
                        return {
                            "client_id": client_id, "credits_added": 0,
                            "balance": int(client["credits_balance"]),
                            "ledger_entry_id": int(prior["entry_id"]), "idempotent_replay": True,
                        }
                changed = db.execute(
                    "UPDATE clients SET credits_balance=credits_balance+? WHERE client_id=?",
                    (credits, client_id),
                ).rowcount
                if changed != 1:
                    raise ValueError("client not found")
                cursor = db.execute(
                    "INSERT INTO credit_ledger(client_id, delta_credits, reason, reference) VALUES (?, ?, ?, ?)",
                    (client_id, credits, reason, reference),
                )
                balance = db.execute(
                    "SELECT credits_balance FROM clients WHERE client_id=?", (client_id,)
                ).fetchone()["credits_balance"]
                db.commit()
                return {"client_id": client_id, "credits_added": credits,
                        "balance": int(balance), "ledger_entry_id": int(cursor.lastrowid),
                        "idempotent_replay": False}
            except Exception:
                db.rollback()
                raise

    def issue_key(self, client_id: str, label: str = "default") -> dict[str, str]:
        if not label or len(label) > 80:
            raise ValueError("label must be a non-empty string of at most 80 characters")
        key_id = uuid.uuid4().hex
        secret = secrets.token_urlsafe(32)
        raw_key = f"{KEY_PREFIX}_{key_id}.{secret}"
        digest = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()
        with connect(self.db_path) as db:
            exists = db.execute("SELECT 1 FROM clients WHERE client_id=?", (client_id,)).fetchone()
            if exists is None:
                raise ValueError("client not found")
            db.execute(
                "INSERT INTO api_keys(key_id, client_id, label, key_prefix, key_hash) VALUES (?, ?, ?, ?, ?)",
                (key_id, client_id, label, raw_key[:14], digest),
            )
        # Plaintext is returned once. It is not recoverable from the database afterwards.
        return {"key_id": key_id, "client_id": client_id, "label": label, "api_key": raw_key}

    def authenticate(self, raw_key: str) -> dict[str, str] | None:
        if not isinstance(raw_key, str) or len(raw_key) > 256:
            return None
        try:
            prefix, rest = raw_key.split("_", 1)
            key_id, _secret = rest.split(".", 1)
        except ValueError:
            return None
        if prefix != KEY_PREFIX or len(key_id) != 32:
            return None
        digest = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()
        with connect(self.db_path) as db:
            row = db.execute(
                "SELECT key_hash, client_id, key_id, revoked_at FROM api_keys WHERE key_id=?",
                (key_id,),
            ).fetchone()
            if row is None or row["revoked_at"] is not None:
                return None
            if not hmac.compare_digest(row["key_hash"], digest):
                return None
            db.execute(
                "UPDATE api_keys SET last_used_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE key_id=?",
                (key_id,),
            )
            return {"client_id": row["client_id"], "key_id": row["key_id"]}

    def revoke_key(self, key_id: str, client_id: str | None = None) -> bool:
        with connect(self.db_path) as db:
            if client_id is None:
                changed = db.execute(
                    "UPDATE api_keys SET revoked_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') "
                    "WHERE key_id=? AND revoked_at IS NULL",
                    (key_id,),
                ).rowcount
            else:
                changed = db.execute(
                    "UPDATE api_keys SET revoked_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') "
                    "WHERE key_id=? AND client_id=? AND revoked_at IS NULL",
                    (key_id, client_id),
                ).rowcount
            return changed == 1

    def list_keys(self, client_id: str) -> list[dict[str, Any]]:
        with connect(self.db_path) as db:
            rows = db.execute(
                "SELECT key_id, client_id, label, key_prefix, created_at, last_used_at, revoked_at "
                "FROM api_keys WHERE client_id=? ORDER BY created_at DESC",
                (client_id,),
            ).fetchall()
            return [dict(row) for row in rows]

    def get_balance(self, client_id: str) -> int:
        with connect(self.db_path) as db:
            row = db.execute("SELECT credits_balance FROM clients WHERE client_id=?", (client_id,)).fetchone()
            if row is None:
                raise ValueError("client not found")
            return int(row["credits_balance"])
