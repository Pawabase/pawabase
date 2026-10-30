"""Running the service: one uvicorn listener, the database prepared first."""

from __future__ import annotations

import logging

import uvicorn

from pawabase_server.agent.service.app import create_agent_app
from pawabase_server.db.database import prepare
from pawabase_server.settings import Settings

logger = logging.getLogger("pawabase.agent.service")


async def serve(settings: Settings | None = None) -> None:
    settings = settings or Settings()
    if outcome := await prepare(settings):
        logger.info("database %s", outcome)
    app = create_agent_app(settings)
    config = uvicorn.Config(
        app,
        host=settings.agent_service_host,
        port=settings.agent_service_port,
        log_level=settings.log_level,
        proxy_headers=True,
        forwarded_allow_ips=settings.forwarded_allow_ips,
        access_log=settings.log_level == "debug",
    )
    logger.info("agent service on %s:%s", settings.agent_service_host, settings.agent_service_port)
    await uvicorn.Server(config).serve()
