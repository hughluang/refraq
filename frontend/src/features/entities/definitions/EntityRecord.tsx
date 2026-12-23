"use client";

import { Button, Group, Stack } from "@mantine/core";
import {
  CanAccess,
  useNotification,
  usePermissions,
  useTranslate,
} from "@refinedev/core";
import { useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { DisplayField } from "@/components/display/DisplayField";
import { StatusBadge } from "@/components/display/StatusBadge";
import { presentEntityStatus } from "@/components/display/statusTone";
import { ConfirmActionModal } from "@/components/feedback/ConfirmActionModal";
import { presentProblemNotification } from "@/components/feedback/presentProblemNotification";
import { presentSaveFailure } from "@/components/feedback/presentSaveFailure";
import { useConsoleMutation } from "@/components/feedback/useConsoleMutation";
import { EmptyState } from "@/components/feedback/EmptyState";
import { HeaderAction, HeaderActions } from "@/components/layout/HeaderActions";
import { PageChrome } from "@/components/layout/PageChrome";
import { useConsoleTab } from "@/components/layout/consoleTabs";
import { useConsoleForm } from "@/components/form/useConsoleForm";
import { ConsoleLink } from "@/components/navigation/ConsoleLink";
import { suppressLeaveGuard } from "@/components/navigation/leaveGuard";
import { useConsoleNavigation } from "@/components/navigation/useConsoleNavigation";
import { ModuleAction, ModuleId } from "@/features/console/module-identity";
import { MonitoringLink } from "@/features/console/MonitoringLink";
import { entityMonitoringRoutes } from "@/features/console/monitoringRoutes";
import { RecordDomainControl } from "@/features/domains/RecordDomainControl";
import {
  type AttributeReveal,
} from "@/features/entities/definitions/AttributeEditor";
import {
  attributeDraftIssues,
  attributeIndexFromPath,
  firstAttributeErrorIndex,
  type AttributeIssueField,
} from "@/features/entities/definitions/attributeDraftValidation";
import { EntityAttributesTab } from "@/features/entities/definitions/EntityAttributesTab";
import { EntityAccessTab } from "@/features/entities/definitions/EntityAccessTab";
import { domLiveSchedule, httpAccessPort } from "@/features/entities/definitions/accessWorkbench";
import { EntityChangeLogTab } from "@/features/entities/definitions/EntityChangeLogTab";
import { EntityDataBrowser } from "@/features/entities/definitions/EntityDataBrowser";
import { EntityChangeLogFields } from "@/features/entities/definitions/EntityChangeLogFields";
import { EntityIdentityFields } from "@/features/entities/definitions/EntityIdentityFields";
import { EntityOverviewTab } from "@/features/entities/definitions/EntityOverviewTab";
import { EntityTabs } from "@/features/entities/definitions/EntityTabs";
import { EntityMembershipTab } from "@/features/entities/definitions/EntityMembershipTab";
import { EntityVersionsTab } from "@/features/entities/definitions/EntityVersionsTab";
import { canCreateEntity } from "@/features/identity/roles/permissionDependencies";
import { EntityStatusBadge } from "@/features/entities/definitions/EntityStatusBadge";
import {
  EntityTagsControl,
  type EntityTagsControlHandle,
} from "@/features/entities/definitions/EntityTagsControl";
import { EntityTitleAttributeControl } from "@/features/entities/definitions/EntityTitleAttributeControl";
import type { EntitySummary } from "@/features/entities/definitions/api";
import {
  createEntity,
  deleteEntity,
  deprecateEntity,
  enqueueDropTable,
  getEntity,
  getEntitySummary,
  getVersion,
  listVersions,
  openVersion,
  patchEntity,
  publishVersion,
  setEntityDomain,
  setEntityTitleAttribute,
} from "@/features/entities/definitions/api";
import { EntityPublishConfirm } from "@/features/entities/definitions/EntityPublishConfirm";
import { DATA_READ_PERMISSION, DROP_TABLE_PERMISSION } from "@/features/entities/definitions/constants";
import {
  createFormErrorTab,
  entityDetailHref,
  entityEditHref,
  entityRecordHref,
  parseEntityDetailTab,
} from "@/features/entities/definitions/entityDetailTab";
import {
  attributesFromDrafts,
  draftsFromVersion,
} from "@/features/entities/definitions/entityPresentation";
import {
  ENTITY_RECORD_FORM_ID,
  entityRecordHeaderActions,
  type EntityRecordMode,
} from "@/features/entities/definitions/entityRecordActions";
import { canAuthor, isPublishing } from "@/features/entities/definitions/publishStatus";
import type {
  BusinessEntity,
  EffectiveChangeLog,
  EntityRecordFormValues,
  EntityTag,
  EntityVersion,
} from "@/features/entities/definitions/types";
import { getJob } from "@/features/operations/jobs/api";
import { JobDetailModal } from "@/features/operations/jobs/JobDetailModal";
import { useConfirmAction } from "@/hooks/useConfirmAction";
import { useFormatInstant } from "@/hooks/useFormatInstant";
import { useLiveStatus } from "@/hooks/useLiveStatus";
import { ApiError } from "@/lib/api";
import { problemMessage } from "@/lib/problem";

export type { EntityRecordMode };

type Props =
  | { mode: "create" }
  | { mode: "show" | "edit"; entityId: string };

const EMPTY_TAGS: EntityTag[] = [];

/** Canonical decimal text of an integer of at least 1. No leading zero, no fraction. */
const WHOLE_RETENTION_DAYS = /^[1-9]\d*$/;

function retentionDraft(days: number | null | undefined): string {
  return days == null ? "" : String(days);
}

/** Empty is never-expire. Call only after the draft has passed validation. */
function retentionDays(value: string): number | null {
  if (value === "") return null;
  return Number(value);
}

function inflightReconcileJobId(version: EntityVersion | null): string | null {
  const id = version?.alignment.latest_job_id;
  const status = version?.alignment.latest_job_status;
  if (id && (status === "queued" || status === "running")) return id;
  return null;
}

function jobIsTerminal(status: string): boolean {
  return status === "succeeded" || status === "failed" || status === "cancelled";
}

export function EntityRecord(props: Props) {
  const mode = props.mode;
  const entityId = props.mode === "create" ? undefined : props.entityId;
  const t = useTranslate();
  const { open } = useNotification();
  const openVersionAction = useConsoleMutation();
  const { push, replace } = useConsoleNavigation();
  const formatInstant = useFormatInstant();
  const { data: permissions, isLoading: permissionsLoading } =
    usePermissions<string[]>({});
  const held = Array.isArray(permissions) ? permissions : [];
  const permissionKey = held.join("\0");
  const permissionsReady = !permissionsLoading && Array.isArray(permissions);
  const canReadDefinition = held.includes("entity:read");
  const canManageMemberships = held.includes("entity:membership_manage");
  const canReadJobs = held.includes("jobs:read");
  const canDropTable =
    Array.isArray(permissions) && permissions.includes(DROP_TABLE_PERMISSION);
  const canData = held.includes(DATA_READ_PERMISSION);

  const [entity, setEntity] = useState<BusinessEntity | null>(null);
  const [summary, setSummary] = useState<EntitySummary | null>(null);
  const definitionLoaded = entity != null;
  const recordingOn =
    entity != null
      ? entity.change_log_recording === true
      : summary?.change_log_enabled === true;
  const caps = (entity ?? summary)?.management_capabilities ?? {
    definition: false,
    access_policy: false,
    view_memberships: false,
    manage_memberships: false,
  };
  const canAccess = caps.access_policy;
  const canViewMemberships = caps.view_memberships;
  const canManageDefinition = caps.definition;

  const tabItems = useMemo(() => {
    const items =
      definitionLoaded || mode === "create"
        ? [
            { value: "overview" },
            { value: "attributes" },
            { value: "versions" },
          ]
        : [{ value: "overview" }];
    if (mode !== "create" && canViewMemberships) items.push({ value: "memberships" });
    if (mode !== "create" && canAccess) items.push({ value: "access" });
    if (mode !== "create" && canData) items.push({ value: "data" });
    if (mode !== "create" && canData && recordingOn) {
      items.push({ value: "change_log" });
    }
    return items;
  }, [canAccess, canData, canViewMemberships, definitionLoaded, mode, recordingOn]);
  const consoleTab = useConsoleTab(tabItems);
  const tab = parseEntityDetailTab(consoleTab.value);
  const setTab = consoleTab.setTab;

  const [versions, setVersions] = useState<EntityVersion[]>([]);
  const [current, setCurrent] = useState<EntityVersion | null>(null);
  const [loading, setLoading] = useState(mode !== "create");
  const [loadFailed, setLoadFailed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [jobId, setJobId] = useState<string | null>(null);
  const [jobOpened, setJobOpened] = useState(false);
  const [watchedJobId, setWatchedJobId] = useState<string | null>(null);
  const reloadedJobId = useRef<string | null>(null);

  const dropConfirm = useConfirmAction<EntityVersion>();
  const publishConfirm = useConfirmAction<true>();
  const lifecycle = useConsoleMutation();

  const [attributeEditorOpen, setAttributeEditorOpen] = useState(false);
  const [attributeReveal, setAttributeReveal] = useState<AttributeReveal | null>(
    null,
  );
  const [tagDraft, setTagDraft] = useState<{ tag_ids: string[]; names: string[] }>({
    tag_ids: [],
    names: [],
  });
  const searchParams = useSearchParams();
  const [domainDraftId, setDomainDraftId] = useState<string | null>(() =>
    mode === "create" ? searchParams.get("domain_id") : null,
  );
  const tagsControl = useRef<EntityTagsControlHandle>(null);

  const attributeFieldMessage = (
    values: EntityRecordFormValues,
    path: string,
    field: AttributeIssueField,
  ): string | null => {
    const index = attributeIndexFromPath(path);
    if (index == null) return null;
    const draft = values.attributes[index];
    if (!draft) return null;
    const issue = attributeDraftIssues(
      draft,
      values.attributes.map((item) => item.name),
      values.attributes.filter((_, itemIndex) => itemIndex !== index),
    ).find((item) => item.field === field);
    if (!issue) return null;
    return issue.values ? t(issue.key, issue.values) : t(issue.key);
  };

  const form = useConsoleForm<EntityRecordFormValues>({
    initialValues: {
      table_name: "",
      name: "",
      description: "",
      title_attribute: null,
      attributes: [],
      change_log_enabled: false,
      change_log_retention_days: "",
    },
    validate: {
      table_name: (value) =>
        mode === "create" && !value.trim()
          ? t("entities.validation.required")
          : null,
      name: (value) =>
        value.trim() ? null : t("entities.validation.required"),
      description: (value) =>
        value.trim() ? null : t("entities.validation.required"),
      change_log_retention_days: (value) => {
        if (value === "" || WHOLE_RETENTION_DAYS.test(value)) return null;
        return t("entities.validation.changeLogRetention");
      },
      attributes: {
        name: (_value, values, path) =>
          attributeFieldMessage(values, path, "name"),
        max_length: (_value, values, path) =>
          attributeFieldMessage(values, path, "max_length"),
        precision: (_value, values, path) =>
          attributeFieldMessage(values, path, "precision"),
        scale: (_value, values, path) =>
          attributeFieldMessage(values, path, "scale"),
        dictionary_id: (_value, values, path) =>
          attributeFieldMessage(values, path, "dictionary_id"),
        target_entity_id: (_value, values, path) =>
          attributeFieldMessage(values, path, "target_entity_id"),
      },
    },
  });

  const loadGeneration = useRef(0);

  const load = useCallback(async () => {
    if (!entityId || !permissionsReady) return;
    const generation = ++loadGeneration.current;
    setLoading(true);
    setLoadFailed(false);
    const applySummary = (loadedSummary: EntitySummary) => {
      setSummary(loadedSummary);
      setEntity(null);
      setVersions([]);
      setCurrent(null);
    };
    try {
      if (!canReadDefinition) {
        const purpose = canManageMemberships
          ? "membership"
          : held.includes("entity:access_manage") ||
              held.includes("entity:access_manage_assigned")
            ? "access_policy"
            : undefined;
        const loadedSummary = await getEntitySummary(entityId, { purpose });
        if (generation !== loadGeneration.current) return;
        applySummary(loadedSummary);
        return;
      }
      try {
        await getEntitySummary(entityId, { purpose: "browse" });
      } catch (err) {
        if (!(err instanceof ApiError && err.status === 404)) throw err;
        if (canManageMemberships) {
          const loadedSummary = await getEntitySummary(entityId, {
            purpose: "membership",
          });
          if (generation !== loadGeneration.current) return;
          applySummary(loadedSummary);
          return;
        }
        if (
          held.includes("entity:access_manage") ||
          held.includes("entity:access_manage_assigned")
        ) {
          const loadedSummary = await getEntitySummary(entityId, {
            purpose: "access_policy",
          });
          if (generation !== loadGeneration.current) return;
          applySummary(loadedSummary);
          return;
        }
        throw err;
      }
      if (generation !== loadGeneration.current) return;
      const [entityRes, versionsRes] = await Promise.all([
        getEntity(entityId),
        listVersions(entityId, { limit: 200 }),
      ]);
      if (generation !== loadGeneration.current) return;
      const loaded = entityRes.entity;
      const currentId = loaded.current_version?.id;
      let version: EntityVersion | null = null;
      if (currentId) {
        const versionRes = await getVersion(entityId, currentId);
        if (generation !== loadGeneration.current) return;
        version = versionRes.version;
      }
      setEntity(loaded);
      setSummary(null);
      setVersions(versionsRes.items);
      setCurrent(version);
      form.setValues({
        table_name: loaded.table_name,
        name: loaded.name,
        description: loaded.description,
        title_attribute: loaded.title_attribute ?? null,
        attributes: version ? draftsFromVersion(version) : [],
        change_log_enabled: version?.change_log_enabled ?? false,
        change_log_retention_days: retentionDraft(version?.change_log_retention_days),
      });
      form.markSaved();
    } catch (err) {
      if (generation !== loadGeneration.current) return;
      setLoadFailed(true);
      setEntity(null);
      setSummary(null);
      presentProblemNotification(t, err, { onRetry: () => void load() });
    } finally {
      if (generation === loadGeneration.current) setLoading(false);
    }
  }, [
    canManageMemberships,
    canReadDefinition,
    entityId,
    permissionKey,
    permissionsReady,
  ]);

  const publishJobId = inflightReconcileJobId(current);
  const followedJobId = publishJobId ?? watchedJobId;

  const watchedJob = useLiveStatus({
    enabled: canReadJobs && followedJobId != null,
    key: followedJobId,
    fetch: async (signal) => {
      const body = await getJob(followedJobId as string, { signal });
      return body.job;
    },
    isTerminal: (job) => jobIsTerminal(job.status),
  });

  const watchedVersion = useLiveStatus({
    enabled:
      !canReadJobs &&
      Boolean(entityId) &&
      (current?.publish_status === "publishing" || watchedJobId != null),
    key: `${entityId ?? ""}:${current?.id ?? watchedJobId ?? ""}`,
    fetch: async () => {
      if (definitionLoaded && current?.id) {
        const body = await getVersion(entityId as string, current.id);
        return body.version;
      }
      await load();
      return current;
    },
    isTerminal: (version) =>
      version != null && version.publish_status !== "publishing",
  });

  useEffect(() => {
    const job = watchedJob.data;
    if (!job || !jobIsTerminal(job.status) || reloadedJobId.current === job.id) {
      return;
    }
    reloadedJobId.current = job.id;
    void load();
  }, [load, watchedJob.data]);

  useEffect(() => {
    const version = watchedVersion.data;
    if (
      !version ||
      version.publish_status === "publishing" ||
      reloadedJobId.current === version.id
    ) {
      return;
    }
    reloadedJobId.current = version.id;
    void load();
  }, [load, watchedVersion.data]);

  useEffect(() => {
    if (mode === "create") return;
    void load();
  }, [load, mode]);

  useEffect(() => {
    if (mode === "create" || !permissionsReady || definitionLoaded || summary == null) {
      return;
    }
    if (
      tab === "data" ||
      tab === "access" ||
      tab === "change_log" ||
      tab === "memberships"
    ) {
      return;
    }
    if (canData) setTab("data");
    else if (canAccess) setTab("access");
    else if (canViewMemberships) setTab("memberships");
  }, [
    canAccess,
    canData,
    canViewMemberships,
    definitionLoaded,
    mode,
    permissionsReady,
    setTab,
    summary,
    tab,
  ]);

  useEffect(() => {
    if (mode !== "edit" || !entityId) return;
    if (entity) {
      if (canAuthor(entity) && canManageDefinition) return;
      suppressLeaveGuard();
      replace(entityDetailHref(entityId, tab));
      return;
    }
    if (!summary) return;
    suppressLeaveGuard();
    replace(entityDetailHref(entityId, tab));
  }, [canManageDefinition, entity, entityId, mode, replace, summary, tab]);

  useEffect(() => {
    if (!Array.isArray(permissions) || mode === "create") return;
    const hidden =
      (tab === "access" && !canAccess) ||
      (tab === "data" && !canData) ||
      (tab === "memberships" && !canViewMemberships) ||
      ((tab === "attributes" || tab === "versions") && summary != null);
    if (!hidden) return;
    setTab("overview");
  }, [
    canAccess,
    canData,
    canViewMemberships,
    entityId,
    mode,
    permissions,
    setTab,
    summary,
    tab,
  ]);

  const selectTab = (next: typeof tab) => {
    setTab(next);
  };

  const notifyError = (err: unknown, fallback: string) => {
    open?.({
      type: "error",
      message: problemMessage(t, err, fallback),
    });
  };

  const openJob = (id: string | null) => {
    if (!id || !canReadJobs) return;
    setJobId(id);
    setJobOpened(true);
  };

  const fieldsWritable =
    mode === "create"
      ? canCreateEntity(held)
      : mode === "edit" &&
        canManageDefinition &&
        entity != null &&
        canAuthor(entity);

  const submit = async (values: EntityRecordFormValues) => {
    if (mode === "create" ? !canCreateEntity(held) : !canManageDefinition) return;
    try {
      if (mode === "create") {
        const created = await createEntity({
          table_name: values.table_name.trim(),
          name: values.name.trim(),
          description: values.description.trim(),
          title_attribute: values.title_attribute,
          attributes: attributesFromDrafts(values.attributes),
          tags: tagsControl.current?.flush() ?? tagDraft,
          domain_id: domainDraftId,
          change_log_enabled: values.change_log_enabled,
          change_log_retention_days: retentionDays(values.change_log_retention_days),
        });
        form.markSaved();
        suppressLeaveGuard();
        open?.({ type: "success", message: t("entities.create.success") });
        window.location.replace(entityEditHref(created.entity.id, "attributes"));
        return;
      }
      if (mode !== "edit" || !entityId) return;
      await patchEntity(entityId, {
        name: values.name.trim(),
        description: values.description.trim(),
        title_attribute: values.title_attribute,
        attributes: attributesFromDrafts(values.attributes),
        change_log_enabled: values.change_log_enabled,
        change_log_retention_days: retentionDays(values.change_log_retention_days),
      });
      form.markSaved();
      open?.({ type: "success", message: t("entities.update.success") });
      await load();
    } catch (err) {
      presentSaveFailure(t, err, form.applyApiError);
    }
  };

  const confirmPublish = async (versionId: string | undefined, preserveRows?: boolean) => {
    if (!entityId || !versionId) return;
    setBusy(true);
    try {
      const result = await publishVersion(entityId, versionId, preserveRows);
      publishConfirm.close();
      if (result.job) {
        open?.({ type: "success", message: t("entities.publish.queued") });
        setWatchedJobId(result.job.id);
        openJob(result.job.id);
      }
      await load();
    } catch (err) {
      notifyError(err, t("entities.publish.failed"));
    } finally {
      setBusy(false);
    }
  };

  function onDeprecate() {
    if (!entityId || !entity) return;
    lifecycle.run({
      safety: "confirm",
      key: "deprecate",
      recordName: entity.name,
      title: t("entities.deprecate.confirmTitle"),
      consequence: t("entities.deprecate.consequence"),
      confirmLabel: t("entities.deprecate"),
      confirmColor: "red",
      outcome: t("entities.deprecate.success"),
      execute: () => deprecateEntity(entityId),
      onSuccess: () => load(),
    });
  }

  function onDeleteEntity() {
    if (!entityId || !entity) return;
    lifecycle.run({
      safety: "confirm",
      key: "delete",
      recordName: entity.name,
      title: t("entities.delete.confirmTitle"),
      consequence: t("entities.delete.consequence"),
      confirmLabel: t("actions.delete"),
      confirmColor: "red",
      outcome: t("entities.delete.success"),
      execute: async () => {
        await deleteEntity(entityId);
        suppressLeaveGuard();
        push("/console/entities");
      },
    });
  }

  const confirmDrop = async () => {
    const pending = dropConfirm.pending;
    if (!pending || !entityId) return;
    setBusy(true);
    try {
      const result = await enqueueDropTable(entityId, pending.id);
      dropConfirm.close();
      if (result.job) {
        open?.({ type: "success", message: t("entities.drop.queued") });
        openJob(result.job.id);
        setWatchedJobId(result.job.id);
      } else {
        open?.({ type: "success", message: t("entities.drop.noop") });
      }
      await load();
    } catch (err) {
      notifyError(err, t("entities.drop.failed"));
    } finally {
      setBusy(false);
    }
  };

  const shown = entity ?? summary;

  if (mode !== "create" && loading && !shown) {
    return (
      <PageChrome
        title={t("entities.title")}
        description={t("entities.description")}
        status="loading"
      />
    );
  }

  if (mode !== "create" && loadFailed) {
    return (
      <PageChrome
        title={t("entities.title")}
        description={t("entities.description")}
        status="unloaded"
        onRetry={() => void load()}
      />
    );
  }

  if (mode !== "create" && !shown) {
    return (
      <PageChrome
        title={t("entities.title")}
        description={t("entities.description")}
        status="notFound"
      />
    );
  }

  if (
    mode === "edit" &&
    ((entity != null && (!canAuthor(entity) || !canManageDefinition)) ||
      (summary != null && entity == null))
  ) {
    return <PageChrome title={t("entities.edit.title")} status="loading" />;
  }

  const writable = entity ? canAuthor(entity) : false;
  const publishing = entity ? isPublishing(entity) : false;
  const deprecated = Boolean(entity?.deprecated_at);
  const dirty = form.isDirty();
  const savedEmpty = (current?.attributes ?? []).length === 0;
  const published = entity?.current_version?.publish_status === "published";
  const recordTitle =
    mode === "create" || shown == null
      ? undefined
      : `${shown.name} · ${shown.table_name}`;
  const title = recordTitle ? t("entities.title") : mode === "create"
    ? t("entities.create.title")
    : t("entities.edit.title");

  const header = entityRecordHeaderActions({
    mode,
    canWrite:
      mode === "create"
        ? canCreateEntity(held)
        : canManageDefinition && entity != null,
    canAuthor: writable,
    publishing,
    deprecated,
    published,
    everPublished: Boolean(entity?.ever_published),
    hasCurrentVersion: current != null,
  });

  const navigationActions = header.navigation ? (
      <Group gap="xs" wrap="nowrap" aria-label={t("entities.actions.navigation")}>
        <Button
          component={ConsoleLink}
          href="/console/entities"
          variant="default"
          size="sm"
        >
          {t("entities.backToList")}
        </Button>
        <Button size="sm" variant="light" onClick={() => void load()}>
          {t("jobs.refresh")}
        </Button>
        {entityId && <MonitoringLink routes={entityMonitoringRoutes} recordId={entityId} />}
      </Group>
  ) : null;
  const lifecycleActions = header.lifecycle ? (
      <Group gap="xs" wrap="nowrap" aria-label={t("entities.actions.lifecycle")}>
        {canManageDefinition && entity?.current_version?.alignment.change_log_policy_pending ? (
          <Button
            size="sm"
            color="yellow"
            variant="light"
            loading={busy}
            onClick={() => void confirmPublish(current?.id)}
          >
            {t("entities.versions.retryPolicy")}
          </Button>
        ) : null}
        {header.publish ? (
          <CanAccess resource={ModuleId.entities} action={ModuleAction.edit}>
            {header.publishFilled ? (
              <HeaderAction primary>
                <Button
                  size="sm"
                  loading={busy}
                  disabled={dirty || savedEmpty}
                  onClick={() => publishConfirm.open(true)}
                >
                  {t("entities.publish")}
                </Button>
              </HeaderAction>
            ) : (
              <Button
                size="sm"
                variant="light"
                loading={busy}
                disabled={dirty || savedEmpty}
                onClick={() => publishConfirm.open(true)}
              >
                {t("entities.publish")}
              </Button>
            )}
          </CanAccess>
        ) : null}
        {header.openVersion ? (
          <CanAccess resource={ModuleId.entities} action={ModuleAction.edit}>
            <Button
              size="sm"
              variant="light"
              loading={busy || openVersionAction.submitting}
              disabled={dirty}
              onClick={() => {
                if (!entityId || !entity) return;
                openVersionAction.run({
                  safety: "confirm",
                  recordName: entity.name,
                  title: t("entities.versions.open.confirmTitle"),
                  consequence: t("entities.versions.open.confirmBody", { name: entity.name }),
                  confirmLabel: t("entities.versions.open"),
                  outcome: t("entities.versions.open.outcome"),
                  execute: async () => {
                    setBusy(true);
                    try {
                      await openVersion(entityId, {});
                      await load();
                    } finally {
                      setBusy(false);
                    }
                  },
                });
              }}
            >
              {t("entities.versions.open")}
            </Button>
          </CanAccess>
        ) : null}
        {header.deprecate ? (
          <CanAccess resource={ModuleId.entities} action={ModuleAction.edit}>
            <Button
              size="sm"
              variant="light"
              color="red"
              loading={busy || lifecycle.isSubmitting("deprecate")}
              onClick={onDeprecate}
            >
              {t("entities.deprecate")}
            </Button>
          </CanAccess>
        ) : null}
      </Group>
  ) : null;
  const standardActions = header.standard ? (
      <Group gap="xs" wrap="nowrap" aria-label={t("entities.actions.standard")}>
        {header.edit ? (
          <CanAccess resource={ModuleId.entities} action={ModuleAction.edit}>
            <Button
              component={ConsoleLink}
              href={entityEditHref(entityId ?? "", tab)}
              size="sm"
              variant="light"
            >
              {t("actions.edit")}
            </Button>
          </CanAccess>
        ) : null}
        {header.deleteEntity ? (
          <CanAccess resource={ModuleId.entities} action={ModuleAction.delete}>
            <Button
              size="sm"
              color="red"
              variant="light"
              loading={lifecycle.isSubmitting("delete")}
              onClick={onDeleteEntity}
            >
              {t("actions.delete")}
            </Button>
          </CanAccess>
        ) : null}
        {header.cancel ? (
          <Button
            component={ConsoleLink}
            href={
              mode === "create"
                ? "/console/entities"
                : entityDetailHref(entityId ?? "", tab)
            }
            variant="default"
            size="sm"
          >
            {t("common.cancel")}
          </Button>
        ) : null}
        {header.cancel ? (
          <HeaderAction primary>
            <Button
              type="submit"
              form={ENTITY_RECORD_FORM_ID}
              size="sm"
              loading={form.submitting}
              disabled={attributeEditorOpen}
            >
              {mode === "create"
                ? t("entities.create.submit")
                : t("entities.edit.submit")}
            </Button>
          </HeaderAction>
        ) : null}
      </Group>
  ) : null;

  const headerActions =
    header.clusters.length === 0 ? undefined : (
      <HeaderActions
        navigation={navigationActions}
        lifecycle={lifecycleActions}
        standard={standardActions}
      />
    );

  return (
    <EntityTabs
      value={tab}
      onChange={selectTab}
        overview={
          <Stack>
            {entity ? (
              <EntityOverviewTab
                entity={entity}
                formatInstant={formatInstant}
                canOpenJob={canReadJobs}
                onOpenJob={openJob}
              />
            ) : summary ? (
              <DisplayField label={t("entities.fields.name")} value={summary.name} />
            ) : null}
            <EntityIdentityFields
              form={form}
              tableName={
                mode === "create"
                  ? { mode: "create" }
                  : {
                      mode: "readonly",
                      value: entity?.table_name ?? form.values.table_name,
                    }
              }
              editable={fieldsWritable}
            />
            {entity?.current_version?.publish_status === "unpublished" &&
            entity.effective_change_log ? (
              <EntityChangeLogEffectiveFacts facts={entity.effective_change_log} />
            ) : null}
            <EntityChangeLogFields form={form} editable={fieldsWritable} />
            <EntityTagsControl
              ref={tagsControl}
              mode={mode}
              entityId={entityId}
              tags={entity?.tags ?? EMPTY_TAGS}
              tagRevision={entity?.tag_revision ?? 1}
              editable={
                (mode === "create" ? canCreateEntity(held) : canManageDefinition) &&
                (mode === "create" || (entity != null && !entity.deprecated_at))
              }
              onDraftChange={mode === "create" ? setTagDraft : undefined}
              onSaved={(next) => {
                setEntity((current) =>
                  current
                    ? {
                        ...current,
                        tags: next.tags,
                        tag_revision: next.tag_revision,
                      }
                    : current,
                );
              }}
            />
            {mode === "create" ? (
              <RecordDomainControl
                mode="create"
                canWrite={canCreateEntity(held)}
                countKind="entity"
                draftDomainId={domainDraftId}
                onDraftChange={setDomainDraftId}
              />
            ) : (
              <RecordDomainControl
                mode="record"
                canWrite={
                  canManageDefinition &&
                  entity != null &&
                  !entity.deprecated_at
                }
                countKind="entity"
                domain={entity?.domain}
                onSaveDomain={async (nextDomainId) => {
                  if (!entityId) return;
                  const res = await setEntityDomain(entityId, nextDomainId);
                  setEntity((current) =>
                    current
                      ? { ...current, domain: res.entity.domain }
                      : current,
                  );
                }}
              />
            )}
            {mode === "create" ? (
              <EntityTitleAttributeControl
                mode="create"
                canWrite={canCreateEntity(held)}
                attributes={form.values.attributes}
                value={form.values.title_attribute}
                onChange={(next) => form.setFieldValue("title_attribute", next)}
              />
            ) : (
              <EntityTitleAttributeControl
                mode="record"
                canWrite={
                  canManageDefinition &&
                  entity != null &&
                  !entity.deprecated_at
                }
                attributes={form.values.attributes}
                value={entity?.title_attribute}
                onSave={async (next) => {
                  if (!entityId) return;
                  const res = await setEntityTitleAttribute(entityId, next);
                  setEntity((current) =>
                    current
                      ? {
                          ...current,
                          title_attribute: res.entity.title_attribute,
                        }
                      : current,
                  );
                  if (!form.isDirty()) {
                    form.setValues({
                      ...form.values,
                      title_attribute: res.entity.title_attribute ?? null,
                    });
                    form.markSaved();
                  }
                }}
              />
            )}
          </Stack>
        }
        attributes={
          <EntityAttributesTab
            form={form}
            canWrite={fieldsWritable}
            selfEntityId={entity?.id ?? null}
            hintKey={
              mode === "create" ? "entities.create.attributesHint" : undefined
            }
            onEditingChange={setAttributeEditorOpen}
            reveal={attributeReveal}
          />
        }
        memberships={
          entityId && shown ? (
            <EntityMembershipTab
              entityId={entityId}
              entityName={shown.name}
              canManage={caps.manage_memberships}
            />
          ) : null
        }
        showDefinition={mode === "create" || definitionLoaded}
        showMemberships={mode !== "create" && canViewMemberships}
        versions={
          mode === "create" || !entity ? (
            <EmptyState message={t("entities.create.versionsUnavailable")} />
          ) : (
            <EntityVersionsTab
              entity={entity}
              versions={versions}
              canDropTable={canDropTable}
              busy={busy}
              formatInstant={formatInstant}
              onOpenJob={openJob}
              onViewError={(err) =>
                notifyError(err, t("entities.versions.view.failed"))
              }
              onDrop={(version) => dropConfirm.open(version)}
              onRetryPublish={
                canManageDefinition
                  ? (version) => void confirmPublish(version.id)
                  : undefined
              }
              canOpenJob={canReadJobs}
            />
          )
        }
        showAccess={mode !== "create" && canAccess}
        showData={mode !== "create" && canData}
        showChangeLog={mode !== "create" && canData && recordingOn}
        access={
          entityId ? (
            <EntityAccessTab
              entityId={entityId}
              canPreviewRows={canData}
              port={httpAccessPort}
              schedule={domLiveSchedule}
            />
          ) : null
        }
        data={
          shown ? (
            <EntityDataBrowser
              tableName={shown.table_name}
              physicalHidden={Boolean(
                entity != null &&
                  entity.ever_published &&
                  entity.current_version?.table_name == null,
              )}
              active={tab === "data"}
            />
          ) : null
        }
        changeLog={
          entityId ? (
            <EntityChangeLogTab
              entityId={entityId}
              active={tab === "change_log"}
              formatInstant={formatInstant}
              attributes={current?.attributes}
            />
          ) : null
        }
    >
      {({ list, panels }) => (
    <PageChrome
      title={title}
      recordTitle={recordTitle}
      fill={tab === "data"}
      recent={
        recordTitle && shown
          ? { moduleId: "entities", title: shown.name, href: entityRecordHref(mode, shown.id) }
          : undefined
      }
      titleExtra={
        entity ? (
          <EntityStatusBadge entity={entity} />
        ) : summary ? (
          <StatusBadge {...presentEntityStatus(summary.status)} />
        ) : undefined
      }
      actions={headerActions}
      tabs={list}
    >
      {mode === "show" ? (
        <Stack flex={tab === "data" ? 1 : undefined} mih={tab === "data" ? 0 : undefined}>{panels}</Stack>
      ) : (
        <form
          id={ENTITY_RECORD_FORM_ID}
          style={tab === "data" ? { display: "flex", flexDirection: "column", flex: 1, minHeight: 0 } : undefined}
          noValidate
          onKeyDown={(event) => {
            if (tab === "data" && event.key === "Enter" && event.target instanceof HTMLInputElement) {
              event.preventDefault();
            }
          }}
          onSubmit={(event) => {
            if (attributeEditorOpen) {
              event.preventDefault();
              return;
            }
            form.onSubmit(
              (values) => submit(values),
              (errors) => {
                const next = createFormErrorTab(errors);
                selectTab(next);
                if (next !== "attributes") return;
                const index = firstAttributeErrorIndex(errors);
                if (index != null) {
                  setAttributeReveal({ index, nonce: Date.now() });
                }
              },
            )(event);
          }}
        >
          <Stack flex={tab === "data" ? 1 : undefined} mih={tab === "data" ? 0 : undefined}>{panels}</Stack>
        </form>
      )}

      {entity ? (
        <>
          {openVersionAction.dialog}
          <EntityPublishConfirm
            opened={publishConfirm.opened}
            onClose={publishConfirm.close}
            entityId={entity.id}
            versionId={current?.id}
            name={entity.name}
            everPublished={entity.ever_published}
            loading={busy}
            onConfirm={(preserveRows) => void confirmPublish(current?.id, preserveRows)}
          />
          {lifecycle.dialog}
          <ConfirmActionModal
            opened={dropConfirm.opened}
            onClose={dropConfirm.close}
            title={t("entities.drop.confirmTitle")}
            body={t("entities.drop.confirmBody", {
              table: dropConfirm.pending?.table_name ?? "",
            })}
            confirmColor="red"
            loading={busy}
            confirmLabel={t("entities.drop")}
            onConfirm={() => void confirmDrop()}
          />
          <JobDetailModal
            jobId={jobId}
            opened={jobOpened}
            onClose={() => setJobOpened(false)}
            onChanged={() => void load()}
          />
        </>
      ) : null}
    </PageChrome>
      )}
    </EntityTabs>
  );
}

function EntityChangeLogEffectiveFacts({ facts }: { facts: EffectiveChangeLog }) {
  const t = useTranslate();
  const retention =
    facts.retention_days == null
      ? t("entities.fields.changeLogRetentionNever")
      : facts.retention_days;
  return (
    <>
      <DisplayField
        label={t("entities.fields.changeLogEffective")}
        value={facts.enabled ? t("form.value.yes") : t("form.value.no")}
      />
      <DisplayField
        label={t("entities.fields.changeLogEffectiveRetention")}
        value={retention}
      />
    </>
  );
}
