"use client";

import {
  Badge,
  Button,
  Code,
  Group,
  Select,
  Stack,
  Table,
  Tabs,
  Text,
  TextInput,
} from "@mantine/core";
import { useCan, useNotification, useTranslate } from "@refinedev/core";
import { useCallback, useEffect, useMemo, useState } from "react";

import { ListTable } from "@/components/display/ListTable";
import { Callout } from "@/components/feedback/Callout";
import { ConfirmActionModal } from "@/components/feedback/ConfirmActionModal";
import { PageBodySkeleton } from "@/components/feedback/PageBodySkeleton";
import { presentProblemNotification } from "@/components/feedback/presentProblemNotification";
import { presentSaveFailure } from "@/components/feedback/presentSaveFailure";
import { FormSection } from "@/components/form/FormSection";
import { PasswordInput } from "@/components/form/PasswordInput";
import { SegmentedField } from "@/components/form/SegmentedField";
import { SelectField } from "@/components/form/SelectField";
import { SwitchField } from "@/components/form/SwitchField";
import { TagsField } from "@/components/form/TagsField";
import { TextField } from "@/components/form/TextField";
import { useConsoleForm } from "@/components/form/useConsoleForm";
import { HeaderAction, HeaderActions } from "@/components/layout/HeaderActions";
import { PageChrome } from "@/components/layout/PageChrome";
import { ConsoleLink } from "@/components/navigation/ConsoleLink";
import { suppressLeaveGuard } from "@/components/navigation/leaveGuard";
import { useConsoleNavigation } from "@/components/navigation/useConsoleNavigation";
import { ModuleAction, ModuleId } from "@/features/console/module-identity";
import {
  createIdentityProvider,
  deleteIdentityProvider,
  discoverIdentityProviderPreview,
  getIdentityProvider,
  patchIdentityProvider,
  testIdentityProvider,
} from "@/features/identity-providers/api";
import { ScimTokensPanel } from "@/features/identity-providers/ScimTokensPanel";
import type {
  AdmissionMode,
  GroupMapping,
  IdentityProvider,
  IdentityProviderTestResult,
  IdentityProviderWrite,
  ScimSubjectSource,
} from "@/features/identity-providers/types";
import { listOAuthClients } from "@/features/oauth-clients/api";
import type { OAuthClient } from "@/features/oauth-clients/types";
import { listRoles } from "@/features/roles/api";
import type { RoleRow } from "@/features/roles/types";
import { listUserGroups } from "@/features/subjects/api";
import type { UserGroup } from "@/features/subjects/types";
import { useConfirmAction } from "@/hooks/useConfirmAction";
import { useShowInstant } from "@/hooks/useFormatInstant";
import { usePagedList } from "@/hooks/usePagedList";
import { copyText } from "@/lib/copy-text";

const FORM_ID = "identity-provider-record-form";
const GRANTING_PERMISSIONS = new Set([
  "roles:write",
  "users:write",
  "permissions:write",
]);

type GroupMappingRow = {
  externalGroup: string;
  platformGroupKey: string;
};

type FormValues = {
  display_name: string;
  issuer: string;
  enabled: boolean;
  console_sso_enabled: boolean;
  client_id: string;
  client_secret: string;
  scopes: string[];
  admission_mode: AdmissionMode;
  default_role_id: string;
  group_allowlist: string[];
  group_claim: string;
  group_mappings: GroupMappingRow[];
  scim_subject_source: ScimSubjectSource;
};

type Props =
  | { mode: "create" }
  | { mode: "show" | "edit"; providerId: string };

function isRoleForbiddenForDefault(role: RoleRow): boolean {
  if (role.key === "super_admin") return true;
  return role.permissions.some((p) => GRANTING_PERMISSIONS.has(p));
}

function toGroupMappingRows(mappings: GroupMapping[]): GroupMappingRow[] {
  return mappings.map((m) => ({
    externalGroup: m.external_group,
    platformGroupKey: m.group_key,
  }));
}

