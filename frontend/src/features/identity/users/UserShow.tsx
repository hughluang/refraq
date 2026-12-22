"use client";

import { Button, Collapse, Group, Stack, Table, Text, Title } from "@mantine/core";
import { useCan, useNotification, usePermissions, useTranslate } from "@refinedev/core";
import { useCallback, useEffect, useRef, useState } from "react";

import { ForbiddenState } from "@/components/feedback/ForbiddenState";
import { presentProblemNotification } from "@/components/feedback/presentProblemNotification";
import { FieldDisplay } from "@/components/form/FieldDisplay";
import { RecordMultiPicker, RecordPicker } from "@/components/form/RecordPicker";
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
  getUserEntityManagement,
  updateUserRole,
  type UserEntityManagement,
} from "@/features/identity/users/api";
import type { UserRow } from "@/features/identity/users/types";
import { ApiError } from "@/lib/api";
import { problemMessage } from "@/lib/problem";
import { reloadIdentity } from "@/providers/auth-provider";
import { getCurrentUser, useSessionStore } from "@/providers/session-store";

function knownRole(user: UserRow): RecordOption | null {
  if (!user.role_id) return null;
  return {
    id: user.role_id,
    name: user.role_name ?? user.role_key ?? user.role_id,
    key: user.role_key ?? user.role_id,
  };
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
  const sessionUserId = useSessionStore((state) => state.user?.id ?? null);
  const [user, setUser] = useState<UserRow | null>(null);
  const [roleId, setRoleId] = useState<string | null>(null);
  const [roleKnown, setRoleKnown] = useState<RecordOption | null>(null);
  const [lostConsole, setLostConsole] = useState(false);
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
  const roleIdRef = useRef<string | null>(null);
  roleIdRef.current = roleId;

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
      const [loaded, membership, values, defs, access, management] = await Promise.all([
        getUser(userId),
        getUserGroups(userId),
        getUserSubjectValues(userId),
        listAllSubjectAttributes(),
        getUserSourceAccess(userId),
        canViewEntityManagement
          ? getUserEntityManagement(userId)
          : Promise.resolve(null),
      ]);
      if (current !== generation.current) return;
      setUser(loaded.user);
      if (loaded.user) {
        setRoleId(loaded.user.role_id);
        setRoleKnown(knownRole(loaded.user));
      }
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
  }, [canViewEntityManagement, t, userId]);

  loadRef.current = load;

  useEffect(() => {
    void load();
    return () => {
      generation.current += 1;
    };
  }, [load]);

  async function saveRole() {
    const submitted = roleId;
    const confirmed = user;
    setBusy(true);
    try {
      const saved = await updateUserRole(userId, submitted);
      setUser(saved.user);
      setRoleId(saved.user.role_id);
      setRoleKnown(knownRole(saved.user));
      open?.({
        type: "success",
        message: t("users.title"),
        description: t("users.role.saved"),
      });
      if (sessionUserId === userId) {
        await reloadIdentity();
        const next = getCurrentUser();
        if (next && !next.permissions.includes("console:access")) {
          setLostConsole(true);
        }
      }
    } catch (err) {
      notifyError(err);
      if (
        confirmed &&
        err instanceof ApiError &&
        err.status < 500 &&
        roleIdRef.current === submitted
      ) {
        setRoleId(confirmed.role_id);
        setRoleKnown(knownRole(confirmed));
      }
    } finally {
      setBusy(false);
    }
  }

  async function saveGroups() {
    setBusy(true);
    try {
      const saved = await putUserGroups(userId, groupIds);
      setKnownGroups(saved.groups);
      setGroupIds(saved.groups.map((group) => group.id));
      const values = await getUserSubjectValues(userId);
      setEffective(values.effective);
    } catch (err) {
      notifyError(err);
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
  if (lostConsole) {
    return <ForbiddenState reason="console:access" />;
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
          <RecordPicker
            editable={editable}
            label={t("users.fields.role")}
            helper={t("users.fields.role.help")}
            clearable
            placeholder={t("users.roles.none")}
            adapter={roleRecordAdapter()}
            known={roleKnown ? [roleKnown] : undefined}
            value={roleId}
            onChange={(value, option) => {
              roleIdRef.current = value;
              setRoleId(value);
              setRoleKnown(option);
            }}
          />
          {editable ? (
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
        <Stack gap="sm">
          <Title order={4}>{t("users.groups.title")}</Title>
          <RecordMultiPicker
            editable={editable}
            label={t("users.groups.title")}
            adapter={userGroupRecordAdapter()}
            known={knownGroups}
            value={groupIds}
            onChange={setGroupIds}
          />
          {editable ? (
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
            editable={editable}
            onChange={(key, texts) =>
              setDrafts((current) => ({ ...current, [key]: texts }))
            }
          />
          {editable && definitions.length > 0 ? (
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
        {canViewEntityManagement ? (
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
