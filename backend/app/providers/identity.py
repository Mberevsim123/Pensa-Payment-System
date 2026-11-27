"""Liveness scoring. Government identity verification lives in providers/kyc.py."""
from __future__ import annotations

from typing import Protocol


class LivenessProvider(Protocol):
    async def score(self, actions: list[str], frames: list[bytes]) -> float: ...


class SandboxLivenessProvider:
    """Passes when one real image per challenged action is supplied."""

    JPEG, PNG = b"\xff\xd8\xff", b"\x89PNG"

    async def score(self, actions: list[str], frames: list[bytes]) -> float:
        if len(frames) != len(actions):
            return 0.1
        ok = all(len(f) >= 1024 and (f.startswith(self.JPEG) or f.startswith(self.PNG)) for f in frames)
        return 0.97 if ok else 0.2


liveness_provider = SandboxLivenessProvider()
