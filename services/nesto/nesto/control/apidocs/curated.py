"""Hand-written examples for operations that cannot be driven in a throwaway test environment.

Replaying the API teaches the contract generator what most endpoints answer.  A few cannot succeed there: they need an email delivered,
a second factor, a passkey ceremony, an identity provider or a real object.  Their success bodies are written here from the handlers,
as examples; the schema is inferred from the example, exactly as for recorded traffic.  A recorded sample always wins over an entry here.
"""

from __future__ import annotations

from typing import Any

ULID = "01M5Y1G7AF0N78A9EP71BV68MT"
NOW = "2026-10-27T09:30:00+00:00"
TOKEN = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.example.signature"

USER = {
    "id": ULID,
    "email": "ada@example.com",
    "is_anonymous": False,
    "username": "ada",
    "name": "Ada Lovelace",
    "avatar_url": None,
    "email_verified": True,
    "email_verified_at": NOW,
    "user_metadata": {},
    "app_metadata": {},
    "roles": [],
    "mfa_enabled": False,
    "identities": [],
    "created_at": NOW,
    "last_sign_in_at": NOW,
}
SESSION = {
    "access_token": TOKEN,
    "refresh_token": "rt_7d1f0c9b2a4e4c5f9d3e",
    "token_type": "bearer",
    "expires_in": 900,
    "expires_at": 1793085660,
    "session_id": "5aed3421ba5a690ae25ed2e4126a3538db719c97e915846b884273e4dcf06913",
    "org": None,
    "org_role": None,
    "org_permissions": [],
    "user": USER,
}
MFA_REQUIRED = {"mfa_required": True, "mfa_token": "mfa_9c1d0e7a4b2f", "factors": ["totp"]}
SENT = {"sent": True, "message": "If the address has an account, a message is on its way."}
ORG = {
    "id": ULID,
    "slug": "acme",
    "name": "Acme Inc",
    "metadata": {},
    "app_metadata": {"plan": "team"},
    "role": "billing",
    "permissions": ["invoices.read", "invoices.write"],
    "my_teams": ["finance"],
    "require_mfa": False,
    "max_members": 25,
    "suspended": False,
    "created_at": NOW,
}
ORG_ROLE = {
    "key": "billing",
    "name": "Billing",
    "description": "Sees and pays invoices.",
    "permissions": ["invoices.read", "invoices.write"],
    "source": "environment",
    "editable": True,
}
ORG_DOMAIN = {
    "id": ULID,
    "domain": "acme.com",
    "verified": False,
    "verified_at": None,
    "join": "suggest",
    "role": "member",
    "dns_record": {
        "type": "TXT",
        "name": "_pawabase-verification.acme.com",
        "value": "pawabase-verification=3f9c1d0e7a4b2f6c8d5e1a9b7c3d2e4f",
    },
}
VERIFIED_DOMAIN = {**ORG_DOMAIN, "verified": True, "verified_at": NOW, "dns_record": None}
TEAM = {"slug": "finance", "name": "Finance", "description": "", "role": "billing"}


