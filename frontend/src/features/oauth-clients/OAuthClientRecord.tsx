"use client";

import {
  Badge,
  Button,
  Checkbox,
  Code,
  Group,
  Modal,
  Stack,
  Text,
} from "@mantine/core";
import { useCan, useNotification, useTranslate } from "@refinedev/core";
import { useCallback, useEffect, useMemo, useState } from "react";

import { Callout } from "@/components/feedback/Callout";
import { ConfirmActionModal } from "@/components/feedback/ConfirmActionModal";
import { PageBodySkeleton } from "@/components/feedback/PageBodySkeleton";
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
import { HeaderAction, HeaderActions } from "@/components/layout/HeaderActions";
import { PageChrome } from "@/components/layout/PageChrome";
import { ConsoleLink } from "@/components/navigation/ConsoleLink";
import { suppressLeaveGuard } from "@/components/navigation/leaveGuard";
import { useConsoleNavigation } from "@/components/navigation/useConsoleNavigation";
import { ModuleAction, ModuleId } from "@/features/console/module-identity";
import { listIdentityProviders } from "@/features/identity-providers/api";
import type { IdentityProvider } from "@/features/identity-providers/types";
import {
  createOAuthClient,
  deleteOAuthClient,
  getOAuthClient,
  getOAuthDelegationCatalog,
  patchOAuthClient,
  rotateOAuthClientSecret,
} from "@/features/oauth-clients/api";
import type {
  OAuthAuthMethod,
  OAuthClient,
  OAuthClientWrite,
  OAuthDelegationCatalog,
} from "@/features/oauth-clients/types";
import { useConfirmAction } from "@/hooks/useConfirmAction";
import { useShowInstant } from "@/hooks/useFormatInstant";
import { copyText } from "@/lib/copy-text";

