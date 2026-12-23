"use client";

import {
  Badge,
  Box,
  Button,
  Checkbox,
  Code,
  Group,
  Paper,
  SegmentedControl,
  SimpleGrid,
  Stack,
  Text,
} from "@mantine/core";
import { useCan, useNotification, useTranslate } from "@refinedev/core";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { DisplayField } from "@/components/display/DisplayField";
import { StatusBadge } from "@/components/display/StatusBadge";
import { presentOAuthClientEnabled } from "@/components/display/statusTone";
import { Callout } from "@/components/feedback/Callout";
import { ConfirmActionModal } from "@/components/feedback/ConfirmActionModal";
import { presentProblemNotification } from "@/components/feedback/presentProblemNotification";
import { presentSaveFailure } from "@/components/feedback/presentSaveFailure";
import { FormSection } from "@/components/form/FormSection";
import { JsonField } from "@/components/form/JsonField";
import { MultiSelectField } from "@/components/form/MultiSelectField";
import { NumberField } from "@/components/form/NumberField";
import { SegmentedField } from "@/components/form/SegmentedField";
import { SelectField } from "@/components/form/SelectField";
import { SwitchField } from "@/components/form/SwitchField";
import { TagsField } from "@/components/form/TagsField";
import { TextareaField } from "@/components/form/TextareaField";
import { TextField } from "@/components/form/TextField";
import { useConsoleForm } from "@/components/form/useConsoleForm";
import { ChevronDownIcon, ChevronUpIcon } from "@/components/icons";
import { HeaderAction, HeaderActions } from "@/components/layout/HeaderActions";
import { PageChrome } from "@/components/layout/PageChrome";
import { ConsoleLink } from "@/components/navigation/ConsoleLink";
import { suppressLeaveGuard } from "@/components/navigation/leaveGuard";
import { useConsoleNavigation } from "@/components/navigation/useConsoleNavigation";
import { ModuleAction, ModuleId } from "@/features/console/module-identity";
import { listIdentityProviders } from "@/features/identity/identity-providers/api";
import type { IdentityProvider } from "@/features/identity/identity-providers/types";
import {
  createOAuthClient,
  deleteOAuthClient,
  getOAuthClient,
  getOAuthDelegationCatalog,
  patchOAuthClient,
  rotateOAuthClientSecret,
} from "@/features/identity/oauth-clients/api";
import {
  CopyableValue,
  OneTimeCredentialModal,
} from "@/features/identity/oauth-clients/CopyableValue";
import type {
  OAuthAuthMethod,
  OAuthCatalogSurface,
  OAuthClient,
  OAuthClientWrite,
  OAuthDelegationCatalog,
} from "@/features/identity/oauth-clients/types";
import { useConfirmAction } from "@/hooks/useConfirmAction";
import { useShowInstant } from "@/hooks/useFormatInstant";
import { ApiError } from "@/lib/api";
import { ENTITY_MCP_PUBLIC_PATH, METADATA_MCP_PUBLIC_PATH } from "@/lib/mcp-paths";

const FORM_ID = "oauth-client-record-form";
const LIST_HREF = "/console/oauth-clients";
const GRANT_TOKEN_EXCHANGE = "urn:ietf:params:oauth:grant-type:token-exchange";
const GRANT_ID_JAG = "urn:ietf:params:oauth:grant-type:jwt-bearer";
const MIN_TOKEN_TTL_SEC = 60;
const MAX_TOKEN_TTL_SEC = 3600;
const INLINE_SCOPE_LIMIT = 6;

const FALLBACK_SURFACES: readonly OAuthCatalogSurface[] = [
  { id: "entity_mcp", path: ENTITY_MCP_PUBLIC_PATH, resource_uri: null, metadata_uri: null, scopes: [] },
  { id: "metadata_mcp", path: METADATA_MCP_PUBLIC_PATH, resource_uri: null, metadata_uri: null, scopes: [] },
  { id: "api", path: "/api", resource_uri: null, metadata_uri: null, scopes: [] },
  { id: "data_api", path: "/api/data", resource_uri: null, metadata_uri: null, scopes: [] },
];

type AuthCategory = "secret" | "private_key_jwt";
type JwksMode = "jwks_uri" | "jwks";

type FormValues = {
  name: string;
  description: string;
  provider_id: string;
  enabled: boolean;
  allowed_surfaces: string[];
  allowed_scopes: string[];
  allowed_grant_types: string[];
  allowed_subject_audiences: string[];
  auth_category: AuthCategory;
  token_endpoint_auth_method: OAuthAuthMethod;
  jwks_mode: JwksMode;
  jwks_uri: string;
  jwks: Record<string, unknown> | null;
  token_ttl_sec: number | "";
};

type RevealedSecret = {
  clientId: string;
  secret: string;
  navigateToId?: string;
};

type Props =
  | { mode: "create"; initialProviderId?: string }
  | { mode: "show" | "edit"; clientId: string };

function clientToFormValues(c: OAuthClient): FormValues {
  const isPrivateKey = c.token_endpoint_auth_method === "private_key_jwt";
  return {
    name: c.name,
    description: c.description ?? "",
    provider_id: c.provider_id,
    enabled: c.enabled,
    allowed_surfaces: c.allowed_surfaces,
    allowed_scopes: c.allowed_scopes,
    allowed_grant_types: c.allowed_grant_types,
    allowed_subject_audiences: c.allowed_subject_audiences,
    auth_category: isPrivateKey ? "private_key_jwt" : "secret",
    token_endpoint_auth_method: c.token_endpoint_auth_method,
    jwks_mode: c.jwks ? "jwks" : "jwks_uri",
    jwks_uri: c.jwks_uri ?? "",
    jwks: c.jwks ?? null,
    token_ttl_sec: c.token_ttl_sec ?? "",
  };
}

