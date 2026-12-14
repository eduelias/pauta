"""Reviewed HTTP inventory. Each entry is (method, pattern, access, raw).

Keep literals here independent of route registration: adding or changing any route must
make the inventory test fail. The groups describe the current gated slice, not rollout.
"""

from pauta.routes import CRED, ID, TOKEN
from pauta.routes.publishing import IG

ADMIN = [
    ("POST", "/api/invite"),
    ("GET", "/api/export"),
    ("PATCH", f"/api/members/{ID}"),
    ("POST", f"/api/members/{ID}/move"),
    ("DELETE", f"/api/requests/{ID}"),
    ("DELETE", f"/api/clients/{ID}"),
    ("GET", "/api/finance/settings"),
    ("PATCH", "/api/finance/settings"),
    ("GET", "/api/campaigns/settings"),
    ("PATCH", "/api/campaigns/settings"),
    ("POST", "/api/meta/sync"),
    ("GET", "/api/meta"),
    ("PATCH", "/api/meta/accounts/([0-9]{3,20})"),
    ("POST", "/api/meta/connect"),
    ("DELETE", "/api/meta/connections/([0-9]{1,30}|legacy)"),
    ("GET", "/api/meta/log"),
    ("PUT", "/api/options/(kind|goal|segment)"),
    ("GET", "/api/onedrive"),
    ("POST", "/api/onedrive/connect"),
    ("DELETE", "/api/onedrive"),
    ("POST", "/api/instagram/connect"),
    ("PATCH", f"/api/instagram/accounts/{IG}"),
    ("DELETE", f"/api/instagram/accounts/{IG}"),
    ("DELETE", f"/api/instagram/connections/{IG}"),
]

OPEN = [
    ("GET", "/api/me"),
    ("GET", "/api/invite/([A-Za-z0-9_-]{10,64})"),
    ("POST", "/api/passkey/register/options"),
    ("POST", "/api/passkey/register/verify"),
    ("POST", "/api/passkey/login/options"),
    ("POST", "/api/passkey/login/verify"),
    ("GET", "/api/move/([A-Za-z0-9_-]{20,64})"),
    ("POST", "/api/logout"),
    ("GET", "/api/meta/callback"),
    ("GET", "/api/instagram/callback"),
    ("GET", f"/api/r/{TOKEN}"),
    ("GET", f"/r/{TOKEN}"),
    ("GET", f"/api/media/{TOKEN}\\.(jpg|mp4|mov)"),
]

# Reads are filtered by Postgres; external bytes need a visible row before disk/Graph.
READ = [
    ("GET", "/api/boot"),
    ("GET", "/api/members"),
    ("GET", "/api/clients"),
    ("GET", f"/api/clients/{ID}"),
    ("GET", f"/api/clients/{ID}/meta"),
    ("GET", "/api/requests"),
    ("GET", f"/api/requests/{ID}"),
    ("GET", f"/api/files/{ID}"),
    ("GET", f"/api/files/{ID}/thumb"),
    ("GET", "/api/campaigns"),
    ("GET", "/api/campaigns/overview"),
    ("GET", f"/api/campaigns/{ID}"),
    ("GET", "/api/publishing"),
    ("GET", f"/api/posts/media/{TOKEN}"),
]

OWN_ACCOUNT = [
    ("PATCH", "/api/me"),
    ("GET", "/api/me/passkeys"),
    ("PATCH", f"/api/me/passkeys/{CRED}"),
    ("DELETE", f"/api/me/passkeys/{CRED}"),
    ("POST", "/api/me/move"),
    ("POST", "/api/move"),
]

BRIEFING = [
    ("POST", "/api/clients"),
    ("PATCH", f"/api/clients/{ID}"),
    ("POST", "/api/requests"),
    ("PATCH", f"/api/requests/{ID}"),
    ("POST", f"/api/requests/{ID}/comments"),
]

# Refused in this slice. Upload/share/report/push/usage await their own tested grants.
REFUSED = [
    ("GET", f"/api/clients/{ID}/meta-accounts"),
    ("PUT", f"/api/clients/{ID}/meta-accounts/([0-9]{{3,20}})"),
    ("GET", f"/api/clients/{ID}/sellers"),
    ("PUT", f"/api/clients/{ID}/sellers"),
    ("GET", "/api/finance"),
    ("PATCH", f"/api/clients/{ID}/billing"),
    ("POST", f"/api/clients/{ID}/payments"),
    ("DELETE", f"/api/payments/{ID}"),
    ("POST", f"/api/clients/{ID}/reviews"),
    ("POST", "/api/reviews/today"),
    ("PATCH", f"/api/campaigns/{ID}"),
    ("POST", f"/api/campaigns/{ID}/links"),
    ("DELETE", f"/api/campaigns/{ID}/links/{TOKEN}"),
    ("DELETE", f"/api/files/{ID}"),
    ("POST", f"/api/requests/{ID}/share"),
    ("POST", "/api/posts"),
    ("PATCH", f"/api/posts/{ID}"),
    ("DELETE", f"/api/posts/{ID}"),
    ("POST", f"/api/posts/{ID}/publish"),
    ("GET", "/api/push"),
    ("POST", "/api/push"),
    ("POST", "/api/push/off"),
    ("POST", "/api/push/news"),
    ("POST", "/api/usage"),
]
RAW = [("POST", f"/api/requests/{ID}/files"), ("POST", "/api/posts/media")]

INVENTORY = (
    [(m, p, "admin", False) for m, p in ADMIN]
    + [(m, p, "open", False) for m, p in OPEN]
    + [(m, p, "member", False) for m, p in READ + OWN_ACCOUNT + BRIEFING + REFUSED]
    + [(m, p, "member", True) for m, p in RAW]
)


def path(pattern, id=1, token="x" * 32):
    """Concrete ids for a request, never used to derive its expected response."""
    return (
        pattern.replace(ID, str(id))
        .replace(TOKEN, token)
        .replace(CRED, token)
        .replace(IG, "12345")
        .replace("([0-9]{3,20})", "123")
        .replace("([0-9]{1,30}|legacy)", "123")
        .replace("(kind|goal|segment)", "kind")
        .replace("([A-Za-z0-9_-]{10,64})", token)
        .replace("([A-Za-z0-9_-]{20,64})", token)
        .replace("\\.(jpg|mp4|mov)", ".jpg")
    )
