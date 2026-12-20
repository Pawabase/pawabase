"""Agents: definitions, runs, tools."""

from ai.agents import manage as manage
from ai.agents import routes as routes
from ai.agents.engine import RUN_JOB, resume
from ai.agents.models import Agent, AgentRun  # noqa: F401
from ai.platform.jobs import Kind

MODELS = ["ai.agents.models"]


def setup(platform) -> None:
    async def run_agent(platform, payload):
        state = await platform.state()
        await resume(platform, state, payload["run"])

    platform.jobs.register(RUN_JOB, Kind(run=run_agent, timeout=600))
