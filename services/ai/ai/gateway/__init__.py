"""The model gateway: providers, aliases, chat and embeddings."""

from ai.gateway import manage as manage
from ai.gateway import routes as routes
from ai.gateway.models import AiModel, AiProvider, AiRequest  # noqa: F401

MODELS = ["ai.gateway.models"]