function toGroupMappingsList(rows: GroupMappingRow[]): GroupMapping[] {
  const result: GroupMapping[] = [];
  for (const row of rows) {
    const ext = row.externalGroup.trim();
    const key = row.platformGroupKey.trim();
    if (ext && key) {
      result.push({ external_group: ext, group_key: key });
    }
  }
  return result;
}

function fixedCallbackUrl(provider?: IdentityProvider | null): string | null {
  if (provider) return provider.callback_url;
  if (typeof window !== "undefined") {
    return `${window.location.origin}/api/auth/sso/callback`;
  }
  return "/api/auth/sso/callback";
}

function providerToFormValues(p: IdentityProvider): FormValues {
  return {
    display_name: p.display_name,
    issuer: p.issuer,
    enabled: p.enabled,
    console_sso_enabled: p.console_sso_enabled,
    client_id: p.client_id,
    client_secret: "",
    scopes: p.scopes,
    admission_mode: p.admission_mode,
    default_role_id: p.default_role_id ?? "",
    group_allowlist: p.group_allowlist,
    group_claim: p.group_claim,
    group_mappings: toGroupMappingRows(p.group_mappings),
    scim_subject_source: p.scim_subject_source,
  };
}

function validateProviderForm(
  values: FormValues,
  isCreate: boolean,
  hasExistingSecret: boolean,
  t: (key: string) => string,
) {
  const errors: Partial<Record<keyof FormValues, string>> = {};
  if (!values.display_name.trim()) {
    errors.display_name = t("common.required");
  }
  if (!values.issuer.trim()) {
    errors.issuer = t("common.required");
  }
  if (values.console_sso_enabled) {
    if (!values.client_id.trim()) {
      errors.client_id = t("common.required");
    }
    if ((isCreate || !hasExistingSecret) && !values.client_secret.trim()) {
      errors.client_secret = t("common.required");
    }
    if (!values.scopes.includes("openid")) {
      errors.scopes = t("identityProviders.validation.openidRequired");
    }
  }
  if (values.admission_mode !== "manual" && !values.default_role_id) {
    errors.default_role_id = t("common.required");
  }
  if (
    values.admission_mode === "auto_groups" &&
    values.group_allowlist.length === 0
  ) {
    errors.group_allowlist = t("identityProviders.validation.allowlistRequired");
  }
  return errors;
}

export function IdentityProviderRecord(props: Props) {
  if (props.mode === "create") {
    return <IdentityProviderCreate />;
  }
  return (
    <IdentityProviderExisting mode={props.mode} providerId={props.providerId} />
  );
}

function useReferenceCatalogs() {
  const t = useTranslate();
  const [roles, setRoles] = useState<RoleRow[]>([]);
  const [groups, setGroups] = useState<UserGroup[]>([]);

  useEffect(() => {
    let active = true;
    const controller = new AbortController();
    Promise.all([
      listRoles({ limit: 200, offset: 0, signal: controller.signal }),
      listUserGroups({ limit: 200, offset: 0, signal: controller.signal }),
    ])
      .then(([rolesRes, groupsRes]) => {
        if (!active) return;
        setRoles(rolesRes.items);
        setGroups(groupsRes.items);
      })
      .catch((err) => {
        if (!active) return;
        presentProblemNotification(t, err);
      });
    return () => {
      active = false;
      controller.abort();
    };
  }, [t]);

  const safeRoleOptions = useMemo(
    () =>
      roles
        .filter((r) => !isRoleForbiddenForDefault(r))
        .map((r) => ({ value: r.id, label: `${r.name} (${r.key})` })),
    [roles],
  );

  const userGroupOptions = useMemo(
    () =>
      groups.map((g) => ({ value: g.key, label: `${g.name} (${g.key})` })),
    [groups],
  );

  return { roles, groups, safeRoleOptions, userGroupOptions };
}

