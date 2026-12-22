"""Every job class, by name, so a worker and a replay can resolve a payload."""

from flowrun.jobs.events import ProcessEventJob
from flowrun.jobs.flows import RunFlowJob
from flowrun.jobs.internal import CallbackJob
from flowrun.jobs.mail import SendMailJob
from flowrun.jobs.webhooks import DeliverWebhookJob

JOBS = {
    "CallbackJob": CallbackJob,
    "DeliverWebhookJob": DeliverWebhookJob,
    "ProcessEventJob": ProcessEventJob,
    "RunFlowJob": RunFlowJob,
    "SendMailJob": SendMailJob,
}
