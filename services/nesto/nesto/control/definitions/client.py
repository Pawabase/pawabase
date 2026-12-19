"""Reading and writing one environment's definitions, each kind through the service that owns it."""

from __future__ import annotations

import json
from typing import Any

from nesto.container import Nesto
from nesto.control.environments import env_settings
from nesto.control.services import ServiceError, Services, services_of


class PlatformApi:
    """``/platform/v1/envs/{env}/…`` as one API, whoever owns the path."""

    def __init__(self, n: Nesto, env: str) -> None:
        self.n = n
        self.env = env
        self.services: Services = services_of(n)

    async def __aenter__(self) -> PlatformApi:
        return self

    async def __aexit__(self, *_: Any) -> None:
        return None

    async def call(self, method: str, path: str = "", body: Any = None, **kwargs: Any) -> Any:
        if method == "PATCH" and not path and isinstance(body, dict) and isinstance(body.get("settings"), dict):
            body = {**body, "settings": await self._merged(body["settings"])}
        if body is not None:
            kwargs["json"] = body
        return await self.services.call(method, f"/platform/v1/envs/{self.env}{'/' if path else ''}{path}", env=self.env, **kwargs)

    async def _merged(self, patch: dict[str, Any]) -> dict[str, Any]:
        """kessi stores the settings it is given whole, so a patch is checked and laid over what is there first."""
        current = (await self.call("GET")).get("settings") or {}
        merged = {**current, **env_settings.validate(patch)}
        return {key: value for key, value in merged.items() if value is not None}


def rows_of(answer: Any) -> list[dict[str, Any]]:
    if isinstance(answer, dict):
        answer = answer.get("data", answer.get("items", []))
    return [row for row in answer or [] if isinstance(row, dict)]


def problem_text(exc: ServiceError) -> str:
    """What a service said was wrong, as one line."""
    body = exc.body
    detail = body.get("detail", body.get("message", body)) if isinstance(body, dict) else body
    if isinstance(detail, list) and detail and isinstance(detail[0], dict):
        return "; ".join(f"{'.'.join(str(p) for p in d.get('loc', [])[1:])}: {d.get('msg')}".lstrip(": ") for d in detail[:3])
    if isinstance(detail, dict):
        problems = detail.get("problems") or [e.get("message") for e in detail.get("errors") or []]
        return " ".join([str(detail.get("message") or ""), "; ".join(str(p) for p in problems[:3])]).strip() or json.dumps(detail)
    return str(detail)