function IdentityProviderCreate() {
  const t = useTranslate();
  const { open } = useNotification();
  const nav = useConsoleNavigation();
  const { safeRoleOptions, userGroupOptions } = useReferenceCatalogs();

  const form = useConsoleForm<FormValues>({
    initialValues: {
      display_name: "",
      issuer: "",
      enabled: true,
      console_sso_enabled: false,
      client_id: "",
      client_secret: "",
      scopes: ["openid", "profile", "email"],
      admission_mode: "manual",
      default_role_id: "",
      group_allowlist: [],
      group_claim: "groups",
      group_mappings: [],
      scim_subject_source: "external_id",
    },
    validate: (values) => validateProviderForm(values, true, false, t),
  });

  function buildPayload(values: FormValues): IdentityProviderWrite {
    return {
      display_name: values.display_name.trim(),
      issuer: values.issuer.trim(),
      enabled: values.enabled,
      console_sso_enabled: values.console_sso_enabled,
      client_id: values.console_sso_enabled
        ? values.client_id.trim()
        : undefined,
      client_secret:
        values.console_sso_enabled && values.client_secret.trim()
          ? values.client_secret.trim()
          : undefined,
      scopes: values.scopes,
      admission_mode: values.admission_mode,
      auto_provision: values.admission_mode !== "manual",
      default_role_id: values.default_role_id || null,
      group_allowlist:
        values.admission_mode === "auto_groups" ? values.group_allowlist : [],
      group_claim: values.group_claim.trim() || "groups",
      group_mappings: toGroupMappingsList(values.group_mappings),
      scim_subject_source: values.scim_subject_source,
    };
  }

  return (
    <PageChrome
      title={t("identityProviders.createTitle")}
      actions={
        <HeaderActions
          standard={
            <>
              <Button
                component={ConsoleLink}
                href="/console/identity-providers"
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
                  {t("identityProviders.createSubmit")}
                </Button>
              </HeaderAction>
            </>
          }
        />
      }
    >
      <form
        id={FORM_ID}
        noValidate
        onSubmit={form.onSubmit((values) => {
          void createIdentityProvider(buildPayload(values))
            .then((created) => {
              form.markSaved();
              suppressLeaveGuard();
              open?.({
                type: "success",
                message: t("identityProviders.created"),
              });
              nav.push(`/console/identity-providers/${created.provider.id}`);
            })
            .catch((err: unknown) => {
              presentSaveFailure(t, err, form.applyApiError);
            });
        })}
      >
        <IdentityProviderConfigFields
          form={form}
          editable
          isCreate
          provider={null}
          safeRoleOptions={safeRoleOptions}
          userGroupOptions={userGroupOptions}
        />
      </form>
    </PageChrome>
  );
}

