"""Where a file of the state directory is (docs/designs/2026-11-22_tenants-and-sellers.md,
"Files beside the database"). None of these is in the database or its backups.

    <state>/session-key  push-key  meta-secret  ig-secret         the environment's
    <state>/t<id>/onedrive-token  meta-token.<business id>         the tenant's own
                  ig-tokens  media/  thumbs/

The state directory is PAUTA_STATE_DIR (./state when unset). The session key, the push
signing key and the two apps' secrets are shared by every tenant of the environment; the
tokens, Publicações' media and the thumbnail cache belong to one tenant.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ENVIRONMENT = ("session-key", "push-key", "meta-secret", "ig-secret")
TENANT = ("onedrive-token", "meta-token", "ig-tokens", "media", "thumbs")


@dataclass(frozen=True)
class Paths:
    state: Path
    tenant: int = 1

    def __post_init__(self):
        object.__setattr__(self, "state", Path(self.state))
        self.folder.mkdir(parents=True, exist_ok=True)

    @classmethod
    def from_env(cls, tenant: int = 1) -> Paths:
        return cls(Path(os.environ.get("PAUTA_STATE_DIR") or "state"), tenant)

    @property
    def folder(self) -> Path:
        return self.state / f"t{self.tenant}"

    def of(self, name: str) -> Path:
        """The file `name` (one of ENVIRONMENT, or of TENANT with an optional `.<part>`)."""
        return (self.state if name in ENVIRONMENT else self.folder) / name

    session_key = property(lambda self: self.of("session-key"))
    push_key = property(lambda self: self.of("push-key"))
    meta_secret = property(lambda self: self.of("meta-secret"))
    ig_secret = property(lambda self: self.of("ig-secret"))
    onedrive_token = property(lambda self: self.of("onedrive-token"))
    # the single file of releases before v10; each portfolio's is `meta-token.<business id>`
    meta_token = property(lambda self: self.of("meta-token"))
    ig_tokens = property(lambda self: self.of("ig-tokens"))
    media = property(lambda self: self.of("media"))
    thumbs = property(lambda self: self.of("thumbs"))
