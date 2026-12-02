"""Storage for uploaded photos / voice notes and generated advisory audio (never inside case JSON)."""
from __future__ import annotations

import os
import re
from abc import ABC, abstractmethod
from pathlib import Path

CASE_ID_RE = re.compile(r"^case_[0-9a-f]{12}$")
_KIND_RE = re.compile(r"^(image|audio|advisory_audio_v[0-9]{1,4})$")


def _check(case_id: str, kind: str) -> None:
    if not CASE_ID_RE.match(case_id) or not _KIND_RE.match(kind):  # blocks path traversal
        raise ValueError("invalid media key")


class MediaStore(ABC):
    @abstractmethod
    def save(self, case_id: str, kind: str, data: bytes, mime: str) -> None: ...

    @abstractmethod
    def load(self, case_id: str, kind: str) -> tuple[bytes, str] | None: ...


class FileMediaStore(MediaStore):
    """Local-disk store. On hosts with an ephemeral disk, files vanish on redeploy: use a volume or object storage."""

    def __init__(self, base_dir: str):
        self.base = Path(base_dir)

    @classmethod
    def from_env(cls) -> "FileMediaStore":
        return cls(os.environ.get("MEDIA_STORAGE_DIR", "./var/media"))

    def save(self, case_id, kind, data, mime):
        _check(case_id, kind)
        d = self.base / case_id
        d.mkdir(parents=True, exist_ok=True)
        (d / kind).write_bytes(data)
        (d / f"{kind}.mime").write_text(mime, encoding="utf-8")

    def load(self, case_id, kind):
        _check(case_id, kind)
        p = self.base / case_id / kind
        if not p.is_file():
            return None
        m = self.base / case_id / f"{kind}.mime"
        return p.read_bytes(), (m.read_text(encoding="utf-8").strip() if m.is_file() else "application/octet-stream")


class InMemoryMediaStore(MediaStore):
    """Tests only."""

    def __init__(self) -> None:
        self._d: dict[tuple[str, str], tuple[bytes, str]] = {}

    def save(self, case_id, kind, data, mime):
        _check(case_id, kind)
        self._d[(case_id, kind)] = (data, mime)

    def load(self, case_id, kind):
        _check(case_id, kind)
        return self._d.get((case_id, kind))
