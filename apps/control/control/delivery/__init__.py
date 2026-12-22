"""What leaves the instance and what it needs: mail, secrets, integrations and custom domains."""

from control.container import Domain, Control
from control.delivery import hooks
from control.delivery.domains import routes as domains
from control.delivery.integrations import payments
from control.delivery.integrations import routes as integrations
from control.delivery.mail import public as mail_public
from control.delivery.mail import routes as mail
from control.delivery.mail.queue import deliver
from control.delivery.mail.service import MailManager
from control.delivery.secrets import routes as secrets


def setup(n: Control) -> None:
    n.mail = MailManager(n)


domain = Domain(
    "delivery",
    models=["control.delivery.secrets.models", "control.delivery.mail.models", "control.delivery.domains.models", "control.delivery.integrations.models"],
    manage="/mail/v1/manage",
    platform=[secrets.register, mail.register, domains.register, integrations.register],
    mounts=[secrets.mount, mail_public.mount, hooks.mount, payments.mount],
    loops=[deliver],
    setup=[setup],
)
