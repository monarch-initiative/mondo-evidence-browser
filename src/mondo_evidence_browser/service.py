"""The sign-off service: the one part of the browser that cannot be static.

The static site logs curators in with ORCID (OpenID Connect implicit flow) and posts
sign-offs here with the ORCID id_token as a bearer token. The service verifies the
token's signature against ORCID's published keys, its audience (this deployment's
ORCID client id), issuer and expiry; checks the curator registry; checks the form
values against the schema-derived form; and appends the decision to the log.

It can also serve the static site itself, which is how ``just serve`` runs
everything locally. In a free, stateless deployment (a Vercel function, ``app.py``) it keeps
nothing on disk: records come from the build's lookup shards (``MEB_LOOKUP_URL``) and
decisions are committed to a GitHub repository (``MEB_DECISIONS_REPO``).

=========================  =====================================================
``MEB_INDEX``              SQLite index (default ``var/evidence.db``)
``MEB_DECISIONS``          decision log (default ``var/decisions.jsonl``)
``MEB_CONFIG``             score rule + registries (default ``config``)
``MEB_SITE``               static site to serve, if any (default ``site``)
``MEB_ALLOWED_ORIGINS``    comma-separated origins allowed to call the API (CORS)
``MEB_LOOKUP_URL``         lookup shards URL (``…/lookup/``); replaces the local index
``MEB_DECISIONS_REPO``     GitHub repository ("owner/name") to commit decisions to;
                           replaces the local log
``MEB_DECISIONS_BRANCH``   its branch (default ``main``)
``MEB_GITHUB_APP_ID``      GitHub App installed on that repository (preferred) …
``MEB_GITHUB_APP_PRIVATE_KEY``  … and its private key (PEM; ``\n`` escapes allowed)
``MEB_GITHUB_TOKEN``       or a fine-grained token that can write only to that repository
``ORCID_CLIENT_ID``        ORCID API client id (the id_token audience)
``ORCID_BASE_URL``         ``https://sandbox.orcid.org`` (default) or ``https://orcid.org``
``MEB_OPEN_SIGN_OFF``      ``true`` lets any ORCID sign off, not only registered curators;
                           their decisions are marked unregistered (default off)
=========================  =====================================================
"""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import jwt
from fastapi import FastAPI, Header
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from mondo_evidence_browser.decision_store import (
    DecisionStoreError,
    GitHubAppToken,
    GitHubDecisionStore,
)
from mondo_evidence_browser.decisions import (
    DecisionLog,
    DecisionStore,
    Refusal,
    add_support,
    current_profile,
    record_history,
    save_profile,
    sign_off,
    vote,
    withdraw_support,
)
from mondo_evidence_browser.index import EvidenceIndex
from mondo_evidence_browser.lookup import IndexSource, LookupUnavailable, ShardLookup
from mondo_evidence_browser.records import (
    current_additions,
    current_review_states,
    current_votes,
    review_status,
    sign_offs,
)
from mondo_evidence_browser.registry import ORCID_PATTERN, Registry, normalise_orcid
from mondo_evidence_browser.viewspec import SCHEMA_PATH, build_view_spec


