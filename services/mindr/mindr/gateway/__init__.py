"""The model gateway: providers, aliases, chat and embeddings."""

from mindr.gateway import manage as manage
from mindr.gateway import routes as routes
from mindr.gateway.models import AiModel, AiProvider, AiRequest  # noqa: F401

MODELS = ["mindr.gateway.models"]
