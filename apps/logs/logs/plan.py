"""What the project's plan lets it see: how far back analytics goes, how long requests and log lines are kept, and which parts it leaves out.

idhub says it here when the platform sets the plan. It is kept in this service's own database, and read again every half a minute so every
process follows. A project nobody put on a plan (a server you run yourself) has everything.
"""

from __future__ import annotations

import json
import time
from typing import Any

from sillo.exceptions import HTTPException

HELD_FOR = 30.0
#: The parts by what they are called when refused.
WORDS = {"alerts": "alerts", "audience": "audience figures", "engines": "database engine figures", "queries": "query performance", "tracing": "request traces", "unusual": "unusual activity"}
AUDIENCE = ("ip", "key", "country", "agent")


def refused(plan: dict[str, Any], text: str, needs: str) -> HTTPException:
    return HTTPException(status_code=403, detail={"error": "plan_needed", "message": text, "needs": needs, "plan": plan.get("plan")})


class Plan:
    def __init__(self) -> None:
        self._held: tuple[float, dict[str, Any]] | None = None

    async def read(self, pool: Any) -> dict[str, Any]:
        if self._held is None or self._held[0] < time.monotonic():
            text = await pool.fetchval("SELECT body FROM plan WHERE id = 1")
            self._held = (time.monotonic() + HELD_FOR, json.loads(text) if text else {})
        return self._held[1]

    async def save(self, pool: Any, plan: dict[str, Any]) -> None:
        await pool.execute("INSERT INTO plan (id, body) VALUES (1, $1) ON CONFLICT (id) DO UPDATE SET body = EXCLUDED.body", json.dumps(plan))
        self._held = None

    async def number(self, pool: Any, name: str) -> int:
        """A limit; 0 when there is none."""
        value = (await self.read(pool)).get(name)
        return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0

    async def need(self, pool: Any, part: str) -> None:
        plan = await self.read(pool)
        if part in (plan.get("without") or []):
            raise refused(plan, f"The {plan.get('plan')} plan does not include {WORDS.get(part, part)}.", part)

    async def reach(self, pool: Any, minutes: int) -> int:
        """*minutes*, once the plan lets analytics look that far back."""
        days = await self.number(pool, "analytics_days")
        if days and minutes > days * 1440:
            raise refused(await self.read(pool), f"This plan shows the last {days} day{'s' if days != 1 else ''} of analytics.", "analytics_days")
        return minutes
