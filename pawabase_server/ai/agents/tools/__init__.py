"""What an agent can do, as pydantic_ai toolsets, with Pawabase's rules wrapped around them.

One file per kind of tool, each with an ``add`` that puts its tools on the run's :class:`~.base.Offer`:

========================  ===============================================================================
``table``                 Find, open, add, change or delete records, under the same policies as REST
``flow``                  Run one of your flows
``web``                   Read pages (``web_fetch``) and search (``web_search``: DuckDuckGo, Tavily, Exa, the model's own)
``notion``                Find, read, create and add to Notion pages
``mcp``                   Any app's MCP server: GitHub, Linear, Stripe, Zapier, Neon and the rest
``agent``                 Hand work to another agent
``code``                  Run code in the model provider's sandbox
``image``                 Make images and keep them in the environment's storage
``x_search``              Search X through an xAI model
``tool_search``           Keep app tools hidden until the agent looks for them
``knowledge``             Search the agent's knowledge bases (from its ``knowledge`` list, not ``tools``)
========================  ===============================================================================

:class:`~.base.Rules` wraps every tool pydantic_ai calls here and adds what only Pawabase knows: when a person must agree first,
and when a run has read something from outside.
"""

from pawabase_server.ai.agents.tools.base import Caller, Offer, RunDeps
from pawabase_server.ai.agents.tools.build import KINDS, build
from pawabase_server.ai.agents.tools.notion import NOTION_ACTIONS
from pawabase_server.ai.agents.tools.table import TABLE_ACTIONS

__all__ = ["KINDS", "NOTION_ACTIONS", "TABLE_ACTIONS", "Caller", "Offer", "RunDeps", "build"]
