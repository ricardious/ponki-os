"""SHA-256 content-addressed local media cache with per-attempt isolation."""

import hashlib
import json
import os
import shutil
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class CachedAsset:
    asset_id: str
    sha256: str
    mime_type: str
    path: Path
    size_bytes: int
    width: int | None
    height: int | None


_EXT_BY_MIME = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
    "image/svg+xml": ".svg",
}


class MediaCache:
    """Durable SHA-256 cache isolated by run/attempt with bounded disk usage."""

    def __init__(
        self,
        root_dir: Path,
        *,
        attempt_scope: str = "default",
        max_bytes: int = 256 * 1024 * 1024,
        max_memory_bytes: int = 64 * 1024 * 1024,
        enabled: bool = True,
    ) -> None:
        safe_scope = (
            "".join(c for c in attempt_scope if c.isalnum() or c in ("-", "_")) or "default"
        )
        self.root_dir = root_dir
        self.scope_dir = root_dir / safe_scope
        self.max_bytes = max_bytes
        self.max_memory_bytes = max_memory_bytes
        self.enabled = enabled
        self.hits = 0
        self.misses = 0
        self._url_index: dict[str, CachedAsset] = {}
        self._sha_index: dict[str, CachedAsset] = {}
        self._mem_by_id: dict[str, tuple[bytes, CachedAsset]] = {}
        self._mem_bytes: int = 0
        self.scope_dir.mkdir(parents=True, exist_ok=True, mode=0o700)

    def _remember_in_memory(self, data: bytes, asset: CachedAsset) -> None:
        self._sha_index[asset.sha256] = asset
        if asset.asset_id in self._mem_by_id:
            return
        size = len(data)
        if size > self.max_memory_bytes:
            return
        while self._mem_by_id and self._mem_bytes + size > self.max_memory_bytes:
            oldest_key = next(iter(self._mem_by_id))
            old_bytes, _ = self._mem_by_id.pop(oldest_key)
            self._mem_bytes -= len(old_bytes)
        self._mem_by_id[asset.asset_id] = (data, asset)
        self._mem_bytes += size

    def _meta_path(self, sha256: str) -> Path:
        return self.scope_dir / f"{sha256}.meta.json"

    def get_by_url(self, url: str) -> CachedAsset | None:
        if not self.enabled:
            return None
        asset = self._url_index.get(url)
        if asset is not None and asset.path.is_file():
            self.hits += 1
            return asset
        return None

    def get_by_sha256(self, sha256: str) -> CachedAsset | None:
        if not self.enabled:
            return None
        in_mem = self._sha_index.get(sha256)
        if in_mem is not None and in_mem.path.is_file():
            self.hits += 1
            return in_mem
        meta_path = self._meta_path(sha256)
        if not meta_path.is_file():
            return None
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            file_path = self.scope_dir / str(meta["filename"])
            if not file_path.is_file():
                return None
            self.hits += 1
            asset = CachedAsset(
                asset_id=str(meta["asset_id"]),
                sha256=sha256,
                mime_type=str(meta["mime_type"]),
                path=file_path,
                size_bytes=int(meta["size_bytes"]),
                width=meta.get("width"),
                height=meta.get("height"),
            )
            self._sha_index[sha256] = asset
            return asset
        except (OSError, ValueError, KeyError):
            return None

    def put(
        self,
        data: bytes,
        *,
        mime_type: str,
        width: int | None = None,
        height: int | None = None,
        source_url: str | None = None,
    ) -> CachedAsset:
        sha256 = hashlib.sha256(data).hexdigest()
        existing = self.get_by_sha256(sha256)
        if existing is not None:
            self._remember_in_memory(data, existing)
            if source_url:
                self._url_index[source_url] = existing
            return existing

        self.misses += 1
        ext = _EXT_BY_MIME.get(mime_type, ".bin")
        filename = f"{sha256}{ext}"
        file_path = self.scope_dir / filename
        asset_id = f"asset_{sha256[:16]}"
        self._enforce_budget(len(data))

        tmp = self.scope_dir / f".{filename}.tmp"
        tmp.write_bytes(data)
        os.chmod(tmp, 0o600)
        os.replace(tmp, file_path)

        meta = {
            "asset_id": asset_id,
            "sha256": sha256,
            "mime_type": mime_type,
            "filename": filename,
            "size_bytes": len(data),
            "width": width,
            "height": height,
        }
        meta_tmp = self.scope_dir / f".{sha256}.meta.tmp"
        meta_tmp.write_text(json.dumps(meta, indent=2), encoding="utf-8")
        os.chmod(meta_tmp, 0o600)
        os.replace(meta_tmp, self._meta_path(sha256))

        asset = CachedAsset(
            asset_id=asset_id,
            sha256=sha256,
            mime_type=mime_type,
            path=file_path,
            size_bytes=len(data),
            width=width,
            height=height,
        )
        self._remember_in_memory(data, asset)
        if source_url:
            self._url_index[source_url] = asset
        return asset

    def read_bytes(self, asset_id: str) -> tuple[bytes, CachedAsset] | None:
        if cached := self._mem_by_id.get(asset_id):
            return cached
        for meta_path in self.scope_dir.glob("*.meta.json"):
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                if meta.get("asset_id") == asset_id:
                    file_path = self.scope_dir / str(meta["filename"])
                    if file_path.is_file():
                        raw = file_path.read_bytes()
                        asset = CachedAsset(
                            asset_id=asset_id,
                            sha256=str(meta["sha256"]),
                            mime_type=str(meta["mime_type"]),
                            path=file_path,
                            size_bytes=int(meta["size_bytes"]),
                            width=meta.get("width"),
                            height=meta.get("height"),
                        )
                        self._remember_in_memory(raw, asset)
                        return raw, asset
            except (OSError, ValueError, KeyError):
                continue
        return None

    def list_assets(self) -> list[CachedAsset]:
        out: list[CachedAsset] = []
        for meta_path in sorted(self.scope_dir.glob("*.meta.json")):
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                file_path = self.scope_dir / str(meta["filename"])
                if file_path.is_file():
                    out.append(
                        CachedAsset(
                            asset_id=str(meta["asset_id"]),
                            sha256=str(meta["sha256"]),
                            mime_type=str(meta["mime_type"]),
                            path=file_path,
                            size_bytes=int(meta["size_bytes"]),
                            width=meta.get("width"),
                            height=meta.get("height"),
                        )
                    )
            except (OSError, ValueError, KeyError):
                continue
        return out

    def _enforce_budget(self, incoming_bytes: int) -> None:
        files = [
            p for p in self.scope_dir.iterdir() if p.is_file() and not p.name.endswith(".meta.json")
        ]
        total = sum(p.stat().st_size for p in files)
        if total + incoming_bytes <= self.max_bytes:
            return
        files.sort(key=lambda p: p.stat().st_mtime)
        for oldest in files:
            if total + incoming_bytes <= self.max_bytes:
                break
            size = oldest.stat().st_size
            sha = oldest.stem
            oldest.unlink(missing_ok=True)
            self._meta_path(sha).unlink(missing_ok=True)
            total -= size

    def cleanup(self) -> None:
        if self.scope_dir.exists():
            shutil.rmtree(self.scope_dir, ignore_errors=True)