@dataclass(frozen=True)
class ServiceSettings:
    """Everything the service needs."""

    index_path: Path
    decisions_path: Path
    config_dir: Path
    schema_path: Path = SCHEMA_PATH
    site_dir: Path | None = None
    orcid_client_id: str | None = None
    orcid_base_url: str = "https://sandbox.orcid.org"
    allowed_origins: tuple[str, ...] = ()
    lookup_url: str | None = None
    decisions_repo: str | None = None
    decisions_branch: str = "main"
    github_token: str | None = None
    github_app_id: str | None = None
    github_app_private_key: str | None = None
    open_sign_off: bool = False

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> ServiceSettings:
        """Read settings from environment variables (see the module docstring).

        >>> s = ServiceSettings.from_env({"MEB_ALLOWED_ORIGINS": "https://a.org, https://b.org"})
        >>> s.allowed_origins, s.orcid_client_id
        (('https://a.org', 'https://b.org'), None)
        """
        # Values pasted into a host's settings page often carry a space or a newline.
        env = {k: v.strip() for k, v in (os.environ if env is None else env).items()}
        site = Path(env.get("MEB_SITE", "site"))
        origins = env.get("MEB_ALLOWED_ORIGINS", "")
        return cls(
            index_path=Path(env.get("MEB_INDEX", "var/evidence.db")),
            decisions_path=Path(env.get("MEB_DECISIONS", "var/decisions.jsonl")),
            config_dir=Path(env.get("MEB_CONFIG", "config")),
            site_dir=site if site.exists() else None,
            orcid_client_id=env.get("ORCID_CLIENT_ID") or None,
            orcid_base_url=env.get("ORCID_BASE_URL", "https://sandbox.orcid.org").rstrip("/"),
            allowed_origins=tuple(o.strip() for o in origins.split(",") if o.strip()),
            lookup_url=env.get("MEB_LOOKUP_URL") or None,
            decisions_repo=env.get("MEB_DECISIONS_REPO") or None,
            decisions_branch=env.get("MEB_DECISIONS_BRANCH", "main"),
            github_token=env.get("MEB_GITHUB_TOKEN") or None,
            github_app_id=env.get("MEB_GITHUB_APP_ID") or None,
            github_app_private_key=(
                env.get("MEB_GITHUB_APP_PRIVATE_KEY", "").replace("\\n", "\n").strip() or None
            ),
            open_sign_off=env.get("MEB_OPEN_SIGN_OFF", "").lower() in ("1", "true", "yes"),
        )


@dataclass(frozen=True)
class Identity:
    """The curator an id_token identifies."""

    orcid: str
    name: str | None


