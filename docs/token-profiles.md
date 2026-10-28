# Token profiles

Token profiles issue additional JWTs for a receiving service without replacing a user's Pawabase access token. In Studio, open **User Auth → Developers → Token profiles**, choose a setup, enter the audience expected by your service, and select claims. Identity, organization membership, roles, permissions and administrator-managed data are supported. User-editable metadata is deliberately excluded from authorization claim sources.

Use **Preview & connect** to select a real user, resolve their claims without issuing a token, and copy connection details. Organization previews validate membership; MFA assurance is populated from the real session when issuing.

```ts
const token = await pawabase.auth.getToken({ profile: "analytics" });
await fetch("https://analytics.example.com/api", {
  headers: { Authorization: `Bearer ${token}` },
});
```

The HTTP equivalent is `POST /auth/v1/token-profiles/issue` with `{"profile":"analytics"}`, your publishable API key and the signed-in user's bearer access token. The response contains `token`, `token_type`, `expires_in`, `expires_at`, and `audience`. Personal API keys cannot mint integration tokens; a live sign-in session is required.

Public verification keys are available without credentials at `/auth/v1/token-keys/{environment}/jwks`. Tokens use Ed25519 (`EdDSA`), carry a `kid`, and use keys derived separately for each environment and isolated from normal user access-token signing. The issuer is `{public_url}/auth/v1/token-profiles/{environment}`. Configure the receiving service to require the expected issuer, audience, expiry and EdDSA algorithm, verify the signature using JWKS, and apply its own authorization rules. Receiving services must support EdDSA; this feature does not claim compatibility with services requiring other algorithms.

Each profile supports 30–3,600 second lifetimes, up to 32 custom claims, organization and MFA requirements, typed fixed values, required source values and missing-value fallbacks. The environment can contain up to 50 profiles. Source booleans, arrays and objects preserve their types. Standard claims cannot be overridden. Claims resolve from current server data at issuance, including current organization membership. Treat token contents as readable, not encrypted; select only necessary fields.

Profile settings are stored in the environment's `auth.token_profiles` array and validated on save. Signing secrets never appear in Studio or JWKS. Disable or delete a profile to stop new issuance. Existing tokens verified offline remain usable until expiry, including after logout or changes to roles and membership. Keep lifetimes short when access changes often. Configuration updates follow the normal auth configuration cache interval.

The signing key is deterministically derived from the server JWT master secret with a separate integration-token purpose and environment. A master-secret change changes the integration verification key too. Refresh JWKS when an unknown `kid` is encountered. This first implementation does not retain an overlapping previous key during master-secret rotation.
