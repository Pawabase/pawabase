"""Enterprise sign-in: a connection belongs to an organization, its verified domains route people to it, people join just in time
with a mapped role, and a required connection is the only way in for them."""

import base64
import re
import zlib
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from lxml import etree

from pawabase_server.core.clients import ServiceError
from pawabase_server.core.tokens import peek_claims
from pawabase_server.identity import federation

ADMIN = "/admin/v1/envs/development"
SSO = f"{ADMIN}/sso-connections"
BASE = "http://gateway.test/auth/v1/saml/development/acme-saml"


def identity_provider():
    """A throwaway SAML identity provider: a key, a self-signed certificate, and a way to sign a Response."""
    signxml = pytest.importorskip("signxml")
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "idp.acme.test")])
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=30))
        .sign(key, hashes.SHA256())
    )
    key_pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    cert_pem = cert.public_bytes(serialization.Encoding.PEM)

    def response(*, request_id, email, groups=(), issuer="https://idp.acme.test", sign=True):
        acs, audience = f"{BASE}/acs", BASE
        stamp = lambda delta: (now + timedelta(minutes=delta)).strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731
        group_values = "".join(f"<saml:AttributeValue>{g}</saml:AttributeValue>" for g in groups)
        group_attribute = (
            f'<saml:Attribute Name="groups">{group_values}</saml:Attribute>' if groups else ""
        )
        xml = f"""<samlp:Response xmlns:samlp="urn:oasis:names:tc:SAML:2.0:protocol"
 xmlns:saml="urn:oasis:names:tc:SAML:2.0:assertion" ID="_resp1" Version="2.0"
 IssueInstant="{stamp(0)}" Destination="{acs}" InResponseTo="{request_id}">
<saml:Issuer>{issuer}</saml:Issuer>
<samlp:Status><samlp:StatusCode Value="urn:oasis:names:tc:SAML:2.0:status:Success"/></samlp:Status>
<saml:Assertion ID="_assert1" Version="2.0" IssueInstant="{stamp(0)}">
<saml:Issuer>{issuer}</saml:Issuer>
<saml:Subject><saml:NameID Format="urn:oasis:names:tc:SAML:1.1:nameid-format:emailAddress">{email}</saml:NameID>
<saml:SubjectConfirmation Method="urn:oasis:names:tc:SAML:2.0:cm:bearer">
<saml:SubjectConfirmationData Recipient="{acs}" InResponseTo="{request_id}" NotOnOrAfter="{stamp(5)}"/>
</saml:SubjectConfirmation></saml:Subject>
<saml:Conditions NotBefore="{stamp(-1)}" NotOnOrAfter="{stamp(5)}"><saml:AudienceRestriction><saml:Audience>{audience}</saml:Audience></saml:AudienceRestriction></saml:Conditions>
<saml:AttributeStatement>
<saml:Attribute Name="displayName"><saml:AttributeValue>Ada Lovelace</saml:AttributeValue></saml:Attribute>
<saml:Attribute Name="dept"><saml:AttributeValue>Analytical Engines</saml:AttributeValue></saml:Attribute>
{group_attribute}
</saml:AttributeStatement>
</saml:Assertion></samlp:Response>"""
        root = etree.fromstring(xml.encode())
        if sign:
            signer = signxml.XMLSigner(
                method=signxml.methods.enveloped,
                signature_algorithm="rsa-sha256",
                digest_algorithm="sha256",
                c14n_algorithm="http://www.w3.org/2001/10/xml-exc-c14n#",
            )
            root = signer.sign(root, key=key_pem, cert=cert_pem, reference_uri="_resp1")
        return base64.b64encode(etree.tostring(root)).decode()

    return cert_pem.decode(), response


async def organization(akz, slug="acme", domain="acme.com"):
    await akz.admin.post(f"{ADMIN}/orgs", json={"slug": slug, "name": slug.title()})
    if domain:
        await akz.admin.post(
            f"{ADMIN}/orgs/{slug}/domains", json={"domain": domain, "verified": True}
        )


async def saml_connection(akz, cert, **extra):
    return await akz.admin.post(
        SSO,
        json={
            "name": "acme-saml",
            "type": "saml",
            "organization": "acme",
            "enabled": True,
            "settings": {
                "idp_entity_id": "https://idp.acme.test",
                "idp_sso_url": "https://idp.acme.test/sso",
                "idp_cert": cert,
                "attribute_map": {"name": "displayName", "department": "dept"},
            },
            **extra,
        },
    )


