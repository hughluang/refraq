"use client";

import { ActionIcon, Button, Skeleton, Text } from "@mantine/core";
import { useTranslate } from "@refinedev/core";
import type { HTMLAttributes, ReactNode } from "react";

import { StatusBadge } from "@/components/display/StatusBadge";
import type { StatusTone } from "@/components/display/statusTone";
import {
  AdjustmentsIcon,
  CloseIcon,
  GripVerticalIcon,
} from "@/components/icons";
import { ConsoleLink } from "@/components/navigation/ConsoleLink";

import classes from "./observation.module.css";

export type WidgetFrameState =
  | "loading"
  | "unloaded"
  | "unconfigured"
  | "empty"
  | "ready";

export type WidgetBadge = StatusTone;

export type WidgetFrameProps = {
  title: string;
  scope?: string | null;
  badge?: WidgetBadge | null;
  moduleHref?: string | null;
  state: WidgetFrameState;
  loadingKind?: "stat" | "list" | "meter" | "chart";
  emptyMessage?: string;
  onConfigure?: () => void;
  onRetry?: () => void;
  editMode?: boolean;
  dragging?: boolean;
  configurable?: boolean;
  onRemove?: () => void;
  dragHandleProps?: HTMLAttributes<HTMLDivElement>;
  children?: ReactNode;
};

function LoadingSkeleton({
  kind = "list",
}: {
  kind: NonNullable<WidgetFrameProps["loadingKind"]>;
}) {
  if (kind === "stat") {
    return (
      <div className={classes.skeletonPad}>
        <Skeleton height={34} width="45%" />
        <Skeleton height={12} width="65%" />
      </div>
    );
  }
  if (kind === "chart") {
    return (
      <div className={classes.skeletonPad}>
        <Skeleton height={12} width="35%" />
        <Skeleton height="100%" style={{ flex: 1, minHeight: 72 }} />
      </div>
    );
  }
  if (kind === "meter") {
    return (
      <div className={classes.skeletonPad}>
        <Skeleton height={16} />
        <Skeleton height={16} />
        <Skeleton height={16} width="80%" />
      </div>
    );
  }
  return (
    <div className={classes.skeletonPad}>
      <Skeleton height={22} />
      <Skeleton height={22} />
      <Skeleton height={22} width="78%" />
    </div>
  );
}

export function WidgetFrame({
  title,
  scope,
  badge,
  moduleHref,
  state,
  loadingKind = "list",
  emptyMessage,
  onConfigure,
  onRetry,
  editMode = false,
  dragging = false,
  configurable = false,
  onRemove,
  dragHandleProps,
  children,
}: WidgetFrameProps) {
  const t = useTranslate();
  const frameClass = dragging
    ? `${classes.frame} ${classes.frameDragging}`
    : classes.frame;
  const headerClass = editMode
    ? `${classes.header} ${classes.headerEditable}`
    : classes.header;

  return (
    <section className={frameClass} aria-label={title}>
      <div
        className={headerClass}
        {...(editMode ? dragHandleProps : undefined)}
      >
        <div className={classes.titleCluster}>
          <span className={classes.title} title={title}>
            {title}
          </span>
          {scope ? (
            <span className={classes.scope} title={scope}>
              {scope}
            </span>
          ) : null}
        </div>
        <div
          className={classes.utilityCluster}
          onPointerDown={(event) => {
            if (editMode) event.stopPropagation();
          }}
        >
          {editMode ? (
            <>
              <GripVerticalIcon aria-hidden="true" />
              {configurable && onConfigure ? (
                <ActionIcon
                  size="sm"
                  variant="subtle"
                  color="gray"
                  aria-label={t("dashboard.edit.configure")}
                  onClick={onConfigure}
                >
                  <AdjustmentsIcon size={14} />
                </ActionIcon>
              ) : null}
              {onRemove ? (
                <ActionIcon
                  size="sm"
                  variant="subtle"
                  color="gray"
                  aria-label={t("dashboard.edit.remove")}
                  onClick={onRemove}
                >
                  <CloseIcon size={14} />
                </ActionIcon>
              ) : null}
            </>
          ) : (
            <>
              {badge ? (
                <StatusBadge tone={badge.tone} labelKey={badge.labelKey} />
              ) : null}
              {moduleHref ? (
                <ConsoleLink href={moduleHref} className={classes.moduleLink}>
                  {t("dashboard.edit.openModule")}
                </ConsoleLink>
              ) : null}
            </>
          )}
        </div>
      </div>

      <div className={classes.body}>
        {state === "loading" ? (
          <LoadingSkeleton kind={loadingKind} />
        ) : state === "unloaded" ? (
          <div className={classes.stateBox}>
            <StatusBadge tone="warning" labelKey="status.unloaded" />
            {onRetry ? (
              <Button size="xs" variant="subtle" onClick={onRetry}>
                {t("dashboard.edit.retry")}
              </Button>
            ) : null}
          </div>
        ) : state === "unconfigured" ? (
          <div className={classes.stateBox}>
            <Text size="xs" c="dimmed">
              {t("dashboard.edit.unconfigured")}
            </Text>
            {onConfigure ? (
              <Button size="xs" variant="default" onClick={onConfigure}>
                {t("dashboard.edit.configure")}
              </Button>
            ) : null}
          </div>
        ) : state === "empty" ? (
          <div className={classes.stateBox}>
            <Text size="xs" c="dimmed">
              {emptyMessage ?? t("dashboard.edit.empty")}
            </Text>
          </div>
        ) : (
          children
        )}
      </div>
    </section>
  );
}
