"""Temporary S3 keys, borrowed from Cloud.

A project's server holds no S3 key of its own. It holds a token that is good for one thing: asking Cloud for a short-lived key that opens only
this project's folder in the shared bucket. The key expires within the hour, so a broken-into server can reach its own files until it is cut
off, and no one else's, and nothing it takes away stays useful.
"""

from __future__ import annotations

import asyncio
import time
from functools import cache

import httpx

#: Renew when this many seconds are left, so a request never starts with a key about to lapse.
RENEW_BEFORE = 600


class LeaseError(Exception):
    """Cloud did not hand out a key."""


class Lease:
    def __init__(self, url: str, token: str) -> None:
        self.url, self.token = url, token
        self._keys: tuple[str, str, str] = ("", "", "")
        self._expires = 0.0
        self._lock = asyncio.Lock()

    def current(self) -> tuple[str, str, str]:
        """``(access key, secret key, session token)`` as last fetched."""
        return self._keys

    def fresh(self) -> bool:
        return time.time() < self._expires - RENEW_BEFORE

    async def ensure(self) -> None:
        """Fetch a key when there is none or it is close to lapsing. Many requests at once make one call."""
        if self.fresh():
            return
        async with self._lock:
            if self.fresh():
                return
            try:
                async with httpx.AsyncClient(timeout=httpx.Timeout(15, connect=5)) as http:
                    response = await http.post(self.url, headers={"Authorization": f"Bearer {self.token}"})
            except httpx.HTTPError as error:
                self._still_usable(f"Cloud could not be reached ({type(error).__name__})")
                return
            if response.status_code != 200:
                self._still_usable(f"Cloud refused to hand out a storage key ({response.status_code})")
                return
            body = response.json()
            self._keys = (body["access_key"], body["secret_key"], body["session_token"])
            self._expires = time.time() + max(60, int(body["expires_in"]))

    def _still_usable(self, why: str) -> None:
        """A failed renewal is harmless while the key in hand has not lapsed; when it has, nothing can be done."""
        if time.time() >= self._expires:
            raise LeaseError(why)


@cache
def lease_for(url: str, token: str) -> Lease:
    """One lease for every driver of the process."""
    return Lease(url, token)