async def saml_start(akz):
    redirect = await akz.http.get(
        "/auth/v1/authorize/development/acme-saml", params={"redirect_to": "https://app.test/cb"}
    )
    assert redirect.status_code in (302, 307), redirect.text
    query = parse_qs(urlsplit(redirect.headers["location"]).query)
    xml = zlib.decompress(base64.b64decode(query["SAMLRequest"][0]), -15).decode()
    return re.search(r'ID="([^"]+)"', xml).group(1), query["RelayState"][0]


async def saml_finish(akz, reply, relay):
    return await akz.http.post(
        "/auth/v1/saml/development/acme-saml/acs", data={"SAMLResponse": reply, "RelayState": relay}
    )


def fragment(response) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlsplit(response.headers["location"]).fragment).items()}


async def test_a_saml_connection_signs_an_organizations_people_in_and_makes_them_members(akz):
    cert, make_response = identity_provider()
    # Public sign-up is off: the organization's own login still brings its people in.
    akz.api.auth = {"site_url": "https://app.test", "signup_enabled": False}
    await organization(akz)
    made = await saml_connection(
        akz, cert, groups_attribute="groups", role_mapping={"Engineering Leads": "admin"}
    )
    assert made["state"] == "active" and made["domains"] == ["acme.com"]
    assert made["addresses"] == {
        "entity_id": BASE,
        "acs_url": f"{BASE}/acs",
        "metadata_url": f"{BASE}/metadata",
    }
    assert made["certificate_expires_at"]

    meta = await akz.http.get("/auth/v1/saml/development/acme-saml/metadata")
    assert meta.status_code == 200 and f'entityID="{BASE}"' in meta.text

    request_id, relay = await saml_start(akz)
    done = await saml_finish(
        akz,
        make_response(request_id=request_id, email="ada@acme.com", groups=["Engineering Leads"]),
        relay,
    )
    assert done.status_code in (302, 307), done.text
    claims = peek_claims(fragment(done)["access_token"])
    assert claims["org"] == "acme" and claims["org_role"] == "admin"

    users = await akz.admin.get(f"{ADMIN}/users")
    ada = next(u for u in users["data"] if u["email"] == "ada@acme.com")
    assert (
        ada["name"] == "Ada Lovelace" and ada["user_metadata"]["department"] == "Analytical Engines"
    )
    assert ada["email_verified"]
    members = (await akz.admin.get(f"{ADMIN}/orgs/acme"))["members"]
    assert [(m["email"], m["role"]) for m in members] == [("ada@acme.com", "admin")]
    assert any(e["name"] == "organization.member_joined" for e in akz.api.events)

    # The directory stays the source of truth: out of the mapped group, the default role applies at the next sign-in only for
    # newcomers, while an existing member keeps theirs; a mapped group changes it again.
    request_id, relay = await saml_start(akz)
    again = await saml_finish(
        akz, make_response(request_id=request_id, email="ada@acme.com"), relay
    )
    assert peek_claims(fragment(again)["access_token"])["org_role"] == "admin"

    # The same state cannot be used twice, and a tampered, unsigned or foreign response is refused.
    replay = await saml_finish(
        akz, make_response(request_id=request_id, email="ada@acme.com"), relay
    )
    assert "saml_state" in replay.headers["location"]
    request_id, relay = await saml_start(akz)
    forged = base64.b64encode(
        base64.b64decode(make_response(request_id=request_id, email="ada@acme.com")).replace(
            b"ada@acme.com", b"ceo@acme.com"
        )
    ).decode()
    assert "saml_signature" in (await saml_finish(akz, forged, relay)).headers["location"]
    request_id, relay = await saml_start(akz)
    unsigned = make_response(request_id=request_id, email="ada@acme.com", sign=False)
    assert "saml_unsigned" in (await saml_finish(akz, unsigned, relay)).headers["location"]
    request_id, relay = await saml_start(akz)
    outsider = make_response(request_id=request_id, email="mallory@evil.test")
    assert (
        "email_domain_not_allowed" in (await saml_finish(akz, outsider, relay)).headers["location"]
    )


