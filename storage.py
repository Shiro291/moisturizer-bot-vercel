#!/usr/bin/env python3
"""
=============================================================================
  PERSISTENT STORAGE BACKEND — Supabase (cloud) + Local filesystem (fallback)
=============================================================================
  Auto-detected from environment variables:
    - SUPABASE_URL + SUPABASE_KEY set → Supabase PostgreSQL
    - Otherwise                    → Local filesystem (maps/, configs/)

  Supabase free tier: 500MB PostgreSQL, unlimited API requests.
  All bot data (maps, configs, timezone settings) persists across redeployments.
=============================================================================
"""

import os
import re
import json
import logging
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)

# Base directory for local storage fallback
BOT_DIR = Path(__file__).resolve().parent


def _sanitize_name(name: str) -> str:
    """Sanitize name for use as filename / storage key."""
    return re.sub(r"[^\w\-]", "_", name.strip())[:60]


# ═══════════════════════════════════════════════════════════════════════════
#  ABSTRACT BASE
# ═══════════════════════════════════════════════════════════════════════════
class StorageBackend:
    """Abstract base class for storage backends."""

    def save_json(self, category: str, name: str, data: dict) -> None:
        raise NotImplementedError

    def load_json(self, category: str, name: str) -> Optional[dict]:
        raise NotImplementedError

    def list_names(self, category: str) -> list[str]:
        raise NotImplementedError

    def delete_json(self, category: str, name: str) -> bool:
        raise NotImplementedError


# ═══════════════════════════════════════════════════════════════════════════
#  LOCAL FILESYSTEM STORAGE (fallback — works on Termux / local dev)
# ═══════════════════════════════════════════════════════════════════════════
class LocalStorage(StorageBackend):
    """Local filesystem storage — maps/, configs/, and settings JSON files."""

    def __init__(self):
        self.base_dir = BOT_DIR
        # Ensure directories exist
        (self.base_dir / "maps").mkdir(parents=True, exist_ok=True)
        (self.base_dir / "configs").mkdir(parents=True, exist_ok=True)

    def _path(self, category: str, name: str) -> Path:
        if category == "settings":
            return self.base_dir / f"{name}.json"
        return self.base_dir / category / f"{_sanitize_name(name)}.json"

    def save_json(self, category: str, name: str, data: dict) -> None:
        path = self._path(category, name)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        logger.info("Saved [%s/%s] → %s", category, name, path)

    def load_json(self, category: str, name: str) -> Optional[dict]:
        path = self._path(category, name)
        if not path.exists():
            return None
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            logger.error("Failed to load [%s/%s]: %s", category, name, e)
            return None

    def list_names(self, category: str) -> list[str]:
        if category == "settings":
            return []
        dir_path = self.base_dir / category
        if not dir_path.exists():
            return []
        return sorted(p.stem for p in dir_path.glob("*.json"))

    def delete_json(self, category: str, name: str) -> bool:
        path = self._path(category, name)
        if path.exists():
            path.unlink()
            return True
        return False

    def seed_to(self, target: "SupabaseStorage") -> int:
        """Migrate all local data to a SupabaseStorage instance.

        Called once on first cloud startup to pre-populate Supabase
        with the maps and configs baked into the Docker image.

        Returns the number of items migrated.
        """
        count = 0
        for category in ("maps", "configs"):
            dir_path = self.base_dir / category
            if not dir_path.exists():
                continue
            for path in dir_path.glob("*.json"):
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                    target.save_json(category, path.stem, data)
                    count += 1
                    logger.info("Seeded [%s/%s] → Supabase", category, path.stem)
                except Exception as e:
                    logger.error("Failed to seed [%s/%s]: %s", category, path.stem, e)

        # Seed timezone if it exists locally
        tz_path = self.base_dir / "timezone.json"
        if tz_path.exists():
            try:
                data = json.loads(tz_path.read_text(encoding="utf-8"))
                target.save_json("settings", "timezone", data)
                count += 1
                logger.info("Seeded [settings/timezone] → Supabase")
            except Exception as e:
                logger.error("Failed to seed timezone: %s", e)

        return count


