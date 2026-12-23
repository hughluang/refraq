"use client";

import { Button, Collapse, Group, Stack, Table, Text, Title } from "@mantine/core";
import { useCan, useNotification, usePermissions, useTranslate } from "@refinedev/core";
import { useCallback, useEffect, useRef, useState } from "react";

import { ForbiddenState } from "@/components/feedback/ForbiddenState";
import { presentProblemNotification } from "@/components/feedback/presentProblemNotification";
import { FieldDisplay } from "@/components/form/FieldDisplay";
import { RecordMultiPicker } from "@/components/form/RecordPicker";
import {
  roleRecordAdapter,
  userGroupRecordAdapter,
  type RecordOption,
} from "@/components/form/recordPickerAdapters";
import { PageChrome } from "@/components/layout/PageChrome";
import { ConsoleLink } from "@/components/navigation/ConsoleLink";
import { ModuleAction, ModuleId } from "@/features/console/module-identity";
import {
  contributionPath,
  membershipLevelLabel,
  type UserSourceAccessItem,
} from "@/features/metadata/sources/membership";
import {
  getUser,
  getUserGroups,
  getUserSourceAccess,
  getUserSubjectValues,
  listAllSubjectAttributes,
  putUserGroups,
  putUserSubjectValues,
} from "@/features/identity/subjects/api";
import { encodeSubjectDrafts } from "@/features/identity/subjects/rules";
import {
  formatSubjectValues,
  SubjectValuesEditor,
} from "@/features/identity/subjects/SubjectValuesEditor";
import type { SubjectAttribute, SubjectValues } from "@/features/identity/subjects/types";
import { useUserLabels } from "@/features/identity/users/useUserLabels";
import {
  getUserEffectivePermissions,
  getUserEntityManagement,
  replaceUserRoles,
  type UserEntityManagement,
} from "@/features/identity/users/api";
import type { UserRow } from "@/features/identity/users/types";
import { ApiError } from "@/lib/api";
import { problemMessage } from "@/lib/problem";
import { reloadIdentity } from "@/providers/auth-provider";
import { getCurrentUser, useSessionStore } from "@/providers/session-store";

function knownRoles(user: UserRow): RecordOption[] {
  return user.roles.map((role) => ({
    id: role.id,
    name: role.name,
    key: role.key,
  }));
}

function assignedRoleIds(user: UserRow): string[] {
  return user.roles.map((role) => role.id);
}

type Props = { userId: string };

