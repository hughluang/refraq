"use client";

import {
  Badge,
  Box,
  Button,
  Code,
  Group,
  Paper,
  SimpleGrid,
  Stack,
  Table,
  Text,
  TextInput,
  Tooltip,
} from "@mantine/core";
import { useCan, useNotification, useTranslate } from "@refinedev/core";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { DisplayField } from "@/components/display/DisplayField";
import { ListTable } from "@/components/display/ListTable";
import { RecordReference } from "@/components/display/RecordReference";
import { StatusBadge } from "@/components/display/StatusBadge";
import {
  presentIdentityProviderEnabled,
  presentOAuthClientEnabled,
} from "@/components/display/statusTone";
import { Callout } from "@/components/feedback/Callout";
import { presentProblemNotification } from "@/components/feedback/presentProblemNotification";
import { presentSaveFailure } from "@/components/feedback/presentSaveFailure";
import { FormSection } from "@/components/form/FormSection";
import { PasswordInput } from "@/components/form/PasswordInput";
import { SegmentedField } from "@/components/form/SegmentedField";
import { RecordPicker } from "@/components/form/RecordPicker";
import {
  RECORD_PICKER_LIMIT, resolveEach, roleRecordAdapter, type PagedRecordPickerAdapter,
} from "@/components/form/recordPickerAdapters";
import { SwitchField } from "@/components/form/SwitchField";
import { TagsField } from "@/components/form/TagsField";
import { TextField } from "@/components/form/TextField";
import { useConsoleForm } from "@/components/form/useConsoleForm";
import { ChevronDownIcon, ChevronUpIcon } from "@/components/icons";
import { PageTabs, useConsoleTab } from "@/components/layout/consoleTabs";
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
} from "@/features/identity/identity-providers/api";
import { ProviderCascadeModal } from "@/features/identity/identity-providers/ProviderCascadeModal";
import { ScimTokensPanel } from "@/features/identity/identity-providers/ScimTokensPanel";
import type {
  AdmissionMode,
  GroupMapping,
  IdentityProvider,
  IdentityProviderTestResult,
  IdentityProviderWrite,
  ScimSubjectSource,
} from "@/features/identity/identity-providers/types";
import {
  CopyableValue,
  CopyButtonWithToast,
} from "@/features/identity/oauth-clients/CopyableValue";
import { listOAuthClients } from "@/features/identity/oauth-clients/api";
import type { OAuthClient } from "@/features/identity/oauth-clients/types";
import { listRoles } from "@/features/identity/roles/api";
import type { RoleRow } from "@/features/identity/roles/types";
import { listUserGroups } from "@/features/identity/subjects/api";
import type { UserGroup } from "@/features/identity/subjects/types";
import { useConfirmAction } from "@/hooks/useConfirmAction";
import { useShowInstant } from "@/hooks/useFormatInstant";
import { usePagedList } from "@/hooks/usePagedList";
import { ApiError } from "@/lib/api";