function validateOAuthForm(
  values: FormValues,
  isCreate: boolean,
  t: (key: string) => string,
) {
  const errors: Partial<Record<keyof FormValues, string>> = {};
  if (!values.name.trim()) {
    errors.name = t("common.required");
  }
  if (isCreate && !values.provider_id) {
    errors.provider_id = t("common.required");
  }
  if (values.allowed_surfaces.length === 0) {
    errors.allowed_surfaces = t("oauthClients.validation.surfaceRequired");
  }
  if (values.allowed_scopes.length === 0) {
    errors.allowed_scopes = t("oauthClients.validation.scopeRequired");
  }
  if (values.allowed_grant_types.length === 0) {
    errors.allowed_grant_types = t("oauthClients.validation.grantRequired");
  }
  if (
    values.allowed_grant_types.includes(GRANT_TOKEN_EXCHANGE) &&
    values.allowed_subject_audiences.length === 0
  ) {
    errors.allowed_subject_audiences = t(
      "oauthClients.validation.audienceRequired",
    );
  }
  if (values.auth_category === "private_key_jwt") {
    if (values.jwks_mode === "jwks_uri" && !values.jwks_uri.trim()) {
      errors.jwks_uri = t("common.required");
    }
    if (values.jwks_mode === "jwks" && !values.jwks) {
      errors.jwks = t("common.required");
    }
  }
  if (values.token_ttl_sec !== "") {
    const ttl = Number(values.token_ttl_sec);
    if (!Number.isInteger(ttl) || ttl < MIN_TOKEN_TTL_SEC || ttl > MAX_TOKEN_TTL_SEC) {
      errors.token_ttl_sec = t("oauthClients.validation.ttlRange");
    }
  }
  return errors;
}

function buildWritePayload(values: FormValues, isCreate: boolean): OAuthClientWrite {
  const authMethod: OAuthAuthMethod =
    values.auth_category === "private_key_jwt"
      ? "private_key_jwt"
      : values.token_endpoint_auth_method;

  const payload: OAuthClientWrite = {
    name: values.name.trim(),
    description: values.description.trim() || null,
    enabled: values.enabled,
    allowed_surfaces: values.allowed_surfaces,
    allowed_scopes: values.allowed_scopes,
    allowed_grant_types: values.allowed_grant_types,
    allowed_subject_audiences: values.allowed_grant_types.includes(
      GRANT_TOKEN_EXCHANGE,
    )
      ? values.allowed_subject_audiences
      : [],
    token_endpoint_auth_method: authMethod,
    jwks_uri:
      authMethod === "private_key_jwt" && values.jwks_mode === "jwks_uri"
        ? values.jwks_uri.trim() || null
        : null,
    jwks:
      authMethod === "private_key_jwt" && values.jwks_mode === "jwks"
        ? values.jwks
        : null,
    token_ttl_sec:
      values.token_ttl_sec === "" ? null : Number(values.token_ttl_sec),
  };
  if (isCreate) {
    payload.provider_id = values.provider_id;
  }
  return payload;
}

function useOAuthCatalogAndProviders() {
  const t = useTranslate();
  const [catalog, setCatalog] = useState<OAuthDelegationCatalog | null>(null);
  const [providers, setProviders] = useState<IdentityProvider[]>([]);
  const [loadError, setLoadError] = useState(false);
  const [ready, setReady] = useState(false);

  useEffect(() => {
    let active = true;
    Promise.all([
      getOAuthDelegationCatalog(),
      listIdentityProviders({ limit: 200, offset: 0 }),
    ])
      .then(([cat, prov]) => {
        if (!active) return;
        setCatalog(cat);
        setProviders(prov.items);
        setLoadError(false);
        setReady(true);
      })
      .catch((err) => {
        if (!active) return;
        setLoadError(true);
        setReady(true);
        presentProblemNotification(t, err);
      });
    return () => {
      active = false;
    };
  }, [t]);

  return { catalog, providers, loadError, ready };
}

export function OAuthClientRecord(props: Props) {
  if (props.mode === "create") {
    return <OAuthClientCreate initialProviderId={props.initialProviderId} />;
  }
  return <OAuthClientExisting mode={props.mode} clientId={props.clientId} />;
}

