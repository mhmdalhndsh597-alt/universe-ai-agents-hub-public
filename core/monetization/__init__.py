"""Local developer revenue attribution and customer credit ledger.

This package tracks simulated/accounting credits in SQLite. It does not charge cards,
transfer funds, or pay developers.
"""

from .api_key_manager import APIKeyManager
from .developer_registry import discover_manifests, load_manifest, register_manifest, validate_manifest
from .metering_engine import MeteringEngine

__all__ = [
    "APIKeyManager",
    "MeteringEngine",
    "discover_manifests",
    "load_manifest",
    "register_manifest",
    "validate_manifest",
]
