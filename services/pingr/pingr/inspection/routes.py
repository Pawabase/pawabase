"""What the management plane and Studio ask of realtime: publish on a project's behalf, and inspect what is connected. Service tokens only."""

from __future__ import annotations

from gatekit import manage, require_service
from sillo import HttpContext, Router, SilloApp
from sillo.exceptions import HTTPException

from pingr.channels.names import check_channel, room_name
from pingr.connections.errors import PayloadTooLarge
from pingr.hub import Realtime
from pingr.messaging.routes import PublishBody, limit_from, too_large
from pingr.platform.cluster import merge_sum
from pingr.usage.meter import MESSAGES, METERED, month


class ServerPublishBody(PublishBody):
    #: The environment to publish in; the one the request names when left out.
    env: str | None = None


def register(app: SilloApp, realtime: Realtime) -> None:
    router = Router(prefix="/internal/v1", tags=["internal"], exclude_from_schema=True)
    processes = realtime.cluster

    @router.post("/publish", request_model=ServerPublishBody)
    async def publish(ctx: HttpContext, payload: ServerPublishBody):
        env = payload.env or require_service(ctx).env
        manage(ctx, env)
        try:
            return await realtime.publish(
                env,
                check_channel(payload.channel),
                payload.event,
                payload.payload,
                sender="server",
                client_msg_id=payload.client_msg_id,
            )
        except PayloadTooLarge as exc:
            raise too_large(exc) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    # Each server process holds its own connections; Studio asks all of them and sees one realtime service.

    @processes.on("realtime.summary")
    def _summary(payload):
        return realtime.summary()

    @processes.on("realtime.env_summary")
    def _env_summary(payload):
        return realtime.environment_summary(payload["env"])

    @processes.on("realtime.channels")
    def _channels(payload):
        return realtime.channels(payload["env"])

    @processes.on("realtime.subscribers")
    def _subscribers(payload):
        room = room_name(payload["env"], payload["channel"])
        return [
            realtime.connections[str(peer.id)].describe()
            for peer in realtime.hub.members(room)
            if str(peer.id) in realtime.connections
        ]

    @processes.on("realtime.connections")
    def _connections(payload):
        return [c.describe() for c in realtime.connections.values() if c.env == payload["env"]]

    @processes.on("realtime.disconnect")
    async def _disconnect(payload):
        connection = realtime.connections.get(payload["id"])
        if connection is None or connection.env != payload["env"]:
            return False
        await connection.peer.close()
        await realtime.disconnect(connection)
        return True

    @processes.on("realtime.refresh")
    async def _refresh(payload):
        env = payload["env"]
        realtime.drop_cached(env)
        await realtime.store.get(env)
        revoked = 0
        for connection in [c for c in realtime.connections.values() if c.env == env]:
            revoked += await realtime.revalidate(connection)
        return revoked

    @processes.on("realtime.channel_stats")
    def _channel_stats(payload):
        return realtime.channel_stats(payload["env"], payload["channel"])

    @processes.on("realtime.remove_subscriber")
    async def _remove_subscriber(payload):
        return await realtime.remove_subscriber(
            payload["env"], payload["channel"], payload["id"], payload["reason"]
        )

    @processes.on("realtime.close_channel")
    async def _close_channel(payload):
        return await realtime.close_channel(payload["env"], payload["channel"], payload["reason"])

    @processes.on("realtime.activity")
    def _activity(payload):
        env = payload["env"]
        return {
            "deliveries": [item for item in realtime.recent if item["env"] == env][-100:],
            "errors": [item for item in realtime.errors if item["env"] == env][-100:],
        }

    @router.get("/realtime/summary")
    async def summary(ctx: HttpContext):
        require_service(ctx)
        answers = await processes.gather("realtime.summary")
        merged = merge_sum(answers)
        # Each process has its own id; the uptime is the longest-running one's, not their sum.
        merged["instance"] = answers[0]["instance"]
        merged["instances"] = sorted({i for a in answers for i in a.get("instances", [])})
        merged["uptime_seconds"] = max(a.get("uptime_seconds", 0) for a in answers)
        merged["fanout"] = answers[0]["fanout"]
        merged["processes"] = len(answers)
        return merged

    @router.get("/realtime/usage")
    async def usage(ctx: HttpContext):
        """What the plan's realtime limits are measured against, for the instance's usage page."""
        require_service(ctx)
        metric = METERED[MESSAGES]
        answers = merge_sum(await processes.gather("realtime.summary"))
        return {"period": month(), metric: await realtime.platform.usage.used(metric), "connections": answers["connections"]}

    @router.get("/realtime/{env}/summary")
    async def environment_summary(ctx: HttpContext, env: str):
        manage(ctx, env)
        answers = await processes.gather("realtime.env_summary", {"env": env})
        merged = merge_sum(answers)
        merged["env"] = env
        # A channel can have subscribers in several processes: count each channel once, and only while someone is on it.
        rows = _merge_channels(await processes.gather("realtime.channels", {"env": env}))
        merged["channels"] = sum(1 for row in rows if row.get("subscribers"))
        return merged

    @router.get("/realtime/{env}/channels")
    async def channels(ctx: HttpContext, env: str):
        manage(ctx, env)
        return {"data": _merge_channels(await processes.gather("realtime.channels", {"env": env}))}

    @router.get("/realtime/{env}/channels/{channel}")
    async def channel_detail(ctx: HttpContext, env: str, channel: str):
        """One channel as Studio shows it: who is subscribed and present, recent messages, its counters, and the rule that governs it."""
        manage(ctx, env)
        try:
            check_channel(channel)
        except PermissionError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        payload = {"env": env, "channel": channel}
        answers = await processes.gather("realtime.subscribers", payload)
        counters = await processes.gather("realtime.channel_stats", payload)
        rule = (await realtime.config(env)).rule_for(channel)
        return {
            "channel": channel,
            "subscribers": [s for answer in answers for s in answer or []],
            "presence": realtime.presence_members(env, channel),
            "history": await realtime.history(env, channel, limit_from(ctx, 50)),
            "stats": {
                "published": sum(c.get("published", 0) for c in counters if c),
                "delivered": sum(c.get("delivered", 0) for c in counters if c),
                "last_at": max((c.get("last_at") or 0 for c in counters if c), default=0) or None,
            },
            "rule": rule.describe(),
        }

    @router.delete(
        "/realtime/{env}/channels/{channel}/subscribers/{connection_id}"
    )
    async def remove_subscriber(ctx: HttpContext, env: str, channel: str, connection_id: str):
        """Take one connection off a channel. It stays connected; it is told with ``channel_closed`` and may subscribe again if allowed."""
        manage(ctx, env)
        answers = await processes.gather(
            "realtime.remove_subscriber",
            {
                "env": env,
                "channel": channel,
                "id": connection_id,
                "reason": "removed by an administrator",
            },
        )
        if not any(answers):
            raise HTTPException(status_code=404, detail="that connection is not on this channel")
        return {"channel": channel, "removed": connection_id}

    @router.delete("/realtime/{env}/channels/{channel}/subscribers")
    async def clear_channel(ctx: HttpContext, env: str, channel: str):
        """Take every connection off a channel, on every server process."""
        manage(ctx, env)
        answers = await processes.gather(
            "realtime.close_channel",
            {"env": env, "channel": channel, "reason": "closed by an administrator"},
        )
        return {"channel": channel, "removed": sum(a or 0 for a in answers)}

    @router.get("/realtime/{env}/connections")
    async def connections(ctx: HttpContext, env: str):
        manage(ctx, env)
        answers = await processes.gather("realtime.connections", {"env": env})
        return {"data": [c for answer in answers for c in answer or []]}

    @router.delete("/realtime/{env}/connections/{connection_id}")
    async def disconnect(ctx: HttpContext, env: str, connection_id: str):
        manage(ctx, env)
        answers = await processes.gather("realtime.disconnect", {"env": env, "id": connection_id})
        if not any(answers):
            raise HTTPException(status_code=404, detail="no such connection")
        return {"closed": connection_id}

    @router.post("/realtime/{env}/refresh")
    async def refresh(ctx: HttpContext, env: str):
        """Drop the cached rules for an environment and re-check every subscription against what the API says now."""
        manage(ctx, env)
        answers = await processes.gather("realtime.refresh", {"env": env})
        return {"env": env, "revoked": sum(a or 0 for a in answers)}

    @router.get("/realtime/{env}/activity")
    async def activity(ctx: HttpContext, env: str):
        manage(ctx, env)
        answers = await processes.gather("realtime.activity", {"env": env})
        return {
            "deliveries": _newest([d for a in answers for d in (a or {}).get("deliveries", [])]),
            "errors": _newest([e for a in answers for e in (a or {}).get("errors", [])]),
        }

    app.mount_router(router)


def _newest(items: list[dict]) -> list[dict]:
    """The 100 most recent, newest first, from every process's list."""
    return sorted(items, key=lambda item: item.get("at") or 0, reverse=True)[:100]


def _merge_channels(answers: list[list[dict]]) -> list[dict]:
    """One row per channel: subscribers and traffic add up across processes; presence is replicated, so it is the largest
    count seen; the last activity is the latest any process saw."""
    rows: dict[tuple[str, str], dict] = {}
    for answer in answers:
        for row in answer or []:
            key = (row["env"], row["channel"])
            if key not in rows:
                rows[key] = dict(row)
                continue
            merged = rows[key]
            for name in ("subscribers", "published", "delivered"):
                merged[name] = merged.get(name, 0) + row.get(name, 0)
            merged["presence"] = max(merged.get("presence", 0), row.get("presence", 0))
            merged["last_at"] = max(merged.get("last_at") or 0, row.get("last_at") or 0) or None
    return sorted(rows.values(), key=lambda item: (item["env"], item["channel"]))
