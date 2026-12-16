"""Pawabase queue jobs. Imported here so a worker can resolve every payload."""

from pawabase_server.automation.jobs.agents import IngestDocumentJob, RunAgentJob, RunPawaTaskJob
from pawabase_server.automation.jobs.environments import PurgeEnvironmentJob
from pawabase_server.automation.jobs.events import ProcessEventJob
from pawabase_server.automation.jobs.flows import RunFlowJob
from pawabase_server.automation.jobs.importer import RunImportJob
from pawabase_server.automation.jobs.mail import SendMailJob
from pawabase_server.automation.jobs.webhooks import DeliverWebhookJob

__all__ = [
    "DeliverWebhookJob",
    "ProcessEventJob",
    "PurgeEnvironmentJob",
    "IngestDocumentJob",
    "RunAgentJob",
    "RunPawaTaskJob",
    "RunFlowJob",
    "RunImportJob",
    "SendMailJob",
]