export function UserShow({ userId }: Props) {
  const t = useTranslate();
  const { open } = useNotification();
  const { data: canWrite } = useCan({
    resource: ModuleId.users,
    action: ModuleAction.edit,
  });
  const editable = Boolean(canWrite?.can);
  const { data: permissions } = usePermissions<string[]>({});
  const held = Array.isArray(permissions) ? permissions : [];
  const canViewEntityManagement =
    held.includes("users:read") && held.includes("entity:membership_manage");
  const canViewPermissions = held.includes("users:read") && held.includes("roles:read");
  const sessionUserId = useSessionStore((state) => state.user?.id ?? null);
  const [actorHeld, setActorHeld] = useState<string[] | null>(null);
  const viewHeld = actorHeld ?? held;
  const canEdit = actorHeld ? actorHeld.includes("users:write") : editable;
  const showEntityManagement =
    viewHeld.includes("users:read") && viewHeld.includes("entity:membership_manage");
  const showPermissions =
    viewHeld.includes("users:read") && viewHeld.includes("roles:read");
  const [user, setUser] = useState<UserRow | null>(null);
  const [roleIds, setRoleIds] = useState<string[]>([]);
  const [roleKnown, setRoleKnown] = useState<RecordOption[]>([]);
  const [permissionSources, setPermissionSources] = useState<
    Array<{ permission: string; role_ids: string[] }>
  >([]);
  const [lostReason, setLostReason] = useState<string | null>(null);
  const [knownGroups, setKnownGroups] = useState<RecordOption[]>([]);
  const [groupIds, setGroupIds] = useState<string[]>([]);
  const [definitions, setDefinitions] = useState<SubjectAttribute[]>([]);
  const [drafts, setDrafts] = useState<Record<string, string[]>>({});
  const [effective, setEffective] = useState<SubjectValues>({});
  const userKeys = new Set(definitions.filter(d => d.value_type === "user").map(d => d.key));
  const labels = useUserLabels([...userKeys].flatMap(key => (effective[key] ?? []).map(String)), effective);
  const [sourceAccess, setSourceAccess] = useState<UserSourceAccessItem[]>([]);
  const [entityManagement, setEntityManagement] = useState<UserEntityManagement | null>(
    null,
  );
  const [expandedEntity, setExpandedEntity] = useState<string | null>(null);
  const [failure, setFailure] = useState(false);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const generation = useRef(0);
  const loadRef = useRef<() => Promise<void>>(async () => {});
  const derivedRefresh = useRef<() => Promise<void>>(async () => {});
  const roleIdsRef = useRef<string[]>([]);
  roleIdsRef.current = roleIds;

  function notifyError(err: unknown) {
    open?.({
      type: "error",
      message: t("users.title"),
      description: problemMessage(t, err, t("common.error.loadFailed")),
    });
  }

  const load = useCallback(async () => {
    const current = ++generation.current;
    setLoading(true);
    setFailure(false);
    try {
      const [loaded, membership, values, defs, access, management, sources] = await Promise.all([
        getUser(userId),
        getUserGroups(userId),
        getUserSubjectValues(userId),
        listAllSubjectAttributes(),
        getUserSourceAccess(userId),
        canViewEntityManagement
          ? getUserEntityManagement(userId)
          : Promise.resolve(null),
        canViewPermissions
          ? getUserEffectivePermissions(userId)
          : Promise.resolve({ items: [] }),
      ]);
      if (current !== generation.current) return;
      setUser(loaded.user);
      if (loaded.user) {
        setRoleIds(assignedRoleIds(loaded.user));
        setRoleKnown(knownRoles(loaded.user));
      }
      setPermissionSources(sources.items);
      setKnownGroups(membership.groups);
      setGroupIds(membership.groups.map((group) => group.id));
      setDefinitions(defs);
      setEffective(values.effective);
      setSourceAccess(access.items);
      setEntityManagement(management);
      const next: Record<string, string[]> = {};
      for (const item of defs) {
        next[item.key] = (values.values[item.key] ?? []).map(String);
      }
      setDrafts(next);
    } catch (err) {
      if (current !== generation.current) return;
      setUser(null);
      setFailure(true);
      presentProblemNotification(t, err, { onRetry: () => void loadRef.current() });
    } finally {
      if (current === generation.current) setLoading(false);
    }
  }, [canViewEntityManagement, canViewPermissions, t, userId]);

  loadRef.current = load;

  useEffect(() => {
    void load();
    return () => {
      generation.current += 1;
    };
  }, [load]);

  async function refreshDerived(options: {
    includePermissions: boolean;
    includeManagement: boolean;
    includeSubjectValues: boolean;
  }) {
    derivedRefresh.current = () => refreshDerived(options);
    try {
      const [access, management, sources, values] = await Promise.all([
        getUserSourceAccess(userId),
        options.includeManagement
          ? getUserEntityManagement(userId)
          : Promise.resolve(null),
        options.includePermissions
          ? getUserEffectivePermissions(userId)
          : Promise.resolve({ items: [] as Array<{ permission: string; role_ids: string[] }> }),
        options.includeSubjectValues
          ? getUserSubjectValues(userId)
          : Promise.resolve(null),
      ]);
      setSourceAccess(access.items);
      setEntityManagement(management);
      if (options.includePermissions) setPermissionSources(sources.items);
      if (values) setEffective(values.effective);
    } catch (err) {
      setSourceAccess([]);
      setEntityManagement(null);
      setPermissionSources([]);
      presentProblemNotification(t, err, {
        onRetry: () => void derivedRefresh.current(),
      });
    }
  }

  async function saveRole() {
    if (!user) return;
    const submitted = roleIds;
    const confirmed = user;
    setBusy(true);
    try {
      let saved: { user: UserRow };
      try {
        saved = await replaceUserRoles(
          userId,
          submitted,
          confirmed.roles_revision,
        );
      } catch (err) {
        notifyError(err);
        if (
          confirmed &&
          err instanceof ApiError &&
          err.status < 500 &&
          roleIdsRef.current.join() === submitted.join()
        ) {
          setRoleIds(assignedRoleIds(confirmed));
          setRoleKnown(knownRoles(confirmed));
        }
        return;
      }
      setUser(saved.user);
      setRoleIds(assignedRoleIds(saved.user));
      setRoleKnown(knownRoles(saved.user));
      open?.({
        type: "success",
        message: t("users.title"),
        description: t("users.role.saved"),
      });
      let includePermissions = canViewPermissions;
      let includeManagement = canViewEntityManagement;
      if (sessionUserId === userId) {
        await reloadIdentity();
        const next = getCurrentUser();
        if (next) {
          setActorHeld(next.permissions);
          if (!next.permissions.includes("console:access")) {
            setLostReason("console:access");
            return;
          }
          if (!next.permissions.includes("users:read")) {
            setLostReason("users:read");
            return;
          }
          includePermissions = next.permissions.includes("roles:read");
          includeManagement = next.permissions.includes("entity:membership_manage");
        }
      }
      await refreshDerived({
        includePermissions,
        includeManagement,
        includeSubjectValues: false,
      });
    } finally {
      setBusy(false);
    }
  }

  async function saveGroups() {
    setBusy(true);
    try {
      try {
        const saved = await putUserGroups(userId, groupIds);
        setKnownGroups(saved.groups);
        setGroupIds(saved.groups.map((group) => group.id));
      } catch (err) {
        notifyError(err);
        return;
      }
      await refreshDerived({
        includePermissions: false,
        includeManagement: canViewEntityManagement,
        includeSubjectValues: true,
      });
    } finally {
      setBusy(false);
    }
  }

  async function saveValues() {
    const encoded = encodeSubjectDrafts(
      definitions.map((item) => ({
        key: item.key,
        valueType: item.value_type,
        multiValue: item.multi_value,
        texts: drafts[item.key] ?? [],
      })),
    );
    if (!encoded.ok) {
      open?.({
        type: "error",
        message: t("subjectAttributes.title"),
        description: t(`subjectAttributes.values.error.${encoded.issue.reason}`, {
          key: encoded.issue.key,
        }),
      });
      return;
    }
    setBusy(true);
    try {
      const saved = await putUserSubjectValues(userId, encoded.values);
      const next: Record<string, string[]> = {};
      for (const item of definitions) {
        next[item.key] = (saved.values[item.key] ?? []).map(String);
      }
      setDrafts(next);
      setEffective(saved.effective);
    } catch (err) {
      notifyError(err);
    } finally {
      setBusy(false);
    }
  }

  if (loading) {
    return <PageChrome title={t("users.title")} status="loading" />;
  }
  if (failure) {
    return (
      <PageChrome
        title={t("users.title")}
        status="unloaded"
        onRetry={() => void loadRef.current()}
      />
    );
  }
  if (!user) {
    return <PageChrome title={t("users.title")} status="notFound" />;
  }
  if (lostReason) {
    return (
      <Stack gap="sm">
        <ForbiddenState reason={lostReason} />
        {lostReason !== "console:access" ? (
          <Text size="sm">
            {t("forbidden.requiredPermission", { permission: lostReason })}
          </Text>
        ) : null}
      </Stack>
    );
  }

  return (
    <PageChrome
      title={t("users.title")}
      recordTitle={user.display_name}
      description={user.account}
      recent={{ moduleId: "users", title: user.display_name }}
      actions={
        <Button component={ConsoleLink} href="/console/users" size="sm" variant="default">
          {t("users.back")}
        </Button>
      }
    >
      <Stack gap="lg">
        <FieldDisplay label={t("users.fields.status")} value={t(`users.status.${user.status}`)} />
        <Stack gap="sm">
          <RecordMultiPicker
            editable={canEdit}
            label={t("users.fields.roles")}
            helper={t("users.fields.role.help")}
            clearable
            placeholder={t("users.roles.none")}
            adapter={roleRecordAdapter()}
            known={roleKnown}
            value={roleIds}
            onChange={(value) => {
              roleIdsRef.current = value;
              setRoleIds(value);
            }}
          />
          {canEdit ? (
            <Group>
              <Button size="sm" loading={busy} onClick={() => void saveRole()}>
                {t("users.role.save")}
              </Button>
            </Group>
          ) : null}
          <Text size="sm" c="dimmed">
            {t("users.role.membershipHint")}
          </Text>
        </Stack>
        {showPermissions ? (
          <Stack gap="sm">
            <Title order={4}>{t("users.permissions.title")}</Title>
            {permissionSources.length === 0 ? (
              <Text size="sm">{t("users.permissions.empty")}</Text>
            ) : (
              <Table>
                <Table.Thead>
                  <Table.Tr>
                    <Table.Th>{t("users.permissions.permission")}</Table.Th>
                    <Table.Th>{t("users.permissions.sources")}</Table.Th>
                  </Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {permissionSources.map((item) => (
                    <Table.Tr key={item.permission}>
                      <Table.Td>{item.permission}</Table.Td>
                      <Table.Td>
                        {item.role_ids
                          .map(
                            (roleId) =>
                              roleKnown.find((role) => role.id === roleId)?.name ?? roleId,
                          )
                          .join(", ")}
                      </Table.Td>
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </Table>
            )}
          </Stack>
        ) : null}
        <Stack gap="sm">
          <Title order={4}>{t("users.groups.title")}</Title>
          <RecordMultiPicker
            editable={canEdit}
            label={t("users.groups.title")}
            adapter={userGroupRecordAdapter()}
            known={knownGroups}
            value={groupIds}
            onChange={setGroupIds}
          />
          {canEdit ? (
            <Group>
              <Button size="sm" loading={busy} onClick={() => void saveGroups()}>
                {t("users.groups.save")}
              </Button>
            </Group>
          ) : null}
        </Stack>
        <Stack gap="sm">
          <Title order={4}>{t("subjectAttributes.values.title")}</Title>
          <SubjectValuesEditor
            definitions={definitions}
            drafts={drafts}
            editable={canEdit}
            onChange={(key, texts) =>
              setDrafts((current) => ({ ...current, [key]: texts }))
            }
          />
          {canEdit && definitions.length > 0 ? (
            <Group>
              <Button size="sm" loading={busy} onClick={() => void saveValues()}>
                {t("subjectAttributes.values.save")}
              </Button>
            </Group>
          ) : null}
          <Text size="sm" c="dimmed">
            {t("subjectAttributes.values.effective")}
          </Text>
          <FieldDisplay
            label={t("subjectAttributes.values.effective")}
            value={formatSubjectValues(effective, userKeys, labels) || t("subjectAttributes.values.none")}
          />
        </Stack>
        {showEntityManagement ? (
          <Stack gap="sm">
            <Title order={4}>{t("users.entityManagement.title")}</Title>
            <Text size="sm">
              {t("users.entityManagement.global")}:{" "}
              {(entityManagement?.global_capabilities ?? [])
                .map((cap) => t(`users.entityManagement.capability.${cap}`))
                .join(", ") || t("users.entityManagement.none")}
            </Text>
            {(entityManagement?.items.length ?? 0) === 0 ? (
              <Text size="sm">{t("users.entityManagement.empty")}</Text>
            ) : (
              <Table>
                <Table.Thead>
                  <Table.Tr>
                    <Table.Th>{t("entities.fields.name")}</Table.Th>
                    <Table.Th>{t("users.entityManagement.definition")}</Table.Th>
                    <Table.Th>{t("users.entityManagement.accessPolicy")}</Table.Th>
                    <Table.Th>{t("users.entityManagement.sources")}</Table.Th>
                  </Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {(entityManagement?.items ?? []).map((item) => (
                    <Table.Tr key={item.entity_id}>
                      <Table.Td>
                        <Button
                          variant="subtle"
                          size="compact-sm"
                          onClick={() =>
                            setExpandedEntity((current) =>
                              current === item.entity_id ? null : item.entity_id,
                            )
                          }
                        >
                          {item.name}
                        </Button>
                        <Text span c="dimmed" size="sm">
                          {" "}
                          {item.table_name}
                        </Text>
                        <Collapse expanded={expandedEntity === item.entity_id}>
                          <Stack gap={4} mt="xs">
                            {item.contributions.map((contribution, index) => (
                              <Text key={`${item.entity_id}-${index}`} size="sm">
                                {t(`users.entityManagement.kind.${contribution.kind}`)}
                                {contribution.subject_name
                                  ? ` · ${contribution.subject_name}`
                                  : ""}
                                {": "}
                                {contribution.capabilities
                                  .map((cap) =>
                                    t(`users.entityManagement.capability.${cap}`),
                                  )
                                  .join(", ")}
                                {contribution.effective
                                  ? ` (${t("users.entityManagement.effective")})`
                                  : ` (${t("users.entityManagement.suspended")})`}
                                {contribution.missing_permissions?.length
                                  ? ` — ${t("users.entityManagement.missing", {
                                      names: contribution.missing_permissions.join(", "),
                                    })}`
                                  : ""}
                              </Text>
                            ))}
                          </Stack>
                        </Collapse>
                      </Table.Td>
                      <Table.Td>
                        {item.effective_capabilities.includes("definition")
                          ? t("users.entityManagement.effective")
                          : item.suspended_capabilities.includes("definition")
                            ? t("users.entityManagement.suspended")
                            : t("users.entityManagement.unassigned")}
                      </Table.Td>
                      <Table.Td>
                        {item.effective_capabilities.includes("access_policy")
                          ? t("users.entityManagement.effective")
                          : item.suspended_capabilities.includes("access_policy")
                            ? t("users.entityManagement.suspended")
                            : t("users.entityManagement.unassigned")}
                      </Table.Td>
                      <Table.Td>
                        {item.contributions
                          .map((contribution) =>
                            t(`users.entityManagement.kind.${contribution.kind}`),
                          )
                          .join(" + ")}
                      </Table.Td>
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </Table>
            )}
          </Stack>
        ) : null}
        <Stack gap="sm">
          <Title order={4}>{t("sources.membership.userAccess")}</Title>
          {sourceAccess.length === 0 ? (
            <Text size="sm">{t("sources.membership.userAccess.empty")}</Text>
          ) : (
            <Table>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>{t("sources.membership.userAccess.source")}</Table.Th>
                  <Table.Th>{t("sources.membership.level")}</Table.Th>
                  <Table.Th>{t("sources.membership.userAccess.path")}</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {sourceAccess.map((item) => (
                  <Table.Tr key={item.source_id}>
                    <Table.Td>
                      {item.name}
                      <Text span c="dimmed" size="sm">
                        {" "}
                        {item.key}
                      </Text>
                    </Table.Td>
                    <Table.Td>{membershipLevelLabel(t, item.level)}</Table.Td>
                    <Table.Td>{contributionPath(t, item.contributions)}</Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          )}
        </Stack>
      </Stack>
    </PageChrome>
  );
}