function OAuthClientCreate({
  initialProviderId,
}: {
  initialProviderId?: string;
}) {
  const t = useTranslate();
  const { open } = useNotification();
  const nav = useConsoleNavigation();
  const { catalog, providers, loadError, ready } =
    useOAuthCatalogAndProviders();
  const [revealed, setRevealed] = useState<RevealedSecret | null>(null);

  const form = useConsoleForm<FormValues>({
    initialValues: {
      name: "",
      description: "",
      provider_id: initialProviderId ?? "",
      enabled: true,
      allowed_surfaces: ["entity_mcp"],
      allowed_scopes: [],
      allowed_grant_types: [GRANT_TOKEN_EXCHANGE],
      allowed_subject_audiences: [],
      auth_category: "secret",
      token_endpoint_auth_method: "client_secret",
      jwks_mode: "jwks_uri",
      jwks_uri: "",
      jwks: null,
      token_ttl_sec: "",
    },
    validate: (values) => validateOAuthForm(values, true, t),
  });

  useEffect(() => {
    if (
      ready &&
      !form.values.provider_id &&
      providers.length === 1 &&
      providers[0]
    ) {
      form.setFieldValue("provider_id", providers[0].id);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ready, providers]);

  useEffect(() => {
    if (!catalog) return;
    if (form.values.allowed_scopes.length > 0 || form.isDirty("allowed_scopes")) {
      return;
    }
    const entitySurface = catalog.surfaces.find((s) => s.id === "entity_mcp");
    const defaultScope = entitySurface?.scopes[0]?.key;
    if (defaultScope && form.values.allowed_surfaces.includes("entity_mcp")) {
      form.setFieldValue("allowed_scopes", [defaultScope]);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [catalog]);

  return (
    <PageChrome
      title={t("oauthClients.createTitle")}
      actions={
        <HeaderActions
          standard={
            <>
              <Button
                component={ConsoleLink}
                href={LIST_HREF}
                variant="default"
                size="sm"
              >
                {t("common.cancel")}
              </Button>
              <HeaderAction primary>
                <Button
                  type="submit"
                  form={FORM_ID}
                  size="sm"
                  loading={form.submitting}
                  disabled={ready && (loadError || providers.length === 0)}
                >
                  {t("oauthClients.createSubmit")}
                </Button>
              </HeaderAction>
            </>
          }
        />
      }
    >
      {ready && !loadError && providers.length === 0 ? (
        <Callout tone="notice" title={t("oauthClients.noProvidersTitle")}>
          <Stack gap="xs">
            <Text size="sm">{t("oauthClients.noProvidersHint")}</Text>
            <Group>
              <Button
                component={ConsoleLink}
                href="/console/identity-providers/new"
                size="xs"
              >
                {t("identityProviders.create")}
              </Button>
            </Group>
          </Stack>
        </Callout>
      ) : null}

      <form
        id={FORM_ID}
        noValidate
        onSubmit={form.onSubmit((values) => {
          void createOAuthClient(buildWritePayload(values, true))
            .then((res) => {
              form.markSaved();
              suppressLeaveGuard();
              open?.({ type: "success", message: t("oauthClients.created") });
              if (res.client_secret) {
                setRevealed({
                  clientId: res.oauth_client.client_id,
                  secret: res.client_secret,
                  navigateToId: res.oauth_client.id,
                });
              } else {
                nav.push(`${LIST_HREF}/${res.oauth_client.id}/edit`);
              }
            })
            .catch((err: unknown) => {
              presentSaveFailure(t, err, form.applyApiError);
            });
        })}
      >
        <OAuthClientFields
          form={form}
          editable
          isCreate
          client={null}
          catalog={catalog}
          providers={providers}
        />
      </form>

      <OneTimeCredentialModal
        opened={revealed !== null}
        title={t("oauthClients.secretOnceTitle")}
        warning={t("oauthClients.secretOnceWarning")}
        hint={t("oauthClients.secretOnceHint")}
        fields={
          revealed
            ? [
                {
                  label: t("oauthClients.fields.clientId"),
                  value: revealed.clientId,
                },
                {
                  label: t("oauthClients.fields.clientSecret"),
                  value: revealed.secret,
                  isSecret: true,
                },
                ...(catalog?.token_endpoint
                  ? [
                      {
                        label: t("oauthClients.integrationGuide.tokenEndpoint"),
                        value: catalog.token_endpoint,
                      },
                    ]
                  : []),
              ]
            : []
        }
        doneLabel={t("actions.done")}
        onClose={() => {
          const targetId = revealed?.navigateToId;
          setRevealed(null);
          if (targetId) {
            nav.push(`${LIST_HREF}/${targetId}/edit`);
          }
        }}
      />
    </PageChrome>
  );
}

function OAuthClientExisting({
  mode,
  clientId,
}: {
  mode: "show" | "edit";
  clientId: string;
}) {
  const t = useTranslate();
  const { open } = useNotification();
  const nav = useConsoleNavigation();
  const { catalog, providers } = useOAuthCatalogAndProviders();
  const { data: canEdit } = useCan({
    resource: ModuleId.oauthClients,
    action: ModuleAction.edit,
  });
  const { data: canDelete } = useCan({
    resource: ModuleId.oauthClients,
    action: ModuleAction.delete,
  });

  const [client, setClient] = useState<OAuthClient | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadFailed, setLoadFailed] = useState(false);
  const [notFound, setNotFound] = useState(false);
  const [rotating, setRotating] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [togglingEnabled, setTogglingEnabled] = useState(false);
  const [revealed, setRevealed] = useState<RevealedSecret | null>(null);
  const deleteConfirm = useConfirmAction<OAuthClient>();
  const rotateConfirm = useConfirmAction<OAuthClient>();
  const disableConfirm = useConfirmAction<OAuthClient>();
  const loadRef = useRef<() => void>(() => undefined);

  const form = useConsoleForm<FormValues>({
    initialValues: {
      name: "",
      description: "",
      provider_id: "",
      enabled: true,
      allowed_surfaces: [],
      allowed_scopes: [],
      allowed_grant_types: [],
      allowed_subject_audiences: [],
      auth_category: "secret",
      token_endpoint_auth_method: "client_secret",
      jwks_mode: "jwks_uri",
      jwks_uri: "",
      jwks: null,
      token_ttl_sec: "",
    },
    validate: (values) => validateOAuthForm(values, false, t),
  });

  const loadClient = useCallback(async () => {
    setLoading(true);
    setLoadFailed(false);
    setNotFound(false);
    try {
      const res = await getOAuthClient(clientId);
      setClient(res.oauth_client);
      const next = clientToFormValues(res.oauth_client);
      form.setValues(next);
      form.resetDirty(next);
      form.markSaved();
    } catch (err: unknown) {
      if (
        err instanceof ApiError &&
        err.status === 404 &&
        err.code === "OAUTH_CLIENT_NOT_FOUND"
      ) {
        setNotFound(true);
      } else {
        setLoadFailed(true);
        presentProblemNotification(t, err, {
          onRetry: () => loadRef.current(),
        });
      }
    } finally {
      setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [clientId]);

  loadRef.current = () => void loadClient();

  useEffect(() => {
    void loadClient();
  }, [loadClient]);

  useEffect(() => {
    if (mode !== "edit" || canEdit?.can !== false) return;
    suppressLeaveGuard();
    nav.replace(`${LIST_HREF}/${clientId}`);
  }, [canEdit?.can, clientId, mode, nav]);

  async function handleConfirmRotate() {
    if (!client || rotating) return;
    setRotating(true);
    try {
      const res = await rotateOAuthClientSecret(client.id);
      setClient(res.oauth_client);
      rotateConfirm.close();
      setRevealed({
        clientId: res.oauth_client.client_id,
        secret: res.client_secret,
      });
      open?.({ type: "success", message: t("oauthClients.secretRotated") });
    } catch (err: unknown) {
      presentProblemNotification(t, err);
    } finally {
      setRotating(false);
    }
  }

  async function handleToggleEnabled(nextEnabled: boolean) {
    if (!client || togglingEnabled) return;
    setTogglingEnabled(true);
    try {
      const res = await patchOAuthClient(client.id, { enabled: nextEnabled });
      setClient(res.oauth_client);
      const next = clientToFormValues(res.oauth_client);
      form.setValues(next);
      form.resetDirty(next);
      disableConfirm.close();
      open?.({
        type: "success",
        message: res.oauth_client.enabled
          ? t("oauthClients.enabledNotice")
          : t("oauthClients.disabledNotice"),
      });
    } catch (err: unknown) {
      presentProblemNotification(t, err);
    } finally {
      setTogglingEnabled(false);
    }
  }

  async function handleConfirmDelete() {
    if (!client || deleting) return;
    setDeleting(true);
    try {
      await deleteOAuthClient(client.id);
      open?.({ type: "success", message: t("oauthClients.deleted") });
      deleteConfirm.close();
      suppressLeaveGuard();
      nav.push(LIST_HREF);
    } catch (err: unknown) {
      presentProblemNotification(t, err);
    } finally {
      setDeleting(false);
    }
  }

  if (mode === "edit" && canEdit?.can !== true) {
    return <PageChrome title={t("oauthClients.title")} status="loading" />;
  }

  if (loading || notFound || loadFailed || !client) {
    return (
      <PageChrome
        title={t("oauthClients.title")}
        status={notFound ? "notFound" : loadFailed ? "unloaded" : "loading"}
        onRetry={loadFailed ? () => void loadClient() : undefined}
      />
    );
  }

  const editable = mode === "edit" && Boolean(canEdit?.can);

  return (
    <PageChrome
      title={t("oauthClients.title")}
      recordTitle={client.name}
      titleExtra={<StatusBadge {...presentOAuthClientEnabled(client.enabled)} />}
      recent={{ moduleId: "oauth-clients", title: client.name }}
      actions={
        <HeaderActions
          navigation={
            <>
              <Button
                component={ConsoleLink}
                href={LIST_HREF}
                variant="default"
                size="sm"
              >
                {t("oauthClients.backToList")}
              </Button>
              <Button
                type="button"
                size="sm"
                variant="light"
                disabled={form.dirty || form.submitting}
                onClick={() => void loadClient()}
              >
                {t("jobs.refresh")}
              </Button>
            </>
          }
          lifecycle={
            canEdit?.can ? (
              <>
                {client.token_endpoint_auth_method !== "private_key_jwt" ? (
                  <Button
                    variant="default"
                    size="sm"
                    onClick={() => rotateConfirm.open(client)}
                  >
                    {t("oauthClients.rotateSecret")}
                  </Button>
                ) : null}
                {!editable ? (
                  <Button
                    variant="default"
                    size="sm"
                    loading={togglingEnabled}
                    onClick={() => {
                      if (client.enabled) {
                        disableConfirm.open(client);
                      } else {
                        void handleToggleEnabled(true);
                      }
                    }}
                  >
                    {client.enabled
                      ? t("oauthClients.disable")
                      : t("oauthClients.enable")}
                  </Button>
                ) : null}
              </>
            ) : null
          }
          standard={
            editable ? (
              <>
                <Button
                  component={ConsoleLink}
                  href={`${LIST_HREF}/${client.id}`}
                  variant="default"
                  size="sm"
                >
                  {t("common.cancel")}
                </Button>
                <HeaderAction primary>
                  <Button
                    type="submit"
                    form={FORM_ID}
                    size="sm"
                    loading={form.submitting}
                  >
                    {t("actions.save")}
                  </Button>
                </HeaderAction>
                {canDelete?.can ? (
                  <Button
                    color="red"
                    variant="light"
                    size="sm"
                    onClick={() => deleteConfirm.open(client)}
                  >
                    {t("actions.delete")}
                  </Button>
                ) : null}
              </>
            ) : (
              <>
                {canEdit?.can ? (
                  <Button
                    component={ConsoleLink}
                    href={`${LIST_HREF}/${client.id}/edit`}
                    variant="light"
                    size="sm"
                  >
                    {t("actions.edit")}
                  </Button>
                ) : null}
                {canDelete?.can ? (
                  <Button
                    color="red"
                    variant="light"
                    size="sm"
                    onClick={() => deleteConfirm.open(client)}
                  >
                    {t("actions.delete")}
                  </Button>
                ) : null}
              </>
            )
          }
        />
      }
    >
      <Stack gap="lg">
        <ClientSummaryStrip client={client} />

        <form
          id={FORM_ID}
          noValidate
          onSubmit={form.onSubmit((values) => {
            void patchOAuthClient(client.id, buildWritePayload(values, false))
              .then((updated) => {
                setClient(updated.oauth_client);
                const next = clientToFormValues(updated.oauth_client);
                form.setValues(next);
                form.resetDirty(next);
                form.markSaved();
                suppressLeaveGuard();
                open?.({ type: "success", message: t("oauthClients.updated") });
              })
              .catch((err: unknown) => {
                presentSaveFailure(t, err, form.applyApiError);
              });
          })}
        >
          <OAuthClientFields
            form={form}
            editable={editable}
            isCreate={false}
            client={client}
            catalog={catalog}
            providers={providers}
          />
        </form>

        {!editable ? (
          <IntegrationGuideSection client={client} catalog={catalog} />
        ) : null}
      </Stack>

      <OneTimeCredentialModal
        opened={revealed !== null}
        title={t("oauthClients.secretOnceTitle")}
        warning={t("oauthClients.secretOnceWarning")}
        hint={t("oauthClients.secretOnceHint")}
        fields={
          revealed
            ? [
                {
                  label: t("oauthClients.fields.clientId"),
                  value: revealed.clientId,
                },
                {
                  label: t("oauthClients.fields.clientSecret"),
                  value: revealed.secret,
                  isSecret: true,
                },
                ...(catalog?.token_endpoint
                  ? [
                      {
                        label: t("oauthClients.integrationGuide.tokenEndpoint"),
                        value: catalog.token_endpoint,
                      },
                    ]
                  : []),
              ]
            : []
        }
        doneLabel={t("actions.done")}
        onClose={() => setRevealed(null)}
      />

      <ConfirmActionModal
        opened={rotateConfirm.opened}
        onClose={rotateConfirm.close}
        title={t("oauthClients.rotateConfirmTitle")}
        body={t("oauthClients.rotateConfirmBody", { name: client.name })}
        confirmLabel={t("oauthClients.rotateSecret")}
        confirmColor="orange"
        loading={rotating}
        onConfirm={() => void handleConfirmRotate()}
      />

      <ConfirmActionModal
        opened={disableConfirm.opened}
        onClose={disableConfirm.close}
        title={t("oauthClients.disableConfirmTitle")}
        body={t("oauthClients.disableConfirmBody", { name: client.name })}
        confirmLabel={t("oauthClients.disable")}
        confirmColor="orange"
        loading={togglingEnabled}
        onConfirm={() => void handleToggleEnabled(false)}
      />

      <ConfirmActionModal
        opened={deleteConfirm.opened}
        onClose={deleteConfirm.close}
        title={t("oauthClients.deleteConfirmTitle")}
        body={t("oauthClients.deleteConfirmBody", { name: client.name })}
        confirmLabel={t("actions.delete")}
        confirmColor="red"
        loading={deleting}
        onConfirm={() => void handleConfirmDelete()}
      />
    </PageChrome>
  );
}

function ClientSummaryStrip({ client }: { client: OAuthClient }) {
  const t = useTranslate();
  const showInstant = useShowInstant();

  const credentialSummary =
    client.token_endpoint_auth_method === "private_key_jwt"
      ? client.jwks_uri
        ? t("oauthClients.jwksModes.uri")
        : t("oauthClients.jwksModes.inline")
      : client.secret_prefix
        ? `${client.secret_prefix}…`
        : t("oauthClients.secretConfigured");

  return (
    <Paper withBorder p="md">
      <SimpleGrid cols={{ base: 1, sm: 2, lg: 4 }} spacing="md">
        <CopyableValue
          label={t("oauthClients.fields.clientId")}
          value={client.client_id}
        />
        <DisplayField
          label={t("oauthClients.fields.credentialSummary")}
          value={
            <Group gap="xs" align="center">
              <Code>{credentialSummary}</Code>
            </Group>
          }
        />
        <DisplayField
          label={t("oauthClients.fields.provider")}
          value={
            <ConsoleLink
              href={`/console/identity-providers/${client.provider_id}`}
            >
              {client.provider_name || client.provider_id}
            </ConsoleLink>
          }
        />
        <DisplayField
          label={t("oauthClients.fields.lastUsed")}
          value={showInstant(client.last_used_at)}
        />
      </SimpleGrid>
    </Paper>
  );
}

function OAuthClientFields({
  form,
  editable,
  isCreate,
  client,
  catalog,
  providers,
}: {
  form: ReturnType<typeof useConsoleForm<FormValues>>;
  editable: boolean;
  isCreate: boolean;
  client: OAuthClient | null;
  catalog: OAuthDelegationCatalog | null;
  providers: IdentityProvider[];
}) {
  const t = useTranslate();
  const [advancedOpen, setAdvancedOpen] = useState(
    () =>
      form.values.token_ttl_sec !== "" ||
      (form.values.auth_category === "secret" &&
        form.values.token_endpoint_auth_method !== "client_secret"),
  );

  useEffect(() => {
    if (form.errors.token_ttl_sec) {
      setAdvancedOpen(true);
    }
  }, [form.errors.token_ttl_sec]);

  const surfaces = catalog?.surfaces ?? FALLBACK_SURFACES;

  const scopeDescriptionMap = useMemo(() => {
    const map = new Map<string, string>();
    for (const surface of surfaces) {
      for (const scope of surface.scopes) {
        if (!map.has(scope.key)) {
          map.set(scope.key, scope.description);
        }
      }
    }
    return map;
  }, [surfaces]);

  function toggleSurface(surfaceId: string) {
    if (!editable) return;
    const current = form.values.allowed_surfaces;
    const exists = current.includes(surfaceId);
    const nextSurfaces = exists
      ? current.filter((s) => s !== surfaceId)
      : [...current, surfaceId];
    form.setFieldValue("allowed_surfaces", nextSurfaces);

    if (!catalog) return;
    const validScopeSet = new Set<string>();
    for (const surface of catalog.surfaces) {
      if (nextSurfaces.includes(surface.id)) {
        for (const scope of surface.scopes) {
          validScopeSet.add(scope.key);
        }
      }
    }
    let nextScopes = form.values.allowed_scopes.filter((s) =>
      validScopeSet.has(s),
    );
    if (!exists) {
      const addedSurface = catalog.surfaces.find((s) => s.id === surfaceId);
      if (addedSurface && addedSurface.scopes.length === 1) {
        const onlyScope = addedSurface.scopes[0]?.key;
        if (onlyScope && !nextScopes.includes(onlyScope)) {
          nextScopes = [...nextScopes, onlyScope];
        }
      }
    }
    form.setFieldValue("allowed_scopes", nextScopes);
  }

  function toggleSingleScope(scopeKey: string) {
    if (!editable) return;
    const current = form.values.allowed_scopes;
    const next = current.includes(scopeKey)
      ? current.filter((s) => s !== scopeKey)
      : [...current, scopeKey];
    form.setFieldValue("allowed_scopes", next);
  }

  function replaceSurfaceScopes(
    surface: OAuthCatalogSurface,
    selectedForSurface: string[],
  ) {
    const surfaceKeys = new Set(surface.scopes.map((s) => s.key));
    const otherScopes = form.values.allowed_scopes.filter(
      (s) => !surfaceKeys.has(s),
    );
    form.setFieldValue(
      "allowed_scopes",
      Array.from(new Set([...otherScopes, ...selectedForSurface])),
    );
  }

  function toggleGrant(grant: string) {
    if (!editable) return;
    const current = form.values.allowed_grant_types;
    const next = current.includes(grant)
      ? current.filter((g) => g !== grant)
      : [...current, grant];
    form.setFieldValue("allowed_grant_types", next);
  }

  const providerOptions = useMemo(
    () =>
      providers.map((p) => ({
        value: p.id,
        label: `${p.display_name} (${p.issuer})`,
      })),
    [providers],
  );

  const selectedSurfaces = surfaces.filter((s) =>
    form.values.allowed_surfaces.includes(s.id),
  );
  const hasTokenExchange =
    form.values.allowed_grant_types.includes(GRANT_TOKEN_EXCHANGE);
  const hasIdJag = form.values.allowed_grant_types.includes(GRANT_ID_JAG);

  return (
    <Stack gap="lg">
      <Paper withBorder p="md">
        <FormSection
          title={t("oauthClients.sections.appIdentity")}
          description={t("oauthClients.sections.appIdentityHint")}
        >
          <TextField
            editable={editable}
            required={editable}
            label={t("oauthClients.fields.name")}
            placeholder="Acme MCP Agent"
            {...form.getInputProps("name")}
          />

          {isCreate || !client ? (
            <SelectField
              editable
              required
              searchable
              label={t("oauthClients.fields.provider")}
              helper={t("oauthClients.fields.providerHint")}
              data={providerOptions}
              {...form.getInputProps("provider_id")}
            />
          ) : (
            <DisplayField
              label={t("oauthClients.fields.provider")}
              helper={t("oauthClients.fields.providerHint")}
              value={
                <Group gap="xs" wrap="wrap">
                  <ConsoleLink
                    href={`/console/identity-providers/${client.provider_id}`}
                  >
                    {client.provider_name || client.provider_id}
                  </ConsoleLink>
                  {client.provider_issuer ? (
                    <Text size="xs" c="dimmed">
                      ({client.provider_issuer})
                    </Text>
                  ) : null}
                </Group>
              }
            />
          )}

          <SwitchField
            editable={editable}
            label={t("oauthClients.fields.enabled")}
            checked={form.values.enabled}
            onChange={(e) =>
              form.setFieldValue("enabled", e.currentTarget.checked)
            }
          />

          <div style={{ gridColumn: "1 / -1" }}>
            <TextareaField
              editable={editable}
              autosize
              minRows={1}
              label={t("oauthClients.fields.description")}
              {...form.getInputProps("description")}
            />
          </div>
        </FormSection>
      </Paper>

      <Paper withBorder p="md">
        <FormSection
          title={t("oauthClients.sections.surfacesAndScopes")}
          description={t("oauthClients.sections.surfacesAndScopesHint")}
          columns={1}
        >
          <Stack gap="xs">
            <Text size="sm" fw={500}>
              {t("oauthClients.fields.surfaces")}
            </Text>

            <SimpleGrid cols={{ base: 1, sm: 2 }} spacing="sm">
              {(editable ? surfaces : selectedSurfaces).map((surface) => {
                const selected = form.values.allowed_surfaces.includes(
                  surface.id,
                );
                return (
                  <Paper
                    key={surface.id}
                    withBorder
                    p="sm"
                    radius="sm"
                    onClick={
                      editable ? () => toggleSurface(surface.id) : undefined
                    }
                    style={{
                      cursor: editable ? "pointer" : "default",
                      borderColor: selected
                        ? "var(--refraq-tone-info-border)"
                        : "var(--mantine-color-default-border)",
                      backgroundColor: selected
                        ? "var(--refraq-tone-info-bg)"
                        : undefined,
                    }}
                  >
                    <Stack gap={6}>
                      <Group justify="space-between" align="center" wrap="nowrap">
                        <Group gap="xs" wrap="nowrap">
                          {editable ? (
                            <Checkbox
                              checked={selected}
                              onChange={() => toggleSurface(surface.id)}
                              onClick={(e) => e.stopPropagation()}
                              aria-label={t(
                                `oauthClients.surfaces.${surface.id}.short`,
                                surface.id,
                              )}
                            />
                          ) : null}
                          <Text size="sm" fw={600}>
                            {t(
                              `oauthClients.surfaces.${surface.id}.short`,
                              surface.id,
                            )}
                          </Text>
                        </Group>
                        <Code>{surface.path}</Code>
                      </Group>
                      <Text size="xs" c="dimmed">
                        {t(`oauthClients.surfaces.${surface.id}.hint`, "")}
                      </Text>
                    </Stack>
                  </Paper>
                );
              })}
            </SimpleGrid>

            {form.errors.allowed_surfaces ? (
              <Text size="xs" c="red">
                {String(form.errors.allowed_surfaces)}
              </Text>
            ) : null}
          </Stack>

          <Stack gap="sm">
            <Group justify="space-between" align="center" wrap="wrap">
              <div>
                <Text size="sm" fw={500}>
                  {t("oauthClients.fields.scopes")}
                </Text>
                <Text size="xs" c="dimmed">
                  {t("oauthClients.fields.scopesHint")}
                </Text>
              </div>
              {form.errors.allowed_scopes ? (
                <Text size="xs" c="red">
                  {String(form.errors.allowed_scopes)}
                </Text>
              ) : null}
            </Group>

            {selectedSurfaces.map((surface) => {
              function scopeLabel(key: string) {
                const scope = surface.scopes.find((s) => s.key === key);
                return [key, scope?.data_access && t("roles.data"), scope?.privileged && t("roles.privileged")]
                  .filter(Boolean).join(" · ");
              }
              const surfaceSelectedScopes = surface.scopes
                .map((s) => s.key)
                .filter((k) => form.values.allowed_scopes.includes(k));

              if (
                surface.scopes.length > 0 &&
                surface.scopes.length <= INLINE_SCOPE_LIMIT
              ) {
                return (
                  <Paper key={surface.id} withBorder p="sm" radius="sm">
                    <Stack gap="xs">
                      <Group justify="space-between" align="center">
                        <Text size="xs" fw={600} c="dimmed">
                          {t(
                            `oauthClients.surfaces.${surface.id}.short`,
                            surface.id,
                          )}
                        </Text>
                      </Group>
                      {editable ? (
                        <Stack gap="xs">
                          {surface.scopes.map((scope) => (
                            <Checkbox
                              key={scope.key}
                              checked={form.values.allowed_scopes.includes(
                                scope.key,
                              )}
                              onChange={() => toggleSingleScope(scope.key)}
                              label={
                                <Group gap="xs" wrap="wrap">
                                  <Code>{scope.key}</Code>
                                  {scope.data_access && <Badge color="orange">{t("roles.data")}</Badge>}
                                  {scope.privileged && <Badge color="red">{t("roles.privileged")}</Badge>}
                                  {scope.description ? (
                                    <Text size="xs" c="dimmed">
                                      {scope.description}
                                    </Text>
                                  ) : null}
                                </Group>
                              }
                            />
                          ))}
                        </Stack>
                      ) : surfaceSelectedScopes.length > 0 ? (
                        <Group gap="xs" wrap="wrap">
                          {surfaceSelectedScopes.map((scopeKey) => (
                            <Badge key={scopeKey} variant="light">
                              {scopeLabel(scopeKey)}
                            </Badge>
                          ))}
                        </Group>
                      ) : (
                        <Text size="xs" c="dimmed">
                          {t("oauthClients.noScopesInSurface")}
                        </Text>
                      )}
                    </Stack>
                  </Paper>
                );
              }

              const presetScopes = surface.scopes
                .filter((s) => s.read_preset)
                .map((s) => s.key);

              return (
                <Paper key={surface.id} withBorder p="sm" radius="sm">
                  <Stack gap="xs">
                    <Group justify="space-between" align="center" wrap="wrap">
                      <Text size="xs" fw={600} c="dimmed">
                        {t(
                          `oauthClients.surfaces.${surface.id}.short`,
                          surface.id,
                        )}
                      </Text>
                      {editable && surface.scopes.length > 0 ? (
                        <Group gap="xs">
                          <Button
                            type="button"
                            size="xs"
                            variant="subtle"
                            onClick={() =>
                              replaceSurfaceScopes(surface, presetScopes)
                            }
                          >
                            {t("oauthClients.selectReadScopes")}
                          </Button>
                          <Button
                            type="button"
                            size="xs"
                            variant="subtle"
                            color="gray"
                            onClick={() => replaceSurfaceScopes(surface, [])}
                          >
                            {t("common.filters.clear")}
                          </Button>
                        </Group>
                      ) : null}
                    </Group>
                    {editable ? (
                      <MultiSelectField
                        editable
                        searchable
                        placeholder={t("oauthClients.selectScopesPlaceholder")}
                        data={surface.scopes.map((s) => ({
                          value: s.key,
                          label: [scopeLabel(s.key), s.description].filter(Boolean).join(" — "),
                        }))}
                        value={surfaceSelectedScopes}
                        onChange={(next) => replaceSurfaceScopes(surface, next)}
                      />
                    ) : surfaceSelectedScopes.length > 0 ? (
                      <Group gap="xs" wrap="wrap">
                        {surfaceSelectedScopes.map((scopeKey) => (
                          <Badge
                            key={scopeKey}
                            variant="light"
                            title={scopeDescriptionMap.get(scopeKey)}
                          >
                            {scopeLabel(scopeKey)}
                          </Badge>
                        ))}
                      </Group>
                    ) : (
                      <Text size="xs" c="dimmed">
                        {t("oauthClients.noScopesInSurface")}
                      </Text>
                    )}
                  </Stack>
                </Paper>
              );
            })}
          </Stack>
        </FormSection>
      </Paper>

      <Paper withBorder p="md">
        <FormSection
          title={t("oauthClients.sections.identityProof")}
          description={t("oauthClients.sections.identityProofHint")}
          columns={1}
        >
          <Stack gap="xs">
            <Text size="sm" fw={500}>
              {t("oauthClients.fields.grantTypes")}
            </Text>

            <SimpleGrid cols={{ base: 1, sm: 2 }} spacing="md">
              <Paper
                withBorder
                p="sm"
                radius="sm"
                style={{
                  borderColor: hasTokenExchange
                    ? "var(--refraq-tone-info-border)"
                    : "var(--mantine-color-default-border)",
                }}
              >
                <Stack gap="sm">
                  {editable ? (
                    <Checkbox
                      checked={hasTokenExchange}
                      onChange={() => toggleGrant(GRANT_TOKEN_EXCHANGE)}
                      label={t("oauthClients.grantLabels.tokenExchange")}
                      description={t(
                        "oauthClients.grantLabels.tokenExchangeHint",
                      )}
                    />
                  ) : (
                    <Stack gap={4}>
                      <Group gap="xs">
                        <Badge
                          color={hasTokenExchange ? "blue" : "gray"}
                          variant="light"
                        >
                          {t("oauthClients.grantLabels.tokenExchange")}
                        </Badge>
                      </Group>
                      <Text size="xs" c="dimmed">
                        {t("oauthClients.grantLabels.tokenExchangeHint")}
                      </Text>
                    </Stack>
                  )}

                  {hasTokenExchange ? (
                    <TagsField
                      editable={editable}
                      required={editable}
                      label={t("oauthClients.fields.subjectAudiences")}
                      helper={t("oauthClients.fields.subjectAudiencesHint")}
                      placeholder="0oa1234567890"
                      {...form.getInputProps("allowed_subject_audiences")}
                    />
                  ) : null}
                </Stack>
              </Paper>

              <Paper
                withBorder
                p="sm"
                radius="sm"
                style={{
                  borderColor: hasIdJag
                    ? "var(--refraq-tone-info-border)"
                    : "var(--mantine-color-default-border)",
                }}
              >
                <Stack gap="xs">
                  {editable ? (
                    <Checkbox
                      checked={hasIdJag}
                      onChange={() => toggleGrant(GRANT_ID_JAG)}
                      label={t("oauthClients.grantLabels.idJag")}
                      description={t("oauthClients.grantLabels.idJagHint")}
                    />
                  ) : (
                    <Stack gap={4}>
                      <Group gap="xs">
                        <Badge
                          color={hasIdJag ? "blue" : "gray"}
                          variant="light"
                        >
                          {t("oauthClients.grantLabels.idJag")}
                        </Badge>
                      </Group>
                      <Text size="xs" c="dimmed">
                        {t("oauthClients.grantLabels.idJagHint")}
                      </Text>
                    </Stack>
                  )}
                </Stack>
              </Paper>
            </SimpleGrid>

            {form.errors.allowed_grant_types ? (
              <Text size="xs" c="red">
                {String(form.errors.allowed_grant_types)}
              </Text>
            ) : null}
          </Stack>

          <Stack gap="sm">
            <Text size="sm" fw={500}>
              {t("oauthClients.sections.clientAuth")}
            </Text>
            <SegmentedField
              editable={editable}
              value={form.values.auth_category}
              onChange={(val) => {
                const next = val as AuthCategory;
                form.setFieldValue("auth_category", next);
                form.setFieldValue(
                  "token_endpoint_auth_method",
                  next === "private_key_jwt"
                    ? "private_key_jwt"
                    : "client_secret",
                );
              }}
              data={[
                {
                  value: "secret",
                  label: t("oauthClients.authCategories.secret"),
                },
                {
                  value: "private_key_jwt",
                  label: t("oauthClients.authCategories.privateKeyJwt"),
                },
              ]}
              helper={t("oauthClients.sections.clientAuthHint")}
            />

            {form.values.auth_category === "private_key_jwt" ? (
              <Paper withBorder p="sm" radius="sm">
                <Stack gap="sm">
                  <SegmentedField
                    editable={editable}
                    value={form.values.jwks_mode}
                    onChange={(val) =>
                      form.setFieldValue("jwks_mode", val as JwksMode)
                    }
                    data={[
                      {
                        value: "jwks_uri",
                        label: t("oauthClients.jwksModes.uri"),
                      },
                      {
                        value: "jwks",
                        label: t("oauthClients.jwksModes.inline"),
                      },
                    ]}
                  />
                  {form.values.jwks_mode === "jwks_uri" ? (
                    <TextField
                      editable={editable}
                      required={editable}
                      label={t("oauthClients.fields.jwksUri")}
                      placeholder="https://app.example.com/.well-known/jwks.json"
                      {...form.getInputProps("jwks_uri")}
                    />
                  ) : (
                    <JsonField
                      editable={editable}
                      required={editable}
                      label={t("oauthClients.fields.jwks")}
                      value={form.values.jwks}
                      onChange={(val) =>
                        form.setFieldValue(
                          "jwks",
                          val && typeof val === "object"
                            ? (val as Record<string, unknown>)
                            : null,
                        )
                      }
                      notes={
                        form.errors.jwks
                          ? [{ tone: "error", text: String(form.errors.jwks) }]
                          : undefined
                      }
                    />
                  )}
                </Stack>
              </Paper>
            ) : null}
          </Stack>

          <Stack gap="xs">
            <Group justify="flex-start">
              <Button
                type="button"
                variant="subtle"
                size="xs"
                rightSection={
                  advancedOpen ? (
                    <ChevronUpIcon size={14} />
                  ) : (
                    <ChevronDownIcon size={14} />
                  )
                }
                onClick={() => setAdvancedOpen((prev) => !prev)}
              >
                {t("oauthClients.sections.advanced")}
              </Button>
            </Group>

            {advancedOpen ? (
              <Paper withBorder p="sm" radius="sm">
                <SimpleGrid cols={{ base: 1, sm: 2 }} spacing="md">
                  {form.values.auth_category === "secret" ? (
                    <SelectField
                      editable={editable}
                      label={t("oauthClients.fields.authMethodMode")}
                      helper={t("oauthClients.fields.authMethodModeHint")}
                      data={[
                        {
                          value: "client_secret",
                          label: t("oauthClients.authMethods.client_secret"),
                        },
                        {
                          value: "client_secret_basic",
                          label: t(
                            "oauthClients.authMethods.client_secret_basic",
                          ),
                        },
                        {
                          value: "client_secret_post",
                          label: t(
                            "oauthClients.authMethods.client_secret_post",
                          ),
                        },
                      ]}
                      {...form.getInputProps("token_endpoint_auth_method")}
                    />
                  ) : (
                    <Box />
                  )}

                  <NumberField
                    editable={editable}
                    label={t("oauthClients.fields.tokenTtl")}
                    helper={t("oauthClients.fields.tokenTtlHint")}
                    min={MIN_TOKEN_TTL_SEC}
                    max={MAX_TOKEN_TTL_SEC}
                    {...form.getInputProps("token_ttl_sec")}
                  />
                </SimpleGrid>
              </Paper>
            ) : null}
          </Stack>
        </FormSection>
      </Paper>
    </Stack>
  );
}

function IntegrationGuideSection({
  client,
  catalog,
}: {
  client: OAuthClient;
  catalog: OAuthDelegationCatalog | null;
}) {
  const t = useTranslate();
  const [selectedSurfaceId, setSelectedSurfaceId] = useState<string>(
    () => client.allowed_surfaces[0] ?? "",
  );
  const [selectedGrant, setSelectedGrant] = useState<string>(
    () => client.allowed_grant_types[0] ?? GRANT_TOKEN_EXCHANGE,
  );

  useEffect(() => {
    if (!client.allowed_surfaces.includes(selectedSurfaceId)) {
      setSelectedSurfaceId(client.allowed_surfaces[0] ?? "");
    }
  }, [client.allowed_surfaces, selectedSurfaceId]);

  useEffect(() => {
    if (!client.allowed_grant_types.includes(selectedGrant)) {
      setSelectedGrant(client.allowed_grant_types[0] ?? GRANT_TOKEN_EXCHANGE);
    }
  }, [client.allowed_grant_types, selectedGrant]);

  const tokenEndpoint = catalog?.token_endpoint ?? null;
  const enabledSurfaces = (catalog?.surfaces ?? []).filter((s) =>
    client.allowed_surfaces.includes(s.id),
  );
  const activeSurface =
    enabledSurfaces.find((s) => s.id === selectedSurfaceId) ??
    enabledSurfaces[0];
  const resourceUri = activeSurface?.resource_uri ?? null;

  if (!tokenEndpoint || !resourceUri) {
    return (
      <Paper withBorder p="md">
        <FormSection
          title={t("oauthClients.integrationGuide.title")}
          description={t("oauthClients.integrationGuide.hint")}
          columns={1}
        >
          <Callout
            tone="notice"
            title={t("oauthClients.integrationGuide.title")}
          >
            <Text size="sm">
              {t("oauthClients.integrationGuide.endpointsUnavailable")}
            </Text>
          </Callout>
        </FormSection>
      </Paper>
    );
  }

  const scopeParam = client.allowed_scopes
    .filter((scope) =>
      activeSurface?.scopes.some((surfaceScope) => surfaceScope.key === scope),
    )
    .join(" ");

  const authLines =
    client.token_endpoint_auth_method === "private_key_jwt"
      ? [
          `  -d "client_assertion_type=urn:ietf:params:oauth:client-assertion-type:jwt-bearer" \\`,
          `  -d "client_assertion=<CLIENT_JWT>" \\`,
        ]
      : client.token_endpoint_auth_method === "client_secret_post"
        ? [
            `  -d "client_id=${client.client_id}" \\`,
            `  -d "client_secret=<CLIENT_SECRET>" \\`,
          ]
        : [`  -u "${client.client_id}:<CLIENT_SECRET>" \\`];

  const subjectLines =
    selectedGrant === GRANT_TOKEN_EXCHANGE
      ? [
          `  -d "grant_type=${GRANT_TOKEN_EXCHANGE}" \\`,
          `  -d "subject_token=<UPSTREAM_IDP_TOKEN>" \\`,
          `  -d "subject_token_type=urn:ietf:params:oauth:token-type:id_token" \\`,
        ]
      : [
          `  -d "grant_type=${GRANT_ID_JAG}" \\`,
          `  -d "assertion=<ID_JAG_JWT>" \\`,
        ];

  const curlSnippet = [
    `curl -X POST "${tokenEndpoint}" \\`,
    ...authLines,
    ...subjectLines,
    `  -d "resource=${resourceUri}"`,
    ...(scopeParam ? [`  -d "scope=${scopeParam}"`] : []),
  ]
    .map((line, idx, arr) =>
      idx === arr.length - 1 ? line : line.endsWith("\\") ? line : `${line} \\`,
    )
    .join("\n");

  return (
    <Paper withBorder p="md">
      <FormSection
        title={t("oauthClients.integrationGuide.title")}
        description={t("oauthClients.integrationGuide.hint")}
        columns={1}
      >
        <CopyableValue
          label={t("oauthClients.integrationGuide.tokenEndpoint")}
          value={tokenEndpoint}
        />

        <SimpleGrid
          cols={{ base: 1, md: Math.min(enabledSurfaces.length, 3) || 1 }}
          spacing="sm"
        >
          {enabledSurfaces.map((surface) => (
            <Paper key={surface.id} withBorder p="sm" radius="sm">
              <Stack gap="xs">
                <Text size="xs" fw={600}>
                  {t(`oauthClients.surfaces.${surface.id}.short`, surface.id)}
                </Text>
                {surface.resource_uri ? (
                  <CopyableValue
                    label={t("oauthClients.integrationGuide.resourceUri")}
                    value={surface.resource_uri}
                  />
                ) : null}
                {surface.metadata_uri ? (
                  <CopyableValue
                    label={t("oauthClients.integrationGuide.metadataUri")}
                    value={surface.metadata_uri}
                  />
                ) : null}
              </Stack>
            </Paper>
          ))}
        </SimpleGrid>

        <Stack gap="xs">
          <Group gap="sm" wrap="wrap">
            {enabledSurfaces.length > 1 ? (
              <SegmentedControl
                size="xs"
                value={activeSurface?.id ?? ""}
                onChange={setSelectedSurfaceId}
                data={enabledSurfaces.map((s) => ({
                  value: s.id,
                  label: t(`oauthClients.surfaces.${s.id}.short`, s.id),
                }))}
              />
            ) : null}
            {client.allowed_grant_types.length > 1 ? (
              <SegmentedControl
                size="xs"
                value={selectedGrant}
                onChange={setSelectedGrant}
                data={client.allowed_grant_types.map((g) => ({
                  value: g,
                  label:
                    g === GRANT_TOKEN_EXCHANGE
                      ? t("oauthClients.grantBadges.tokenExchange")
                      : t("oauthClients.grantBadges.idJag"),
                }))}
              />
            ) : null}
          </Group>

          <CopyableValue
            block
            label={t("oauthClients.integrationGuide.curlTitle")}
            value={curlSnippet}
          />
        </Stack>
      </FormSection>
    </Paper>
  );
}
