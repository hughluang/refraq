"use client";

import { Alert, Checkbox, Button, Stack, Text } from "@mantine/core";
import { useCallback, useEffect, useRef, useState } from "react";

import { presentProblemNotification } from "@/components/feedback/presentProblemNotification";
import { presentSaveFailure } from "@/components/feedback/presentSaveFailure";
import { TextField } from "@/components/form/TextField";
import { useConsoleForm } from "@/components/form/useConsoleForm";
import { useCreate, useOne, useTranslate, useUpdate } from "@refinedev/core";

import { ConsoleLink } from "@/components/navigation/ConsoleLink";
import { suppressLeaveGuard } from "@/components/navigation/leaveGuard";
import { useConsoleNavigation } from "@/components/navigation/useConsoleNavigation";

import { HeaderAction, HeaderActions } from "@/components/layout/HeaderActions";
import { PageChrome } from "@/components/layout/PageChrome";
import { ModuleId } from "@/features/console/module-identity";
import { PermissionEditor } from "@/features/identity/roles/PermissionEditor";
import type {
  PermissionCatalogEntry,
  RoleFormValues,
  RoleRow,
} from "@/features/identity/roles/types";
import { ConfirmActionModal } from "@/components/feedback/ConfirmActionModal";
import { reloadIdentity } from "@/providers/auth-provider";
import { getCurrentUser } from "@/providers/session-store";
import { validCatalog } from "@/features/identity/roles/permissionGroups";
import {
  rebaseRole,
  withPermissionDependencies,
} from "@/features/identity/roles/permissionDependencies";
import { getRole, previewRole } from "@/features/identity/roles/api";
import { getUserEffectivePermissions } from "@/features/identity/users/api";
import { apiClient } from "@/lib/api";

const ROLE_FORM_ID = "role-record-form";

type RoleFormProps = {
  mode: "create" | "edit";
  roleId?: string;
};

