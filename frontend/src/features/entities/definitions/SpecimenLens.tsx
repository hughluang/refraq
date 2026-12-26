"use client";

import { ActionIcon, Button, CloseButton, FocusTrap, Group, Loader, Select, Text, Tooltip } from "@mantine/core";
import { useTranslate } from "@refinedev/core";
import { useRef, useState } from "react";
import { FitViewIcon, RepeatIcon } from "@/components/icons";
import { RecordPicker } from "@/components/form/RecordPicker";
import { pickedSubject, subjectOption, useAccessSubjectAdapter } from "./useAccessSubjectAdapter";
import type { AccessSummary, PreviewAccessResponse, ProfileCellChange } from "./accessTypes";
import type { AccessWorkbenchSession, NarrowSelection, SpecimenPin, WorkbenchSelection } from "./accessWorkbench";
import { AccessFieldList, AccessMatrix } from "./AccessFieldList";
import { GrantList, PreviewRows } from "./AccessPreviewRows";
import classes from "./AccessWorkbench.module.css";

type Props = {
  summary: AccessSummary;
  pin: SpecimenPin;
  selection: WorkbenchSelection;
  preview: PreviewAccessResponse | null;
  previewBusy: boolean;
  canPreviewRows: boolean;
  busyId: string | null;
  matrixChanges: ProfileCellChange[];
  dispatch: AccessWorkbenchSession["dispatch"];
  onInspect: (selection: NonNullable<WorkbenchSelection>) => void;
};

function narrowKey(narrow: NarrowSelection) {
  return narrow.kind === "role" || narrow.kind === "group" ? narrow.kind + ":" + narrow.id : narrow.kind;
}

export function SpecimenLens(props: Props) {
  const { summary, pin, preview, previewBusy, dispatch } = props;
  const t = useTranslate();
  const users = useAccessSubjectAdapter(summary.entity_id, "user");
  const area = useRef<HTMLDivElement>(null);
  const [reservedHeight, reserve] = useState<number>();
  const expanded = reservedHeight !== undefined;
  const matrix = pin.kind === "profiles";
  const count = props.matrixChanges.length;
  const saving = props.busyId === "matrix-save";
  const user = pin.kind === "user" ? pin.user : null;
  const identities = preview?.identities ?? [];
  const inspect: Props["onInspect"] = (selection) => {
    reserve(undefined);
    props.onInspect(selection);
  };
  const expandLabel = t(expanded ? "entities.access.lens.restore" : "entities.access.lens.expand");

  return (
    <div ref={area} style={{ minWidth: 0, height: reservedHeight }}>
      <FocusTrap active={expanded}>
        <div
          className={classes.lensFrame}
          data-expanded={expanded || undefined}
          role={expanded ? "dialog" : "region"}
          aria-modal={expanded || undefined}
          aria-label={t(matrix ? "entities.access.workbench.lensMatrixTitle" : "entities.access.preview")}
          onKeyDown={(event) => {
            if (
              event.key === "Escape" &&
              !event.defaultPrevented &&
              event.currentTarget.contains(event.target as Node)
            )
              reserve(undefined);
            if (event.key === "Enter" && event.target instanceof HTMLInputElement) event.preventDefault();
          }}
        >
          <div className={classes.lensToolbar}>
            <div className={classes.modeSwitch}>
              <button
                type="button"
                aria-pressed={!matrix}
                onClick={() => matrix && void dispatch({ kind: "clear_user" })}
              >
                {t("entities.access.preview")}
              </button>
              <button
                type="button"
                aria-pressed={matrix}
                onClick={() => !matrix && void dispatch({ kind: "pin_profiles" })}
              >
                {t("entities.access.workbench.lensMatrixTitle")}
                {count > 0 && (
                  <Text component="span" size="xs" fw={600} c="orange" ml="xs" aria-live="polite">
                    {t("entities.access.lens.unsaved", { count })}
                  </Text>
                )}
              </button>
            </div>
            {matrix ? (
              <Group gap="xs">
                <Button type="button" size="xs" variant="default" onClick={() => inspect({ kind: "profile_copy" })}>
                  {t("entities.access.profiles.copy")}
                </Button>
                <Button
                  type="button" size="xs" variant="subtle" color="gray"
                  disabled={!count || saving} onClick={() => void dispatch({ kind: "discard_matrix" })}
                >
                  {t("entities.access.lens.discard")}
                </Button>
                <Button
                  type="button" size="xs" loading={saving} disabled={!count || !!props.busyId}
                  onClick={() => void dispatch({ kind: "save_matrix" })}
                >
                  {t("entities.access.lens.save")}
                </Button>
              </Group>
            ) : (
              <Group gap="xs" className={classes.pickers}>
                <div className={classes.picker}>
                  <RecordPicker
                    editable
                    bare
                    aria-label={t("entities.access.preview")}
                    placeholder={t("entities.access.workbench.inspectUserPlaceholder")}
                    adapter={users}
                    value={user?.id ?? null}
                    known={user ? [subjectOption(user)] : undefined}
                    onChange={(_, option) =>
                      void dispatch({ kind: "pin_user", user: pickedSubject("user", option) })
                    }
                  />
                </div>
                {pin.kind === "user" && (
                  <>
                    <Select
                      size="sm"
                      className={classes.identity}
                      aria-label={t("entities.access.workbench.narrowLabel")}
                      value={narrowKey(pin.narrow)}
                      allowDeselect={false}
                      disabled={previewBusy}
                      data={[
                        { value: "none", label: t("entities.access.workbench.narrowAll") },
                        ...identities.map((item) => ({
                          value: item.type === "user" ? "user" : item.type + ":" + item.id,
                          label: t("entities.access.subject." + item.type) + " · " + item.display_name,
                        })),
                      ]}
                      onChange={(value) => {
                        const identity = identities.find((item) => item.type + ":" + item.id === value);
                        const narrow: NarrowSelection =
                          identity?.id && identity.type !== "user"
                            ? { kind: identity.type, id: identity.id }
                            : { kind: value === "user" ? "user" : "none" };
                        void dispatch({ kind: "set_narrow", narrow });
                      }}
                    />
                    <ActionIcon
                      variant="subtle"
                      loading={previewBusy}
                      aria-label={t("jobs.refresh")}
                      onClick={() => void dispatch({ kind: "refresh_preview" })}
                    >
                      <RepeatIcon size={16} />
                    </ActionIcon>
                    <CloseButton
                      aria-label={t("common.clear")}
                      onClick={() => void dispatch({ kind: "clear_user" })}
                    />
                  </>
                )}
              </Group>
            )}
            <Tooltip label={expandLabel}>
              <ActionIcon
                variant="default"
                ml="auto"
                aria-label={expandLabel}
                aria-pressed={expanded}
                onClick={() => reserve(expanded ? undefined : area.current?.offsetHeight)}
              >
                <FitViewIcon size={16} />
              </ActionIcon>
            </Tooltip>
          </div>
          {matrix ? (
            <AccessMatrix
              summary={summary}
              selection={props.selection}
              inspect={inspect}
              dispatch={dispatch}
              changes={props.matrixChanges}
              busy={saving}
            />
          ) : pin.kind === "user" ? (
            <UserPreview {...props} pin={pin} onInspect={inspect} key={JSON.stringify([pin.user.id, pin.narrow])} />
          ) : (
            <Text className={classes.lensMessage} size="sm" c="dimmed">
              {t("entities.access.lens.pick")}
            </Text>
          )}
        </div>
      </FocusTrap>
    </div>
  );
}

