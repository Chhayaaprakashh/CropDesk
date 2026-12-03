"""Password sign-in for staff (officer / expert) with signed, expiring bearer tokens.

Stdlib only. Credentials come from environment variables; nothing is hard-coded or stored in the repo:
  AUTH_SECRET (16+ chars), OFFICER_USERNAME / OFFICER_PASSWORD, EXPERT_USERNAME / EXPERT_PASSWORD (optional)
If not configured, sign-in is disabled (503) and protected routes stay closed.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
from dataclasses import dataclass, field

from fastapi import Request

from app.core.auth import Principal
from app.core.errors import AppError
from app.schemas.enums import Role

TOKEN_TTL_S = 8 * 3600


def _b64e(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _b64d(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


@dataclass(frozen=True)
class StaffUser:
    username: str
    password: str = field(repr=False)
    role: Role


class StaffAuth:
    def __init__(self, secret: str, users: list[StaffUser], ttl_s: int = TOKEN_TTL_S, clock=time.time):
        self._secret, self.users, self.ttl, self.now = secret, users, ttl_s, clock

    @classmethod
    def from_env(cls) -> "StaffAuth":
        e = os.environ.get
        users = []
        for prefix, role in (("OFFICER", Role.EXTENSION_OFFICER), ("EXPERT", Role.EXPERT)):
            u, p = e(f"{prefix}_USERNAME", ""), e(f"{prefix}_PASSWORD", "")
            if u and p:
                users.append(StaffUser(u, p, role))
        return cls(e("AUTH_SECRET", ""), users)

    @property
    def enabled(self) -> bool:
        return len(self._secret) >= 16 and bool(self.users)

    def _sign(self, body: str) -> str:
        return _b64e(hmac.new(self._secret.encode(), body.encode(), hashlib.sha256).digest())

    def login(self, username: str, password: str) -> tuple[str, Role, int]:
        if not self.enabled:
            raise AppError(503, "AUTH_NOT_CONFIGURED", "Staff sign-in is not configured on the server.")
        found = None
        for u in self.users:  # check every user so timing does not reveal which one matched
            ok = hmac.compare_digest(u.username.encode(), username.encode()) & hmac.compare_digest(u.password.encode(), password.encode())
            if ok:
                found = u
        if found is None:
            raise AppError(401, "INVALID_CREDENTIALS", "Wrong username or password.")
        payload = {"sub": found.username, "role": found.role.value, "exp": int(self.now() + self.ttl)}
        body = _b64e(json.dumps(payload, separators=(",", ":")).encode())
        return f"{body}.{self._sign(body)}", found.role, self.ttl

    def authenticate(self, request: Request) -> Principal | None:
        """AuthProvider protocol: return a Principal for a valid, unexpired token, else None."""
        header = request.headers.get("Authorization", "")
        if not self.enabled or not header.startswith("Bearer "):
            return None
        try:
            body, sig = header[7:].strip().split(".")
            if not hmac.compare_digest(sig, self._sign(body)):
                return None
            data = json.loads(_b64d(body))
            if int(data["exp"]) < self.now():
                return None
            return Principal(str(data["sub"]), frozenset({Role(data["role"])}))
        except Exception:  # malformed token of any kind
            return None
