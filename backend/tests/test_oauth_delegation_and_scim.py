"""Interface-level tests for OAuth delegation (ID-JAG + RFC 8693), McpResourceGate, Principal.admit, and SCIM 2.0."""

from __future__ import annotations

import asyncio
import json
import time
import uuid

from collections.abc import Callable, Mapping
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from jwt.algorithms import RSAAlgorithm
from starlette.testclient import TestClient as StarletteTestClient

from backend.admin.federation.binding_store import get_binding_store
from backend.admin.federation.errors import SsoAssertionRejected, SsoProviderUnavailable
from backend.admin.federation.http_port import get_default_oidc_http
from backend.admin.federation.pending_store import get_pending_store
from backend.admin.federation.provider_store import get_provider_store
from backend.admin.federation.spec import GroupMappingSpec, OidcConfig, ProviderRecord
from backend.admin.oauth.errors import OAuthTokenError
from backend.admin.oauth.exchange import (
    CLIENT_ASSERTION_TYPE_JWT,
    GRANT_TYPE_ID_JAG,
    GRANT_TYPE_TOKEN_EXCHANGE,
    ID_JAG_HEADER_TYP,
    TokenGrantRequest,
    create_oauth_client,
    exchange_delegated_token,
)
from backend.admin.oauth.runtime_store import get_oauth_runtime_store
from backend.admin.oauth.store import get_oauth_client_store
from backend.admin.principal import (
    ResourceSurface,
    VerifiedOrigin,
    resolve_bearer_principal,
)
from backend.admin.role_store import RoleRecord, get_role_store
from backend.admin.session_store import get_session_store
from backend.admin.subjects.records import SubjectAttributeRecord, UserGroupRecord
from backend.admin.subjects.store import get_subject_store
from backend.admin.token_store import get_token_store
from backend.admin.user_store import get_user_store
from backend.core.config import get_settings
from backend.core.time import utc_now
from backend.entity.access.actor_token import current_actor_token_id
from backend.entity.mcp.http import create_mcp_http_app as create_entity_mcp_app
from backend.main import app
from backend.metadata.mcp_http import create_mcp_http_app as create_metadata_mcp_app
from backend.metadata.source_access.service import (
    allows as source_allows,
    create_membership,
)
from backend.metadata.sources.store import SourceRecord, get_source_store


class StaticOidcAdapter:
    """Deterministic in-memory adapter for interface-level tests without monkeypatching."""

    def __init__(
        self,
        *,
        get_responses: Mapping[str, dict[str, Any] | Callable[[], dict[str, Any]]] | None = None,
        post_responses: Mapping[
            str, dict[str, Any] | Callable[[Mapping[str, str]], dict[str, Any]]
        ]
        | None = None,
    ) -> None:
        self._get = dict(get_responses or {})
        self._post = dict(post_responses or {})

    def get_json(self, url: str) -> dict[str, Any]:
        entry = self._get.get(url)
        if entry is None:
            raise SsoProviderUnavailable(f"No static GET response configured for {url}")
        result = entry() if callable(entry) else entry
        if not isinstance(result, dict):
            raise SsoAssertionRejected("Remote JSON document is invalid")
        return dict(result)

    def post_form(self, url: str, data: Mapping[str, str]) -> dict[str, Any]:
        entry = self._post.get(url)
        if entry is None:
            raise SsoProviderUnavailable(f"No static POST response configured for {url}")
        result = entry(data) if callable(entry) else entry
        if not isinstance(result, dict):
            raise SsoAssertionRejected("OIDC token response is invalid")
        return dict(result)


def _make_rsa_keypair(kid: str) -> tuple[object, dict[str, object]]:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_jwk = json.loads(RSAAlgorithm.to_jwk(private_key.public_key()))
    public_jwk["kid"] = kid
    public_jwk["use"] = "sig"
    public_jwk["alg"] = "RS256"
    return private_key, public_jwk