function UserPreview({
  summary,
  pin,
  preview,
  previewBusy,
  canPreviewRows,
  dispatch,
  onInspect,
}: Props & {
  pin: Extract<SpecimenPin, { kind: "user" }>;
}) {
  const t = useTranslate();
  const [grants, setGrants] = useState(false);
  const [search, setSearch] = useState("");
  const [fields, setFields] = useState<string[] | null>(null);
  const active = pin.includeRows ? "rows" : grants ? "grants" : "fields";
  const current = preview?.policy_revision === summary.policy_revision;
  return (
    <>
      <div className={classes.views}>
        {(["fields", "rows", "grants"] as const).map((view) => (
          <button
            type="button"
            key={view}
            aria-pressed={view === active}
            disabled={view === "rows" && (!canPreviewRows || previewBusy)}
            onClick={() => {
              setGrants(view === "grants");
              if ((view === "rows") !== pin.includeRows) {
                void dispatch({ kind: "set_include_rows", includeRows: view === "rows" });
              }
            }}
          >
            {t("entities.access.lens." + view)}
            {view === "grants" && preview && <span>{preview.effective_grants.length}</span>}
          </button>
        ))}
        <Text size="xs" c="dimmed">
          {t(canPreviewRows ? "entities.access.lens.audit" : "entities.access.preview.rowsDenied")}
        </Text>
      </div>
      {previewBusy ? (
        <div className={classes.loading}>
          <Loader size="sm" aria-label={t("common.loading")} />
        </div>
      ) : !preview || !current ? (
        <Group justify="center" py="xl">
          <Text size="sm">{t(preview ? "status.stale" : "status.unloaded")}</Text>
          <Button
            type="button"
            size="xs"
            variant="default"
            onClick={() => void dispatch({ kind: preview ? "reload" : "refresh_preview" })}
          >
            {t("common.retry")}
          </Button>
        </Group>
      ) : pin.includeRows && canPreviewRows && preview.rows ? (
        <PreviewRows
          {...{
            summary,
            pin,
            preview: { ...preview, rows: preview.rows },
            dispatch,
            fields,
            setFields,
            search,
            setSearch,
          }}
          inspect={onInspect}
        />
      ) : grants ? (
        <div className={classes.lensScroll}>
          <GrantList summary={summary} ids={preview.effective_grants} inspect={onInspect} />
        </div>
      ) : (
        <AccessFieldList summary={summary} preview={preview} inspect={onInspect} />
      )}
    </>
  );
}