const FORM_ID = "identity-provider-record-form";
const LIST_HREF = "/console/identity-providers";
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
  if (isCreate && !values.issuer.trim()) {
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

const defaultRoles: PagedRecordPickerAdapter = {
  async searchPage(q, offset, signal) {
    const page = await listRoles({ q, offset, limit: RECORD_PICKER_LIMIT, signal });
    const items = page.items.filter(role => !isRoleForbiddenForDefault(role))
      .map(({ id, key, name }) => ({ id, key, name }));
    const end = offset + page.items.length;
    return { items, nextOffset: page.items.length && end < page.total ? end : null };
  },
  resolve: roleRecordAdapter().resolve,
};

function groupByKey(group: UserGroup) {
  return { id: group.key, key: group.key, name: group.name };
}

const mappedGroups: PagedRecordPickerAdapter = {
  async searchPage(q, offset, signal) {
    const page = await listUserGroups({ q, offset, limit: RECORD_PICKER_LIMIT, signal });
    const end = offset + page.items.length;
    return { items: page.items.map(groupByKey), nextOffset: page.items.length && end < page.total ? end : null };
  },
  resolve(keys, signal) {
    return resolveEach(keys, async key => {
      let offset = 0;
      while (true) {
        signal.throwIfAborted();
        const page = await listUserGroups({ q: key, offset, limit: RECORD_PICKER_LIMIT, signal });
        const match = page.items.find(group => group.key === key);
        if (match) return groupByKey(match);
        offset += page.items.length;
        if (offset >= page.total) return { id: key, error: "missing" };
        if (!page.items.length) return { id: key, error: "unavailable", retry: true };
      }
    });
  },
};

function IdentityProviderCreate() {
  const t = useTranslate();
  const { open } = useNotification();
  const nav = useConsoleNavigation();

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
              nav.push(`${LIST_HREF}/${created.provider.id}/edit`);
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
  const [loadFailed, setLoadFailed] = useState(false);
  const [notFound, setNotFound] = useState(false);
  const [testing, setTesting] = useState(false);
  const [mutating, setMutating] = useState(false);
  const deleteConfirm = useConfirmAction<IdentityProvider>();
  const disableConfirm = useConfirmAction<IdentityProvider>();
  const loadRef = useRef<() => void>(() => undefined);

  const tabMeta = useMemo(
    () => [
      { value: "config" },
      { value: "scim" },
      { value: "clients" },
    ],
    [],
  );
  const consoleTab = useConsoleTab(tabMeta);
  const tab = consoleTab.value;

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
    setLoadFailed(false);
    setNotFound(false);
    try {
      const res = await getIdentityProvider(providerId);
      setProvider(res.provider);
      const next = providerToFormValues(res.provider);
      form.setValues(next);
      form.resetDirty(next);
      form.markSaved();
    } catch (err: unknown) {
      if (
        err instanceof ApiError &&
        err.status === 404 &&
        err.code === "IDENTITY_PROVIDER_NOT_FOUND"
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
  }, [providerId]);

  loadRef.current = () => void loadProvider();

  useEffect(() => {
    void loadProvider();
  }, [loadProvider]);

  useEffect(() => {
    if (mode !== "edit" || canEdit?.can !== false) return;
    suppressLeaveGuard();
    const suffix = tab && tab !== "config" ? `?tab=${encodeURIComponent(tab)}` : "";
    nav.replace(`${LIST_HREF}/${providerId}${suffix}`);
  }, [canEdit?.can, mode, nav, providerId, tab]);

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

  async function handleEnable() {
    if (!provider || mutating) return;
    setMutating(true);
    try {
      const updated = await patchIdentityProvider(provider.id, { enabled: true });
      setProvider(updated.provider);
      const next = providerToFormValues(updated.provider);
      form.setValues(next);
      form.resetDirty(next);
      open?.({
        type: "success",
        message: t("identityProviders.enabledNotice"),
      });
    } catch (err: unknown) {
      presentProblemNotification(t, err);
    } finally {
      setMutating(false);
    }
  }

  async function handleConfirmDisable(disableBoundUsers: boolean) {
    if (!provider || mutating) return;
    setMutating(true);
    try {
      const updated = await patchIdentityProvider(
        provider.id,
        { enabled: false },
        { disableBoundUsers },
      );
      setProvider(updated.provider);
      const next = providerToFormValues(updated.provider);
      form.setValues(next);
      form.resetDirty(next);
      disableConfirm.close();
      open?.({
        type: "success",
        message: t("identityProviders.disabledNotice"),
      });
    } catch (err: unknown) {
      presentProblemNotification(t, err);
    } finally {
      setMutating(false);
    }
  }

  async function handleConfirmDelete(disableBoundUsers: boolean) {
    if (!provider || mutating) return;
    setMutating(true);
    try {
      await deleteIdentityProvider(provider.id, { disableBoundUsers });
      open?.({ type: "success", message: t("identityProviders.deleted") });
      deleteConfirm.close();
      suppressLeaveGuard();
      nav.push(LIST_HREF);
    } catch (err: unknown) {
      presentProblemNotification(t, err);
    } finally {
      setMutating(false);
    }
  }

  if (mode === "edit" && canEdit?.can !== true) {
    return <PageChrome title={t("identityProviders.title")} status="loading" />;
  }

  if (loading || notFound || loadFailed || !provider) {
    return (
      <PageChrome
        title={t("identityProviders.title")}
        status={notFound ? "notFound" : loadFailed ? "unloaded" : "loading"}
        onRetry={loadFailed ? () => void loadProvider() : undefined}
      />
    );
  }

  const editable = mode === "edit" && Boolean(canEdit?.can);
  const tabSuffix =
    tab && tab !== "config" ? `?tab=${encodeURIComponent(tab)}` : "";
  const deleteBlocked = provider.oauth_client_count > 0;
  const deleteButton = canDelete?.can ? (
    <Tooltip
      label={t("identityProviders.deleteInUseHint", {
        count: provider.oauth_client_count,
      })}
      disabled={!deleteBlocked}
    >
      <Box component="span" style={{ display: "inline-flex" }}>
        <Button
          color="red"
          variant="light"
          size="sm"
          disabled={deleteBlocked}
          onClick={() => deleteConfirm.open(provider)}
        >
          {t("actions.delete")}
        </Button>
      </Box>
    </Tooltip>
  ) : null;

  return (
    <PageTabs
      tabs={[
        {
          value: "config",
          label: t("identityProviders.tabs.config"),
          panel: null,
        },
        {
          value: "scim",
          label: `${t("identityProviders.tabs.scim")} (${provider.active_scim_token_count})`,
          panel: null,
        },
        {
          value: "clients",
          label: `${t("identityProviders.tabs.clients")} (${provider.oauth_client_count})`,
          panel: null,
        },
      ]}
      value={tab}
      onChange={consoleTab.setTab}
    >
      {({ list }) => (
        <PageChrome
          title={t("identityProviders.title")}
          recordTitle={provider.display_name}
          titleExtra={
            <StatusBadge {...presentIdentityProviderEnabled(provider.enabled)} />
          }
          recent={{
            moduleId: "identity-providers",
            title: provider.display_name,
          }}
          tabs={list}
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
                    {t("identityProviders.backToList")}
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    variant="light"
                    disabled={form.dirty || form.submitting}
                    onClick={() => void loadProvider()}
                  >
                    {t("jobs.refresh")}
                  </Button>
                </>
              }
              lifecycle={
                <>
                  <Button
                    variant="default"
                    size="sm"
                    loading={testing}
                    onClick={() => void handleTestConnection()}
                  >
                    {t("identityProviders.test")}
                  </Button>
                  {!editable && canEdit?.can ? (
                    <Button
                      variant="default"
                      size="sm"
                      loading={mutating}
                      onClick={() => {
                        if (provider.enabled) {
                          disableConfirm.open(provider);
                        } else {
                          void handleEnable();
                        }
                      }}
                    >
                      {provider.enabled
                        ? t("identityProviders.disable")
                        : t("identityProviders.enable")}
                    </Button>
                  ) : null}
                </>
              }
              standard={
                editable ? (
                  <>
                    <Button
                      component={ConsoleLink}
                      href={`${LIST_HREF}/${provider.id}${tabSuffix}`}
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
                    {deleteButton}
                  </>
                ) : (
                  <>
                    {canEdit?.can ? (
                      <Button
                        component={ConsoleLink}
                        href={`${LIST_HREF}/${provider.id}/edit${tabSuffix}`}
                        variant="light"
                        size="sm"
                      >
                        {t("actions.edit")}
                      </Button>
                    ) : null}
                    {deleteButton}
                  </>
                )
              }
            />
          }
        >
          <div hidden={tab !== "config"}>
            <form
              id={FORM_ID}
              noValidate
              onSubmit={form.onSubmit(
                (values) => {
                  const payload: Partial<IdentityProviderWrite> = {
                    display_name: values.display_name.trim(),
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
                  if (
                    values.console_sso_enabled &&
                    values.client_secret.trim()
                  ) {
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
                    })
                    .catch((err: unknown) => {
                      presentSaveFailure(t, err, form.applyApiError);
                    });
                },
                () => {
                  consoleTab.setTab("config");
                },
              )}
            >
              <IdentityProviderConfigFields
                form={form}
                editable={editable}
                isCreate={false}
                provider={provider}
              />
            </form>
          </div>

          {tab === "scim" ? (
            <ScimTokensPanel
              provider={provider}
              onEditMatchRule={
                canEdit?.can
                  ? () => {
                      if (editable) {
                        consoleTab.setTab("config");
                      } else {
                        nav.push(`${LIST_HREF}/${provider.id}/edit?tab=config`);
                      }
                    }
                  : undefined
              }
              onTokensChanged={() => void loadProvider()}
            />
          ) : null}

          {tab === "clients" ? (
            <AssociatedOAuthClientsPanel provider={provider} />
          ) : null}

          <ProviderCascadeModal
            mode="disable"
            provider={disableConfirm.pending}
            opened={disableConfirm.opened}
            loading={mutating}
            onClose={disableConfirm.close}
            onConfirm={(disableBoundUsers) =>
              void handleConfirmDisable(disableBoundUsers)
            }
          />

          <ProviderCascadeModal
            mode="delete"
            provider={deleteConfirm.pending}
            opened={deleteConfirm.opened}
            loading={mutating}
            onClose={deleteConfirm.close}
            onConfirm={(disableBoundUsers) =>
              void handleConfirmDelete(disableBoundUsers)
            }
          />
        </PageChrome>
      )}
    </PageTabs>
  );
}

