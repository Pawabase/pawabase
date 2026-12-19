"""Knowledge bases: documents, chunks and vectors in mindr's database."""

from mindr.knowledge.models import KnowledgeBase, KnowledgeDocument  # noqa: F401
from mindr.knowledge.service import INGEST, ingest
from mindr.knowledge.service import prepare as prepare
from mindr.platform.jobs import Kind

MODELS = ["mindr.knowledge.models"]


def setup(platform) -> None:
    async def ingest_document(platform, env, payload):
        await ingest(platform, env, payload["document"])

    platform.jobs.register(INGEST, Kind(run=ingest_document, tries=3, backoff=15, timeout=600))
