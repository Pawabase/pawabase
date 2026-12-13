"""Put the service prefix back on request logs written without it.

Until v0.47.x the request log read a request's path after a prefixed router had rewritten it, so a sign-in was logged as ``/token``
instead of ``/auth/v1/token``, a stored file as ``/object/…`` instead of ``/storage/v1/object/…``, and a management call as ``/envs/…``
instead of ``/platform/v1/envs/…``. Filtering requests and logs by service found none of them. The recorder now keeps the path as it
arrived; this repairs the rows already written, where the first segment says unambiguously which service it was. Flow calls (``/<flow>``)
cannot be told from anything else and are left as they are; they age out with the request log.
"""

from tortoise import migrations
from tortoise.migrations import operations as ops

#: First path segments that only the sign-in service answers, the storage service answers, and the management API answers.
AUTH = (
    "token", "signup", "user", "recover", "logout", "verify", "sessions", "orgs", "invitations", "passkeys", "settings", "mfa",
    "identities", "links", "authorize", "callback", "captcha", "email", "history", "otp", "magiclink", "factors", "reauthenticate",
    "resend",
)
STORAGE = ("object", "buckets", "sign", "list")
PLATFORM = ("envs",)


def _matches(segment: str) -> str:
    return f"(path = '/{segment}' OR path LIKE '/{segment}/%' OR path LIKE '/{segment}?%')"


def _rewrite(prefix: str, segments: tuple[str, ...]) -> str:
    where = " OR ".join(_matches(s) for s in segments)
    return f"UPDATE pb_request_logs SET path = '{prefix}' || path WHERE {where}"


class Migration(migrations.Migration):
    dependencies = [("models", "0062_issues")]

    initial = False

    operations = [
        ops.RunSQL(_rewrite("/auth/v1", AUTH)),
        ops.RunSQL(_rewrite("/storage/v1", STORAGE)),
        ops.RunSQL(_rewrite("/platform/v1", PLATFORM)),
    ]
