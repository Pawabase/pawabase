"""Knowledge bases: documents, chunks and vectors in ai's database."""

from ai.knowledge.models import KnowledgeBase, KnowledgeDocument  # noqa: F401
from ai.knowledge.service import INGEST, ingest
from ai.knowledge.service import prepare as prepare
from ai.platform.jobs import Kind

MODELS = ["ai.knowledge.models"]


def setup(platform) -> None:
    async def ingest_document(platform, payload):
        await ingest(platform, payload["document"])

    platform.jobs.register(INGEST, Kind(run=ingest_document, tries=3, backoff=15, timeout=600))
