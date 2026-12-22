"""Temporary S3 keys, got straight from AWS.

A project's server holds no S3 key. It holds an identity token that says which project it is (signed by Pawabase; AWS is set up to trust it), and swaps
it with AWS (``AssumeRoleWithWebIdentity``) for a key that opens only this project's folder in the shared bucket and lapses within hours. Cloud is not
involved, so files keep working when Cloud is down. A broken-into server can reach its own folder and no one else's, and what it takes away goes stale.
"""

from __future__ import annotations

import asyncio
import time
import xml.etree.ElementTree as ET
from functools import cache

import httpx

#: The longest a key may live (the role allows 12 hours); it is renewed once half of that is gone, so AWS can be unreachable for hours without a request failing.
LIFETIME = 12 * 3600


class LeaseError(Exception):
    """AWS did not hand out a key."""


class Lease:
    def __init__(self, region: str, role_arn: str, token: str, session: str = "project") -> None:
        self.url, self.role_arn, self.token = f"https://sts.{region}.amazonaws.com/", role_arn, token
        self.session = "".join(c for c in session if c.isalnum() or c in "+=,.@-_")[:64] or "project"
        self._keys: tuple[str, str, str] = ("", "", "")
        self._expires = 0.0
        self._renew_at = 0.0
        self._lock = asyncio.Lock()

    def current(self) -> tuple[str, str, str]:
        """``(access key, secret key, session token)`` as last fetched."""
        return self._keys

    def fresh(self) -> bool:
        return time.time() < self._renew_at

    async def ensure(self) -> None:
        """Fetch a key when there is none or half its life is gone. Many requests at once make one call."""
        if self.fresh():
            return
        async with self._lock:
            if self.fresh():
                return
            form = {"Action": "AssumeRoleWithWebIdentity", "Version": "2011-06-15", "RoleArn": self.role_arn, "RoleSessionName": self.session,
                    "WebIdentityToken": self.token, "DurationSeconds": str(LIFETIME)}
            try:
                async with httpx.AsyncClient(timeout=httpx.Timeout(15, connect=5)) as http:
                    response = await http.post(self.url, data=form)
            except httpx.HTTPError as error:
                self._still_usable(f"AWS could not be reached ({type(error).__name__})")
                return
            if response.status_code != 200:
                self._still_usable(f"AWS refused to hand out a storage key ({response.status_code})")
                return
            node = next(n for n in ET.fromstring(response.text).iter() if n.tag.endswith("Credentials"))
            field = {child.tag.rsplit("}", 1)[-1]: child.text or "" for child in node}
            self._keys = (field["AccessKeyId"], field["SecretAccessKey"], field["SessionToken"])
            self._expires = time.time() + LIFETIME  # AWS reports the exact time; the request asked for this long
            self._renew_at = time.time() + LIFETIME / 2

    def _still_usable(self, why: str) -> None:
        """A failed renewal is harmless while the key in hand has not lapsed; when it has, nothing can be done."""
        if time.time() >= self._expires:
            raise LeaseError(why)


@cache
def lease_for(region: str, role_arn: str, token: str, session: str = "project") -> Lease:
    """One lease for every driver of the process."""
    return Lease(region, role_arn, token, session)