async def test_newcomers_get_the_default_role_and_a_switched_off_connection_signs_nobody_in(akz):
    cert, make_response = identity_provider()
    akz.api.auth = {"site_url": "https://app.test"}
    await organization(akz)
    await saml_connection(akz, cert, default_role="viewer")
    request_id, relay = await saml_start(akz)
    done = await saml_finish(akz, make_response(request_id=request_id, email="bob@acme.com"), relay)
    assert peek_claims(fragment(done)["access_token"])["org_role"] == "viewer"

    await akz.admin.patch(f"{SSO}/acme-saml", json={"required": True})
    switched = await akz.admin.patch(f"{SSO}/acme-saml", json={"enabled": False})
    assert switched["enabled"] is False and switched["required"] is False
    off = await akz.http.get(
        "/auth/v1/authorize/development/acme-saml", params={"redirect_to": "https://app.test/cb"}
    )
    assert "connection_unavailable" in off.headers["location"]
    lookup = await akz.http.post(
        "/auth/v1/sso/lookup", json={"email": "bob@acme.com"}, headers=akz.headers()
    )
    assert lookup.status_code == 404


async def test_an_oidc_connection_is_found_by_discovery_and_by_email(akz):
    document = {
        "issuer": "https://login.acme.test",
        "authorization_endpoint": "https://login.acme.test/authorize",
        "token_endpoint": "https://login.acme.test/token",
        "userinfo_endpoint": "https://login.acme.test/userinfo",
    }
    federation.TRANSPORT = httpx.MockTransport(lambda request: httpx.Response(200, json=document))
    federation._DISCOVERED.clear()
    try:
        akz.api.auth = {"site_url": "https://app.test"}
        await organization(akz)
        made = await akz.admin.post(
            SSO,
            json={
                "name": "acme",
                "type": "oidc",
                "organization": "acme",
                "settings": {
                    "issuer": "https://login.acme.test",
                    "client_id": "cid",
                    "client_secret": "s3cret",
                },
            },
        )
        # Created off, with the secret never shown back.
        assert made["state"] == "disabled" and made["settings"]["client_secret"] == "••••••"
        assert made["addresses"] == {
            "redirect_uri": "http://gateway.test/auth/v1/callback/development/acme"
        }
        tested = await akz.admin.post(f"{SSO}/acme/test")
        assert tested == {"ok": True, "authorize_endpoint": "https://login.acme.test/authorize"}

        # Sending the masked value back keeps the stored secret.
        await akz.admin.patch(
            f"{SSO}/acme", json={"enabled": True, "settings": {"client_secret": "••••••"}}
        )
        start = await akz.http.get("/auth/v1/authorize/development/acme")
        assert start.status_code in (302, 307)
        assert urlsplit(start.headers["location"]).netloc == "login.acme.test"

        lookup = await akz.http.post(
            "/auth/v1/sso/lookup", json={"email": "Eve@ACME.com"}, headers=akz.headers()
        )
        assert lookup.status_code == 200
        assert lookup.json() == {
            "connection": "acme",
            "type": "oidc",
            "organization": {"slug": "acme", "name": "Acme"},
            "required": False,
            "url": "http://gateway.test/auth/v1/authorize/development/acme",
        }
        by_org = await akz.http.post(
            "/auth/v1/sso/lookup", json={"organization": "acme"}, headers=akz.headers()
        )
        assert by_org.json()["connection"] == "acme"
        nobody = await akz.http.post(
            "/auth/v1/sso/lookup", json={"email": "eve@gmail.com"}, headers=akz.headers()
        )
        assert nobody.status_code == 404
    finally:
        federation.TRANSPORT = None
        federation._DISCOVERED.clear()


async def test_a_required_connection_is_the_only_way_in_for_the_organizations_domains(akz):
    cert, make_response = identity_provider()
    akz.api.auth = {"site_url": "https://app.test"}
    await akz.signup("carol@acme.com")
    await organization(akz)
    await saml_connection(akz, cert, required=True)

    password = await akz.http.post(
        "/auth/v1/token",
        json={"email": "carol@acme.com", "password": "correct-horse-1"},
        headers=akz.headers(),
    )
    assert password.status_code == 403
    assert (
        password.json()["code"] == "sso_required" and password.json()["connection"] == "acme-saml"
    )
    signup = await akz.http.post(
        "/auth/v1/signup",
        json={"email": "dan@acme.com", "password": "correct-horse-1"},
        headers=akz.headers(),
    )
    assert signup.status_code == 403 and signup.json()["code"] == "sso_required"
    # Other domains are untouched.
    await akz.signup("erin@example.com")

    # Through the company login, the existing account is used and made a member.
    request_id, relay = await saml_start(akz)
    done = await saml_finish(
        akz, make_response(request_id=request_id, email="carol@acme.com"), relay
    )
    assert peek_claims(fragment(done)["access_token"])["org"] == "acme"
    users = await akz.admin.get(f"{ADMIN}/users")
    assert [u["email"] for u in users["data"]].count("carol@acme.com") == 1


