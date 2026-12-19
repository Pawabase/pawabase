"""``POST /platform/v1/agent/execute``: a control plane hands this runtime one signed instruction directly, the push counterpart of the polling agent.

The caller needs a management key, and the instruction itself must carry the pool's signature, so a leaked key alone cannot make the runtime do
anything. It is the same executor, allowlist and idempotency as the polling agent.
"""

from __future__ import annotations

from typing import Any

from gatekit import require_service
from pydantic import BaseModel
from sillo import HttpContext, Router
from sillo import json as json_response
from sillo.exceptions import HTTPException

from tendo.container import tendo_of
from tendo.station.executor import Executor, OperationError
from tendo.station.protocol import ProtocolError, verify_job


class JobBody(BaseModel):
    job: dict[str, Any]


def register(r: Router) -> None:
    @r.post(
        "/agent/execute",
        tags=["agent"],
        request_model=JobBody,
        summary="Carry out one signed instruction from the control plane",
    )
    async def execute(ctx: HttpContext, payload: JobBody):
        require_service(ctx)
        t = tendo_of(ctx)
        settings = t.settings
        if not (settings.station_token and settings.pool):
            raise HTTPException(status_code=404, detail="this runtime takes no instructions")
        try:
            job = verify_job(settings.station_token, payload.job, pool=settings.pool)
        except ProtocolError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        try:
            result = await Executor(t).execute(job)
        except OperationError as exc:
            return json_response({"ok": False, "error": str(exc)[:500], "retryable": exc.retryable}, status_code=422)
        return {"ok": True, "result": result}
