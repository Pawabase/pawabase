"""This runtime, its environments, API keys and secrets."""

from __future__ import annotations

import base64
import binascii
import ipaddress
import json
import re
import secrets
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator
from sillo import HttpContext, Router, created, no_content
from sillo.core.http.response import BaseResponse
from sillo.exceptions import HTTPException
from sillo.responses import JSONResponse
from tortoise.transactions import in_transaction

from pawabase_server import blueprints as bundle_blueprints
from pawabase_server.automation.jobs.environments import PurgeEnvironmentJob, purge_environment
from pawabase_server.blueprints.export import export_bundle
from pawabase_server.blueprints.install import install as install_bundle
from pawabase_server.core import envvars
from pawabase_server.core.context import STUDIO_PROJECT_HEADER, current_context
from pawabase_server.core.crypto import mask
from pawabase_server.core.records import upsert
from pawabase_server.db.models import (
    ApiKey,
    Bucket,
    Environment,
    Flow,
    MailTemplate,
    PolicyDef,
    Project,
    ProjectDatabaseBinding,
    Resource,
    RouteDef,
    SchemaDef,
    Secret,
)
from pawabase_server.edge import scopes as key_scopes
from pawabase_server.environments import blueprints, env_settings
from pawabase_server.environments import keys as project_keys
from pawabase_server.environments.keys import create_key
from pawabase_server.environments.state import bump
from pawabase_server.identity import (
    branding,
    captcha,
    directory,
    legal,
    signup_form,
    token_profiles,
)
from pawabase_server.identity.environment import ENTERPRISE_TYPES, enabled_provider_names
from pawabase_server.platform import Platform
from pawabase_server.projects import quotas
from pawabase_server.projects.manager import attach_to_default_project, attach_to_project
from pawabase_server.projects.manager import view as project_view
from pawabase_server.routes.common import (
    MANAGE,
    MANAGE_KEYS_OUTSIDE_ENV,
    NAME_PATTERN,
    actor,
    audit,
    changed,
    dump,
    get_environment,
    get_sibling,
    key_environments,
)

DEFAULT_ENVIRONMENTS = ["development", "production"]
#: Sent with the JSON blueprint routes, which the zip format replaces (RFC 9745 Deprecation, RFC 8288 Link).
DEPRECATED_JSON_BLUEPRINT = {
    "Deprecation": "@1794873600",
    "Link": '</platform/v1/blueprints/install>; rel="successor-version"',
}


class BlueprintApply(BaseModel):
    blueprint: dict[str, Any] = Field(description="An exported blueprint.")
    environments: list[str] = Field(
        default_factory=lambda: list(DEFAULT_ENVIRONMENTS),
        description="The new environments to build from it. Each must not exist yet.",
    )


class EnvironmentCreate(BaseModel):
    name: str = Field(pattern=NAME_PATTERN)
    copy_from: str | None = Field(
        default=None, description="Copy definitions from this environment"
    )


class PreviewCreate(BaseModel):
    name: str | None = Field(default=None, pattern=NAME_PATTERN)
    ref: str = Field(min_length=1, max_length=48, pattern=r"^[a-z0-9][a-z0-9-]*$")
    expires_in_hours: int = Field(default=72, ge=1, le=720)
    infra: dict[str, Any] = Field(default_factory=dict)
    auth: dict[str, Any] = Field(default_factory=dict)
    settings: dict[str, Any] | None = None


#: The secret a captcha provider's key is sealed under when it is sent as plain text.
CAPTCHA_SECRET = "CAPTCHA_SECRET_KEY"


class EnvironmentUpdate(BaseModel):
    infra: dict[str, Any] | None = None
    auth: dict[str, Any] | None = None
    settings: dict[str, Any] | None = None
    is_default: bool | None = None


class KeyCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    role: Literal["publishable", "secret"] = "publishable"
    environments: Literal["all"] | list[str] | None = Field(
        default=None,
        description=(
            "Which environments of the project the key reaches: 'all', or a list of their names. Left out, the key reaches "
            "only the environment in the path, as keys always did."
        ),
    )
    scopes: list[str] = Field(default_factory=list)
    expires_at: datetime | None = None
    allowed_ips: list[str] = Field(default_factory=list, description="Client IPs or CIDR ranges")
    allowed_routes: list[str] = Field(
        default_factory=list,
        description="Gateway route rules such as 'GET /rest/v1/orders' or '/flows/v1/*'",
    )

    @model_validator(mode="after")
    def known_scopes(self):
        try:
            self.scopes = key_scopes.validate(self.scopes, role=self.role)
        except ValueError as exc:
            raise ValueError(str(exc)) from exc
        return self

    @field_validator("allowed_ips")
    @classmethod
    def valid_ip_ranges(cls, values: list[str]) -> list[str]:
        for value in values:
            try:
                ipaddress.ip_network(value, strict=False)
            except ValueError as exc:
                raise ValueError(f"invalid IP address or CIDR: {value}") from exc
        return values

    @field_validator("allowed_routes")
    @classmethod
    def valid_route_rules(cls, values: list[str]) -> list[str]:
        for value in values:
            parts = value.split(None, 1)
            method, path = (parts[0], parts[1]) if len(parts) == 2 else ("*", parts[0])
            if method.upper() not in {
                "*",
                "GET",
                "POST",
                "PUT",
                "PATCH",
                "DELETE",
                "HEAD",
                "OPTIONS",
            } or not path.startswith("/"):
                raise ValueError("route rules must be '/path/*' or 'METHOD /path/*'")
        return values


class SecretPut(BaseModel):
    value: str = Field(min_length=1, max_length=65536)
    description: str = ""
    rotate_every_days: int | None = Field(default=None, ge=1, le=3650)


class SecretRotate(BaseModel):
    """Rotate to a value you give, or leave it empty to have Pawabase generate one."""

    value: str | None = Field(default=None, min_length=1, max_length=65536)


class SecretSettings(BaseModel):
    description: str | None = None
    #: ``0`` clears the schedule.
    rotate_every_days: int | None = Field(default=None, ge=0, le=3650)


class KeyRotate(BaseModel):
    #: How long the old key keeps working, so clients can switch over.
    grace_hours: int = Field(default=24, ge=0, le=24 * 30)