function IdentityProviderExisting({
  mode,
  providerId,
}: {
  mode: "show" | "edit";
  providerId: string;
}) {
  const t = useTranslate();
  const { open } = useNotification();
  const nav = useConsoleNavigation();
  const { safeRoleOptions, userGroupOptions } = useReferenceCatalogs();
  const { data: canEdit } = useCan({
    resource: ModuleId.identityProviders,
    action: ModuleAction.edit,
  });
  const { data: canDelete } = useCan({
    resource: ModuleId.identityProviders,
    action: ModuleAction.delete,
  });

  const [provider, setProvider] = useState<IdentityProvider | null>(null);
  const [loading, setLoading] = useState(true);
  const [testing, setTesting] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [activeTab, setActiveTab] = useState<string>("config");
  const deleteConfirm = useConfirmAction<IdentityProvider>();

  const form = useConsoleForm<FormValues>({
    initialValues: {
      display_name: "",
      issuer: "",
      enabled: true,
      console_sso_enabled: false,
      client_id: "",
      client_secret: "",
      scopes: ["openid", "profile", "email"],
      admission_mode: "manual",
      default_role_id: "",
      group_allowlist: [],
      group_claim: "groups",
      group_mappings: [],
      scim_subject_source: "external_id",
    },
    validate: (values) =>
      validateProviderForm(
        values,
        false,
        Boolean(provider?.client_secret_configured),
        t,
      ),
  });

  const loadProvider = useCallback(async () => {
    setLoading(true);
    try {
      const res = await getIdentityProvider(providerId);
      setProvider(res.provider);
      const next = providerToFormValues(res.provider);
      form.setValues(next);
      form.resetDirty(next);
    } catch (err: unknown) {
      presentProblemNotification(t, err);
    } finally {
      setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [providerId]);

  useEffect(() => {
    void loadProvider();
  }, [loadProvider]);

  async function handleTestConnection() {
    if (!provider || testing) return;
    setTesting(true);
    try {
      const res = await testIdentityProvider(provider.id);
      open?.({
        type: "success",
        message: `${t("identityProviders.testOk")}: ${res.issuer}`,
      });
    } catch (err: unknown) {
      presentProblemNotification(t, err);
    } finally {
      setTesting(false);
    }
  }

  async function handleConfirmDelete() {
    if (!provider || deleting) return;
    setDeleting(true);
    try {
      await deleteIdentityProvider(provider.id);
      open?.({ type: "success", message: t("identityProviders.deleted") });
      deleteConfirm.close();
      suppressLeaveGuard();
      nav.push("/console/identity-providers");
    } catch (err: unknown) {
      presentProblemNotification(t, err);
    } finally {
      setDeleting(false);
    }
  }

  if (loading || !provider) {
    return (
      <PageChrome title={t("identityProviders.title")}>
        <PageBodySkeleton />
      </PageChrome>
    );
  }

  const editable = mode === "edit";

  return (
    <PageChrome
      title={provider.display_name}
      actions={
        editable ? (
          <HeaderActions
            standard={
              <>
                <Button
                  component={ConsoleLink}
                  href={`/console/identity-providers/${provider.id}`}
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
              <Button
                variant="default"
                size="sm"
                loading={testing}
                onClick={() => void handleTestConnection()}
              >
                {t("identityProviders.test")}
              </Button>
            }
            standard={
              <>
                {canEdit?.can ? (
                  <Button
                    component={ConsoleLink}
                    href={`/console/identity-providers/${provider.id}/edit`}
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
                    onClick={() => deleteConfirm.open(provider)}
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
      <Tabs value={activeTab} onChange={(val) => setActiveTab(val ?? "config")}>
        <Tabs.List mb="md">
          <Tabs.Tab value="config">{t("identityProviders.tabs.config")}</Tabs.Tab>
          <Tabs.Tab value="scim">
            {t("identityProviders.tabs.scim")} ({provider.active_scim_token_count})
          </Tabs.Tab>
          <Tabs.Tab value="clients">
            {t("identityProviders.tabs.clients")} ({provider.oauth_client_count})
          </Tabs.Tab>
        </Tabs.List>

        <Tabs.Panel value="config">
          <form
            id={FORM_ID}
            noValidate
            onSubmit={form.onSubmit((values) => {
              const payload: Partial<IdentityProviderWrite> = {
                display_name: values.display_name.trim(),
                issuer: values.issuer.trim(),
                enabled: values.enabled,
                console_sso_enabled: values.console_sso_enabled,
                client_id: values.console_sso_enabled
                  ? values.client_id.trim()
                  : undefined,
                scopes: values.scopes,
                admission_mode: values.admission_mode,
                auto_provision: values.admission_mode !== "manual",
                default_role_id: values.default_role_id || null,
                group_allowlist:
                  values.admission_mode === "auto_groups"
                    ? values.group_allowlist
                    : [],
                group_claim: values.group_claim.trim() || "groups",
                group_mappings: toGroupMappingsList(values.group_mappings),
                scim_subject_source: values.scim_subject_source,
              };
              if (values.console_sso_enabled && values.client_secret.trim()) {
                payload.client_secret = values.client_secret.trim();
              }
              void patchIdentityProvider(provider.id, payload)
                .then((updated) => {
                  setProvider(updated.provider);
                  const next = providerToFormValues(updated.provider);
                  form.setValues(next);
                  form.resetDirty(next);
                  form.markSaved();
                  suppressLeaveGuard();
                  open?.({
                    type: "success",
                    message: t("identityProviders.updated"),
                  });
                  nav.push(`/console/identity-providers/${updated.provider.id}`);
                })
                .catch((err: unknown) => {
                  presentSaveFailure(t, err, form.applyApiError);
                });
            })}
          >
            <IdentityProviderConfigFields
              form={form}
              editable={editable}
              isCreate={false}
              provider={provider}
              safeRoleOptions={safeRoleOptions}
              userGroupOptions={userGroupOptions}
            />
          </form>
        </Tabs.Panel>

        <Tabs.Panel value="scim">
          <ScimTokensPanel provider={provider} />
        </Tabs.Panel>

        <Tabs.Panel value="clients">
          <AssociatedOAuthClientsPanel provider={provider} />
        </Tabs.Panel>
      </Tabs>

      <ConfirmActionModal
        opened={deleteConfirm.opened}
        onClose={deleteConfirm.close}
        title={t("identityProviders.deleteConfirmTitle")}
        body={t("identityProviders.deleteConfirmBody", {
          name: provider.display_name,
        })}
        confirmLabel={t("actions.delete")}
        confirmColor="red"
        loading={deleting}
        onConfirm={() => void handleConfirmDelete()}
      />
    </PageChrome>
  );
}

function IdentityProviderConfigFields({
  form,
  editable,
  isCreate,
  provider,
  safeRoleOptions,
  userGroupOptions,
}: {
  form: ReturnType<typeof useConsoleForm<FormValues>>;
  editable: boolean;
  isCreate: boolean;
  provider: IdentityProvider | null;
  safeRoleOptions: { value: string; label: string }[];
  userGroupOptions: { value: string; label: string }[];
}) {
  const t = useTranslate();
  const [discovering, setDiscovering] = useState(false);
  const [discoveryResult, setDiscoveryResult] = useState<
    | { ok: true; data: IdentityProviderTestResult }
    | { ok: false; detail: string }
    | null
  >(null);

  const callbackUrl = fixedCallbackUrl(provider);

  async function handleDiscoverPreview() {
    const issuer = form.values.issuer.trim();
    if (!issuer || discovering) return;
    setDiscovering(true);
    try {
      const res = await discoverIdentityProviderPreview(issuer);
      setDiscoveryResult({ ok: true, data: res });
      form.setFieldValue("issuer", res.issuer);
    } catch (err: unknown) {
      setDiscoveryResult({
        ok: false,
        detail: err instanceof Error ? err.message : t("identityProviders.discoverFailed"),
      });
    } finally {
      setDiscovering(false);
    }
  }

  return (
    <Stack gap="lg">
      <FormSection
        title={t("identityProviders.sections.trustAnchor")}
        description={t("identityProviders.sections.trustAnchorHint")}
      >
        <TextField
          editable={editable}
          required
          label={t("identityProviders.fields.displayName")}
          placeholder="Okta Workforce"
          {...form.getInputProps("display_name")}
        />

        <Group align="flex-end" gap="sm" wrap="nowrap">
          <TextField
            editable={editable}
            required
            style={{ flex: 1 }}
            label={t("identityProviders.fields.issuer")}
            description={t("identityProviders.fields.issuerHint")}
            placeholder="https://example.okta.com/oauth2/default"
            {...form.getInputProps("issuer")}
          />
          {editable ? (
            <Button
              variant="default"
              loading={discovering}
              disabled={!form.values.issuer.trim()}
              onClick={() => void handleDiscoverPreview()}
            >
              {t("identityProviders.discoverPreview")}
            </Button>
          ) : null}
        </Group>

        {discoveryResult ? (
          <Callout
            tone={discoveryResult.ok ? "info" : "notice"}
            title={
              discoveryResult.ok
                ? t("identityProviders.discoverOk")
                : t("identityProviders.discoverFailed")
            }
          >
            {discoveryResult.ok ? (
              <Stack gap={4}>
                <Text size="sm">
                  {t("identityProviders.discoveredIssuer")}:{" "}
                  <Code>{discoveryResult.data.issuer}</Code>
                </Text>
                <Text size="xs" c="dimmed">
                  JWKS: <Code>{discoveryResult.data.jwks_uri}</Code>
                </Text>
              </Stack>
            ) : (
              <Text size="sm">{discoveryResult.detail}</Text>
            )}
          </Callout>
        ) : null}

        <SwitchField
          editable={editable}
          label={t("identityProviders.fields.enabled")}
          checked={form.values.enabled}
          onChange={(e) =>
            form.setFieldValue("enabled", e.currentTarget.checked)
          }
        />
      </FormSection>

      <FormSection
        title={t("identityProviders.sections.consoleSso")}
        description={t("identityProviders.sections.consoleSsoHint")}
      >
        <SwitchField
          editable={editable}
          label={t("identityProviders.fields.consoleSsoEnabled")}
          description={t("identityProviders.fields.consoleSsoEnabledHint")}
          checked={form.values.console_sso_enabled}
          onChange={(e) =>
            form.setFieldValue("console_sso_enabled", e.currentTarget.checked)
          }
        />

        {form.values.console_sso_enabled ? (
          <>
            <Callout
              tone={callbackUrl ? "info" : "notice"}
              title={t("identityProviders.callbackUrlTitle")}
            >
              {callbackUrl ? (
                <Stack gap="xs">
                  <Text size="sm">{t("identityProviders.callbackUrlHint")}</Text>
                  <Group gap="xs" wrap="wrap">
                    <Code>{callbackUrl}</Code>
                    <Button
                      size="xs"
                      variant="default"
                      onClick={() => void copyText(callbackUrl)}
                    >
                      {t("common.copy.label")}
                    </Button>
                  </Group>
                </Stack>
              ) : (
                <Text size="sm">
                  {t("identityProviders.callbackUrlUnavailable")}
                </Text>
              )}
            </Callout>

            <TextField
              editable={editable}
              required
              label={t("identityProviders.fields.clientId")}
              {...form.getInputProps("client_id")}
            />

            {editable ? (
              <PasswordInput
                required={isCreate || !provider?.client_secret_configured}
                label={t("identityProviders.fields.clientSecret")}
                description={
                  !isCreate && provider?.client_secret_configured
                    ? t("identityProviders.fields.clientSecretKeepHint")
                    : undefined
                }
                {...form.getInputProps("client_secret")}
              />
            ) : (
              <TextField
                editable={false}
                label={t("identityProviders.fields.clientSecret")}
                value={
                  provider?.client_secret_configured
                    ? t("identityProviders.secretConfigured")
                    : t("identityProviders.secretMissing")
                }
              />
            )}

            <TagsField
              editable={editable}
              required
              label={t("identityProviders.fields.scopes")}
              description={t("identityProviders.fields.scopesHint")}
              {...form.getInputProps("scopes")}
            />
          </>
        ) : (
          <Callout tone="info" title={t("identityProviders.headlessTitle")}>
            <Text size="sm">{t("identityProviders.headlessHint")}</Text>
          </Callout>
        )}
      </FormSection>

      <FormSection
        title={t("identityProviders.sections.admission")}
        description={t("identityProviders.sections.admissionHint")}
      >
        <Stack gap="xs">
          <Text size="sm" fw={500}>
            {t("identityProviders.fields.admissionMode")}
          </Text>
          <SegmentedField
            editable={editable}
            value={form.values.admission_mode}
            onChange={(val) =>
              form.setFieldValue("admission_mode", val as AdmissionMode)
            }
            data={[
              {
                value: "manual",
                label: t("identityProviders.admissionModes.manual"),
              },
              {
                value: "auto_all",
                label: t("identityProviders.admissionModes.autoAll"),
              },
              {
                value: "auto_groups",
                label: t("identityProviders.admissionModes.autoGroups"),
              },
            ]}
            helper={t(
              `identityProviders.admissionModeHelp.${form.values.admission_mode}`,
            )}
          />
        </Stack>

        {form.values.admission_mode === "auto_groups" ? (
          <TagsField
            editable={editable}
            required
            label={t("identityProviders.fields.groupAllowlist")}
            description={t("identityProviders.fields.groupAllowlistHint")}
            {...form.getInputProps("group_allowlist")}
          />
        ) : null}

        <SelectField
          editable={editable}
          required={form.values.admission_mode !== "manual"}
          clearable={form.values.admission_mode === "manual"}
          searchable
          label={t("identityProviders.fields.defaultRole")}
          description={t("identityProviders.fields.defaultRoleHint")}
          data={safeRoleOptions}
          {...form.getInputProps("default_role_id")}
        />

        <TextField
          editable={editable}
          label={t("identityProviders.fields.groupClaim")}
          description={t("identityProviders.fields.groupClaimHint")}
          {...form.getInputProps("group_claim")}
        />

        <Stack gap="xs">
          <Group justify="space-between" align="center">
            <div>
              <Text size="sm" fw={500}>
                {t("identityProviders.fields.groupMappings")}
              </Text>
              <Text size="xs" c="dimmed">
                {t("identityProviders.fields.groupMappingsHint")}
              </Text>
            </div>
            {editable ? (
              <Button
                size="xs"
                variant="light"
                onClick={() =>
                  form.setFieldValue("group_mappings", [
                    ...form.values.group_mappings,
                    { externalGroup: "", platformGroupKey: "" },
                  ])
                }
              >
                {t("identityProviders.addGroupMapping")}
              </Button>
            ) : null}
          </Group>

          {form.values.group_mappings.length === 0 ? (
            <Text size="sm" c="dimmed">
              {t("identityProviders.noGroupMappings")}
            </Text>
          ) : (
            <Stack gap="xs">
              {form.values.group_mappings.map((row, index) =>
                editable ? (
                  <Group key={index} gap="sm" align="flex-end">
                    <TextInput
                      style={{ flex: 1 }}
                      label={
                        index === 0
                          ? t("identityProviders.externalGroup")
                          : undefined
                      }
                      placeholder="eng-admins"
                      value={row.externalGroup}
                      onChange={(e) => {
                        const next = [...form.values.group_mappings];
                        next[index] = {
                          ...next[index],
                          externalGroup: e.currentTarget.value,
                        };
                        form.setFieldValue("group_mappings", next);
                      }}
                    />
                    <Select
                      style={{ flex: 1 }}
                      searchable
                      label={
                        index === 0
                          ? t("identityProviders.platformGroup")
                          : undefined
                      }
                      placeholder={t("identityProviders.selectPlatformGroup")}
                      data={userGroupOptions}
                      value={row.platformGroupKey || null}
                      onChange={(val) => {
                        const next = [...form.values.group_mappings];
                        next[index] = {
                          ...next[index],
                          platformGroupKey: val ?? "",
                        };
                        form.setFieldValue("group_mappings", next);
                      }}
                    />
                    <Button
                      size="xs"
                      color="red"
                      variant="subtle"
                      onClick={() => {
                        form.setFieldValue(
                          "group_mappings",
                          form.values.group_mappings.filter(
                            (_, i) => i !== index,
                          ),
                        );
                      }}
                    >
                      {t("actions.delete")}
                    </Button>
                  </Group>
                ) : (
                  <Group key={index} gap="xs">
                    <Code>{row.externalGroup}</Code>
                    <Text size="sm" c="dimmed">
                      →
                    </Text>
                    <Badge variant="light">{row.platformGroupKey}</Badge>
                  </Group>
                ),
              )}
            </Stack>
          )}
        </Stack>

        <Stack gap="xs">
          <Text size="sm" fw={500}>
            {t("identityProviders.fields.scimSubjectSource")}
          </Text>
          <SegmentedField
            editable={editable}
            value={form.values.scim_subject_source}
            onChange={(val) =>
              form.setFieldValue(
                "scim_subject_source",
                val as ScimSubjectSource,
              )
            }
            data={[
              {
                value: "external_id",
                label: t("identityProviders.scimSubjectSources.externalId"),
              },
              {
                value: "user_name",
                label: t("identityProviders.scimSubjectSources.userName"),
              },
            ]}
            helper={t("identityProviders.fields.scimSubjectSourceHint")}
          />
        </Stack>
      </FormSection>
    </Stack>
  );
}

function AssociatedOAuthClientsPanel({
  provider,
}: {
  provider: IdentityProvider;
}) {
  const t = useTranslate();
  const showInstant = useShowInstant();
  const { data: canCreateClient } = useCan({
    resource: ModuleId.oauthClients,
    action: ModuleAction.create,
  });

  const fetchClients = useCallback(
    ({ limit, offset }: { limit: number; offset: number }) =>
      listOAuthClients({ provider_id: provider.id, limit, offset }),
    [provider.id],
  );

  const list = usePagedList<OAuthClient>({
    pageSize: 20,
    fetch: fetchClients,
    resetDeps: [provider.id],
  });

  return (
    <Stack gap="md">
      <Group justify="space-between" align="center">
        <Text size="sm" c="dimmed">
          {t("identityProviders.associatedClientsHint")}
        </Text>
        {canCreateClient?.can ? (
          <Button
            component={ConsoleLink}
            href={`/console/oauth-clients/new?provider_id=${encodeURIComponent(provider.id)}`}
            size="sm"
          >
            {t("identityProviders.createAssociatedClient")}
          </Button>
        ) : null}
      </Group>

      <ListTable
        list={list}
        columnCount={5}
        emptyMessage={t("identityProviders.noAssociatedClients")}
        head={
          <Table.Tr>
            <Table.Th>{t("oauthClients.fields.name")}</Table.Th>
            <Table.Th>{t("oauthClients.fields.clientId")}</Table.Th>
            <Table.Th>{t("oauthClients.fields.surfaces")}</Table.Th>
            <Table.Th>{t("oauthClients.fields.status")}</Table.Th>
            <Table.Th>{t("oauthClients.fields.lastUsed")}</Table.Th>
          </Table.Tr>
        }
      >
        {list.items.map((client) => (
          <Table.Tr key={client.id}>
            <Table.Td>
              <ConsoleLink href={`/console/oauth-clients/${client.id}`}>
                {client.name}
              </ConsoleLink>
            </Table.Td>
            <Table.Td>
              <Code>{client.client_id}</Code>
            </Table.Td>
            <Table.Td>{client.allowed_surfaces.join(", ")}</Table.Td>
            <Table.Td>
              <Badge color={client.enabled ? "green" : "gray"} variant="light">
                {client.enabled
                  ? t("oauthClients.status.enabled")
                  : t("oauthClients.status.disabled")}
              </Badge>
            </Table.Td>
            <Table.Td>{showInstant(client.last_used_at)}</Table.Td>
          </Table.Tr>
        ))}
      </ListTable>
    </Stack>
  );
}
