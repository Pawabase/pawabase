from types import SimpleNamespace

from kessi.control.environments.config import AuthConfig
from kessi.identity.emails import service as emails
from kessi.identity.emails.branding import clean_branding


class Sent:
    """The parts of kessi's container emails use: nesto (whether a template is ready) and the mailer."""

    def __init__(self, templates):
        self.messages = []
        self._templates = templates
        self.nesto = SimpleNamespace(template_ready=self.template_ready)
        self.mail = SimpleNamespace(send=self.send)

    async def template_ready(self, env, name):
        stored = self._templates.get(name)
        return stored is not None and not (stored.status == "draft" and not (stored.html or stored.text))

    async def send(self, env, **message):
        self.messages.append(message)


def config(**emails_config):
    return AuthConfig(
        env="development",
        project_name="Acme",
        emails=emails_config,
        branding={"primary": "#ff7049", "background": "#08090a"},
    )


async def test_a_chosen_mail_template_is_sent_with_the_values_and_the_brand():
    accounts = Sent({"welcome": SimpleNamespace(status="published", html="<p>x</p>", text="x")})
    await emails.send(
        accounts,
        config(verify={"template": "welcome"}),
        "verify",
        "ada@example.com",
        link="https://x.test/v",
    )
    (message,) = accounts.messages
    assert message["template"] == "welcome"
    assert message["data"]["link"] == "https://x.test/v"
    assert message["data"]["email"] == "ada@example.com"
    assert message["data"]["brand"] == {
        "name": "Acme",
        "logo_url": "",
        "primary": "#ff7049",
        "background": "#08090a",
    }


async def test_a_missing_or_unpublished_template_falls_back_to_the_default():
    for templates in ({}, {"welcome": SimpleNamespace(status="draft", html="", text="")}):
        accounts = Sent(templates)
        await emails.send(
            accounts,
            config(verify={"template": "welcome"}),
            "verify",
            "ada@example.com",
            link="https://x.test/v",
        )
        (message,) = accounts.messages
        assert message.get("template") is None
        assert "Confirm your email for Acme" in message["subject"]


async def test_without_a_choice_the_default_text_is_sent():
    accounts = Sent({})
    await emails.send(accounts, config(), "recovery", "ada@example.com", link="https://x.test/r")
    assert accounts.messages[0]["subject"] == "Reset your Acme password"


def test_logo_and_bucket_are_removed_from_branding():
    kept = clean_branding(
        {"logo_url": "https://cdn.test/l.png", "logo_bucket": "brand", "primary": "#ff7049"}
    )
    assert kept == {"primary": "#ff7049"}