class PromoteRequest(BaseModel):
    to: str = Field(pattern=NAME_PATTERN)
    include: list[str] | None = Field(
        default=None, description="Definition kinds to copy; all when omitted"
    )
    dry_run: bool = Field(
        default=False, description="Only report what would change: definitions and table changes"
    )


SECRET_NAME = re.compile(r"^[A-Z][A-Z0-9_]{0,127}$")


def key_view(key: ApiKey, names: dict[str, str] | None = None) -> dict[str, Any]:
    """A key as the API shows it. *names* maps the project's environment ids to their names, to say which ones it reaches."""
    data = dump(
        key,
        exclude=("key_hash", "publishable_value", "environment", "environment_id", "environments"),
    )
    data["project_id"] = key.project_id
    # A publishable key is public by design, so its value is shown again; a secret key's never is (it is in the answer once, at creation).
    data["key"] = key.publishable_value if key.role == "publishable" else None
    limits = project_keys.limited_to(key)
    data["environments"] = "all" if not limits else sorted((names or {}).get(i, i) for i in limits)
    data["active"] = key.revoked_at is None and (
        key.expires_at is None or key.expires_at > datetime.now(UTC)
    )
    return data


async def environment_names(project_id: str | None) -> dict[str, str]:
    """The project's environments, id to name in the project."""
    if project_id is None:
        return {}
    return {
        str(e.id): project_keys.short_name(e)
        for e in await Environment.filter(project_id=project_id)
    }


def within_reach(ctx: HttpContext, reached_names: Iterable[str]) -> bool:
    """Whether the API key behind the request (if any) reaches every environment in *reached_names* (full names)."""
    caller = current_context(ctx)
    if caller is None or not caller.is_service or caller.key_id in (None, "studio"):
        return True
    return all(caller.reaches(name) for name in reached_names)


def secret_status(secret: Secret) -> dict[str, Any]:
    """How old a secret's value is, and whether its rotation reminder has come due."""
    since = secret.rotated_at or secret.created_at
    age = (datetime.now(UTC) - since).days if since else None
    every = secret.rotate_every_days
    return {
        "version": secret.version,
        "rotated_at": secret.rotated_at.isoformat() if secret.rotated_at else None,
        "age_days": age,
        "rotate_every_days": every,
        "due": bool(every and age is not None and age >= every),
        "has_previous": bool(secret.previous_ciphertext),
    }


def check_infra(infra: dict[str, Any] | None) -> None:
    """Validate what is stored in ``infra``. Mail is the environment's own provider, so any block is accepted."""
    return None


def deprecations(environment: Environment) -> list[str]:
    """What an environment still keeps in ``infra``, and where it belongs now."""
    prefix = envvars.prefix_for(environment.name)
    infra = environment.infra or {}
    notes = []
    if infra.get("database_url"):
        notes.append(f"infra.database_url is deprecated: set {prefix}_DATA_URL")
    if infra.get("storage"):
        notes.append(f"infra.storage is deprecated: set {prefix}_STORAGE_* variables")
    return notes


async def check_environment_name(name: str, also: Iterable[str] = ()) -> None:
    """Refuse a name whose ``<NAME>_*`` variables would be read by another environment."""
    existing = await Environment.all().values_list("name", flat=True)
    problem = envvars.name_problem(name, [*existing, *also])
    if problem:
        raise HTTPException(status_code=422, detail=problem)


def environment_view(environment: Environment) -> dict[str, Any]:
    return {**dump(environment), "deprecations": deprecations(environment)}