function IdentityProviderConfigFields({
  form,
  editable,
  isCreate,
  provider,
}: {
  form: ReturnType<typeof useConsoleForm<FormValues>>;
  editable: boolean;
  isCreate: boolean;
  provider: IdentityProvider | null;
}) {
  const t = useTranslate();
  const showInstant = useShowInstant();
  const [discovering, setDiscovering] = useState(false);
  const [discoveryResult, setDiscoveryResult] = useState<
    | { ok: true; data: IdentityProviderTestResult }
    | { ok: false; detail: string }
    | null
  >(null);
  const [advancedOpen, setAdvancedOpen] = useState(
    () =>
      form.values.group_claim !== "groups" ||
      form.values.scim_subject_source !== "external_id",
  );

  useEffect(() => {
    if (form.errors.group_claim) {
      setAdvancedOpen(true);
    }
  }, [form.errors.group_claim]);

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
        detail:
          err instanceof Error
            ? err.message
            : t("identityProviders.discoverFailed"),
      });
    } finally {
      setDiscovering(false);
    }
  }

  return (
    <Stack gap="lg">
      <Paper withBorder p="md">
        <FormSection
          title={t("identityProviders.sections.trustAnchor")}
          description={t("identityProviders.sections.trustAnchorHint")}
        >
          <TextField
            editable={editable}
            required={editable}
            label={t("identityProviders.fields.displayName")}
            placeholder="Okta Workforce"
            {...form.getInputProps("display_name")}
          />

          <SwitchField
            editable={editable}
            label={t("identityProviders.fields.enabled")}
            checked={form.values.enabled}
            onChange={(e) =>
              form.setFieldValue("enabled", e.currentTarget.checked)
            }
          />

          <div style={{ gridColumn: "1 / -1" }}>
            {isCreate ? (
              <Group align="flex-end" gap="sm" wrap="wrap">
                <TextField
                  editable
                  required
                  style={{ flex: "1 1 20rem" }}
                  label={t("identityProviders.fields.issuer")}
                  helper={t("identityProviders.fields.issuerHint")}
                  placeholder="https://example.okta.com/oauth2/default"
                  {...form.getInputProps("issuer")}
                />
                <Button
                  type="button"
                  variant="default"
                  loading={discovering}
                  disabled={!form.values.issuer.trim()}
                  onClick={() => void handleDiscoverPreview()}
                >
                  {t("identityProviders.discoverPreview")}
                </Button>
              </Group>
            ) : (
              <Group align="flex-end" gap="sm" wrap="wrap">
                <Box style={{ flex: "1 1 20rem" }}>
                  <TextField
                    editable={false}
                    label={t("identityProviders.fields.issuer")}
                    helper={t("identityProviders.fields.issuerImmutableHint")}
                    value={form.values.issuer}
                  />
                </Box>
                {provider?.issuer ? (
                  <CopyButtonWithToast value={provider.issuer} />
                ) : null}
              </Group>
            )}
          </div>

          {discoveryResult ? (
            <div style={{ gridColumn: "1 / -1" }}>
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
            </div>
          ) : null}

          {!isCreate && provider ? (
            <>
              <DisplayField
                label={t("identityProviders.fields.boundUsers")}
                value={provider.bound_user_count}
              />
              <DisplayField
                label={t("identityProviders.fields.updatedAt")}
                value={showInstant(provider.updated_at)}
              />
            </>
          ) : null}
        </FormSection>
      </Paper>

      <Paper withBorder p="md">
        <FormSection
          title={t("identityProviders.sections.consoleSso")}
          description={t("identityProviders.sections.consoleSsoHint")}
          columns={1}
        >
          <SwitchField
            editable={editable}
            label={t("identityProviders.fields.consoleSsoEnabled")}
            helper={t("identityProviders.fields.consoleSsoEnabledHint")}
            checked={form.values.console_sso_enabled}
            onChange={(e) =>
              form.setFieldValue("console_sso_enabled", e.currentTarget.checked)
            }
          />

          {form.values.console_sso_enabled ? (
            <Stack gap="md">
              <Paper withBorder p="sm" radius="sm">
                {callbackUrl ? (
                  <Stack gap="xs">
                    <CopyableValue
                      label={t("identityProviders.callbackUrlTitle")}
                      value={callbackUrl}
                    />
                    <Text size="xs" c="dimmed">
                      {t("identityProviders.callbackUrlHint")}
                    </Text>
                  </Stack>
                ) : (
                  <Text size="sm" c="dimmed">
                    {t("identityProviders.callbackUrlUnavailable")}
                  </Text>
                )}
              </Paper>

              <SimpleGrid cols={{ base: 1, sm: 2 }} spacing="md">
                <TextField
                  editable={editable}
                  required={editable}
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
              </SimpleGrid>

              <TagsField
                editable={editable}
                required={editable}
                label={t("identityProviders.fields.scopes")}
                helper={t("identityProviders.fields.scopesHint")}
                {...form.getInputProps("scopes")}
              />
            </Stack>
          ) : (
            <Text size="xs" c="dimmed">
              {t("identityProviders.headlessHint")}
            </Text>
          )}
        </FormSection>
      </Paper>

      <Paper withBorder p="md">
        <FormSection
          title={t("identityProviders.sections.admission")}
          description={t("identityProviders.sections.admissionHint")}
          columns={1}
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
                  value: "auto_groups",
                  label: t("identityProviders.admissionModes.autoGroups"),
                },
                {
                  value: "auto_all",
                  label: t("identityProviders.admissionModes.autoAll"),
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
              required={editable}
              label={t("identityProviders.fields.groupAllowlist")}
              helper={t("identityProviders.fields.groupAllowlistHint")}
              {...form.getInputProps("group_allowlist")}
            />
          ) : null}

          <RecordPicker
            adapter={defaultRoles}
            editable={editable}
            required={editable && form.values.admission_mode !== "manual"}
            clearable={form.values.admission_mode === "manual"}
            label={t("identityProviders.fields.defaultRole")}
            helper={t("identityProviders.fields.defaultRoleHint")}
            {...form.getInputProps("default_role_id")}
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
                  type="button"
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
                    <Group key={index} gap="sm" align="flex-end" wrap="wrap">
                      <TextInput
                        style={{ flex: "1 1 12rem" }}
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
                      <RecordPicker
                        editable
                        adapter={mappedGroups}
                        style={{ flex: "1 1 12rem" }}
                        label={
                          index === 0
                            ? t("identityProviders.platformGroup")
                            : undefined
                        }
                        placeholder={t(
                          "identityProviders.selectPlatformGroup",
                        )}
                        value={row.platformGroupKey || null}
                        onChange={(val) => {
                          const next = [...form.values.group_mappings];
                          next[index] = {
                            ...next[index],
                            platformGroupKey: val,
                          };
                          form.setFieldValue("group_mappings", next);
                        }}
                      />
                      <Button
                        type="button"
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
                      <RecordPicker editable={false} bare adapter={mappedGroups} value={row.platformGroupKey} />
                    </Group>
                  ),
                )}
              </Stack>
            )}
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
                {t("identityProviders.sections.advancedMatching")}
              </Button>
            </Group>

            {advancedOpen ? (
              <Paper withBorder p="sm" radius="sm">
                <SimpleGrid cols={{ base: 1, sm: 2 }} spacing="md">
                  <TextField
                    editable={editable}
                    label={t("identityProviders.fields.groupClaim")}
                    helper={t("identityProviders.fields.groupClaimHint")}
                    {...form.getInputProps("group_claim")}
                  />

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
                          label: t(
                            "identityProviders.scimSubjectSources.externalId",
                          ),
                        },
                        {
                          value: "user_name",
                          label: t(
                            "identityProviders.scimSubjectSources.userName",
                          ),
                        },
                      ]}
                      helper={t(
                        "identityProviders.fields.scimSubjectSourceHint",
                      )}
                    />
                  </Stack>
                </SimpleGrid>
              </Paper>
            ) : null}
          </Stack>
        </FormSection>
      </Paper>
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
        embedded
        list={list}
        columnCount={4}
        emptyMessage={t("identityProviders.noAssociatedClients")}
        head={
          <Table.Tr>
            <Table.Th>{t("oauthClients.fields.name")}</Table.Th>
            <Table.Th>{t("oauthClients.fields.surfaces")}</Table.Th>
            <Table.Th>{t("oauthClients.fields.status")}</Table.Th>
            <Table.Th>{t("oauthClients.fields.lastUsed")}</Table.Th>
          </Table.Tr>
        }
      >
        {list.items.map((client) => (
          <Table.Tr key={client.id}>
            <Table.Td>
              <RecordReference
                name={client.name}
                recordKey={client.client_id}
                href={`/console/oauth-clients/${client.id}`}
              />
            </Table.Td>
            <Table.Td>
              <Group gap={4}>
                {client.allowed_surfaces.map((surface) => (
                  <Badge key={surface} variant="light" size="sm">
                    {t(`oauthClients.surfaces.${surface}.short`, surface)}
                  </Badge>
                ))}
              </Group>
            </Table.Td>
            <Table.Td>
              <StatusBadge {...presentOAuthClientEnabled(client.enabled)} />
            </Table.Td>
            <Table.Td>{showInstant(client.last_used_at)}</Table.Td>
          </Table.Tr>
        ))}
      </ListTable>
    </Stack>
  );
}