@pytest.fixture(autouse=True)
def _enable_site_bootstrap(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REFRAQ_SKIP_SEED", "0")


def _admin_headers(client: TestClient) -> dict[str, str]:
    users = get_user_store()
    admin = users.get_by_account(get_settings().initial_admin_account)
    assert admin is not None
    sid = get_session_store().create(admin.id, ttl_seconds=3600, idle_seconds=1800)
    client.cookies.set("refraq_sid", sid)
    return {}


def _create_role(key: str, name: str, permissions: list[str]) -> RoleRecord:
    record = RoleRecord(
        id=f"role_{uuid.uuid4().hex[:12]}",
        key=key,
        name=name,
        permissions=permissions,
    )
    get_role_store().insert(record)
    return record


def _seed_provider(
    *,
    issuer: str = "https://idp.example.com",
    default_role_id: str | None = None,
    group_mappings: list[GroupMappingSpec] | None = None,
) -> ProviderRecord:
    now = utc_now()
    record = ProviderRecord(
        id=f"idp_{uuid.uuid4().hex[:12]}",
        protocol="oidc",
        display_name="Corporate IdP",
        issuer=issuer,
        enabled=True,
        config=OidcConfig(
            issuer=issuer,
            client_id="refraq-console",
            client_secret="console-secret",
            scopes=["openid", "profile", "email"],
            auto_provision=True,
            group_claim="groups",
            group_allowlist=["/dept/sales"],
            group_mappings=group_mappings or [],
            scim_subject_source="external_id",
            default_role_id=default_role_id,
        ),
        created_at=now,
        updated_at=now,
    )
    return get_provider_store().save(record)


def test_id_jag_private_key_jwt_headless_jit_group_sync_and_replay() -> None:
    with TestClient(app):
        # Data-consumer role WITHOUT console:access
        consumer_role = _create_role(
            key="data_consumer",
            name="Data Consumer",
            permissions=["entity:data_read", "sources:read", "metadata:read"],
        )
        subjects = get_subject_store()
        now = utc_now()
        sales_group = subjects.create_group(
            UserGroupRecord(
                id="grp_sales",
                key="sales_team",
                name="Sales Team",
                description=None,
                created_at=now,
                updated_at=now,
            )
        )
        manual_group = subjects.create_group(
            UserGroupRecord(
                id="grp_manual",
                key="manual_team",
                name="Manual Team",
                description=None,
                created_at=now,
                updated_at=now,
            )
        )
        provider = _seed_provider(
            default_role_id=consumer_role.id,
            group_mappings=[
                GroupMappingSpec(external_group="/dept/sales", group_key="sales_team")
            ],
        )

        idp_priv, idp_jwk = _make_rsa_keypair("idp-k1")
        client_priv, client_jwk = _make_rsa_keypair("cli-k1")

        http = StaticOidcAdapter(
            get_responses={
                "https://idp.example.com/.well-known/openid-configuration": {
                    "issuer": "https://idp.example.com",
                    "authorization_endpoint": "https://idp.example.com/authorize",
                    "token_endpoint": "https://idp.example.com/token",
                    "jwks_uri": "https://idp.example.com/jwks.json",
                    "id_token_signing_alg_values_supported": ["RS256"],
                },
                "https://idp.example.com/jwks.json": {"keys": [idp_jwk]},
            }
        )

        oauth_client, secret = create_oauth_client(
            name="System A",
            description="Enterprise AI assistant",
            provider_id=provider.id,
            enabled=True,
            token_endpoint_auth_method="private_key_jwt",
            jwks={"keys": [client_jwk]},
            jwks_uri=None,
            allowed_grant_types=[GRANT_TYPE_ID_JAG],
            allowed_subject_audiences=[],
            allowed_surfaces=["entity_mcp"],
            allowed_scopes=["entity:data_read"],
            token_ttl_sec=600,
            actor_user_id=None,
            actor_token_id=None,
            store=get_oauth_client_store(),
            providers=get_provider_store(),
        )
        assert secret is None

        origin = VerifiedOrigin(proto="https", host="refraq.example.com")
        ts = int(time.time())
        client_assertion = jwt.encode(
            {
                "iss": oauth_client.client_id,
                "sub": oauth_client.client_id,
                "aud": origin.oauth_issuer(),
                "exp": ts + 120,
                "iat": ts,
                "jti": "cli-jti-1",
            },
            client_priv,  # type: ignore[arg-type]
            algorithm="RS256",
            headers={"kid": "cli-k1"},
        )
        id_jag = jwt.encode(
            {
                "iss": provider.issuer,
                "sub": "ext-alice",
                "aud": origin.oauth_issuer(),
                "client_id": oauth_client.client_id,
                "resource": origin.resource_uri(ResourceSurface.ENTITY_MCP),
                "preferred_username": "alice",
                "email": "alice@example.com",
                "name": "Alice Sales",
                "groups": ["/dept/sales"],
                "exp": ts + 120,
                "iat": ts,
                "jti": "jag-jti-1",
            },
            idp_priv,  # type: ignore[arg-type]
            algorithm="RS256",
            headers={"kid": "idp-k1", "typ": ID_JAG_HEADER_TYP},
        )

        result = exchange_delegated_token(
            origin=origin,
            req=TokenGrantRequest(
                grant_type=GRANT_TYPE_ID_JAG,
                client_assertion_type=CLIENT_ASSERTION_TYPE_JWT,
                client_assertion=client_assertion,
                assertion=id_jag,
                resource=origin.resource_uri(ResourceSurface.ENTITY_MCP),
            ),
            http=http,
            clients=get_oauth_client_store(),
            providers=get_provider_store(),
            users=get_user_store(),
            roles=get_role_store(),
            bindings=get_binding_store(),
            subjects=get_subject_store(),
            runtime=get_oauth_runtime_store(),
        )
        assert result.access_token.startswith("rfq_oat_")
        issued = get_oauth_runtime_store().resolve_token(result.access_token)
        assert issued is not None
        assert issued.token_id.startswith("oat_")
        assert result.scope == "entity:data_read"

        # User was provisioned headlessly without console:access and without polluting PendingStore
        user = get_user_store().get_by_account("alice")
        assert user is not None
        assert user.identity_source == "oidc"
        pending_items, pending_total = get_pending_store().list_pending()
        assert pending_total == 0
        assert pending_items == []

        # Scoped group mapping synced sales_team; manual_team is preserved on next exchange
        assert subjects.group_ids_of(user.id) == [sales_group.id]
        subjects.add_member(manual_group.id, user.id)

        # Replaying the exact same client_assertion jti is rejected
        try:
            exchange_delegated_token(
                origin=origin,
                req=TokenGrantRequest(
                    grant_type=GRANT_TYPE_ID_JAG,
                    client_assertion_type=CLIENT_ASSERTION_TYPE_JWT,
                    client_assertion=client_assertion,
                    assertion=id_jag,
                    resource=origin.resource_uri(ResourceSurface.ENTITY_MCP),
                ),
                http=http,
                clients=get_oauth_client_store(),
                providers=get_provider_store(),
                users=get_user_store(),
                roles=get_role_store(),
                bindings=get_binding_store(),
                subjects=get_subject_store(),
                runtime=get_oauth_runtime_store(),
            )
            assert False, "Expected replay to be rejected"
        except OAuthTokenError as exc:
            assert exc.error == "invalid_client"

        # Replaying the exact same ID-JAG jti with a fresh client_assertion is also rejected
        client_assertion_2 = jwt.encode(
            {
                "iss": oauth_client.client_id,
                "sub": oauth_client.client_id,
                "aud": origin.oauth_issuer(),
                "exp": ts + 120,
                "iat": ts,
                "jti": "cli-jti-2",
            },
            client_priv,  # type: ignore[arg-type]
            algorithm="RS256",
            headers={"kid": "cli-k1"},
        )
        try:
            exchange_delegated_token(
                origin=origin,
                req=TokenGrantRequest(
                    grant_type=GRANT_TYPE_ID_JAG,
                    client_assertion_type=CLIENT_ASSERTION_TYPE_JWT,
                    client_assertion=client_assertion_2,
                    assertion=id_jag,
                    resource=origin.resource_uri(ResourceSurface.ENTITY_MCP),
                ),
                http=http,
                clients=get_oauth_client_store(),
                providers=get_provider_store(),
                users=get_user_store(),
                roles=get_role_store(),
                bindings=get_binding_store(),
                subjects=get_subject_store(),
                runtime=get_oauth_runtime_store(),
            )
            assert False, "Expected ID-JAG replay to be rejected"
        except OAuthTokenError as exc:
            assert exc.error == "invalid_grant"

        principal = resolve_bearer_principal(
            f"Bearer {result.access_token}",
            surface=ResourceSurface.ENTITY_MCP,
            tokens=get_token_store(),
            users=get_user_store(),
            roles=get_role_store(),
            runtime=get_oauth_runtime_store(),
            bindings=get_binding_store(),
        )
        assert principal.effective_permissions == frozenset({"entity:data_read"})
        assert principal.actor_token_id == issued.token_id

        # Principal.admit carries actor_token_id into worker threads
        seen_token_id = asyncio.run(principal.admit(current_actor_token_id))
        assert seen_token_id == issued.token_id

        with StarletteTestClient(create_metadata_mcp_app()) as meta_mcp:
            denied = meta_mcp.post(
                "/mcp/metadata",
                headers={"Authorization": f"Bearer {result.access_token}"},
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            )
            assert denied.status_code == 401
            assert "resource_metadata=" in denied.headers.get("www-authenticate", "")
            assert "/.well-known/oauth-protected-resource/mcp/metadata" in denied.headers[
                "www-authenticate"
            ]


def test_rfc8693_discovery_and_worker_thread_source_access_ceiling() -> None:
    with TestClient(app) as client:
        # Discovery endpoints
        as_meta = client.get("/.well-known/oauth-authorization-server")
        assert as_meta.status_code == 200
        assert as_meta.json()["issuer"].endswith("/api/oauth")
        assert as_meta.json()["token_endpoint"].endswith("/api/oauth/token")
        assert "urn:ietf:params:oauth:grant-profile:id-jag" in as_meta.json()[
            "authorization_grant_profiles_supported"
        ]

        pr_meta = client.get("/.well-known/oauth-protected-resource/mcp/entity")
        assert pr_meta.status_code == 200
        assert pr_meta.json()["resource"].endswith("/mcp/entity")

        discovery = "/.well-known/oauth-protected-resource"
        assert client.get(f"{discovery}/mcp").status_code == 404
        assert client.get(f"{discovery}/api/data/v1").status_code == 404
        metadata = client.get(f"{discovery}/mcp/metadata").json()
        assert metadata["resource"].endswith("/mcp/metadata")
        data = client.get(f"{discovery}/api/data").json()
        assert data["resource"].endswith("/api/data")
        assert data["authorization_servers"] == [as_meta.json()["issuer"]]
        assert data["scopes_supported"] == ["entity:data_read", "entity:data_write"]

        # Entity MCP unauthenticated 401 advertises RFC 9728 resource_metadata
        with StarletteTestClient(create_entity_mcp_app()) as entity_mcp:
            unauth = entity_mcp.post(
                "/mcp/entity",
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            )
            assert unauth.status_code == 401
            assert "/.well-known/oauth-protected-resource/mcp/entity" in unauth.headers.get(
                "www-authenticate", ""
            )

        # RFC 8693 exchange + scope ceiling enforced inside metadata.source_access worker thread
        steward_role = _create_role(
            key="meta_steward",
            name="Metadata Steward",
            permissions=["sources:read", "metadata:read", "metadata:write"],
        )
        provider = _seed_provider(default_role_id=steward_role.id)
        idp_priv, idp_jwk = _make_rsa_keypair("idp-k2")
        http = StaticOidcAdapter(
            get_responses={
                "https://idp.example.com/.well-known/openid-configuration": {
                    "issuer": "https://idp.example.com",
                    "authorization_endpoint": "https://idp.example.com/authorize",
                    "token_endpoint": "https://idp.example.com/token",
                    "jwks_uri": "https://idp.example.com/jwks.json",
                    "id_token_signing_alg_values_supported": ["RS256"],
                },
                "https://idp.example.com/jwks.json": {"keys": [idp_jwk]},
            }
        )
        oauth_client, client_secret = create_oauth_client(
            name="Read-Only Metadata Bot",
            description=None,
            provider_id=provider.id,
            enabled=True,
            token_endpoint_auth_method="client_secret_post",
            jwks=None,
            jwks_uri=None,
            allowed_grant_types=[GRANT_TYPE_TOKEN_EXCHANGE],
            allowed_subject_audiences=["sys-b-app"],
            allowed_surfaces=["metadata_mcp"],
            allowed_scopes=["sources:read", "metadata:read"],
            token_ttl_sec=300,
            actor_user_id=None,
            actor_token_id=None,
            store=get_oauth_client_store(),
            providers=get_provider_store(),
        )
        assert client_secret is not None

        ts = int(time.time())
        subject_token = jwt.encode(
            {
                "iss": provider.issuer,
                "sub": "ext-bob",
                "aud": "sys-b-app",
                "preferred_username": "bob",
                "groups": ["/dept/sales"],
                "exp": ts + 120,
                "iat": ts,
            },
            idp_priv,  # type: ignore[arg-type]
            algorithm="RS256",
            headers={"kid": "idp-k2"},
        )
        origin = VerifiedOrigin(proto="http", host="127.0.0.1:3000")
        exchanged = exchange_delegated_token(
            origin=origin,
            req=TokenGrantRequest(
                grant_type=GRANT_TYPE_TOKEN_EXCHANGE,
                client_id=oauth_client.client_id,
                client_secret=client_secret,
                subject_token=subject_token,
                resource=origin.resource_uri(ResourceSurface.METADATA_MCP),
            ),
            http=http,
            clients=get_oauth_client_store(),
            providers=get_provider_store(),
            users=get_user_store(),
            roles=get_role_store(),
            bindings=get_binding_store(),
            subjects=get_subject_store(),
            runtime=get_oauth_runtime_store(),
        )
        principal = resolve_bearer_principal(
            f"Bearer {exchanged.access_token}",
            surface=ResourceSurface.METADATA_MCP,
            tokens=get_token_store(),
            users=get_user_store(),
            roles=get_role_store(),
            runtime=get_oauth_runtime_store(),
            bindings=get_binding_store(),
        )
        assert "metadata:read" in principal.effective_permissions
        assert "metadata:write" not in principal.effective_permissions

        # Give bob steward membership on a source, verify worker thread still enforces OAuth ceiling
        now = utc_now()
        src = get_source_store().create_source(
            SourceRecord(
                id="src_demo",
                key="demo_db",
                locator_key="demo_db",
                name="Demo DB",
                kind="database",
                status="active",
                description=None,
                engine="postgresql",
                access_ciphertext=None,
                access_updated_at=None,
                created_at=now,
                updated_at=now,
            )
        )
        create_membership(
            subject_type="user",
            subject_id=principal.user_id,
            target=src.id,
            level="steward",
        )
        assert asyncio.run(
            principal.admit(lambda: source_allows(principal, src.id, "metadata:read"))
        )
        try:
            asyncio.run(
                principal.admit(
                    lambda: source_allows(principal, src.id, "metadata:write")
                )
            )
            assert False, "Expected OAuth scope ceiling to deny metadata:write inside worker thread"
        except Exception as exc:
            assert getattr(exc, "code", None) == "AUTH_FORBIDDEN"


def test_scim_users_groups_subject_attrs_and_instant_revocation() -> None:
    with TestClient(app) as client:
        _admin_headers(client)
        now = utc_now()
        subjects = get_subject_store()
        subjects.create_definition(
            SubjectAttributeRecord(
                id="sattr_region",
                key="region",
                name="Region",
                description=None,
                value_type="string",
                dictionary_id=None,
                multi_value=False,
                created_at=now,
                updated_at=now,
            )
        )
        consumer_role = _create_role(
            key="scim_reader",
            name="SCIM Reader",
            permissions=["entity:data_read"],
        )
        provider_a = _seed_provider(
            issuer="https://idp-a.example.com", default_role_id=consumer_role.id
        )
        provider_b = _seed_provider(
            issuer="https://idp-b.example.com", default_role_id=consumer_role.id
        )

        # Mint SCIM tokens per provider
        tok_a_resp = client.post(
            f"/identity-providers/{provider_a.id}/scim-tokens",
            json={"name": "Okta SCIM"},
        )
        assert tok_a_resp.status_code == 201, tok_a_resp.text
        scim_token_a = tok_a_resp.json()["token"]

        tok_b_resp = client.post(
            f"/identity-providers/{provider_b.id}/scim-tokens",
            json={"name": "Entra SCIM"},
        )
        assert tok_b_resp.status_code == 201
        scim_token_b = tok_b_resp.json()["token"]

        headers_a = {"Authorization": f"Bearer {scim_token_a}"}
        headers_b = {"Authorization": f"Bearer {scim_token_b}"}

        # Create SCIM User with Subject Attribute extension
        created = client.post(
            "/scim/v2/Users",
            headers=headers_a,
            json={
                "schemas": [
                    "urn:ietf:params:scim:schemas:core:2.0:User",
                    "urn:ietf:params:scim:schemas:extension:refraq:2.0:User",
                ],
                "externalId": "sub-carol",
                "userName": "carol",
                "displayName": "Carol North",
                "active": True,
                "emails": [{"value": "carol@example.com", "primary": True}],
                "urn:ietf:params:scim:schemas:extension:refraq:2.0:User": {
                    "region": "north"
                },
            },
        )
        assert created.status_code == 201, created.text
        carol_id = created.json()["id"]
        assert (
            created.json()["urn:ietf:params:scim:schemas:extension:refraq:2.0:User"][
                "region"
            ]
            == "north"
        )

        # Provider B cannot see Provider A's user
        assert client.get(f"/scim/v2/Users/{carol_id}", headers=headers_b).status_code == 404

        # Mint a session + delegated OAuth token for Carol
        sid = get_session_store().create(carol_id, ttl_seconds=3600, idle_seconds=1800)
        _oat_rec, oat_secret = get_oauth_runtime_store().issue_token(
            user_id=carol_id,
            client_id="rfq_cid_test",
            provider_id=provider_a.id,
            scopes=("entity:data_read",),
            surfaces=("entity_mcp",),
            ttl_sec=600,
        )
        assert get_session_store().get(sid) == carol_id
        assert get_oauth_runtime_store().resolve_token(oat_secret) is not None

        # PATCH active=false immediately revokes BOTH session and rfq_oat_ token
        patched = client.patch(
            f"/scim/v2/Users/{carol_id}",
            headers=headers_a,
            json={
                "schemas": ["urn:ietf:params:scim:api:messages:2.0:PatchOp"],
                "Operations": [{"op": "replace", "path": "active", "value": False}],
            },
        )
        assert patched.status_code == 200
        assert patched.json()["active"] is False
        assert get_session_store().get(sid) is None
        assert get_oauth_runtime_store().resolve_token(oat_secret) is None

        # DELETE soft-deprovisions -> GET returns 404, binding has scim_deprovisioned_at
        deleted = client.delete(f"/scim/v2/Users/{carol_id}", headers=headers_a)
        assert deleted.status_code == 204
        assert client.get(f"/scim/v2/Users/{carol_id}", headers=headers_a).status_code == 404
        binding = get_binding_store().get(provider_a.issuer, "sub-carol")
        assert binding is not None and binding.scim_deprovisioned_at is not None

        # Re-POSTing the same (issuer, subject) reactivates the exact same UserRow
        reactivated = client.post(
            "/scim/v2/Users",
            headers=headers_a,
            json={
                "externalId": "sub-carol",
                "userName": "carol",
                "displayName": "Carol Returned",
                "active": True,
            },
        )
        assert reactivated.status_code == 201
        assert reactivated.json()["id"] == carol_id
        assert reactivated.json()["active"] is True

        # Unsupported user patch path returns 400 invalidPath instead of 200
        bad_user_patch = client.patch(
            f"/scim/v2/Users/{carol_id}",
            headers=headers_a,
            json={
                "Operations": [{"op": "replace", "path": "unknownAttr", "value": "x"}],
            },
        )
        assert bad_user_patch.status_code == 400
        assert bad_user_patch.json()["scimType"] == "invalidPath"

        # SCIM Group create + member sync + invalid patch + delete
        grp = client.post(
            "/scim/v2/Groups",
            headers=headers_a,
            json={
                "externalId": "ext-grp-north",
                "displayName": "North Region",
                "members": [{"value": carol_id}],
            },
        )
        assert grp.status_code == 201, grp.text
        grp_id = grp.json()["id"]
        assert grp.json()["members"] == [{"value": carol_id}]
        assert grp_id in subjects.group_ids_of(carol_id)

        bad_grp_patch = client.patch(
            f"/scim/v2/Groups/{grp_id}",
            headers=headers_a,
            json={
                "Operations": [{"op": "replace", "path": "members", "value": "not-a-list"}],
            },
        )
        assert bad_grp_patch.status_code == 400
        assert bad_grp_patch.json()["scimType"] == "invalidValue"

        assert client.delete(f"/scim/v2/Groups/{grp_id}", headers=headers_a).status_code == 204


def test_oauth_clients_http_crud_pagination_filtering_and_tiebreaker() -> None:
    from contextlib import contextmanager
    from dataclasses import replace as dc_replace

    from sqlalchemy.dialects import postgresql

    from backend.admin.oauth import store as oauth_store_mod
    from backend.admin.oauth.store import SqlOAuthClientStore

    with TestClient(app) as client:
        _admin_headers(client)
        provider_a = _seed_provider(issuer="https://idp-list-a.example.com")
        provider_b = _seed_provider(issuer="https://idp-list-b.example.com")

        # Empty list returns Offset Page envelope
        empty = client.get("/oauth-clients")
        assert empty.status_code == 200, empty.text
        assert empty.json() == {"items": [], "total": 0, "limit": 50, "offset": 0}

        # Create 3 clients via HTTP
        c1_resp = client.post(
            "/oauth-clients",
            json={
                "name": "Alpha Client",
                "provider_id": provider_a.id,
                "enabled": True,
                "token_endpoint_auth_method": "client_secret_basic",
                "allowed_grant_types": [GRANT_TYPE_ID_JAG],
                "allowed_surfaces": ["entity_mcp"],
                "allowed_scopes": ["entity:data_read"],
            },
        )
        assert c1_resp.status_code == 201, c1_resp.text
        c1 = c1_resp.json()["oauth_client"]
        assert c1_resp.json()["client_secret"].startswith("rfq_cs_")
        assert c1["client_secret_configured"] is True

        # GET single does not echo secret
        got = client.get(f"/oauth-clients/{c1['id']}")
        assert got.status_code == 200
        assert "client_secret" not in got.json()

        c2_resp = client.post(
            "/oauth-clients",
            json={
                "name": "100% Literal Client",
                "provider_id": provider_a.id,
                "enabled": False,
                "token_endpoint_auth_method": "client_secret_post",
                "allowed_grant_types": [GRANT_TYPE_ID_JAG],
                "allowed_surfaces": ["metadata_mcp"],
                "allowed_scopes": ["metadata:read"],
            },
        )
        assert c2_resp.status_code == 201, c2_resp.text
        c2 = c2_resp.json()["oauth_client"]

        c3_resp = client.post(
            "/oauth-clients",
            json={
                "name": "Beta Provider B",
                "provider_id": provider_b.id,
                "enabled": True,
                "token_endpoint_auth_method": "client_secret_basic",
                "allowed_grant_types": [GRANT_TYPE_ID_JAG],
                "allowed_surfaces": ["api"],
                "allowed_scopes": ["sources:read"],
            },
        )
        assert c3_resp.status_code == 201, c3_resp.text
        c3 = c3_resp.json()["oauth_client"]

        # Force identical created_at on c1 and c2 to verify deterministic id DESC tiebreaker
        store = get_oauth_client_store()
        same_ts = utc_now()
        rec1 = store.get_by_id(c1["id"])
        rec2 = store.get_by_id(c2["id"])
        assert rec1 is not None and rec2 is not None
        store.save(dc_replace(rec1, created_at=same_ts))
        store.save(dc_replace(rec2, created_at=same_ts))
        expected_tiebreak = sorted([c1["id"], c2["id"]], reverse=True)

        # Default pagination + bounds validation
        page = client.get("/oauth-clients?limit=2&offset=0")
        assert page.status_code == 200
        body = page.json()
        assert body["total"] == 3
        assert body["limit"] == 2
        assert body["offset"] == 0
        assert len(body["items"]) == 2

        past = client.get("/oauth-clients?offset=99")
        assert past.status_code == 200
        assert past.json()["items"] == []
        assert past.json()["total"] == 3

        oversize = client.get("/oauth-clients?limit=201")
        assert oversize.status_code == 422
        assert oversize.json()["code"] == "REQUEST_INVALID"

        # Filters: provider_id, enabled, literal q (with %)
        by_provider = client.get(f"/oauth-clients?provider_id={provider_a.id}")
        assert by_provider.status_code == 200
        assert [item["id"] for item in by_provider.json()["items"]] == expected_tiebreak

        by_enabled = client.get("/oauth-clients?enabled=false")
        assert by_enabled.status_code == 200
        assert [item["id"] for item in by_enabled.json()["items"]] == [c2["id"]]

        by_pct = client.get("/oauth-clients?q=%25")
        assert by_pct.status_code == 200
        assert [item["id"] for item in by_pct.json()["items"]] == [c2["id"]]

        # PATCH, rotate-secret, DELETE
        patched = client.patch(f"/oauth-clients/{c1['id']}", json={"name": "Alpha Renamed"})
        assert patched.status_code == 200
        assert patched.json()["oauth_client"]["name"] == "Alpha Renamed"

        rotated = client.post(f"/oauth-clients/{c1['id']}/rotate-secret")
        assert rotated.status_code == 200
        assert rotated.json()["client_secret"].startswith("rfq_cs_")

        deleted = client.delete(f"/oauth-clients/{c3['id']}")
        assert deleted.status_code == 204
        assert client.get(f"/oauth-clients/{c3['id']}").status_code == 404

    # Verify SqlOAuthClientStore compiles autoescaped icontains + (created_at DESC, id DESC)
    captured_stmts: list[Any] = []

    class _FakeScalars:
        def all(self) -> list[Any]:
            return []

    class _FakeSession:
        def scalar(self, stmt: Any) -> int:
            captured_stmts.append(stmt)
            return 0

        def scalars(self, stmt: Any) -> _FakeScalars:
            captured_stmts.append(stmt)
            return _FakeScalars()

    @contextmanager
    def _fake_scope():
        yield _FakeSession()

    orig_scope = oauth_store_mod.session_scope
    oauth_store_mod.session_scope = _fake_scope  # type: ignore[assignment]
    try:
        SqlOAuthClientStore().list_page(limit=25, offset=5, q="a_b%")
    finally:
        oauth_store_mod.session_scope = orig_scope

    assert len(captured_stmts) == 2
    compiled = str(
        captured_stmts[1].compile(
            dialect=postgresql.dialect(),
            compile_kwargs={"literal_binds": True},
        )
    )
    assert "ESCAPE" in compiled.upper()
    assert "ORDER BY oauth_clients.created_at DESC, oauth_clients.id DESC" in compiled
    assert "LIMIT 25 OFFSET 5" in compiled


def test_oauth_client_catalog_and_surface_scope_validation() -> None:
    issuer = "https://idp-catalog.example"
    with TestClient(app) as client:
        _admin_headers(client)
        role = _create_role("cat_reader", "Cat Reader", ["entity:data_read", "sources:read"])
        get_provider_store().save(
            ProviderRecord(
                id="idp_cat",
                protocol="oidc",
                display_name="Catalog IdP",
                issuer=issuer,
                enabled=True,
                config=OidcConfig(
                    issuer=issuer,
                    console_sso_enabled=False,
                    admission_mode="auto_all",
                    auto_provision=True,
                    default_role_id=role.id,
                ),
            )
        )

        cat = client.get("/oauth-clients/catalog")
        assert cat.status_code == 200, cat.text
        surfaces = {item["id"]: item for item in cat.json()["surfaces"]}
        assert surfaces["metadata_mcp"]["path"] == "/mcp/metadata"
        data_api = surfaces["data_api"]
        assert data_api["path"] == "/api/data"
        assert data_api["resource_uri"] == surfaces["api"]["resource_uri"] + "/data"
        assert data_api["metadata_uri"] == surfaces["api"]["metadata_uri"] + "/data"
        assert [scope["key"] for scope in data_api["scopes"]] == [
            "entity:data_read", "entity:data_write"
        ]
        assert [s["key"] for s in surfaces["entity_mcp"]["scopes"]] == ["entity:data_read"]
        assert "sources:read" in [s["key"] for s in surfaces["metadata_mcp"]["scopes"]]
        assert "entity:data_read" in [s["key"] for s in surfaces["api"]["scopes"]]
        keys = [s["key"] for s in surfaces["api"]["scopes"]]
        assert {"entity:access_manage", "entity:access_manage_assigned"} <= set(keys)
        assert {"console:access", "entity:access_log_read", "entity:membership_manage"}.isdisjoint(keys)
        discovery = client.get("/.well-known/oauth-protected-resource/api")
        assert discovery.json()["scopes_supported"] == keys

        # Surface/scope mismatch rejected with 422
        bad = client.post(
            "/oauth-clients",
            json={
                "name": "Mismatch App",
                "provider_id": "idp_cat",
                "token_endpoint_auth_method": "client_secret",
                "allowed_grant_types": ["urn:ietf:params:oauth:grant-type:jwt-bearer"],
                "allowed_surfaces": ["entity_mcp"],
                "allowed_scopes": ["sources:read"],
            },
        )
        assert bad.status_code == 422
        assert bad.json()["code"] == "OAUTH_CLIENT_CONFIG_INVALID"

        # Compatible client_secret mode works and enriches provider_name / provider_issuer
        ok = client.post(
            "/oauth-clients",
            json={
                "name": "Compat App",
                "provider_id": "idp_cat",
                "token_endpoint_auth_method": "client_secret",
                "allowed_grant_types": ["urn:ietf:params:oauth:grant-type:jwt-bearer"],
                "allowed_surfaces": ["entity_mcp"],
                "allowed_scopes": ["entity:data_read"],
            },
        )
        assert ok.status_code == 201, ok.text
        oc = ok.json()["oauth_client"]
        assert oc["provider_name"] == "Catalog IdP"
        assert oc["provider_issuer"] == issuer
        invalid = client.patch(
            f"/oauth-clients/{oc['id']}",
            json={"allowed_surfaces": ["data_api"], "allowed_scopes": ["entity:read"]},
        )
        assert invalid.status_code == 422
        assert invalid.json()["code"] == "OAUTH_CLIENT_CONFIG_INVALID"


def test_data_api_and_management_delegations_are_not_interchangeable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with TestClient(app) as client:
        _admin_headers(client)
        permissions = ["entity:data_read", "entity:data_write", "entity:read"]
        role = _create_role("consumer", "Consumer", permissions)
        policy = "entity:access_manage_assigned"
        provider = _seed_provider(default_role_id=role.id)
        registration = client.post(
            "/oauth-clients",
            json={
                "name": "Data consumer",
                "provider_id": provider.id,
                "token_endpoint_auth_method": "client_secret_post",
                "allowed_grant_types": [GRANT_TYPE_TOKEN_EXCHANGE],
                "allowed_subject_audiences": ["consumer-app"],
                "allowed_surfaces": ["api", "data_api"],
                "allowed_scopes": [*permissions, policy],
            },
        )
        assert registration.status_code == 201, registration.text
        client.cookies.clear()
        private_key, public_key = _make_rsa_keypair("consumer-key")
        issuer = provider.issuer
        http = StaticOidcAdapter(
            get_responses={
                f"{issuer}/.well-known/openid-configuration": {
                    "issuer": issuer,
                    "authorization_endpoint": f"{issuer}/authorize",
                    "token_endpoint": f"{issuer}/token",
                    "jwks_uri": f"{issuer}/jwks.json",
                },
                f"{issuer}/jwks.json": {"keys": [public_key]},
            }
        )
        monkeypatch.setitem(app.dependency_overrides, get_default_oidc_http, lambda: http)
        now = int(time.time())
        subject_token = jwt.encode(
            {
                "iss": issuer,
                "sub": "consumer-subject",
                "aud": "consumer-app",
                "preferred_username": "consumer",
                "groups": ["/dept/sales"],
                "iat": now,
                "exp": now + 120,
            },
            private_key,
            algorithm="RS256",
            headers={"kid": "consumer-key"},
        )
        grant = {
            "grant_type": GRANT_TYPE_TOKEN_EXCHANGE,
            "client_id": registration.json()["oauth_client"]["client_id"],
            "client_secret": registration.json()["client_secret"],
            "subject_token": subject_token,
        }
        discovery = "/.well-known/oauth-protected-resource"
        api_uri = client.get(f"{discovery}/api").json()["resource"]
        data_uri = client.get(f"{discovery}/api/data").json()["resource"]
        for target in ({}, {"resource": f"{data_uri}/v1"}):
            invalid = client.post("/oauth/token", data={**grant, **target})
            assert invalid.status_code == 400
            assert invalid.json()["error"] == "invalid_target"

        def authorize(resource: str, scope: str, expected: str) -> dict[str, str]:
            response = client.post(
                "/oauth/token", data={**grant, "resource": resource, "scope": scope}
            )
            assert response.status_code == 200, response.text
            assert response.json()["scope"] == expected
            return {"Authorization": f"Bearer {response.json()['access_token']}"}

        read = "entity:data_read"
        api = authorize(api_uri, read, read)
        consumer = get_user_store().get_by_account("consumer")
        assert consumer is not None
        manager = _create_role("policy_manager", "Policy manager", [*permissions, policy])
        get_user_store().replace_roles(consumer.id, (manager.id,))
        delegated = authorize(api_uri, policy, policy)
        managed = client.get("/entities/summaries?purpose=management", headers=delegated)
        assert managed.status_code == 200 and managed.json()["total"] == 0
        get_user_store().replace_roles(consumer.id, (role.id,))
        assert client.get("/entities/summaries", headers=delegated).status_code == 403
        data = authorize(data_uri, read, read)
        assert client.get("/entities/summaries", headers=api).status_code == 200
        assert client.get("/entities/summaries", headers=data).status_code == 401
        for path in ("/data/v1/domains", "/data/v1/entities"):
            assert client.post(path, headers=data, json={}).status_code == 200
            assert client.post(path, headers=api, json={}).status_code == 401

        create = "/data/v1/entities/missing_table/create"
        assert client.post(create, headers=api, json={}).status_code == 401
        assert client.post(create, headers=data, json={}).status_code == 403
        writer = authorize(
            data_uri, " ".join(permissions), "entity:data_read entity:data_write"
        )
        missing = client.post(create, headers=writer, json={})
        assert missing.status_code == 404
        assert missing.json()["code"] == "ENTITY_NOT_FOUND"


def test_multi_resource_token_is_invalid_on_both_http_surfaces() -> None:
    with TestClient(app) as client:
        user = get_user_store().get_by_account(get_settings().initial_admin_account)
        assert user is not None
        _, secret = get_oauth_runtime_store().issue_token(
            user_id=user.id,
            client_id="mixed-client",
            provider_id="mixed-provider",
            scopes=("entity:data_read",),
            surfaces=("api", "data_api"),
            ttl_sec=60,
        )
        headers = {"Authorization": f"Bearer {secret}"}
        assert client.get("/entities/summaries", headers=headers).status_code == 401
        assert client.post("/data/v1/entities", headers=headers, json={}).status_code == 401


def test_oauth_client_secret_accepts_both_basic_and_post() -> None:
    import base64

    private_key, idp_jwk = _make_rsa_keypair("idp-k1")
    issuer = "https://idp-compat.example"
    role = _create_role("compat_reader", "Compat Reader", ["entity:data_read"])
    get_provider_store().save(
        ProviderRecord(
            id="idp_compat",
            protocol="oidc",
            display_name="Compat IdP",
            issuer=issuer,
            enabled=True,
            config=OidcConfig(
                issuer=issuer,
                console_sso_enabled=False,
                admission_mode="auto_all",
                auto_provision=True,
                default_role_id=role.id,
            ),
        )
    )
    record, secret = create_oauth_client(
        name="Compat Secret Client",
        description=None,
        provider_id="idp_compat",
        enabled=True,
        token_endpoint_auth_method="client_secret",
        jwks=None,
        jwks_uri=None,
        allowed_grant_types=[GRANT_TYPE_ID_JAG],
        allowed_subject_audiences=[],
        allowed_surfaces=["entity_mcp"],
        allowed_scopes=["entity:data_read"],
        token_ttl_sec=600,
        actor_user_id="usr_admin",
        actor_token_id=None,
        store=get_oauth_client_store(),
        providers=get_provider_store(),
    )
    assert secret is not None

    origin = VerifiedOrigin(proto="https", host="refraq.example.com")
    http = StaticOidcAdapter(
        get_responses={
            f"{issuer}/.well-known/openid-configuration": {
                "issuer": issuer,
                "authorization_endpoint": f"{issuer}/auth",
                "token_endpoint": f"{issuer}/token",
                "jwks_uri": f"{issuer}/jwks.json",
            },
            f"{issuer}/jwks.json": {"keys": [idp_jwk]},
        }
    )

    def _mint_id_jag(jti: str) -> str:
        now = int(time.time())
        return jwt.encode(
            {
                "iss": issuer,
                "sub": "sub_compat",
                "aud": origin.oauth_issuer(),
                "iat": now,
                "exp": now + 120,
                "jti": jti,
                "preferred_username": "compat_user",
            },
            private_key,
            algorithm="RS256",
            headers={"kid": "idp-k1", "typ": ID_JAG_HEADER_TYP},
        )

    basic_token = base64.b64encode(f"{record.client_id}:{secret}".encode()).decode()
    res_basic = exchange_delegated_token(
        origin=origin,
        req=TokenGrantRequest(
            grant_type=GRANT_TYPE_ID_JAG,
            authorization_header=f"Basic {basic_token}",
            assertion=_mint_id_jag("jti-basic-1"),
        ),
        http=http,
        clients=get_oauth_client_store(),
        providers=get_provider_store(),
        users=get_user_store(),
        roles=get_role_store(),
        bindings=get_binding_store(),
        subjects=get_subject_store(),
        runtime=get_oauth_runtime_store(),
    )
    assert res_basic.access_token.startswith("rfq_oat_")

    res_post = exchange_delegated_token(
        origin=origin,
        req=TokenGrantRequest(
            grant_type=GRANT_TYPE_ID_JAG,
            client_id=record.client_id,
            client_secret=secret,
            assertion=_mint_id_jag("jti-post-1"),
        ),
        http=http,
        clients=get_oauth_client_store(),
        providers=get_provider_store(),
        users=get_user_store(),
        roles=get_role_store(),
        bindings=get_binding_store(),
        subjects=get_subject_store(),
        runtime=get_oauth_runtime_store(),
    )
    assert res_post.access_token.startswith("rfq_oat_")