const FORM_ID = "oauth-client-record-form";
const GRANT_TOKEN_EXCHANGE = "urn:ietf:params:oauth:grant-type:token-exchange";
const GRANT_ID_JAG = "urn:ietf:params:oauth:grant-type:jwt-bearer";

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
      allowed_surfaces: ["entities-mcp"],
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

  return (
    <PageChrome
      title={t("oauthClients.createTitle")}
      actions={
        <HeaderActions
          standard={
            <>
              <Button
                component={ConsoleLink}
                href="/console/oauth-clients"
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
                nav.push(`/console/oauth-clients/${res.oauth_client.id}`);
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

      <OneTimeSecretModal
        revealed={revealed}
        onClose={() => {
          const targetId = revealed?.navigateToId;
          setRevealed(null);
          if (targetId) {
            nav.push(`/console/oauth-clients/${targetId}`);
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
  const showInstant = useShowInstant();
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
  const [rotating, setRotating] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [togglingEnabled, setTogglingEnabled] = useState(false);
  const [revealed, setRevealed] = useState<RevealedSecret | null>(null);
  const deleteConfirm = useConfirmAction<OAuthClient>();
  const rotateConfirm = useConfirmAction<OAuthClient>();
  const disableConfirm = useConfirmAction<OAuthClient>();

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
    try {
      const res = await getOAuthClient(clientId);
      setClient(res.oauth_client);
      const next = clientToFormValues(res.oauth_client);
      form.setValues(next);
      form.resetDirty(next);
    } catch (err: unknown) {
      presentProblemNotification(t, err);
    } finally {
      setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [clientId]);

  useEffect(() => {
    void loadClient();
  }, [loadClient]);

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
    } catch (err: unknown) {
      presentProblemNotification(t, err);
    } finally {
      setRotating(false);
    }
  }

  async function handleConfirmDisable() {
    if (!client || togglingEnabled) return;
    setTogglingEnabled(true);
    try {
      const res = await patchOAuthClient(client.id, { enabled: !client.enabled });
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
      nav.push("/console/oauth-clients");
    } catch (err: unknown) {
      presentProblemNotification(t, err);
    } finally {
      setDeleting(false);
    }
  }

  if (loading || !client) {
    return (
      <PageChrome title={t("oauthClients.title")}>
        <PageBodySkeleton />
      </PageChrome>
    );
  }

  const editable = mode === "edit";

  return (
    <PageChrome
      title={client.name}
      description={client.client_id}
      actions={
        editable ? (
          <HeaderActions
            standard={
              <>
                <Button
                  component={ConsoleLink}
                  href={`/console/oauth-clients/${client.id}`}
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
              </>
            }
          />
        ) : (
          <HeaderActions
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
                  <Button
                    variant="default"
                    size="sm"
                    onClick={() => disableConfirm.open(client)}
                  >
                    {client.enabled
                      ? t("oauthClients.disable")
                      : t("oauthClients.enable")}
                  </Button>
                </>
              ) : null
            }
            standard={
              <>
                {canEdit?.can ? (
                  <Button
                    component={ConsoleLink}
                    href={`/console/oauth-clients/${client.id}/edit`}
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
            }
          />
        )
      }
    >
      <Stack gap="lg">
        <Group gap="xs">
          <Badge color={client.enabled ? "green" : "gray"} variant="light">
            {client.enabled
              ? t("oauthClients.status.enabled")
              : t("oauthClients.status.disabled")}
          </Badge>
          {client.last_used_at ? (
            <Text size="xs" c="dimmed">
              {t("oauthClients.fields.lastUsed")}:{" "}
              {showInstant(client.last_used_at)}
            </Text>
          ) : null}
        </Group>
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
                nav.push(`/console/oauth-clients/${updated.oauth_client.id}`);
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

      <OneTimeSecretModal
        revealed={revealed}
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
        title={
          client.enabled
            ? t("oauthClients.disableConfirmTitle")
            : t("oauthClients.enableConfirmTitle")
        }
        body={
          client.enabled
            ? t("oauthClients.disableConfirmBody", { name: client.name })
            : t("oauthClients.enableConfirmBody", { name: client.name })
        }
        confirmLabel={
          client.enabled ? t("oauthClients.disable") : t("oauthClients.enable")
        }
        confirmColor={client.enabled ? "orange" : "blue"}
        loading={togglingEnabled}
        onConfirm={() => void handleConfirmDisable()}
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

  const availableScopes = useMemo(() => {
    if (!catalog) return [];
    const seen = new Map<string, string>();
    for (const surface of catalog.surfaces) {
      if (form.values.allowed_surfaces.includes(surface.id)) {
        for (const scope of surface.scopes) {
          if (!seen.has(scope.key)) {
            seen.set(scope.key, scope.description);
          }
        }
      }
    }
    return Array.from(seen.entries()).map(([key, description]) => ({
      value: key,
      label: description ? `${key} — ${description}` : key,
    }));
  }, [catalog, form.values.allowed_surfaces]);

  function handleSurfaceChange(nextSurfaces: string[]) {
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
    const filtered = form.values.allowed_scopes.filter((s) =>
      validScopeSet.has(s),
    );
    if (filtered.length !== form.values.allowed_scopes.length) {
      form.setFieldValue("allowed_scopes", filtered);
    }
  }

  const providerOptions = useMemo(
    () =>
      providers.map((p) => ({
        value: p.id,
        label: `${p.display_name} (${p.issuer})`,
      })),
    [providers],
  );

  const hasTokenExchange =
    form.values.allowed_grant_types.includes(GRANT_TOKEN_EXCHANGE);

  return (
    <Stack gap="lg">
      <FormSection
        title={t("oauthClients.sections.appIdentity")}
        description={t("oauthClients.sections.appIdentityHint")}
      >
        <TextField
          editable={editable}
          required
          label={t("oauthClients.fields.name")}
          placeholder="Acme MCP Agent"
          {...form.getInputProps("name")}
        />
        <TextareaField
          editable={editable}
          label={t("oauthClients.fields.description")}
          {...form.getInputProps("description")}
        />
        {isCreate ? (
          <SelectField
            editable
            required
            searchable
            label={t("oauthClients.fields.provider")}
            description={t("oauthClients.fields.providerHint")}
            data={providerOptions}
            {...form.getInputProps("provider_id")}
          />
        ) : client ? (
          <Stack gap={4}>
            <Text size="sm" fw={500}>
              {t("oauthClients.fields.provider")}
            </Text>
            <Group gap="xs">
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
          </Stack>
        ) : null}

        <SwitchField
          editable={editable}
          label={t("oauthClients.fields.enabled")}
          checked={form.values.enabled}
          onChange={(e) =>
            form.setFieldValue("enabled", e.currentTarget.checked)
          }
        />
      </FormSection>

      <FormSection
        title={t("oauthClients.sections.surfacesAndScopes")}
        description={t("oauthClients.sections.surfacesAndScopesHint")}
      >
        <Stack gap="xs">
          <Text size="sm" fw={500}>
            {t("oauthClients.fields.surfaces")}
          </Text>
          {editable ? (
            <Checkbox.Group
              value={form.values.allowed_surfaces}
              onChange={handleSurfaceChange}
              error={form.errors.allowed_surfaces}
            >
              <Stack gap="xs">
                {(catalog?.surfaces ?? []).map((surface) => (
                  <Checkbox
                    key={surface.id}
                    value={surface.id}
                    label={
                      <Group gap="xs">
                        <Text size="sm" fw={500}>
                          {t(`oauthClients.surfaces.${surface.id}`, surface.id)}
                        </Text>
                        <Code>{surface.path}</Code>
                      </Group>
                    }
                  />
                ))}
              </Stack>
            </Checkbox.Group>
          ) : (
            <Group gap="xs">
              {form.values.allowed_surfaces.map((s) => (
                <Badge key={s} variant="light">
                  {t(`oauthClients.surfaces.${s}`, s)}
                </Badge>
              ))}
            </Group>
          )}
        </Stack>

        <MultiSelectField
          editable={editable}
          required
          searchable
          label={t("oauthClients.fields.scopes")}
          description={t("oauthClients.fields.scopesHint")}
          data={availableScopes}
          {...form.getInputProps("allowed_scopes")}
        />
      </FormSection>

      <FormSection
        title={t("oauthClients.sections.identityProof")}
        description={t("oauthClients.sections.identityProofHint")}
      >
        {editable ? (
          <Checkbox.Group
            label={t("oauthClients.fields.grantTypes")}
            value={form.values.allowed_grant_types}
            onChange={(val) => form.setFieldValue("allowed_grant_types", val)}
            error={form.errors.allowed_grant_types}
          >
            <Stack gap="xs" mt="xs">
              <Checkbox
                value={GRANT_TOKEN_EXCHANGE}
                label={t("oauthClients.grantLabels.tokenExchange")}
                description={t("oauthClients.grantLabels.tokenExchangeHint")}
              />
              <Checkbox
                value={GRANT_ID_JAG}
                label={t("oauthClients.grantLabels.idJag")}
                description={t("oauthClients.grantLabels.idJagHint")}
              />
            </Stack>
          </Checkbox.Group>
        ) : (
          <Group gap="xs">
            {form.values.allowed_grant_types.map((g) => (
              <Badge key={g} variant="light">
                {g === GRANT_TOKEN_EXCHANGE
                  ? t("oauthClients.grantLabels.tokenExchange")
                  : t("oauthClients.grantLabels.idJag")}
              </Badge>
            ))}
          </Group>
        )}

        {hasTokenExchange ? (
          <TagsField
            editable={editable}
            required
            label={t("oauthClients.fields.subjectAudiences")}
            description={t("oauthClients.fields.subjectAudiencesHint")}
            placeholder="0oa1234567890"
            {...form.getInputProps("allowed_subject_audiences")}
          />
        ) : null}
      </FormSection>

      <FormSection
        title={t("oauthClients.sections.clientAuth")}
        description={t("oauthClients.sections.clientAuthHint")}
      >
        <SegmentedField
          editable={editable}
          value={form.values.auth_category}
          onChange={(val) => {
            const next = val as AuthCategory;
            form.setFieldValue("auth_category", next);
            form.setFieldValue(
              "token_endpoint_auth_method",
              next === "private_key_jwt" ? "private_key_jwt" : "client_secret",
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
        />

        {form.values.auth_category === "secret" ? (
          <SelectField
            editable={editable}
            label={t("oauthClients.fields.authMethodMode")}
            description={t("oauthClients.fields.authMethodModeHint")}
            data={[
              {
                value: "client_secret",
                label: t("oauthClients.authMethods.client_secret"),
              },
              {
                value: "client_secret_basic",
                label: t("oauthClients.authMethods.client_secret_basic"),
              },
              {
                value: "client_secret_post",
                label: t("oauthClients.authMethods.client_secret_post"),
              },
            ]}
            {...form.getInputProps("token_endpoint_auth_method")}
          />
        ) : (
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
                required
                label={t("oauthClients.fields.jwksUri")}
                placeholder="https://app.example.com/.well-known/jwks.json"
                {...form.getInputProps("jwks_uri")}
              />
            ) : (
              <JsonField
                editable={editable}
                required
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
        )}

        <NumberField
          editable={editable}
          label={t("oauthClients.fields.tokenTtl")}
          description={t("oauthClients.fields.tokenTtlHint")}
          min={60}
          max={86400}
          {...form.getInputProps("token_ttl_sec")}
        />
      </FormSection>
    </Stack>
  );
}

function OneTimeSecretModal({
  revealed,
  onClose,
}: {
  revealed: RevealedSecret | null;
  onClose: () => void;
}) {
  const t = useTranslate();
  return (
    <Modal
      opened={revealed !== null}
      onClose={onClose}
      title={t("oauthClients.secretOnceTitle")}
      size="lg"
    >
      {revealed ? (
        <Stack gap="md">
          <Callout tone="notice" title={t("oauthClients.secretOnceWarning")}>
            <Text size="sm">{t("oauthClients.secretOnceHint")}</Text>
          </Callout>
          <Stack gap="xs">
            <Text size="xs" c="dimmed">
              {t("oauthClients.fields.clientId")}
            </Text>
            <Group gap="xs">
              <Code>{revealed.clientId}</Code>
              <Button
                size="xs"
                variant="default"
                onClick={() => void copyText(revealed.clientId)}
              >
                {t("common.copy.label")}
              </Button>
            </Group>
          </Stack>
          <Stack gap="xs">
            <Text size="xs" c="dimmed">
              {t("oauthClients.fields.clientSecret")}
            </Text>
            <Group gap="xs">
              <Code>{revealed.secret}</Code>
              <Button
                size="xs"
                variant="default"
                onClick={() => void copyText(revealed.secret)}
              >
                {t("common.copy.label")}
              </Button>
            </Group>
          </Stack>
          <Group justify="flex-end">
            <Button onClick={onClose}>{t("actions.done")}</Button>
          </Group>
        </Stack>
      ) : null}
    </Modal>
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
  const tokenEndpoint = catalog?.token_endpoint ?? null;
  const primarySurface = catalog?.surfaces.find((s) =>
    client.allowed_surfaces.includes(s.id),
  );
  const resourceUri = primarySurface?.resource_uri ?? null;
  if (!tokenEndpoint || !resourceUri) {
    return (
      <FormSection
        title={t("oauthClients.integrationGuide.title")}
        description={t("oauthClients.integrationGuide.hint")}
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
    );
  }
  const grantType = client.allowed_grant_types[0];
  const scopeParam = client.allowed_scopes.join(" ");

  const authLines =
    client.token_endpoint_auth_method === "private_key_jwt"
      ? [
          `  -d "client_assertion_type=urn:ietf:params:oauth:client-assertion-type:jwt-bearer" \\`,
          `  -d "client_assertion=<CLIENT_JWT>" \\`,
        ]
      : [
          `  -u "${client.client_id}:<CLIENT_SECRET>" \\`,
        ];

  const subjectLines =
    grantType === GRANT_TOKEN_EXCHANGE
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
    `  -d "resource=${resourceUri}" \\`,
    `  -d "scope=${scopeParam}"`,
  ].join("\n");

  return (
    <FormSection
      title={t("oauthClients.integrationGuide.title")}
      description={t("oauthClients.integrationGuide.hint")}
    >
      <Stack gap="sm">
        <Group justify="space-between" align="center">
          <div>
            <Text size="xs" c="dimmed">
              {t("oauthClients.integrationGuide.tokenEndpoint")}
            </Text>
            <Code>{tokenEndpoint}</Code>
          </div>
          <Button
            size="xs"
            variant="default"
            onClick={() => void copyText(tokenEndpoint)}
          >
            {t("common.copy.label")}
          </Button>
        </Group>

        <Group justify="space-between" align="center">
          <div>
            <Text size="xs" c="dimmed">
              {t("oauthClients.integrationGuide.resourceUri")}
            </Text>
            <Code>{resourceUri}</Code>
          </div>
          <Button
            size="xs"
            variant="default"
            onClick={() => void copyText(resourceUri)}
          >
            {t("common.copy.label")}
          </Button>
        </Group>

        <Stack gap={4}>
          <Group justify="space-between">
            <Text size="xs" c="dimmed">
              {t("oauthClients.integrationGuide.curlTitle")}
            </Text>
            <Button
              size="xs"
              variant="default"
              onClick={() => void copyText(curlSnippet)}
            >
              {t("common.copy.label")}
            </Button>
          </Group>
          <Code block>{curlSnippet}</Code>
        </Stack>
      </Stack>
    </FormSection>
  );
}
