"""The ``pawabase-server`` command.

=========  ==============================================================================
serve      run the server (the default); it also starts the worker and the scheduler as child processes unless
           PAWABASE_WORKER_MODE=external
worker     run the queue worker, as a process of its own
scheduler  run the scheduler, as a process of its own
migrate    apply pending database migrations; ``migrate make NAME`` writes a new one
check      validate the configuration and exit non-zero when something is wrong
agent      ``agent serve|key|credentials|check``: the agent service (projects and metrics behind an API key). Alone, the poll-based runtime agent: it applies provisioning instructions and is not in the request path (``agent once`` takes one round)
project    manage projects and their databases from this machine (``project --help``); ``env`` manages a project's environments
backups    the central database backups: list who owns what, take, verify, export, restore-test, prune (``backups --help``)
copy-data  copy every environment's resource data from another database (e.g. SQLite files) into the configured one
plane      move the plane's data without stopping it: its databases, its files, or one project's database (``plane --help``)
mcp        serve the Model Context Protocol on stdin/stdout for local AI clients (Claude Desktop, Codex)
version    print the version
=========  ==============================================================================
"""

from __future__ import annotations

import asyncio
import sys

from pawabase_server import __version__


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    command = args.pop(0) if args else "serve"

    if command == "version":
        print(__version__)
        return 0

    from pawabase_server.settings import Settings

    if command == "check":
        settings = Settings()
        problems = settings.validate_for_production() if settings.app_env == "production" else []
        for problem in problems:
            print(problem, file=sys.stderr)
        print("configuration ok" if not problems else "configuration has problems")
        return 1 if problems else 0

    if command == "migrate":
        from pawabase_server.db.database import main as migrate

        asyncio.run(migrate(args))
        return 0

    if (
        command == "agent"
        and args[:1]
        and args[0] in ("serve", "key", "credentials", "check", "--json")
    ):
        from pawabase_server.agent.service.cli import main as agent_service

        return agent_service(args, Settings())

    if command == "agent":
        import logging

        from pawabase_server.agent.runner import ConfigurationError
        from pawabase_server.agent.runner import run as run_agent

        settings = Settings()
        logging.basicConfig(
            level=settings.log_level.upper(), format="%(levelname)s %(name)s: %(message)s"
        )
        try:
            return asyncio.run(run_agent(settings, once="once" in args))
        except ConfigurationError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 78
        except KeyboardInterrupt:
            return 0

    if command in ("project", "env"):
        from pawabase_server.projects.cli import run as manage_projects

        return asyncio.run(manage_projects([command, *args], Settings()))

    if command == "backups":
        from pawabase_server.backup.cli import run as manage_backups

        return asyncio.run(manage_backups(args, Settings()))

    if command == "plane":
        from pawabase_server.plane.cli import run as move_plane

        return asyncio.run(move_plane(args, Settings()))

    if command == "copy-data":
        from pawabase_server.data.copy_cli import run as copy_data

        return asyncio.run(copy_data(args, Settings()))

    if command == "mcp":
        import logging

        from pawabase_server.mcp.stdio import run as run_mcp

        settings = Settings()
        # stdout is the protocol channel; logs belong on stderr.
        logging.basicConfig(
            level=settings.log_level.upper(),
            format="%(levelname)s %(name)s: %(message)s",
            stream=sys.stderr,
        )
        try:
            return asyncio.run(run_mcp(settings))
        except KeyboardInterrupt:
            return 0

    if command in ("worker", "scheduler"):
        import logging

        from pawabase_server.automation.runner import run

        settings = Settings()
        logging.basicConfig(
            level=settings.log_level.upper(), format="%(levelname)s %(name)s: %(message)s"
        )
        try:
            asyncio.run(run(command, settings))
        except KeyboardInterrupt:
            pass
        return 0

    if command == "serve":
        import logging

        from pawabase_server.server import serve

        settings = Settings()
        logging.basicConfig(
            level=settings.log_level.upper(), format="%(levelname)s %(name)s: %(message)s"
        )
        try:
            asyncio.run(serve(settings))
        except KeyboardInterrupt:
            pass
        return 0

    print(
        f"usage: pawabase-server [serve|worker|scheduler|agent|project|env|plane|migrate|copy-data|mcp|check|version] (got {command!r})",
        file=sys.stderr,
    )
    return 64
