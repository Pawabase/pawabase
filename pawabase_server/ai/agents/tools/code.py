"""Running code in the model provider's own sandbox: pydantic_ai's native code execution.

It runs at the provider, never on your server, so it works with models that offer it: Anthropic's and Google's.
"""

from __future__ import annotations

from typing import Any

from pydantic_ai.capabilities import NativeTool
from pydantic_ai.native_tools import CodeExecutionTool

from pawabase_server.ai.agents.tools.base import Context, Offer

#: The providers whose models run code for an agent here.
CODE_PROVIDERS = ("anthropic", "gemini")


async def add(ctx: Context, spec: dict[str, Any], offer: Offer) -> None:
    offer.capabilities.append(NativeTool(CodeExecutionTool()))