class OrcidVerifier:
    """Verify ORCID id_tokens against ORCID's published signing keys."""

    def __init__(
        self, base_url: str, client_id: str, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        """Verify tokens issued by ``base_url`` for ``client_id``."""
        self.base_url = base_url.rstrip("/")
        self.client_id = client_id
        self.transport = transport
        self._keys: dict[str, Any] | None = None

    async def _fetch_keys(self) -> dict[str, Any]:
        async with httpx.AsyncClient(transport=self.transport, timeout=15) as client:
            response = await client.get(f"{self.base_url}/oauth/jwks")
        response.raise_for_status()
        return {k["kid"]: jwt.algorithms.RSAAlgorithm.from_jwk(k) for k in response.json()["keys"]}

    async def verify(self, token: str) -> Identity | str:
        """The identity in a valid token, or why the token is not valid."""
        try:  # the token is untrusted input from the network
            kid = str(jwt.get_unverified_header(token).get("kid"))
        except jwt.PyJWTError:
            return "The ORCID token is not a valid token."
        if self._keys is None or kid not in self._keys:
            try:  # ORCID is an external system; it may be unreachable
                self._keys = await self._fetch_keys()
            except httpx.HTTPError:
                return "Could not fetch ORCID's signing keys to check the token."
        key = self._keys.get(kid)
        if key is None:
            return "The ORCID token signature uses an unknown key."
        try:
            claims = jwt.decode(
                token,
                key,
                algorithms=["RS256"],
                audience=self.client_id,
                issuer=self.base_url,
                options={"require": ["exp", "iat", "sub", "aud", "iss"]},
            )
        except jwt.ExpiredSignatureError:
            return "The ORCID login has expired; log in again."
        except jwt.InvalidAudienceError:
            return (
                "The ORCID token was issued for another application (audience); "
                f"this service expects ORCID client {self.client_id}."
            )
        except jwt.InvalidIssuerError:
            return "The ORCID token was not issued by the configured ORCID (issuer)."
        except jwt.InvalidSignatureError:
            return "The ORCID token signature is not valid."
        except jwt.PyJWTError as exc:
            return f"The ORCID token is not valid ({type(exc).__name__})."
        if not ORCID_PATTERN.search(str(claims["sub"])):
            return "The ORCID token does not identify an ORCID iD."
        name = " ".join(p for p in (claims.get("given_name"), claims.get("family_name")) if p)
        return Identity(orcid=normalise_orcid(claims["sub"]), name=name or None)


class SignOffRequest(BaseModel):
    """What the record page sends: the version it showed, and the form values."""

    seen_version: str
    seen_rule_version: str | None = None
    # The latest decision the page showed (None: none); a newer one refuses the sign-off.
    seen_decision: str | None = None
    values: dict[str, Any]


class VoteRequest(BaseModel):
    """A vote on one part of one support (#45): the version the page showed, the
    support (evidence item) and the part of it (aspect), and the vote form's values."""

    seen_version: str
    seen_rule_version: str | None = None
    item: str
    aspect: str
    values: dict[str, Any]


class AdditionRequest(BaseModel):
    """Support a curator adds (#44): the version the page showed, and the "Add support"
    form's values."""

    seen_version: str
    seen_rule_version: str | None = None
    values: dict[str, Any]


class ProfileRequest(BaseModel):
    """A reviewer's profile (#65): the profile form's values."""

    values: dict[str, Any]


class WithdrawalRequest(BaseModel):
    """Support a curator withdraws (#44): the addition's id."""

    support: str


def _error(status: int, detail: str) -> JSONResponse:
    return JSONResponse({"detail": detail}, status_code=status)


def create_service(
    settings: ServiceSettings,
    orcid_transport: httpx.AsyncBaseTransport | None = None,
    lookup_transport: httpx.BaseTransport | None = None,
    github_transport: httpx.BaseTransport | None = None,
) -> FastAPI:
    """Build the service app. The transports stand in for ORCID, the data host and
    GitHub in tests."""
    spec = build_view_spec(settings.schema_path)
    records: ShardLookup | IndexSource = (
        ShardLookup(settings.lookup_url, transport=lookup_transport)
        if settings.lookup_url
        else IndexSource(EvidenceIndex(settings.index_path, spec))
    )
    log: DecisionStore = DecisionLog(settings.decisions_path)
    if settings.decisions_repo:
        credentials: str | GitHubAppToken
        if settings.github_app_id and settings.github_app_private_key:
            credentials = GitHubAppToken(
                settings.github_app_id,
                settings.github_app_private_key,
                settings.decisions_repo,
                transport=github_transport,
            )
        elif settings.github_token:
            credentials = settings.github_token
        else:
            raise ValueError(
                "MEB_DECISIONS_REPO is set but neither MEB_GITHUB_APP_ID with "
                "MEB_GITHUB_APP_PRIVATE_KEY nor MEB_GITHUB_TOKEN is"
            )
        log = GitHubDecisionStore(
            settings.decisions_repo,
            credentials,
            branch=settings.decisions_branch,
            transport=github_transport,
        )
    registry = Registry.from_dir(settings.config_dir)
    verifier = (
        OrcidVerifier(settings.orcid_base_url, settings.orcid_client_id, orcid_transport)
        if settings.orcid_client_id
        else None
    )

    app = FastAPI(title="Mondo evidence browser: sign-off service", docs_url="/api/docs")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.allowed_origins),
        allow_methods=["GET", "POST"],
        allow_headers=["Authorization", "Content-Type"],
    )

    @app.exception_handler(LookupUnavailable)
    def lookups_unavailable(request: Any, error: LookupUnavailable) -> JSONResponse:
        detail = f"The record lookups cannot be read ({error}); check MEB_LOOKUP_URL."
        return JSONResponse(
            {"status": "unavailable", "detail": detail, "lookups": settings.lookup_url},
            status_code=503,
        )

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        meta = records.meta()
        return {
            "status": "ok",
            "lookups": settings.lookup_url,
            "records": meta["record_count"],
            "schema_version": meta["schema_version"],
            "mondo_release": meta.get("mondo_release"),
            "rule_version": meta.get("rule_version"),
            "orcid": bool(verifier),
            "orcid_client_id": settings.orcid_client_id,
        }

    # Record ids may contain "/" (mondoai:pkt/…), hence the path converter. The routes
    # with a suffix come before the plain one, which would otherwise match them too.
    @app.get("/api/records/{record_id:path}/decisions", response_model=None)
    def decisions(record_id: str) -> JSONResponse | dict[str, Any]:
        found = records.get(record_id)
        if found is None:
            return _error(404, f"No evidence record {record_id}.")
        try:  # GitHub is an external system
            everything = record_history(log, found)
        except DecisionStoreError as error:
            return _error(503, str(error))
        history = sign_offs(everything)
        version, rule = found["record_version"], found["inclusion_score"].get("rule_version")
        return {
            "decisions": history,
            "status": _status(record_id, history),
            "current_reviews": current_review_states(history, version, rule),
            "support_votes": current_votes(everything, version, rule),
            "added_supports": current_additions(everything, version, rule),
        }

    def _status(record_id: str, history: Sequence[Mapping[str, Any]]) -> str | None:
        """The live review status given a record's decisions, oldest first."""
        found = records.get(record_id)
        if found is None or not history:
            return None
        return review_status(
            history, found["record_version"], found["inclusion_score"].get("rule_version")
        )

    @app.post("/api/records/{record_id:path}/votes", status_code=201, response_model=None)
    async def record_vote(
        record_id: str,
        body: VoteRequest,
        authorization: str | None = Header(default=None),
    ) -> JSONResponse | dict[str, Any]:
        if verifier is None:
            return _error(503, "Votes are not configured on this service (ORCID_CLIENT_ID).")
        if not authorization or not authorization.lower().startswith("bearer "):
            return _error(401, "The ORCID token is missing; log in with ORCID.")
        identity = await verifier.verify(authorization.split(" ", 1)[1].strip())
        if isinstance(identity, str):
            return _error(401, identity)
        try:  # the decision store may be GitHub, an external system
            result = vote(
                records,
                log,
                registry,
                spec,
                record_id=record_id,
                seen_version=body.seen_version,
                seen_rule_version=body.seen_rule_version,
                item=body.item,
                aspect=body.aspect,
                values=body.values,
                orcid=identity.orcid,
                name=identity.name,
                now=datetime.now(UTC).replace(microsecond=0),
                open_sign_off=settings.open_sign_off,
            )
        except DecisionStoreError as error:
            return _error(503, f"The vote could not be saved: {error}")
        if isinstance(result, Refusal):
            return _error(result.status_code, result.message)
        return {"vote": result}

    @app.post("/api/records/{record_id:path}/supports", status_code=201, response_model=None)
    async def record_addition(
        record_id: str,
        body: AdditionRequest,
        authorization: str | None = Header(default=None),
    ) -> JSONResponse | dict[str, Any]:
        identity = await _curator_identity(authorization, "Adding support")
        if isinstance(identity, JSONResponse):
            return identity
        try:  # the decision store may be GitHub, an external system
            result = add_support(
                records,
                log,
                registry,
                spec,
                record_id=record_id,
                seen_version=body.seen_version,
                seen_rule_version=body.seen_rule_version,
                values=body.values,
                orcid=identity.orcid,
                name=identity.name,
                now=datetime.now(UTC).replace(microsecond=0),
                open_sign_off=settings.open_sign_off,
            )
        except DecisionStoreError as error:
            return _error(503, f"The support could not be saved: {error}")
        if isinstance(result, Refusal):
            return _error(result.status_code, result.message)
        return {"support": result}

    @app.post("/api/records/{record_id:path}/withdrawals", status_code=201, response_model=None)
    async def record_withdrawal(
        record_id: str,
        body: WithdrawalRequest,
        authorization: str | None = Header(default=None),
    ) -> JSONResponse | dict[str, Any]:
        identity = await _curator_identity(authorization, "Withdrawing support")
        if isinstance(identity, JSONResponse):
            return identity
        try:  # the decision store may be GitHub, an external system
            result = withdraw_support(
                records,
                log,
                registry,
                record_id=record_id,
                support=body.support,
                orcid=identity.orcid,
                name=identity.name,
                now=datetime.now(UTC).replace(microsecond=0),
                open_sign_off=settings.open_sign_off,
            )
        except DecisionStoreError as error:
            return _error(503, f"The withdrawal could not be saved: {error}")
        if isinstance(result, Refusal):
            return _error(result.status_code, result.message)
        return {"withdrawal": result}

    async def _curator_identity(authorization: str | None, action: str) -> Identity | JSONResponse:
        """The ORCID identity behind a request's bearer token, or the error response."""
        if verifier is None:
            return _error(503, f"{action} is not configured on this service (ORCID_CLIENT_ID).")
        if not authorization or not authorization.lower().startswith("bearer "):
            return _error(401, "The ORCID token is missing; log in with ORCID.")
        identity = await verifier.verify(authorization.split(" ", 1)[1].strip())
        if isinstance(identity, str):
            return _error(401, identity)
        return identity

    @app.get("/api/profiles/{orcid:path}", response_model=None)
    def profile(orcid: str) -> JSONResponse | dict[str, Any]:
        """A reviewer's current profile (#65), or null if they have none."""
        if not ORCID_PATTERN.search(orcid):
            return _error(422, f"{orcid} is not an ORCID iD.")
        try:  # the decision store may be GitHub, an external system
            return {"profile": current_profile(log, normalise_orcid(orcid))}
        except DecisionStoreError as error:
            return _error(503, str(error))

    @app.post("/api/profile", status_code=201, response_model=None)
    async def save_reviewer_profile(
        body: ProfileRequest,
        authorization: str | None = Header(default=None),
    ) -> JSONResponse | dict[str, Any]:
        if spec.get("profile") is None:
            return _error(503, "Reviewer profiles are not configured in this schema.")
        identity = await _curator_identity(authorization, "Saving a profile")
        if isinstance(identity, JSONResponse):
            return identity
        try:  # the decision store may be GitHub, an external system
            result = save_profile(
                log,
                registry,
                spec["profile"],
                values=body.values,
                orcid=identity.orcid,
                name=identity.name,
                now=datetime.now(UTC).replace(microsecond=0),
                open_sign_off=settings.open_sign_off,
            )
        except DecisionStoreError as error:
            return _error(503, f"The profile could not be saved: {error}")
        if isinstance(result, Refusal):
            return _error(result.status_code, result.message)
        return {"profile": result}

    @app.get("/api/records/{record_id:path}", response_model=None)
    def record(record_id: str) -> JSONResponse | dict[str, Any]:
        found = records.get(record_id)
        if found is None:
            return _error(404, f"No evidence record {record_id}.")
        return {"record": found}

    @app.get("/api/decisions/recent", response_model=None)
    def recent(since: str | None = None) -> JSONResponse | dict[str, Any]:
        """Live statuses of records signed off after ``since`` (the site's build)."""
        try:  # GitHub is an external system
            changed = {d["packet_id"] for d in sign_offs(log.since(since or None))}
            histories = {
                record_id: sign_offs(record_history(log, found))
                for record_id in changed
                if (found := records.get(record_id)) is not None
            }
        except DecisionStoreError as error:
            return _error(503, str(error))
        statuses = {}
        for record_id, history in histories.items():
            status = _status(record_id, history)
            if status is not None:
                decision = history[-1]
                curator = decision.get("curator") or {}
                statuses[record_id] = {
                    "status": status,
                    "outcome": decision.get("outcome"),
                    "curator": curator.get("name") or curator.get("orcid"),
                    "decided_at": decision["decided_at"],
                    "decision_id": decision["decision_id"],
                }
        return {"statuses": statuses}

    @app.post("/api/records/{record_id:path}/sign-off", status_code=201, response_model=None)
    async def record_sign_off(
        record_id: str,
        body: SignOffRequest,
        authorization: str | None = Header(default=None),
    ) -> JSONResponse | dict[str, Any]:
        if verifier is None or spec["form"] is None:
            return _error(503, "Sign-off is not configured on this service (ORCID_CLIENT_ID).")
        if not authorization or not authorization.lower().startswith("bearer "):
            return _error(401, "The ORCID token is missing; log in with ORCID.")
        identity = await verifier.verify(authorization.split(" ", 1)[1].strip())
        if isinstance(identity, str):
            return _error(401, identity)
        try:  # the decision store may be GitHub, an external system
            result = sign_off(
                records,
                log,
                registry,
                spec["form"],
                record_id=record_id,
                seen_version=body.seen_version,
                seen_rule_version=body.seen_rule_version,
                seen_decision=body.seen_decision,
                values=body.values,
                orcid=identity.orcid,
                name=identity.name,
                now=datetime.now(UTC).replace(microsecond=0),
                open_sign_off=settings.open_sign_off,
            )
        except DecisionStoreError as error:
            return _error(503, f"The sign-off could not be saved: {error}")
        if isinstance(result, Refusal):
            return _error(result.status_code, result.message)
        return {"decision": result}

    if settings.site_dir is not None:
        app.mount("/", StaticFiles(directory=settings.site_dir, html=True), name="site")
    return app