# ═══════════════════════════════════════════════════════════════════════════
#  SUPABASE POSTGRESQL STORAGE (persistent across cloud redeployments)
# ═══════════════════════════════════════════════════════════════════════════
class SupabaseStorage(StorageBackend):
    """Supabase PostgreSQL storage — data survives container restarts.

    Table schema (must be created via supabase_setup.sql):
        bot_data (category TEXT, name TEXT, data JSONB, updated_at TIMESTAMPTZ)
        UNIQUE(category, name)

    Uses upsert for save operations (insert or update).
    """

    def __init__(self, url: str, key: str):
        from supabase import create_client, Client

        self.client: Client = create_client(url, key)
        self.table_name = "bot_data"
        logger.info("Supabase storage initialized (url=%s…)", url[:30])

    def save_json(self, category: str, name: str, data: dict) -> None:
        sname = _sanitize_name(name) if category != "settings" else name
        try:
            self.client.table(self.table_name).upsert(
                {
                    "category": category,
                    "name": sname,
                    "data": data,
                },
                on_conflict="category,name",
            ).execute()
            logger.info("Saved [%s/%s] → Supabase", category, sname)
        except Exception as e:
            logger.error("Supabase save failed [%s/%s]: %s", category, sname, e)
            raise

    def load_json(self, category: str, name: str) -> Optional[dict]:
        sname = _sanitize_name(name) if category != "settings" else name
        try:
            result = (
                self.client.table(self.table_name)
                .select("data")
                .eq("category", category)
                .eq("name", sname)
                .execute()
            )
            if result.data and len(result.data) > 0:
                return result.data[0]["data"]
            return None
        except Exception as e:
            logger.error("Supabase load failed [%s/%s]: %s", category, sname, e)
            return None

    def list_names(self, category: str) -> list[str]:
        try:
            result = (
                self.client.table(self.table_name)
                .select("name")
                .eq("category", category)
                .order("name")
                .execute()
            )
            return [row["name"] for row in result.data]
        except Exception as e:
            logger.error("Supabase list failed [%s]: %s", category, e)
            return []

    def delete_json(self, category: str, name: str) -> bool:
        sname = _sanitize_name(name) if category != "settings" else name
        try:
            # Check existence first
            check = (
                self.client.table(self.table_name)
                .select("id")
                .eq("category", category)
                .eq("name", sname)
                .execute()
            )
            if not check.data:
                return False
            self.client.table(self.table_name).delete().eq(
                "category", category
            ).eq("name", sname).execute()
            logger.info("Deleted [%s/%s] from Supabase", category, sname)
            return True
        except Exception as e:
            logger.error("Supabase delete failed [%s/%s]: %s", category, sname, e)
            return False


# ═══════════════════════════════════════════════════════════════════════════
#  AUTO-DETECT & SINGLETON
# ═══════════════════════════════════════════════════════════════════════════
_storage: Optional[StorageBackend] = None


def get_storage() -> StorageBackend:
    """Get the storage backend singleton (auto-detected from env vars).

    Priority:
      1. If SUPABASE_URL + SUPABASE_KEY are set → SupabaseStorage
      2. Otherwise → LocalStorage (file-based, works on Termux)
    """
    global _storage
    if _storage is not None:
        return _storage

    supabase_url = os.environ.get("SUPABASE_URL", "").strip()
    supabase_key = os.environ.get("SUPABASE_KEY", "").strip()

    if supabase_url and supabase_key:
        try:
            supabase = SupabaseStorage(supabase_url, supabase_key)

            # Auto-seed: if Supabase has no maps yet, upload local files
            existing_maps = supabase.list_names("maps")
            if not existing_maps:
                logger.info("Supabase is empty — auto-seeding from local files…")
                local = LocalStorage()
                migrated = local.seed_to(supabase)
                logger.info("Auto-seeded %d items to Supabase", migrated)
            else:
                logger.info(
                    "Supabase already has %d maps — skipping seed",
                    len(existing_maps),
                )

            _storage = supabase
            logger.info("✅ Using Supabase storage (persistent)")
            return _storage
        except Exception as e:
            logger.error(
                "Failed to initialize Supabase: %s — falling back to local", e
            )

    _storage = LocalStorage()
    logger.info("📁 Using local filesystem storage")
    return _storage
