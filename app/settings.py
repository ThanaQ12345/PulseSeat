"""Backward-compatible exports for settings previously defined in this module."""

from app.core.config import Settings, normalize_database_url, settings

__all__ = ["Settings", "normalize_database_url", "settings"]
