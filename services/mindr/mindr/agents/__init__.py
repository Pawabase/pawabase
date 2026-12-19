"""Agents: definitions, runs, tools."""

from mindr.agents import manage as manage
from mindr.agents import routes as routes
from mindr.agents.engine import RUN_JOB, resume
from mindr.agents.models import Agent, AgentRun  # noqa: F401
from mindr.platform.jobs import Kind

MODELS = ["mindr.agents.models"]


def setup(platform) -> None:
    async def run_agent(platform, env, payload):
        state = await platform.state(env)
        await resume(platform, state, payload["run"])

    platform.jobs.register(RUN_JOB, Kind(run=run_agent, timeout=600))