def register(r: Router, platform: Platform) -> None:

    async def require_environment_capacity(extra: int = 1, project: Project | None = None) -> None:
        maximum = platform.settings.max_environments
        if maximum and await Environment.all().count() + extra > maximum:
            raise HTTPException(
                status_code=403, detail="the installation environment limit has been reached"
            )
        project = project or await Project.get_or_none(is_default=True)
        if project is not None:
            await quotas.check_project_count(project, "max_environments", extra)

    def key_limit(env: str) -> int:
        return platform.limit(
            env, "MAX_API_KEYS_PER_ENVIRONMENT", platform.settings.max_api_keys_per_environment
        )

    # ── this runtime ─────────────────────────────────────────────────────

    @r.get("/runtime", auth=MANAGE, tags=["runtime"], summary="This runtime and its environments")
    async def runtime(ctx: HttpContext):
        environments = await Environment.all()
        projects = []
        for project in await Project.all():
            binding = await ProjectDatabaseBinding.get_or_none(project_id=project.id)
            projects.append(project_view(project, binding))
        return {
            "name": platform.settings.project_name,
            "app_env": platform.settings.app_env,
            "projects": projects,
            "environments": [environment_view(e) for e in environments],
        }

    @r.get(
        "/usage",
        auth=MANAGE,
        tags=["runtime"],
        summary="Configured runtime limits and management-plane usage",
    )
    async def usage(ctx: HttpContext):
        env = ctx.query_params.get("env") or None
        environments = await Environment.all()
        # With an environment named, the limits are the ones it actually runs under: its
        # own `<ENV>_*` variables first, the deployment-wide ones otherwise.
        keys = 0
        if env:
            environment = await get_environment(env)
            keys = len(await project_keys.keys_reaching(environment, active=True))
        return {
            "environments": {
                "used": len(environments),
                "limit": platform.settings.max_environments,
            },
            "api_keys": {
                "used": keys,
                "limit": key_limit(env) if env else platform.settings.max_api_keys_per_environment,
            },
            "uploads": {
                "limit": platform.limit(env, "MAX_UPLOAD_BYTES", platform.settings.max_upload_bytes)
                if env
                else platform.settings.max_upload_bytes
            },
            "users": {
                "limit": platform.limit(env, "MAX_USERS", platform.settings.max_users)
                if env
                else platform.settings.max_users
            },
        }

    async def _new_environments(
        ctx: HttpContext, names: list[str]
    ) -> tuple[list[Environment], dict[str, dict[str, str | None]]]:
        """Create the empty environments a blueprint builds into: each must be new."""
        await require_environment_capacity(len(names))
        for name in names:
            if not re.match(NAME_PATTERN, name):
                raise HTTPException(status_code=422, detail=f"invalid environment name {name!r}")
        for name in names:
            await check_environment_name(name, also=names)
        taken = [name for name in names if await Environment.filter(name=name).exists()]
        if taken:
            raise HTTPException(
                status_code=409,
                detail=f"environment {taken[0]!r} already exists; a blueprint only creates new environments",
            )
        keys: dict[str, dict[str, str | None]] = {}
        environments: list[Environment] = []
        async with in_transaction():
            for name in names:
                environment = await Environment.create(name=name, settings={"public_docs": False})
                await attach_to_default_project(environment)
                await project_keys.adopt_default(environment)
                environments.append(environment)
                # The project's keys reach every new environment; only a project without any gets them, once.
                keys[name] = await project_keys.ensure_default_keys(
                    await project_keys.project_of(environment),
                    created_by=_actor(ctx),
                    max_keys=key_limit(environment.name),
                )
        return environments, keys

    async def _bundle_request(ctx: HttpContext) -> tuple[bytes, dict[str, Any], list[str] | None]:
        """The zip, the variables and the environment names, from a multipart form (file, variables, environments) or a JSON
        body ({"bundle": base64, "variables": {...}, "environments": [...]}). Variables never travel in the address."""
        content_type = ctx.headers.get("content-type", "")
        variables: Any = {}
        envs: Any = None
        if content_type.startswith("multipart/form-data"):
            files = await ctx.files
            upload = files.get("file") or next(iter(files.values()), None)
            if upload is None:
                raise HTTPException(
                    status_code=400, detail="send the blueprint zip in a 'file' form field"
                )
            data = await upload.read()
            form = await ctx.form
            try:
                variables = json.loads(form.get("variables") or "{}")
                raw_envs = form.get("environments")
                envs = (
                    json.loads(raw_envs)
                    if raw_envs and raw_envs.strip().startswith("[")
                    else (
                        [e.strip() for e in raw_envs.split(",") if e.strip()] if raw_envs else None
                    )
                )
            except ValueError as exc:
                raise HTTPException(
                    status_code=400, detail="variables must be a JSON object"
                ) from exc
        elif content_type.startswith(("application/zip", "application/octet-stream")):
            data = await ctx.body
        else:
            try:
                body = json.loads(await ctx.body or b"{}")
                data = base64.b64decode(body.get("bundle") or "", validate=True)
            except (ValueError, binascii.Error, AttributeError) as exc:
                raise HTTPException(
                    status_code=400,
                    detail="send a zip: a multipart 'file', an application/zip body, or JSON with a base64 'bundle'",
                ) from exc
            variables, envs = body.get("variables") or {}, body.get("environments")
        if not data:
            raise HTTPException(status_code=400, detail="the blueprint zip is empty")
        if not isinstance(variables, dict):
            raise HTTPException(
                status_code=400, detail="variables must be a JSON object of NAME: value"
            )
        if envs is not None and (
            not isinstance(envs, list) or not all(isinstance(e, str) for e in envs)
        ):
            raise HTTPException(status_code=400, detail="environments must be a list of names")
        return data, variables, envs

    async def _discard(environments: list[Environment]) -> None:
        """Remove environments a blueprint left half-built, with everything made for them (tables, AI providers, roles…)."""
        for environment in environments:
            try:
                await purge_environment(platform, environment.name, requested_by="blueprint")
            except Exception:
                await environment.delete()
                platform.envs.forget(environment.name)

    def _bundle_problem(exc: Exception, message: str) -> HTTPException:
        return HTTPException(
            status_code=422,
            detail={
                "message": message,
                "where": getattr(exc, "where", ""),
                "problem": getattr(exc, "message", str(exc)),
            },
        )

    @r.post(
        "/blueprints/plan",
        auth=MANAGE,
        tags=["runtime"],
        summary="Check a blueprint zip: what it would build, the variables it needs, and the first problem",
    )
    async def plan_blueprint_zip(ctx: HttpContext):
        data, variables, _ = await _bundle_request(ctx)
        try:
            loaded = bundle_blueprints.read_zip(data)
        except bundle_blueprints.BundleError as exc:
            raise _bundle_problem(exc, "this is not a readable blueprint") from exc
        return bundle_blueprints.plan(loaded, variables)

    @r.post(
        "/blueprints/install",
        auth=MANAGE,
        tags=["runtime"],
        summary="Build new environments from a blueprint zip (blueprint.yml and the files it includes)",
    )
    async def install_blueprint_zip(ctx: HttpContext):
        data, variables, envs = await _bundle_request(ctx)
        try:
            loaded = bundle_blueprints.read_zip(data)
            document = bundle_blueprints.prepare(loaded, variables)
        except (bundle_blueprints.BundleError, bundle_blueprints.BlueprintError) as exc:
            raise _bundle_problem(exc, "this blueprint can't be installed") from exc
        names = list(dict.fromkeys(envs or document.environments or DEFAULT_ENVIRONMENTS))
        environments, keys = await _new_environments(ctx, names)
        try:
            report = await install_bundle(platform, environments, document)
        except bundle_blueprints.BlueprintError as exc:
            # Half-built environments are worse than none: remove them, and everything already made for them, and say where it failed.
            await _discard(environments)
            raise _bundle_problem(exc, "the blueprint could not be installed") from exc
        await audit(
            ctx,
            "blueprint.installed",
            target=", ".join(names),
            details={
                "name": document.name,
                "counts": document.counts(),
                "variables": sorted(variables),
            },
        )
        return created({"environments": names, "keys": keys, "blueprint": report})

    async def _has_definitions(environment: Environment) -> bool:
        """Whether the environment already holds an app: any table, policy, flow, route, bucket or mail template."""
        for model in (Resource, PolicyDef, Flow, RouteDef, Bucket, MailTemplate, SchemaDef):
            if await model.filter(environment=environment).exists():
                return True
        return False

    @r.post(
        "/envs/{env}/blueprint/install",
        auth=MANAGE,
        tags=["runtime"],
        summary="Build an app from a blueprint zip in an environment that is still empty",
    )
    async def install_blueprint_into(ctx: HttpContext, env: str):
        """Install into an existing environment (a hosted project's first one, say). The environment must hold no app yet. The
        blueprint is first rehearsed in a scratch environment of the same project, so one that fails leaves this one as it was."""
        environment = await get_environment(env)
        data, variables, _ = await _bundle_request(ctx)
        try:
            loaded = bundle_blueprints.read_zip(data)
            document = bundle_blueprints.prepare(loaded, variables)
        except (bundle_blueprints.BundleError, bundle_blueprints.BlueprintError) as exc:
            raise _bundle_problem(exc, "this blueprint can't be installed") from exc
        if ctx.headers.get(STUDIO_PROJECT_HEADER) and document.infra:
            raise HTTPException(
                status_code=403,
                detail="this blueprint sets infrastructure (infra:), which your hosting service manages",
            )
        if await _has_definitions(environment):
            raise HTTPException(
                status_code=409,
                detail=f"environment {env!r} already has an app in it; install into an empty environment",
            )
        scratch = await Environment.create(
            name=f"bp-{secrets.token_hex(5)}", settings={"public_docs": False}
        )
        project = (
            await Project.get_or_none(id=environment.project_id) if environment.project_id else None
        )
        if project is not None:
            await attach_to_project(scratch, project)
        else:
            await attach_to_default_project(scratch)
        try:
            await install_bundle(platform, [scratch], document)
        except bundle_blueprints.BlueprintError as exc:
            raise _bundle_problem(exc, "the blueprint could not be installed") from exc
        finally:
            await _discard([scratch])
        try:
            report = await install_bundle(platform, [environment], document)
        except (
            bundle_blueprints.BlueprintError
        ) as exc:  # it installed in rehearsal, so this is a fault here, not in the blueprint
            raise _bundle_problem(exc, "the blueprint could not be installed") from exc
        await audit(
            ctx,
            "blueprint.installed",
            env=env,
            target=env,
            details={
                "name": document.name,
                "version": document.version,
                "counts": document.counts(),
            },
        )
        return created({"environment": env, "blueprint": report})

    @r.get(
        "/envs/{env}/blueprint.zip",
        auth=MANAGE,
        tags=["environments"],
        summary="Export the environment as a blueprint zip (credentials become variables; optional sample data)",
    )
    async def export_blueprint_zip(ctx: HttpContext, env: str):
        environment = await get_environment(env)
        try:
            include_data = ctx.query_params.get("data", "false").lower() in ("1", "true", "yes")
            max_rows = int(ctx.query_params.get("max_rows", 200))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="max_rows must be an integer") from exc
        bundle = await export_bundle(
            platform, environment, include_data=include_data, max_rows=max_rows
        )
        await audit(
            ctx,
            "blueprint.exported",
            env=env,
            target=env,
            details={"data": include_data, "format": 2},
        )
        return BaseResponse(
            body=bundle.to_zip(),
            content_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{env}.blueprint.zip"'},
        )

    @r.post(
        "/blueprints/apply",
        auth=MANAGE,
        tags=["runtime"],
        request_model=BlueprintApply,
        summary="Create new environments from a JSON blueprint (deprecated: use /blueprints/install with a zip)",
        deprecated=True,
    )
    async def apply_blueprint(ctx: HttpContext, body: BlueprintApply):
        try:
            blueprint = blueprints.parse(body.blueprint)
        except blueprints.BlueprintError as exc:
            raise HTTPException(
                status_code=422,
                detail={
                    "message": "this is not a valid blueprint",
                    "where": exc.where,
                    "problem": exc.message,
                },
            ) from exc
        names = list(dict.fromkeys(body.environments or DEFAULT_ENVIRONMENTS))
        environments, keys = await _new_environments(ctx, names)
        try:
            report = await blueprints.apply(platform, environments, blueprint)
        except blueprints.BlueprintError as exc:
            # Half-built environments are worse than none: remove them and say where it failed.
            await _discard(environments)
            raise HTTPException(
                status_code=422,
                detail={
                    "message": "the blueprint could not be applied",
                    "where": exc.where,
                    "problem": exc.message,
                },
            ) from exc
        await audit(
            ctx,
            "blueprint.applied",
            target=", ".join(names),
            details={"blueprint": blueprints.summarise(blueprint)},
        )
        return created(
            {"environments": names, "keys": keys, "blueprint": report},
            headers=DEPRECATED_JSON_BLUEPRINT,
        )

    @r.get(
        "/envs/{env}/blueprint",
        auth=MANAGE,
        tags=["environments"],
        summary="Export the environment as a JSON blueprint (deprecated: use /envs/{env}/blueprint.zip)",
        deprecated=True,
    )
    async def export_blueprint(ctx: HttpContext, env: str):
        environment = await get_environment(env)
        try:
            include_data = ctx.query_params.get("data", "false").lower() in ("1", "true", "yes")
            max_rows = int(ctx.query_params.get("max_rows", 200))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="max_rows must be an integer") from exc
        document = await blueprints.export_environment(
            platform, environment, include_data=include_data, max_rows=max_rows
        )
        await audit(
            ctx,
            "blueprint.exported",
            env=env,
            target=env,
            details={"data": include_data, **blueprints.summarise(blueprints.parse(document))},
        )
        return JSONResponse(document, headers=DEPRECATED_JSON_BLUEPRINT)

    @r.post(
        "/code/reload",
        auth=MANAGE,
        tags=["environments"],
        summary="Reload the mounted Python code",
    )
    async def reload_code(ctx: HttpContext):
        loaded = platform.reload_code()
        await audit(ctx, "code.reloaded", target="code")
        return {
            "modules": loaded.modules,
            "errors": loaded.errors,
            "router": loaded.router is not None,
        }

    # ── environments ─────────────────────────────────────────────────────

    @r.get(
        "/envs", auth=MANAGE_KEYS_OUTSIDE_ENV, tags=["environments"], summary="List environments"
    )
    async def list_environments(ctx: HttpContext):
        # An API key sees the environments it reaches; Studio and the operator see every one.
        own = key_environments(ctx)
        environments = await (
            Environment.filter(name__in=own) if own is not None else Environment.all()
        )
        return {"data": [environment_view(e) for e in environments]}

    @r.post(
        "/envs",
        auth=MANAGE,
        tags=["environments"],
        request_model=EnvironmentCreate,
        summary="Create an environment",
    )
    async def create_environment(ctx: HttpContext, body: EnvironmentCreate):
        # A project-confined Studio session names its project in a header only the Studio bridge sets: the environment is made there,
        # never in the default project, and may only copy from that project's own environments.
        project = None
        project_id = ctx.headers.get(STUDIO_PROJECT_HEADER)
        if project_id:
            project = await Project.get_or_none(id=project_id)
            if project is None:
                raise HTTPException(status_code=404, detail="no such project")
        await require_environment_capacity(project=project)
        # An environment's name is its key across the whole installation, so a project's own "test" is keyed ``<project>-test`` (the
        # default project keeps the plain name) and shown by its slug. Two projects can both have a "test".
        slug = body.name
        key = body.name
        if project is not None:
            key = slug if project.is_default else f"{project.slug}-{slug}"
            if len(key) > 63:
                raise HTTPException(
                    status_code=422,
                    detail="the project and environment names are too long together",
                )
            if await Environment.filter(project_id=project.id, slug=slug).exists():
                raise HTTPException(
                    status_code=409, detail=f"environment {slug!r} already exists in this project"
                )
        if await Environment.filter(name=key).exists():
            raise HTTPException(status_code=409, detail=f"environment {key!r} already exists")
        await check_environment_name(key)
        if body.copy_from and project is not None:
            origin = await get_environment(body.copy_from)
            if origin.project_id != project.id:
                raise HTTPException(
                    status_code=403, detail=f"{body.copy_from!r} belongs to a different project"
                )
        environment = await Environment.create(
            name=key, slug=slug if project is not None else None, settings={"public_docs": False}
        )
        if project is not None:
            await attach_to_project(environment, project)
        else:
            await attach_to_default_project(environment)
        await project_keys.adopt_default(environment)
        # The project's keys reach the new environment; only a project without whole-project keys gets them now.
        made = await project_keys.ensure_default_keys(
            await project_keys.project_of(environment),
            created_by=_actor(ctx),
            max_keys=key_limit(environment.name),
        )
        publishable, secret = made["publishable"], made["secret"]
        copied = {}
        if body.copy_from:
            from pawabase_server.routes.platform import promote as promotion
            from pawabase_server.routes.platform.promote import (
                copy_definitions,
                deleted_resource_names,
            )

            source = await get_environment(body.copy_from)
            copied = await copy_definitions(
                source,
                environment,
                box=platform.box,
                skip_resources=await deleted_resource_names(source),
            )
            await bump(environment.id)
            copied["tables"] = await promotion.create_tables(
                platform, environment, actor=actor(ctx)
            )
        await audit(ctx, "environment.created", env=body.name, target=body.name)
        return created(
            {
                **environment_view(environment),
                "keys": {"publishable": publishable, "secret": secret},
                "copied": copied,
            }
        )

    @r.post(
        "/envs/{env}/previews",
        auth=MANAGE,
        tags=["previews"],
        request_model=PreviewCreate,
        summary="Create an expiring deploy-preview environment",
    )
    async def create_preview(ctx: HttpContext, env: str, body: PreviewCreate):
        """Clone definitions into an isolated, automatically-expiring environment."""
        source = await get_environment(env)
        # A preview belongs to the project it copies, and counts against that project's plan.
        project = await Project.get_or_none(id=source.project_id) if source.project_id else None
        own = project is not None and not project.is_default
        await require_environment_capacity(project=project)
        slug = body.name or f"pr-{body.ref}"
        name = f"{project.slug}-{slug}" if own else slug
        if len(name) > 63:
            raise HTTPException(
                status_code=422, detail="the project and preview names are too long together"
            )
        if await Environment.filter(name=name).exists():
            raise HTTPException(status_code=409, detail=f"environment {name!r} already exists")
        await check_environment_name(name)
        check_infra(body.infra)
        settings = {**(source.settings or {}), **(body.settings or {}), "public_docs": False}
        preview = await Environment.create(
            name=name,
            infra=body.infra,
            auth=body.auth,
            settings=settings,
            preview_source=source.name,
            preview_expires_at=datetime.now(UTC) + timedelta(hours=body.expires_in_hours),
            slug=slug if own else None,
        )
        if own:
            await attach_to_project(preview, project)
        else:
            await attach_to_default_project(preview)
        # A preview's keys reach the preview only, expire with it, and are deleted with it.
        preview_project = await project_keys.project_of(preview)
        publishable, _ = await create_key(
            preview_project,
            "Preview publishable key",
            "publishable",
            environments=[str(preview.id)],
            home=preview,
            expires_at=preview.preview_expires_at,
            created_by=_actor(ctx),
            max_keys=key_limit(preview.name),
        )
        secret, _ = await create_key(
            preview_project,
            "Preview secret key",
            "secret",
            environments=[str(preview.id)],
            home=preview,
            expires_at=preview.preview_expires_at,
            created_by=_actor(ctx),
            max_keys=key_limit(preview.name),
        )
        from pawabase_server.routes.platform import promote as promotion
        from pawabase_server.routes.platform.promote import copy_definitions, deleted_resource_names

        copied = await copy_definitions(
            source,
            preview,
            box=platform.box,
            skip_resources=await deleted_resource_names(source),
        )
        await bump(preview.id)
        copied["tables"] = await promotion.create_tables(platform, preview, actor=actor(ctx))
        await audit(
            ctx,
            "preview.created",
            env=name,
            target=name,
            details={
                "source": env,
                "expires_at": preview.preview_expires_at.isoformat(),
                "copied": copied,
            },
        )
        return created(
            {
                **environment_view(preview),
                "keys": {"publishable": publishable, "secret": secret},
                "copied": copied,
            }
        )

    @r.get(
        "/envs/{env}",
        auth=MANAGE,
        tags=["environments"],
        summary="Get an environment's configuration",
    )
    async def get_environment_view(ctx: HttpContext, env: str):
        environment = await get_environment(env)
        return environment_view(environment)

    async def _captcha_settings(
        ctx: HttpContext, environment: Environment, update: dict[str, Any]
    ) -> dict[str, Any]:
        """The captcha settings to store: the update laid over what is there, checked as a whole. A secret key sent as plain text is
        sealed as the secret ``CAPTCHA_SECRET_KEY`` and only the reference to it is kept, so the key is never readable again."""
        if not isinstance(update, dict):
            raise ValueError("captcha must be an object")
        merged = {**((environment.auth or {}).get("captcha") or {}), **update}
        secret = merged.get("secret_key")
        if isinstance(secret, str) and secret.strip() and not captcha.is_secret_reference(secret):
            existing = await Secret.get_or_none(environment=environment, name=CAPTCHA_SECRET)
            defaults: dict[str, Any] = {
                "ciphertext": platform.box.seal(secret.strip(), environment.name),
                "description": "The captcha provider's secret key (set from Users & auth).",
                "updated_by": _actor(ctx),
            }
            if existing is not None:
                defaults.update(
                    previous_ciphertext=existing.ciphertext,
                    version=existing.version + 1,
                    rotated_at=datetime.now(UTC),
                )
            await upsert(Secret, environment=environment, name=CAPTCHA_SECRET, defaults=defaults)
            merged["secret_key"] = f"secret://{CAPTCHA_SECRET}"
        return captcha.clean(merged, strict=True)

    @r.patch(
        "/envs/{env}",
        auth=MANAGE,
        tags=["environments"],
        request_model=EnvironmentUpdate,
        summary="Update infrastructure, auth or settings",
    )
    async def update_environment(ctx: HttpContext, env: str, body: EnvironmentUpdate):
        environment = await get_environment(env)
        updates = body.model_dump(exclude_unset=True)
        check_infra(updates.get("infra"))
        if updates.get("settings") is not None:
            updates["settings"] = env_settings.validate(updates["settings"])
        brand = (updates.get("auth") or {}).get("branding")
        if brand is not None:
            try:
                updates["auth"]["branding"] = branding.clean_branding(brand, strict=True)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
        auth_update = updates.get("auth") or {}
        enterprise = sorted(
            name
            for name, conf in (auth_update.get("providers") or {}).items()
            if isinstance(conf, dict) and conf.get("type") in ENTERPRISE_TYPES
        )
        if enterprise:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"{', '.join(enterprise)}: OIDC and SAML connections belong to an organization; "
                    "create them under Enterprise sign-in (sso-connections), not in auth.providers"
                ),
            )
        try:
            if "token_profiles" in auth_update:
                auth_update["token_profiles"] = token_profiles.clean(auth_update["token_profiles"])
            if auth_update.get("signup_form") is not None:
                auth_update["signup_form"] = signup_form.clean(
                    auth_update["signup_form"], strict=True
                )
            if auth_update.get("legal") is not None:
                auth_update["legal"] = legal.clean(auth_update["legal"], strict=True)
            if auth_update.get("directory") is not None:
                auth_update["directory"] = directory.clean(auth_update["directory"], strict=True)
            if auth_update.get("captcha") is not None:
                auth_update["captcha"] = await _captcha_settings(
                    ctx, environment, auth_update["captcha"]
                )
            if auth_update.get("password_rules") is not None:
                auth_update["password_rules"] = {
                    k: bool(v)
                    for k, v in auth_update["password_rules"].items()
                    if k in ("upper", "lower", "digit", "symbol")
                }
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        for section in ("infra", "auth", "settings"):
            if section in updates and updates[section] is not None:
                merged = {**(getattr(environment, section) or {}), **updates[section]}
                setattr(environment, section, {k: v for k, v in merged.items() if v is not None})
        if "auth" in updates:
            # Counted as saved: the plan limits sign-in providers that are on and usable.
            quotas.check_auth_providers(
                (await platform.state(env)).project_limits,
                enabled_provider_names((environment.auth or {}).get("providers") or {}),
            )
        if updates.get("is_default"):
            # The default of its project only: other projects on this server keep theirs.
            await project_keys.make_default(environment)
        await environment.save()
        await changed(ctx, environment, "environment.updated", env, {"sections": sorted(updates)})
        return environment_view(environment)

    @r.delete(
        "/envs/{env}",
        auth=MANAGE,
        tags=["environments"],
        summary="Delete an environment",
    )
    async def delete_environment(ctx: HttpContext, env: str):
        environment = await get_environment(env)
        if await Environment.all().count() <= 1:
            raise HTTPException(status_code=409, detail="a runtime keeps at least one environment")
        if (environment.settings or {}).get("deletion_pending"):
            raise HTTPException(
                status_code=409, detail="this environment is already queued for deletion"
            )

        # Keep the environment in place until the worker has removed every
        # external concern (identity records, resource tables and objects).
        # This makes the operation durable and avoids a request timeout
        # leaving orphaned data behind.
        environment.settings = {**(environment.settings or {}), "deletion_pending": True}
        await environment.save()
        job_id = await platform.dispatch(
            PurgeEnvironmentJob,
            env=env,
            target=env,
            source="environment.delete",
            requested_by=actor(ctx),
        )
        await audit(
            ctx, "environment.deletion_queued", env=env, target=env, details={"job_id": job_id}
        )
        return {"queued": True, "job_id": job_id}

    @r.delete(
        "/envs/{env}/previews/{preview}",
        auth=MANAGE,
        tags=["previews"],
        summary="Delete a deploy-preview environment",
    )
    async def delete_preview(ctx: HttpContext, env: str, preview: str):
        source = await get_environment(env)
        target = await get_environment(preview)
        if target.preview_source != source.name:
            raise HTTPException(status_code=404, detail="no such deploy preview")
        await target.delete()
        platform.envs.forget(preview)
        await audit(ctx, "preview.deleted", env=preview, target=preview)
        return no_content()

    @r.post(
        "/envs/{env}/promote",
        auth=MANAGE,
        tags=["environments"],
        request_model=PromoteRequest,
        summary="Copy definitions to another environment, and add what its tables need",
    )
    async def promote(ctx: HttpContext, env: str, body: PromoteRequest):
        from pawabase_server.data import schema as table_schema
        from pawabase_server.data.store import ResourceSpec
        from pawabase_server.environments.versions import ADDITIVE
        from pawabase_server.routes.platform import promote as promotion

        source = await get_environment(env)
        target = await get_sibling(source, body.to)
        kinds = promotion.kinds_for(body.include)
        definitions = await promotion.diff_definitions(source, target, include=kinds)
        tables: list[dict[str, Any]] = []
        blocked: list[str] = []
        applying: list[tuple[Any, list[str]]] = []
        data_source = None
        if kinds is None or "resources" in kinds:
            data_source = await (await platform.envs.get(body.to)).source()
            for item in await Resource.filter(environment_id=source.id):
                spec = ResourceSpec.from_model(item)
                seen = await table_schema.observe(data_source, spec)
                changes = table_schema.plan(
                    data_source.dialect, spec, seen, "promote", detect_renames=False
                )
                adds = [c for c in changes if c.op in ADDITIVE]
                blocked += [f"{item.name}: {c.blocked}" for c in adds if c.blocked]
                review = [c for c in changes if c.op not in ADDITIVE]
                if adds or review:
                    tables.append(
                        {
                            "resource": item.name,
                            "applies": [c.view() for c in adds],
                            "needs_review": [c.view() for c in review],
                        }
                    )
                if adds and not any(c.blocked for c in adds):
                    applying.append((spec, [c.id for c in adds]))
        if body.dry_run:
            return {
                "from": env,
                "to": body.to,
                "dry_run": True,
                "definitions": definitions,
                "tables": tables,
                "blocked": blocked,
            }
        if blocked:
            raise HTTPException(
                status_code=409,
                detail={
                    "message": "a table change cannot be made as things stand",
                    "problems": blocked,
                },
            )
        copied = await promotion.copy_definitions(source, target, include=kinds, box=platform.box)
        await changed(ctx, target, "environment.promoted", body.to, {"from": env, "copied": copied})
        applied = 0
        for spec, ids in applying:
            try:
                migration = await table_schema.apply(
                    body.to,
                    data_source,
                    spec,
                    select=ids,
                    actor=actor(ctx),
                    origin="promote",
                    detect_renames=False,
                )
            except table_schema.SchemaError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            applied += 1 if migration else 0
        needs_review = [t for t in tables if t["needs_review"]]
        return {
            "from": env,
            "to": body.to,
            "copied": copied,
            "tables_changed": applied,
            "needs_review": needs_review,
        }

    # ── keys ─────────────────────────────────────────────────────────────

    @r.get(
        "/key-scopes",
        auth=MANAGE_KEYS_OUTSIDE_ENV,
        tags=["keys"],
        summary="Every scope an API key can hold",
    )
    async def key_scope_catalog(ctx: HttpContext):
        return key_scopes.catalog()

    @r.get("/envs/{env}/keys", auth=MANAGE, tags=["keys"], summary="List API keys")
    async def list_keys(ctx: HttpContext, env: str):
        """The keys that reach this environment, or with ``?scope=project`` every key of its project."""
        environment = await get_environment(env)
        names = await environment_names(environment.project_id)
        if ctx.query_params.get("scope") == "project":
            rows = await ApiKey.filter(project_id=environment.project_id).order_by("-created_at")
            full = {
                str(e.id): e.name
                for e in await Environment.filter(project_id=environment.project_id)
            }
            rows = [k for k in rows if within_reach(ctx, reached_by(k, full))]
        else:
            rows = await project_keys.keys_reaching(environment)
        return {"data": [key_view(k, names) for k in rows]}

    def reached_by(key: ApiKey, full: dict[str, str]) -> list[str]:
        """The full names of the environments *key* reaches, given the project's id-to-full-name map."""
        limits = project_keys.limited_to(key)
        return [name for i, name in full.items() if not limits or i in limits]

    async def key_in_project(environment: Environment, key_id: str) -> ApiKey:
        key = await ApiKey.get_or_none(id=key_id, project_id=environment.project_id)
        if key is None:
            raise HTTPException(status_code=404, detail="no such key")
        return key

    @r.post(
        "/envs/{env}/keys",
        auth=MANAGE,
        tags=["keys"],
        request_model=KeyCreate,
        summary="Create an API key (shown once)",
    )
    async def create_key_route(ctx: HttpContext, env: str, body: KeyCreate):
        environment = await get_environment(env)
        project = await project_keys.project_of(environment)
        caller = current_context(ctx)
        if caller is not None and not key_scopes.covers(caller.scopes, body.scopes):
            raise HTTPException(
                status_code=403,
                detail="a key can only create keys with scopes it holds itself",
            )
        if body.environments is None:
            limits = [str(environment.id)]
        elif body.environments == "all":
            limits = []
        else:
            limits = await project_keys.limits_for(project, body.environments) or [
                str(environment.id)
            ]
        full_names = {str(e.id): e.name for e in await Environment.filter(project_id=project.id)}
        reached = [name for i, name in full_names.items() if not limits or i in limits]
        if not within_reach(ctx, reached):
            raise HTTPException(
                status_code=403,
                detail="a key can only create keys for environments it reaches itself",
            )
        full, key = await create_key(
            project,
            body.name,
            body.role,
            environments=limits,
            scopes=body.scopes,
            expires_at=body.expires_at,
            allowed_ips=body.allowed_ips,
            allowed_routes=body.allowed_routes,
            created_by=_actor(ctx),
            max_keys=key_limit(environment.name),
        )
        await audit(
            ctx,
            "key.created",
            env=env,
            target=str(key.id),
            details={
                "role": body.role,
                "scopes": body.scopes,
                "environments": body.environments or [env],
            },
        )
        return created({**key_view(key, await environment_names(project.id)), "key": full})

    @r.post(
        "/envs/{env}/keys/{key_id}/rotate",
        auth=MANAGE,
        tags=["keys"],
        request_model=KeyRotate,
        summary="Issue a replacement key; the old one keeps working for a grace period",
    )
    async def rotate_key(ctx: HttpContext, env: str, key_id: str, body: KeyRotate):
        environment = await get_environment(env)
        old = await key_in_project(environment, key_id)
        if old.revoked_at is not None:
            raise HTTPException(status_code=404, detail="no such active key")
        full_names = {
            str(e.id): e.name for e in await Environment.filter(project_id=old.project_id)
        }
        if not within_reach(ctx, reached_by(old, full_names)):
            raise HTTPException(
                status_code=403, detail="this key reaches environments yours does not"
            )
        project = await project_keys.project_of(environment)
        # A preview's key goes when the preview does, and so does its replacement.
        home = await Environment.get_or_none(id=old.environment_id) if old.environment_id else None
        full, new = await create_key(
            project,
            old.name,
            old.role,
            environments=list(old.environments or []),
            home=home if home is not None and home.preview_source else None,
            scopes=list(old.scopes or []),
            expires_at=None,
            allowed_ips=list(old.allowed_ips or []),
            allowed_routes=list(old.allowed_routes or []),
            created_by=_actor(ctx),
            max_keys=0,  # a replacement is not a new key: the old one is on its way out
        )
        ends = datetime.now(UTC) + timedelta(hours=body.grace_hours)
        old.expires_at = ends if old.expires_at is None else min(old.expires_at, ends)
        if body.grace_hours == 0:
            old.revoked_at = datetime.now(UTC)
        await old.save(update_fields=["expires_at", "revoked_at"])
        await audit(
            ctx,
            "key.rotated",
            env=env,
            target=str(old.id),
            details={"new_key": str(new.id), "grace_hours": body.grace_hours},
        )
        return created(
            {
                **key_view(new, await environment_names(project.id)),
                "key": full,
                "replaces": str(old.id),
                "old_key_ends": ends.isoformat(),
            }
        )

    @r.post(
        "/envs/{env}/keys/{key_id}/revoke",
        auth=MANAGE,
        tags=["keys"],
        summary="Revoke an API key",
    )
    async def revoke_key(ctx: HttpContext, env: str, key_id: str):
        environment = await get_environment(env)
        key = await key_in_project(environment, key_id)
        full_names = {
            str(e.id): e.name for e in await Environment.filter(project_id=key.project_id)
        }
        if not within_reach(ctx, reached_by(key, full_names)):
            raise HTTPException(
                status_code=403, detail="this key reaches environments yours does not"
            )
        key.revoked_at = datetime.now(UTC)
        await key.save(update_fields=["revoked_at"])
        await audit(ctx, "key.revoked", env=env, target=key_id)
        return key_view(key, await environment_names(key.project_id))

    # ── secrets ──────────────────────────────────────────────────────────

    @r.get(
        "/envs/{env}/secrets",
        auth=MANAGE,
        tags=["secrets"],
        summary="List secrets (values are never returned)",
    )
    async def list_secrets(ctx: HttpContext, env: str):
        environment = await get_environment(env)
        secrets = await Secret.filter(environment=environment)
        state = await platform.state(env)
        return {
            "data": [
                {
                    "name": s.name,
                    "description": s.description,
                    "preview": mask(state.secret_values.get(s.name)),
                    "updated_at": s.updated_at.isoformat() if s.updated_at else None,
                    "updated_by": s.updated_by,
                    **secret_status(s),
                }
                for s in secrets
            ]
        }

    @r.put(
        "/envs/{env}/secrets/{name}",
        auth=MANAGE,
        tags=["secrets"],
        request_model=SecretPut,
        summary="Set a secret",
    )
    async def put_secret(ctx: HttpContext, env: str, name: str, body: SecretPut):
        if not SECRET_NAME.match(name):
            raise HTTPException(status_code=422, detail="secret names are UPPER_SNAKE_CASE")
        environment = await get_environment(env)
        existing = await Secret.get_or_none(environment=environment, name=name)
        defaults: dict[str, Any] = {
            "ciphertext": platform.box.seal(body.value, env),
            "description": body.description,
            "updated_by": _actor(ctx),
        }
        if existing is not None:
            defaults.update(
                previous_ciphertext=existing.ciphertext,
                version=existing.version + 1,
                rotated_at=datetime.now(UTC),
            )
        if body.rotate_every_days is not None:
            defaults["rotate_every_days"] = body.rotate_every_days
        await upsert(Secret, environment=environment, name=name, defaults=defaults)
        await changed(ctx, environment, "secret.set", name)
        return {"name": name, "reference": f"secret://{name}"}

    @r.patch(
        "/envs/{env}/secrets/{name}",
        auth=MANAGE,
        tags=["secrets"],
        request_model=SecretSettings,
        summary="Change a secret's description or rotation reminder",
    )
    async def secret_settings(ctx: HttpContext, env: str, name: str, body: SecretSettings):
        environment = await get_environment(env)
        found = await Secret.get_or_none(environment=environment, name=name)
        if found is None:
            raise HTTPException(status_code=404, detail="no such secret")
        if body.description is not None:
            found.description = body.description
        if body.rotate_every_days is not None:
            found.rotate_every_days = body.rotate_every_days or None
        await found.save()
        await audit(ctx, "secret.updated", env=env, target=name)
        return {"name": name, **secret_status(found)}

    @r.post(
        "/envs/{env}/secrets/{name}/rotate",
        auth=MANAGE,
        tags=["secrets"],
        request_model=SecretRotate,
        summary="Replace a secret's value, keeping the old one for rollback",
    )
    async def rotate_secret(ctx: HttpContext, env: str, name: str, body: SecretRotate):
        environment = await get_environment(env)
        found = await Secret.get_or_none(environment=environment, name=name)
        if found is None:
            raise HTTPException(status_code=404, detail="no such secret")
        generated = body.value is None
        value = body.value or secrets.token_urlsafe(32)
        found.previous_ciphertext = found.ciphertext
        found.ciphertext = platform.box.seal(value, env)
        found.version += 1
        found.rotated_at = datetime.now(UTC)
        found.updated_by = _actor(ctx)
        await found.save()
        await changed(ctx, environment, "secret.rotated", name, {"version": found.version})
        # A generated value is shown once, here; a value you supplied you already have.
        return {"name": name, "version": found.version, **({"value": value} if generated else {})}

    @r.post(
        "/envs/{env}/secrets/{name}/rollback",
        auth=MANAGE,
        tags=["secrets"],
        summary="Put back the value a rotation replaced",
    )
    async def rollback_secret(ctx: HttpContext, env: str, name: str):
        environment = await get_environment(env)
        found = await Secret.get_or_none(environment=environment, name=name)
        if found is None or not found.previous_ciphertext:
            raise HTTPException(status_code=404, detail="there is no earlier value to go back to")
        found.ciphertext, found.previous_ciphertext = found.previous_ciphertext, found.ciphertext
        found.version += 1
        found.rotated_at = datetime.now(UTC)
        await found.save()
        await changed(ctx, environment, "secret.rolled_back", name, {"version": found.version})
        return {"name": name, "version": found.version}

    @r.delete(
        "/envs/{env}/secrets/{name}",
        auth=MANAGE,
        tags=["secrets"],
        summary="Delete a secret",
    )
    async def delete_secret(ctx: HttpContext, env: str, name: str):
        environment = await get_environment(env)
        deleted = await Secret.filter(environment=environment, name=name).delete()
        if not deleted:
            raise HTTPException(status_code=404, detail="no such secret")
        await changed(ctx, environment, "secret.deleted", name)
        return no_content()


def _actor(ctx: HttpContext) -> str | None:
    from pawabase_server.routes.common import actor

    return actor(ctx)
