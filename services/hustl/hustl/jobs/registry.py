"""Every job class, by name, so a worker and a replay can resolve a payload."""

from hustl.jobs.events import ProcessEventJob
from hustl.jobs.flows import RunFlowJob
from hustl.jobs.internal import CallbackJob
from hustl.jobs.mail import SendMailJob
from hustl.jobs.webhooks import DeliverWebhookJob

JOBS = {
    "CallbackJob": CallbackJob,
    "DeliverWebhookJob": DeliverWebhookJob,
    "ProcessEventJob": ProcessEventJob,
    "RunFlowJob": RunFlowJob,
    "SendMailJob": SendMailJob,
}