def _both(route: str, entry: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The same example for an admin route under ``/admin/v1/envs/{env}`` and under the management plane."""
    method, path = route.split(" ", 1)
    return {
        f"{method} /admin/v1/envs/{{env}}{path}": entry,
        f"{method} /platform/v1/envs/{{env}}/auth{path}": entry,
    }


RECOVERY = {"recovery_codes": ["7f3k-92ma", "b81q-x0ln", "4dce-p7tr", "m2yz-6hvs", "w9ua-3jfe"]}
CHANNEL = "orders:42"
ROW = {"id": ULID, "created_at": NOW, "updated_at": NOW}
OBJECT = {
    "bucket": "avatars",
    "key": "ada.png",
    "size": 20480,
    "content_type": "image/png",
    "etag": "9b2cf535f27731c974343645a3985328",
    "url": "https://api.example.com/storage/v1/files/production/avatars/ada.png",
}


def one(status: int, example: Any, **extra: Any) -> dict[str, Any]:
    return {"responses": {str(status): {"example": example, **extra}}}


CURATED: dict[str, dict[str, Any]] = {
    # ── end-user authentication ──────────────────────────────────────────────
    "POST /auth/v1/token": one(200, SESSION),
    "POST /auth/v1/logout": one(200, {"signed_out": True, "scope": "local"}),
    "PATCH /auth/v1/user": one(200, {**USER, "changed": ["name"]}),
    "POST /auth/v1/verify": one(200, SESSION),
    "POST /auth/v1/recover/confirm": one(200, SESSION),
    "POST /auth/v1/email-code": one(200, SENT),
    "POST /auth/v1/email-code/verify": one(200, SESSION),
    "POST /auth/v1/magic-link/verify": one(200, SESSION),
    "POST /auth/v1/email/confirm": one(200, SESSION),
    "POST /auth/v1/anonymous": one(
        201,
        {
            **SESSION,
            "user": {**USER, "email": None, "is_anonymous": True, "username": None, "name": ""},
        },
    ),
    "POST /auth/v1/anonymous/upgrade": one(200, {"user": USER, "verification_sent": True}),
    "POST /auth/v1/passkeys/register/options": one(
        200,
        {
            "ticket": "tk_5c0a1d9e7b3f",
            "options": {
                "challenge": "Zm9vYmFyYmF6",
                "rp": {"name": "Acme", "id": "example.com"},
                "user": {"id": ULID, "name": "ada@example.com", "displayName": "Ada Lovelace"},
                "pubKeyCredParams": [{"type": "public-key", "alg": -7}],
                "timeout": 60000,
            },
        },
    ),
    "POST /auth/v1/passkeys/register/verify": one(
        201,
        {
            "passkey": {
                "id": ULID,
                "name": "MacBook",
                "device_type": "multiDevice",
                "backed_up": True,
                "transports": ["internal"],
                "created_at": NOW,
                "last_used_at": None,
            }
        },
    ),
    "DELETE /auth/v1/passkeys/{passkey_id}": one(200, {"deleted": True}),
    "POST /auth/v1/passkeys/authenticate/options": one(
        200,
        {
            "ticket": "tk_5c0a1d9e7b3f",
            "options": {
                "challenge": "Zm9vYmFyYmF6",
                "rpId": "example.com",
                "allowCredentials": [],
                "timeout": 60000,
            },
        },
    ),
    "POST /auth/v1/passkeys/authenticate/verify": one(200, SESSION),
    "POST /auth/v1/identities/link": one(
        200, {"url": "https://accounts.google.com/o/oauth2/v2/auth?client_id=…&state=…"}
    ),
    "POST /auth/v1/mfa/setup/start": one(
        200,
        {
            "method": "totp",
            "factor_id": ULID,
            "secret": "JBSWY3DPEHPK3PXP",
            "otpauth_uri": "otpauth://totp/Acme:ada@example.com?secret=JBSWY3DPEHPK3PXP&issuer=Acme",
        },
    ),
    "POST /auth/v1/mfa/setup/complete": one(200, {**SESSION, **RECOVERY}),
    "POST /auth/v1/mfa/challenge": one(200, {"sent": True}),
    "POST /auth/v1/mfa/email/enroll": one(200, {"method": "email", "sent_to": "a***@example.com"}),
    "POST /auth/v1/mfa/totp/verify": one(200, {"enabled": True, **RECOVERY}),
    "POST /auth/v1/mfa/recovery-codes": one(200, RECOVERY),
    "PUT /auth/v1/orgs/{slug}/members/{user_id}": one(200, {"user_id": ULID, "role": "admin"}),
    "POST /auth/v1/orgs/{slug}/invitations": one(
        201, {"id": ULID, "email": "grace@example.com", "role": "member", "expires_at": NOW}
    ),
    "POST /auth/v1/invitations/accept": one(200, ORG),
    "PUT /auth/v1/orgs/{slug}/teams/{team}/members/{user_id}": one(
        200, {"team": "engineering", "user_id": ULID}
    ),
    "POST /auth/v1/user/api-keys": one(
        201,
        {
            "id": ULID,
            "name": "CI",
            "prefix": "uk_live_exa",
            "scopes": [],
            "org": None,
            "status": "active",
            "created_at": NOW,
            "expires_at": None,
            "last_used_at": None,
            "last_ip": None,
            "use_count": 0,
            "key": "uk_live_example_shown_once",
        },
    ),
    "GET /auth/v1/orgs/{slug}/teams/{team}/members": one(
        200, {"data": [{"user_id": ULID, "email": "grace@example.com", "name": "Grace"}]}
    ),
    "POST /auth/v1/orgs/{slug}/teams": one(201, {**TEAM, "members": 0}),
    "PATCH /auth/v1/orgs/{slug}/teams/{team}": one(200, {**TEAM, "members": 3}),
    "PUT /auth/v1/orgs/{slug}/roles/{key}": one(
        200,
        {
            **ORG_ROLE,
            "key": "support",
            "name": "Support",
            "permissions": ["invoices.read", "org:members.invite"],
            "source": "organization",
        },
    ),
    "POST /auth/v1/orgs/{slug}/transfer": one(200, {"owner": ULID, "your_role": "admin"}),
    "POST /auth/v1/orgs/{slug}/domains": one(201, ORG_DOMAIN),
    "PATCH /auth/v1/orgs/{slug}/domains/{domain}": one(200, VERIFIED_DOMAIN),
    "POST /auth/v1/orgs/{slug}/domains/{domain}/verify": one(200, VERIFIED_DOMAIN),
    "PATCH /auth/v1/orgs/{slug}/security": one(200, {"require_mfa": True}),
    "POST /auth/v1/joinable-orgs/{slug}/join": one(201, {**ORG, "role": "member"}),
    "GET /auth/v1/authorize/{env}/{provider}": {"responses": {"302": {}}},
    "GET /auth/v1/saml/{env}/{provider}/metadata": one(
        200,
        '<?xml version="1.0"?><EntityDescriptor entityID="https://api.example.com/auth/v1/saml/production/okta" …/>',
        media="application/samlmetadata+xml",
    ),
    # ── admin ────────────────────────────────────────────────────────────────
    "GET /admin/v1/users/{user_id}": one(
        200, {**USER, "disabled": False, "failed_sign_ins": 0, "locked_until": None}
    ),
    "POST /admin/v1/envs/{env}/users/{user_id}/mfa/reset": one(200, {"mfa_enabled": False}),
    "POST /platform/v1/envs/{env}/auth/users/{user_id}/mfa/reset": one(200, {"mfa_enabled": False}),
    "DELETE /admin/v1/envs/{env}/users/{user_id}/permissions": one(
        200, {"permissions": ["posts:read"]}
    ),
    "DELETE /platform/v1/envs/{env}/auth/users/{user_id}/permissions": one(
        200, {"permissions": ["posts:read"]}
    ),
    "POST /platform/v1/envs/{env}/auth/restore": one(
        200, {"dry_run": True, "roles": 3, "users": 12, "organizations": 2, "replace": False}
    ),
    "POST /platform/v1/envs/{env}/auth/orgs": one(
        201, {"slug": "acme", "name": "Acme Inc", "id": ULID}
    ),
    **_both("POST /orgs", one(201, {"slug": "acme", "name": "Acme Inc", "id": ULID})),
    **_both(
        "POST /orgs/{slug}/members",
        one(201, {"user_id": ULID, "email": "grace@example.com", "role": "member"}),
    ),
    **_both("PATCH /orgs/{slug}/members/{user_id}", one(200, {"user_id": ULID, "role": "admin"})),
    **_both(
        "POST /orgs/{slug}/invitations",
        one(201, {"id": ULID, "email": "grace@example.com", "role": "member", "expires_at": NOW}),
    ),
    **_both("PUT /org-roles/{key}", one(200, ORG_ROLE)),
    **_both(
        "PUT /org-permissions/{key}",
        one(
            200,
            {"key": "invoices.write", "description": "Create and pay invoices", "system": False},
        ),
    ),
    **_both(
        "PUT /orgs/{slug}/roles/{key}",
        one(200, {**ORG_ROLE, "key": "support", "name": "Support", "source": "organization"}),
    ),
    **_both("PUT /orgs/{slug}/teams/{team}", one(200, TEAM)),
    **_both(
        "PUT /orgs/{slug}/teams/{team}/members/{user_id}",
        one(200, {"team": "finance", "user_id": ULID}),
    ),
    **_both("POST /orgs/{slug}/domains", one(201, ORG_DOMAIN)),
    **_both("PATCH /orgs/{slug}/domains/{domain}", one(200, VERIFIED_DOMAIN)),
    **_both("POST /orgs/{slug}/domains/{domain}/verify", one(200, VERIFIED_DOMAIN)),
    "POST /platform/v1/envs/{env}/auth/orgs/{slug}/members": one(
        201, {"user_id": ULID, "email": "grace@example.com", "role": "member"}
    ),
    "PATCH /platform/v1/envs/{env}/auth/orgs/{slug}/members/{user_id}": one(
        200, {"user_id": ULID, "role": "admin"}
    ),
    "POST /platform/v1/envs/{env}/auth/orgs/{slug}/invitations": one(
        201, {"id": ULID, "email": "grace@example.com", "role": "member", "expires_at": NOW}
    ),
    "POST /platform/v1/envs/{env}/auth/invitations/{invitation_id}/resend": one(
        200, {"id": ULID, "email": "grace@example.com", "expires_at": NOW}
    ),
    # ── storage ──────────────────────────────────────────────────────────────
    "GET /storage/v1/list/{bucket}": one(
        200,
        {
            "files": [
                {
                    "key": "avatars/ada.png",
                    "size": 20480,
                    "content_type": "image/png",
                    "modified": NOW,
                    "etag": "9b2cf535f27731c974343645a3985328",
                    "url": "https://api.example.com/storage/v1/files/production/avatars/avatars/ada.png",
                }
            ],
            "prefixes": ["avatars/2026/"],
            "cursor": None,
        },
    ),
    "POST /storage/v1/sign/{bucket}/{key}": one(
        200,
        {
            "url": "https://api.example.com/storage/v1/signed/production/avatars/ada.png?token=…",
            "expires_at": 1793085660,
            "method": "GET",
        },
    ),
    "PUT /storage/v1/object/{bucket}/{key}": one(201, OBJECT),
    "POST /storage/v1/object/{bucket}/{key}": one(201, OBJECT),
    "GET /storage/v1/object/{bucket}/{key}": one(
        200, "(the object's bytes)", media="application/octet-stream"
    ),
    "GET /storage/v1/files/{env}/{bucket}/{key}": one(
        200, "(the object's bytes)", media="application/octet-stream"
    ),
    "GET /storage/v1/share/{token}": one(
        200, "(the shared object's bytes)", media="application/octet-stream"
    ),
    # ── realtime, flows, hooks ───────────────────────────────────────────────
    "GET /realtime/v1/channels/{channel}/presence": one(
        200,
        {
            "channel": CHANNEL,
            "members": [
                {
                    "presence_ref": "c1f0e8a4",
                    "user_id": ULID,
                    "meta": {"name": "Ada"},
                    "online_at": NOW,
                }
            ],
        },
    ),
    "GET /realtime/v1/channels/{channel}/history": one(
        200,
        {
            "channel": CHANNEL,
            "messages": [
                {
                    "type": "message",
                    "id": "5b0f1c2d3e4f4a5b8c9d0e1f2a3b4c5d",
                    "channel": CHANNEL,
                    "event": "order.updated",
                    "payload": {"status": "paid"},
                    "from": "server",
                    "sent_at": NOW,
                }
            ],
        },
    ),
    "GET /realtime/v1/sse": one(
        200, 'event: order.updated\ndata: {"status":"paid"}\n\n', media="text/event-stream"
    ),
    "POST /flows/v1/{name}": one(200, {"ok": True}),
    "POST /hooks/v1/{env}/{slug}": one(202, {"accepted": True, "event_id": ULID}),
    "POST /internal/v1/publish": one(
        200,
        {"id": "5b0f1c2d3e4f4a5b8c9d0e1f2a3b4c5d", "channel": CHANNEL, "event": "order.updated"},
    ),
    # ── management ───────────────────────────────────────────────────────────
    "POST /platform/v1/envs/{env}/previews": one(
        201,
        {
            "id": ULID,
            "name": "pr-42",
            "key": "pr-42",
            "is_default": False,
            "created_at": NOW,
            "keys": {
                "publishable": "pk_live_example_shown_once",
                "secret": "sk_live_example_shown_once",
            },
            "copied": {"resources": 4, "policies": 2, "flows": 3},
        },
    ),
    "GET /platform/v1/envs/{env}/routes/{key}": one(
        200,
        {
            **ROW,
            "method": "POST",
            "path": "/orders/{id}/pay",
            "name": "Pay order",
            "policy": "authenticated",
            "handler_type": "flow",
            "handler": "pay-order",
            "rate_limit": {},
            "cache_ttl": 0,
            "tags": [],
            "enabled": True,
        },
    ),
    "GET /platform/v1/envs/{env}/database/tables/{table}": one(
        200,
        {
            "name": "orders",
            "columns": [
                {
                    "name": "id",
                    "type": "text",
                    "nullable": False,
                    "default": None,
                    "primary_key": True,
                }
            ],
            "indexes": [
                {
                    "name": "orders_pkey",
                    "unique": True,
                    "columns": ["id"],
                    "desc": [],
                    "partial": False,
                }
            ],
            "foreign_keys": [],
        },
    ),
    "POST /platform/v1/envs/{env}/webhook-deliveries/{delivery_id}/redeliver": one(
        200, {"delivery_id": ULID, "job_id": ULID}
    ),
    "GET /platform/v1/envs/{env}/types": one(
        200, "export interface Order {\n  id: string;\n  total: number;\n}\n", media="text/plain"
    ),
    "POST /platform/v1/envs/{env}/versions/{name}/retire": one(
        200,
        {
            "name": "v2",
            "status": "retired",
            "live": False,
            "from_env": "development",
            "notes": "Second API version",
            "created_by": "ada@example.com",
            "created_at": NOW,
            "retired_at": NOW,
            "resources": 4,
            "routes": 2,
        },
    ),
    "POST /platform/v1/envs/{env}/resources/{name}/indexes/{index}/drop": one(
        200, {"dropped": "orders_status_idx", "migration": {"id": ULID, "number": 4}}
    ),
    "GET /platform/v1/envs/{env}/mail-templates/{key}": one(
        200,
        {
            **ROW,
            "name": "welcome",
            "description": "",
            "subject": "Welcome to Acme",
            "preheader": "",
            "html": "<p>Hello {{ name }}</p>",
            "text": "Hello {{ name }}",
            "status": "published",
            "category": "",
            "folder": "",
            "favorite": False,
            "published_at": NOW,
            "variables": [{"name": "name", "example": "Ada"}],
        },
    ),
    "GET /platform/v1/envs/{env}/mail-templates/{name}/versions/{number}": one(
        200,
        {
            "number": 2,
            "subject": "Welcome to Acme",
            "html": "<p>Hello {{ name }}</p>",
            "text": "Hello {{ name }}",
            "created_at": NOW,
        },
    ),
    "GET /platform/v1/envs/{env}/mcp/activity": one(
        200,
        {
            "data": [
                {
                    "id": "01JC8Z4K3M6TQ2W9RX5B7N1VHD",
                    "env": "development",
                    "actor": "key:01JC8YQW2PD5S6M3K8T4V0ZR1A",
                    "action": "mcp.tool",
                    "target": "create_resource",
                    "details": {"ok": True, "arguments": ["fields", "name"]},
                    "created_at": NOW,
                    "updated_at": NOW,
                }
            ]
        },
    ),
    "GET /platform/v1/audit/export": one(
        200, "id,env,actor,action,target,details,created_at\n", media="text/csv"
    ),
    "GET /internal/v1/telemetry/requests": one(
        200,
        {
            "service": "server",
            "requests": [{"at": NOW, "method": "GET", "path": "/rest/v1/orders", "status": 200}],
        },
    ),
    "GET /internal/v1/gateway/stats": one(
        200,
        {
            "key_lookups": 1204,
            "key_stale_served": 0,
            "latency": {"p50_ms": 4.1, "p95_ms": 18.7},
            "custom_domains": 2,
        },
    ),
    "GET /internal/v1/gateway/usage": one(
        200,
        {
            "project": {
                "id": ULID,
                "limits": {"max_requests": 1000000},
                "limits_version": 3,
                "usage": {"requests": 90210},
            }
        },
    ),
    "DELETE /internal/v1/realtime/{env}/connections/{connection_id}": one(200, {"closed": ULID}),
    "GET /internal/v1/realtime/{env}/channels/{channel}": one(
        200,
        {
            "channel": CHANNEL,
            "subscribers": 4,
            "presence": [
                {"presence_ref": "c1f0e8a4", "user_id": ULID, "meta": {}, "online_at": NOW}
            ],
            "history": [
                {
                    "id": "5b0f1c2d3e4f4a5b8c9d0e1f2a3b4c5d",
                    "channel": CHANNEL,
                    "event": "order.updated",
                    "payload": {"status": "paid"},
                }
            ],
        },
    ),
    # ── needs a real AI provider, an outside service or a solved check ─────────
    "POST /ai/v1/chat/completions": one(
        200,
        {
            "id": "chatcmpl-01M5Y1G7AF0N78A9EP71BV68MT",
            "object": "chat.completion",
            "created": 1793085600,
            "model": "assistant",
            "choices": [
                {
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "content": "A webhook is a request one service sends another when something happens.",
                    },
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 24, "completion_tokens": 16, "total_tokens": 40},
        },
    ),
    "POST /auth/v1/captcha/redeem": one(
        200, {"pass": "pass_7d1f0c9b2a4e4c5f9d3e", "action": "signup", "expires_at": 1793085900}
    ),
    "POST /auth/v1/captcha/siteverify": one(
        200,
        {
            "success": True,
            "challenge_ts": "2026-10-27T09:30:00Z",
            "hostname": "app.example.com",
            "action": "signup",
            "provider": "pawabase",
            "score": 0.9,
            "unverified": False,
            "same_address": True,
            "error-codes": [],
        },
    ),
    "POST /auth/v1/token-profiles/issue": one(
        200,
        {
            "token": TOKEN,
            "token_type": "bearer",
            "expires_in": 300,
            "expires_at": 1793085900,
            "audience": "https://api.example.com",
        },
    ),
    "POST /platform/v1/envs/{env}/knowledge-bases/{name}/sync": one(
        200, {"pages": 12, "added": 3, "unchanged": 9, "failed": 0}
    ),
    "POST /platform/v1/code/check": one(
        200,
        {
            "ok": True,
            "errors": [],
            "counts": {"resource": 1, "flow": 1, "route": 1, "seed_rows": 2},
            "project": {
                "name": "Shop",
                "description": "A small shop: products, orders and an order email.",
                "version": "1.0.0",
                "environments": ["development", "production"],
            },
            "variables": [
                {
                    "name": "SUPPORT_EMAIL",
                    "description": "Where replies go",
                    "secret": False,
                    "default": "help@example.com",
                    "set": True,
                }
            ],
        },
    ),
    "POST /platform/v1/code/install": one(
        201,
        {
            "environments": ["development", "production"],
            "keys": {},
            "revealed": {},
            "counts": {"resource": 1, "flow": 1, "route": 1},
        },
    ),
    "POST /platform/v1/envs/{env}/code/install": one(
        201, {"environment": "development", "revealed": {}, "counts": {"resource": 1, "flow": 1}}
    ),
    "POST /platform/v1/envs/{env}/integrations/bachs/check": one(
        200, {"mode": "sandbox", "base_url": "https://sandbox-api.bachs.io"}
    ),
}