export function RoleForm({ mode, roleId }: RoleFormProps) {
  const t = useTranslate();
  const tRef = useRef(t);
  tRef.current = t;
  const { push } = useConsoleNavigation();
  const [catalog, setCatalog] = useState<PermissionCatalogEntry[] | null>(null);
  const [catalogFailed, setCatalogFailed] = useState(false);
  const [catalogAttempt, setCatalogAttempt] = useState(0);
  const [permissionSources, setPermissionSources] = useState<Record<string, string[]>>({});
  const [sourcesFailed, setSourcesFailed] = useState(false);
  const [sourcesReady, setSourcesReady] = useState(mode !== "edit");
  const [holderImpact, setHolderImpact] = useState<string[]>([]);

  const [baseline, setBaseline] = useState<RoleRow>();
  const [latest, setLatest] = useState<RoleRow>();
  const [remoteName, setRemoteName] = useState(false);
  const [remoteDeps, setRemoteDeps] = useState(false);
  const [review, setReview] = useState(false);
  const [revision, setRevision] = useState("");
  const [stale, setStale] = useState(false);
  const roleQuery = useOne<RoleRow>({
    resource: ModuleId.roles,
    id: roleId ?? "",
    queryOptions: { enabled: mode === "edit" && Boolean(roleId) },
    errorNotification: false,
  });
  const refetchRoleRef = useRef(roleQuery.query.refetch);
  refetchRoleRef.current = roleQuery.query.refetch;

  const { mutate: createRole } = useCreate<RoleRow>();
  const { mutate: updateRole } = useUpdate<RoleRow>();

  const form = useConsoleForm<RoleFormValues>({
    initialValues: {
      key: "",
      name: "",
      permissions: [],
    },
    validate: {
      key: (value) =>
        mode === "create"
          ? /^[a-z][a-z0-9_]{0,63}$/.test(value)
            ? null
            : t("roles.validation.key")
          : null,
      name: (value) => (value.trim().length > 0 ? null : t("roles.validation.required")),
    },
  });

  const reloadCatalog = useCallback(() => {
    setCatalogAttempt((value) => value + 1);
  }, []);

  useEffect(() => {
    let cancelled = false;
    setCatalog(null);
    setCatalogFailed(false);
    void (async () => {
      try {
        const data = await apiClient<{
          catalog_revision: string;
          items: PermissionCatalogEntry[];
        }>("/permissions");
        if (
          !validCatalog(data.items) ||
          typeof data.catalog_revision !== "string" ||
          !data.catalog_revision.trim()
        )
          throw new Error(tRef.current("roles.invalid"));
        if (!cancelled) {
          setCatalog(data.items);
          setRevision(data.catalog_revision);
          setStale(false);
        }
      } catch (error) {
        if (cancelled) return;
        setCatalogFailed(true);
        presentProblemNotification(tRef.current, error, { onRetry: reloadCatalog });
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [catalogAttempt, reloadCatalog]);

  useEffect(() => {
    if (mode !== "edit" || !roleQuery.query.isError) return;
    presentProblemNotification(tRef.current, roleQuery.query.error, {
      onRetry: () => {
        void refetchRoleRef.current();
      },
    });
  }, [mode, roleQuery.query.error, roleQuery.query.isError]);

  useEffect(() => {
    const role = roleQuery.result;
    if (mode === "edit" && role && role.id === roleId && baseline?.id !== role.id) {
      setBaseline(role);
      form.setValues({
        key: role.key,
        name: role.name,
        permissions: [...role.permissions],
      });
      form.markSaved();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- sync once when role loads
  }, [mode, roleId, roleQuery.result, baseline]);

  useEffect(() => {
    const me = getCurrentUser();
    if (!me?.id || mode !== "edit" || !roleId) {
      setSourcesReady(true);
      return;
    }
    const holds = me.roles.some((role) => role.id === roleId);
    if (!holds) {
      setSourcesReady(true);
      return;
    }
    let cancelled = false;
    setSourcesFailed(false);
    setSourcesReady(false);
    void getUserEffectivePermissions(me.id)
      .then((result) => {
        if (cancelled) return;
        const next: Record<string, string[]> = {};
        for (const item of result.items) next[item.permission] = item.role_ids;
        setPermissionSources(next);
        setSourcesReady(true);
      })
      .catch((error) => {
        if (cancelled) return;
        setSourcesFailed(true);
        presentProblemNotification(tRef.current, error);
      });
    return () => {
      cancelled = true;
    };
  }, [mode, roleId]);

  const me = getCurrentUser();
  const heldRoles = me?.roles ?? [];
  const own =
    !!baseline &&
    heldRoles.some((role) => role.id === baseline.id);
  const current = form.values.permissions;
  const previous = baseline?.permissions ?? [];
  const added = current.filter((key) => !previous.includes(key));
  const removed = previous.filter((key) => !current.includes(key));
  const selfLoss =
    own &&
    removed.some((key) => {
      if (!["console:access", "roles:read", "roles:write"].includes(key)) return false;
      const sources = permissionSources[key];
      if (sources) return sources.every((roleId) => roleId === baseline?.id);
      return heldRoles.length <= 1;
    });
  const combo = (keys: string[]) =>
    keys.includes("entity:membership_manage") &&
    (keys.includes("entity:write_assigned") || keys.includes("entity:access_manage_assigned"));
  const highImpact =
    selfLoss ||
    holderImpact.length > 0 ||
    (combo(current) && !combo(previous)) ||
    catalog?.some(
      (entry) => added.includes(entry.key) && (entry.privileged || entry.data_access),
    );
  const merge =
    latest && baseline && catalog ? rebaseRole(baseline, form.values, latest, catalog) : null;
  const invalid =
    catalog &&
    ([...current, ...previous].some((key) => !catalog.some((entry) => entry.key === key)) ||
      withPermissionDependencies(current, catalog).length !== current.length);
  function diff(values: RoleFormValues) {
    return (
      <Stack gap={3}>
        {values.name !== baseline?.name && (
          <Text size="sm">
            {baseline?.name} → {values.name}
          </Text>
        )}
        {[
          ...values.permissions.filter((key) => !previous.includes(key)),
          ...previous.filter((key) => !values.permissions.includes(key)),
        ].map((key) => {
          const entry = catalog?.find((e) => e.key === key);
          const add = values.permissions.includes(key);
          return (
            <Text key={key} size="sm" c={add ? "teal.8" : "red.8"}>
              {add ? "+" : "−"}{" "}
              {t("roles.label." + key.replace(":", "."), {}, entry?.description ?? key)} ({key}){" "}
              {entry?.privileged && t("roles.privileged")}{" "}
              {entry?.data_access && t("roles.data")}
            </Text>
          );
        })}
      </Stack>
    );
  }
  const summary = (
    <Stack gap={4}>
      {baseline && (
        <Text size="sm">
          {t("roles.affected")} · {baseline.user_count}
        </Text>
      )}
      {diff(form.values)}
      {combo(current) && !combo(previous) && (
        <Text size="sm">{t("roles.permissions.hint.membershipSelfGrant")}</Text>
      )}
      {selfLoss && <Text c="red">{t("roles.own")}</Text>}
      {holderImpact.length > 0 && (
        <Text size="sm">
          {t("roles.crossRole")} · {holderImpact.join(", ")}
        </Text>
      )}
    </Stack>
  );
  function resolveLatest(reapply: boolean) {
    if (!latest || !merge) return;
    const next = reapply
      ? {
          ...merge.local,
          name: remoteName ? merge.remote.name : merge.local.name,
          permissions: remoteDeps ? merge.remote.permissions : merge.local.permissions,
        }
      : latest;
    const { key, name, permissions } = latest;
    form.resetDirty({ key, name, permissions });
    form.setValues({ key, name: next.name, permissions: next.permissions });
    setBaseline(latest);
    setLatest(undefined);
    setRemoteName(false);
    setRemoteDeps(false);
  }
  function submit(values: RoleFormValues) {
    return new Promise<void>((resolve, reject) => {
      const callbacks = {
        onSuccess: async () => {
          suppressLeaveGuard();
          if (own) await reloadIdentity();
          const held = getCurrentUser()?.permissions ?? [];
          push(
            own && !held.includes("console:access")
              ? "/403"
              : own && !held.includes("roles:read")
                ? "/console"
                : "/console/roles",
          );
          resolve();
        },
        onError: async (error: unknown) => {
          const code = (error as { code?: string }).code;
          if (code === "PERMISSION_CATALOG_CHANGED") setStale(true);
          else if (code === "ROLE_REVISION_CONFLICT" && roleId) {
            try {
              setLatest((await getRole(roleId)).role);
            } catch (e) {
              presentProblemNotification(t, e);
            }
          } else presentSaveFailure(t, error, form.applyApiError);
          reject(error);
        },
      };
      const options = {
        resource: ModuleId.roles,
        errorNotification: false as const,
        successNotification: {
          message: t("roles.title"),
          description: t(mode === "create" ? "roles.create.success" : "roles.update.success"),
          type: "success" as const,
        },
      };
      if (mode === "create")
        createRole(
          { ...options, values: { ...values, catalog_revision: revision } },
          callbacks,
        );
      else
        updateRole(
          {
            ...options,
            id: roleId as string,
            values: {
              base_revision: (baseline as RoleRow).revision,
              catalog_revision: revision,
              name: values.name,
              permissions: values.permissions,
            },
          },
          callbacks,
        );
    });
  }

  const roleFailed = mode === "edit" && !baseline && Boolean(roleQuery.query.isError);
  const locked = mode === "edit" && Boolean(baseline?.locked);
  const blocked = !!(
    locked ||
    latest ||
    stale ||
    invalid ||
    sourcesFailed ||
    (mode === "edit" && !sourcesReady) ||
    (mode === "edit" && baseline?.id !== roleId)
  );
  const visibleCatalog = catalog != null && !catalogFailed && !roleFailed ? catalog : null;
  const pageStatus =
    roleFailed || catalogFailed ? "unloaded" : catalog == null ? "loading" : "ready";

  function retryLoad() {
    if (catalogFailed) reloadCatalog();
    if (roleFailed) void refetchRoleRef.current();
  }

  if (mode === "edit" && !baseline && roleQuery.query.isLoading) {
    return <PageChrome title={t("roles.edit.title")} status="loading" />;
  }

  return (
    <PageChrome
      title={mode === "create" ? t("roles.create.title") : t("roles.title")}
      recordTitle={mode === "edit" ? baseline?.name : undefined}
      recent={
        mode === "edit" && roleQuery.result
          ? { moduleId: "roles", title: roleQuery.result.name }
          : undefined
      }
      status={pageStatus}
      onRetry={pageStatus === "unloaded" ? retryLoad : undefined}
      actions={
        visibleCatalog ? (
          <HeaderActions
            standard={
              <>
                <Button
                  component={ConsoleLink}
                  href="/console/roles"
                  variant="default"
                  size="sm"
                >
                  {t("common.cancel")}
                </Button>
                {locked ? null : (
                  <HeaderAction primary>
                    <Button
                      type="submit"
                      form={ROLE_FORM_ID}
                      size="sm"
                      disabled={blocked}
                      loading={form.submitting}
                    >
                      {mode === "create" ? t("roles.create.submit") : t("roles.edit.submit")}
                    </Button>
                  </HeaderAction>
                )}
              </>
            }
          />
        ) : undefined
      }
    >
      {visibleCatalog ? (
        <form
          id={ROLE_FORM_ID}
          onSubmit={(event) => {
            event.preventDefault();
            if (blocked || form.submitting) return;
            if (mode === "edit" && roleId) {
              void previewRole(roleId, form.values.permissions)
                .then((result) => {
                  const impact = result.high_impact;
                  setHolderImpact(impact);
                  if (result.actor_self_risk) {
                    setReview(true);
                    return;
                  }
                  if (highImpact || impact.length > 0) {
                    if (!form.validate().hasErrors) setReview(true);
                    return;
                  }
                  void form.submit(submit);
                })
                .catch((error) => {
                  presentProblemNotification(t, error);
                });
              return;
            }
            if (highImpact) {
              if (!form.validate().hasErrors) setReview(true);
            } else void form.submit(submit);
          }}
        >
          <fieldset
            disabled={form.submitting}
            style={{ border: 0, margin: 0, padding: 0, minWidth: 0 }}
          >
            <Stack gap="sm">
              <TextField
                label={t("roles.fields.key")}
                required={mode === "create"}
                editable={mode === "create"}
                maxLength={64}
                {...form.fieldProps("key")}
              />
              <TextField
                label={t("roles.fields.name")}
                required
                editable={!locked}
                maxLength={64}
                {...form.fieldProps("name")}
              />
              {!locked && summary}
              {(stale || invalid) && (
                <Alert color="orange">
                  {t(stale ? "roles.changed" : "roles.invalid")}{" "}
                  <Button onClick={reloadCatalog}>{t("common.retry")}</Button>
                </Alert>
              )}
              <ConfirmActionModal
                opened={review}
                title={t("roles.review")}
                onClose={() => setReview(false)}
                confirmDisabled={blocked}
                onConfirm={() => {
                  setReview(false);
                  void form.submit(submit);
                }}
              >
                {summary}
              </ConfirmActionModal>
              {latest && merge && (
                <Alert color="orange" title={t("roles.conflict")}>
                  <Stack gap="xs">
                    <Text fw={600}>{t("roles.latest")}</Text>
                    {diff(latest)}
                    <Text fw={600}>{t("roles.draft")}</Text>
                    {diff(form.values)}
                    {merge.nameConflict && (
                      <Checkbox
                        label={t("roles.discard") + " · " + latest.name}
                        checked={remoteName}
                        onChange={(e) => setRemoteName(e.currentTarget.checked)}
                      />
                    )}
                    {!!merge.dependencyConflict.length && (
                      <Checkbox
                        label={t("roles.discard") + " · " + merge.dependencyConflict.join(", ")}
                        checked={remoteDeps}
                        onChange={(e) => setRemoteDeps(e.currentTarget.checked)}
                      />
                    )}
                    <Button onClick={() => resolveLatest(true)}>{t("roles.reapply")}</Button>
                    <Button variant="default" onClick={() => resolveLatest(false)}>
                      {t("roles.discard")}
                    </Button>
                  </Stack>
                </Alert>
              )}
              <PermissionEditor
                catalog={visibleCatalog}
                selected={form.values.permissions}
                locked={locked}
                onChange={(permissions) => form.setFieldValue("permissions", permissions)}
              />
              {form.values.permissions.includes("entity:write") ||
              form.values.permissions.includes("entity:access_manage") ? (
                <Text size="sm" c="dimmed">
                  {t("roles.permissions.hint.siteWide")}
                </Text>
              ) : null}
              {form.values.permissions.includes("entity:membership_manage") &&
              (form.values.permissions.includes("entity:write_assigned") ||
                form.values.permissions.includes("entity:access_manage_assigned")) ? (
                <Text size="sm" c="dimmed">
                  {t("roles.permissions.hint.membershipSelfGrant")}
                </Text>
              ) : null}
              {form.values.permissions.includes("entity:access_manage") ||
              form.values.permissions.includes("entity:access_manage_assigned") ? (
                <Text size="sm" c="dimmed">
                  {t("roles.permissions.hint.policySelfGrant")}
                </Text>
              ) : null}
              {form.values.permissions.includes("entity:access_manage") ||
              form.values.permissions.includes("entity:access_manage_assigned") ? (
                <Text size="sm" c="dimmed">
                  {t("roles.permissions.hint.previewNeedsDataRead")}
                </Text>
              ) : null}
              {form.values.permissions.includes("domain:write") ? (
                <Text size="sm" c="dimmed">
                  {t("roles.permissions.hint.domainTransfer")}
                </Text>
              ) : null}
              <Text size="sm" c="dimmed">
                {t("roles.permissions.hint.membershipKept")}
              </Text>
              <Text size="sm" c="dimmed">
                {t("roles.permissions.hint.membershipReactivate")}
              </Text>
            </Stack>
          </fieldset>
        </form>
      ) : null}
    </PageChrome>
  );
}
