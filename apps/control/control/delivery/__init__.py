"""What leaves the instance and what it needs: secrets, integrations and custom domains."""

from control.container import Domain
from control.delivery import hooks
from control.delivery.domains import routes as domains
from control.delivery.integrations import payments
from control.delivery.integrations import routes as integrations
from control.delivery.secrets import routes as secrets


domain = Domain(
    "delivery",
    models=["control.delivery.secrets.models", "control.delivery.domains.models", "control.delivery.integrations.models"],
    #: Under the mail service's prefix, which clients already use; the gateway sends these three areas here.
    manage="/mail/v1/manage",
    platform=[secrets.register, domains.register, integrations.register],
    mounts=[secrets.mount, hooks.mount, payments.mount],
)
