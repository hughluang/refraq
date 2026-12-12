"use client";

import { useTranslate } from "@refinedev/core";

import { RowActions, type RowActionVerb } from "@/components/display/RowActions";
import { useConsoleNavigation } from "@/components/navigation/useConsoleNavigation";
import {
  activateChannel,
  deactivateChannel,
  deleteChannel,
} from "@/features/channels/definitions/api";
import type { Channel } from "@/features/channels/definitions/types";

type Props = {
  channel: Channel;
  canWrite: boolean;
  onChanged: () => void;
  onMoveDomain?: () => void;
};

export function ChannelRowActions({
  channel,
  canWrite,
  onChanged,
  onMoveDomain,
}: Props) {
  const t = useTranslate();
  const { push } = useConsoleNavigation();
  const recordName = channel.name;

  const verbs: RowActionVerb[] = [
    {
      key: "edit_canvas",
      label: t("channels.actions.editCanvas"),
      hidden: !canWrite,
      safety: "immediate",
      onClick: () => push(`/console/channels/${channel.id}/edit`),
    },
    {
      key: "toggle_active",
      label: channel.active
        ? t("channels.actions.deactivate")
        : t("channels.actions.activate"),
      hidden: !canWrite,
      disabledReason:
        !channel.active && channel.latest_version === null
          ? t("channels.actions.neverPublished")
          : undefined,
      action: {
        safety: "undoable",
        recordName,
        outcome: channel.active
          ? t("channels.deactivated")
          : t("channels.activated"),
        execute: () =>
          channel.active
            ? deactivateChannel(channel.id)
            : activateChannel(channel.id),
        undo: () =>
          channel.active
            ? activateChannel(channel.id)
            : deactivateChannel(channel.id),
        onSuccess: () => onChanged(),
      },
    },
    {
      key: "runs",
      label: t("channels.actions.runs"),
      safety: "immediate",
      onClick: () => push(`/console/channels/${channel.id}?tab=runs`),
    },
    {
      key: "move_domain",
      label: t("domains.moveToDomain"),
      hidden: !canWrite || !onMoveDomain,
      safety: "immediate",
      onClick: () => onMoveDomain?.(),
    },
    {
      key: "delete",
      label: t("actions.delete"),
      color: "red",
      hidden: !canWrite,
      action: {
        safety: "confirm",
        recordName,
        title: t("channels.delete.confirmTitle"),
        consequence: t("channels.delete.consequence"),
        confirmLabel: t("actions.delete"),
        confirmColor: "red",
        outcome: t("channels.delete.success"),
        execute: () => deleteChannel(channel.id),
        onSuccess: () => onChanged(),
      },
    },
  ];

  return <RowActions recordName={recordName} verbs={verbs} />;
}
