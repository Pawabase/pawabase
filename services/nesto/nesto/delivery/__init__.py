"""What leaves the instance and what it needs: mail, secrets, integrations and custom domains."""

from nesto.container import Domain, Nesto
from nesto.delivery import hooks
from nesto.delivery.domains import routes as domains
from nesto.delivery.integrations import payments
from nesto.delivery.integrations import routes as integrations
from nesto.delivery.lifecycle import follow_environments
from nesto.delivery.mail import public as mail_public
from nesto.delivery.mail import routes as mail
from nesto.delivery.mail.queue import deliver
from nesto.delivery.mail.service import MailManager
from nesto.delivery.secrets import routes as secrets


def setup(n: Nesto) -> None:
    n.mail = MailManager(n)


domain = Domain(
    "delivery",
    models=["nesto.delivery.secrets.models", "nesto.delivery.mail.models", "nesto.delivery.domains.models", "nesto.delivery.integrations.models"],
    platform=[secrets.register, mail.register, domains.register, integrations.register],
    mounts=[secrets.mount, mail_public.mount, hooks.mount, payments.mount],
    loops=[deliver, follow_environments],
    setup=[setup],
)