async def test_connections_are_validated(akz):
    cert, _ = identity_provider()
    akz.api.auth = {"site_url": "https://app.test", "providers": {"okta": {"client_id": "x"}}}
    await organization(akz)
    await organization(akz, slug="bare", domain=None)

    async def refused(path, body, status, method="post"):
        with pytest.raises(ServiceError) as error:
            await getattr(akz.admin, method)(path, json=body)
        assert error.value.status == status, error.value
        return error.value

    base = {"type": "oidc", "organization": "acme"}
    await refused(SSO, {**base, "name": "google"}, 409)
    await refused(SSO, {**base, "name": "okta"}, 409)
    await refused(SSO, {**base, "name": "acme", "organization": "nope"}, 404)
    await refused(SSO, {**base, "name": "acme", "settings": {"idp_cert": cert}}, 422)
    await refused(SSO, {**base, "name": "acme", "enabled": True}, 422)
    await refused(SSO, {**base, "name": "acme", "required": True}, 422)
    await refused(SSO, {**base, "name": "acme", "default_role": "owner"}, 422)
    await refused(SSO, {**base, "name": "acme", "role_mapping": {"x": "nonexistent"}}, 422)
    await refused(
        SSO,
        {"name": "acme", "type": "saml", "organization": "acme", "settings": {"idp_cert": "nope"}},
        422,
    )

    await akz.admin.post(SSO, json={**base, "name": "acme"})
    await refused(SSO, {**base, "name": "acme-two"}, 409)  # one company login per organization
    await refused(SSO, {**base, "name": "acme", "organization": "bare"}, 409)  # names are unique

    # Without a verified domain the connection is waiting for one.
    await akz.admin.post(SSO, json={**base, "name": "bare", "organization": "bare"})
    assert (await akz.admin.get(f"{SSO}/bare"))["state"] == "needs_setup"
    listed = await akz.admin.get(SSO)
    assert [c["name"] for c in listed["data"]] == ["acme", "bare"]

    await akz.admin.delete(f"{SSO}/bare")
    await refused(f"{SSO}/bare", None, 404, method="get")
    audit = await akz.admin.get(f"{ADMIN}/orgs/acme/audit")
    assert any(entry["action"] == "sso.created" for entry in audit["data"])


async def test_a_backup_carries_each_organizations_company_login(akz):
    cert, _ = identity_provider()
    akz.api.auth = {"site_url": "https://app.test"}
    await organization(akz)
    await saml_connection(akz, cert, default_role="viewer", required=True)
    backup = await akz.admin.get(f"{ADMIN}/backup")
    (acme,) = backup["orgs"]
    assert [(c["name"], c["required"], c["default_role"]) for c in acme["sso"]] == [
        ("acme-saml", True, "viewer")
    ]

    await akz.admin.post(f"{ADMIN}/restore", json={"identities": backup, "replace": True})
    restored = await akz.admin.get(f"{SSO}/acme-saml")
    assert restored["organization"]["slug"] == "acme" and restored["state"] == "active"
    assert restored["required"] and restored["settings"]["idp_cert"] == cert


async def test_a_suspended_organization_signs_nobody_in(akz):
    cert, _ = identity_provider()
    akz.api.auth = {"site_url": "https://app.test"}
    await organization(akz)
    await saml_connection(akz, cert)
    await akz.admin.patch(f"{ADMIN}/orgs/acme", json={"suspended": True})
    for body in ({"email": "ada@acme.com"}, {"organization": "acme"}):
        lookup = await akz.http.post("/auth/v1/sso/lookup", json=body, headers=akz.headers())
        assert lookup.status_code == 404
    start = await akz.http.get(
        "/auth/v1/authorize/development/acme-saml", params={"redirect_to": "https://app.test/cb"}
    )
    assert "connection_unavailable" in start.headers["location"]
