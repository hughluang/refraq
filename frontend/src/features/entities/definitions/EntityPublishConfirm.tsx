"use client";

import { Button, Checkbox, Stack, Text } from "@mantine/core";
import { useTranslate } from "@refinedev/core";
import { useEffect, useState } from "react";

import { ConfirmActionModal } from "@/components/feedback/ConfirmActionModal";
import {
  previewEntityPublish,
  type PublishPreview,
} from "@/features/entities/definitions/api";

type PreviewState =
  | { phase: "loading" }
  | { phase: "ready"; data: PublishPreview }
  | { phase: "failed" };

type Props = {
  opened: boolean;
  onClose: () => void;
  entityId: string;
  versionId: string | undefined;
  name: string;
  everPublished: boolean;
  loading: boolean;
  onConfirm: (preserveRows: boolean) => void;
};

export function EntityPublishConfirm({
  opened,
  onClose,
  entityId,
  versionId,
  name,
  everPublished,
  loading,
  onConfirm,
}: Props) {
  const t = useTranslate();
  const [preview, setPreview] = useState<PreviewState>({ phase: "loading" });
  const [attempt, setAttempt] = useState(0);
  const [openEpoch, setOpenEpoch] = useState(opened);
  const [preserveRows, setPreserveRows] = useState(false);

  if (opened !== openEpoch) {
    setOpenEpoch(opened);
    setPreserveRows(false);
    setPreview({ phase: "loading" });
  }

  useEffect(() => {
    if (!opened) return;
    if (!versionId) {
      setPreview({ phase: "failed" });
      return;
    }
    let cancelled = false;
    setPreserveRows(false);
    setPreview({ phase: "loading" });
    void previewEntityPublish(entityId, versionId)
      .then((body) => {
        if (!cancelled) {
          setPreview({ phase: "ready", data: body });
        }
      })
      .catch(() => {
        if (!cancelled) setPreview({ phase: "failed" });
      });
    return () => {
      cancelled = true;
    };
  }, [opened, entityId, versionId, attempt]);

  const retry = () => {
    setPreview({ phase: "loading" });
    setAttempt((current) => current + 1);
  };

  const preservation = preview.phase === "ready" ? preview.data.preserve_rows : undefined;
  const keeping = Boolean(preservation?.eligible && preserveRows);
  return (
    <ConfirmActionModal
      opened={opened}
      onClose={onClose}
      title={t("entities.publish.confirmTitle")}
      body={t(
        keeping
          ? "entities.publish.confirmBodyPreserve"
          : everPublished
          ? "entities.publish.confirmBodySuccessor"
          : "entities.publish.confirmBody",
        { name },
      )}
      loading={loading}
      confirmDisabled={preview.phase !== "ready"}
      confirmLabel={t("entities.publish")}
      onConfirm={() => onConfirm(keeping)}
    >
      {everPublished && preservation && preservation.removed_attributes.length > 0 ? (
        <Stack gap="xs">
          <Text size="sm">
            {t("entities.publish.removed", { names: preservation.removed_attributes.join(", ") })}
          </Text>
          <Checkbox
            label={t("entities.publish.preserveRows")}
            checked={keeping}
            disabled={loading || !preservation.eligible}
            onChange={(event) => setPreserveRows(event.currentTarget.checked)}
          />
          {preservation.blockers.map((reason) => (
            <Text key={reason} size="sm" c="dimmed">
              {t(`entities.publish.blockers.${reason}`)}
            </Text>
          ))}
          {Object.entries(preservation.affected_policies).map(([kind, ids]) =>
            ids.length ? (
              <Text key={kind} size="sm">
                {t(`entities.publish.affected.${kind}`, { names: ids.join(", ") })}
              </Text>
            ) : null,
          )}
          {preservation.affected_channels.length > 0 ? (
            <Text size="sm">
              {t("entities.publish.channels", {
                names: Array.from(new Set(preservation.affected_channels.map(
                  (channel) => channel.name ?? t("entities.publish.hiddenChannel"),
                ))).join(", "),
              })}
            </Text>
          ) : null}
          <Text c="dimmed" size="sm">{t("entities.publish.reviewSql")}</Text>
        </Stack>
      ) : null}
      {!everPublished ? (
        <Text size="sm">{t("entities.publish.firstGrant")}</Text>
      ) : null}
      {preview.phase === "ready" && preview.data.all_clear_effect?.expands_access ? (
        <Text size="sm">
          {t("entities.publish.allClearAdds", {
            names: preview.data.all_clear_effect.added_attributes.join(", "),
          })}
        </Text>
      ) : null}
      {preview.phase === "ready" &&
      preview.data.all_clear_effect != null &&
      preview.data.all_clear_effect.removed_attributes.length > 0 ? (
        <Text size="sm">
          {t("entities.publish.allClearRemoves", {
            names: preview.data.all_clear_effect.removed_attributes.join(", "),
          })}
        </Text>
      ) : null}
      {preview.phase === "ready" && preview.data.change_log_effect === "delete_all" ? (
        <Text size="sm">{t("entities.publish.confirmDeleteAll")}</Text>
      ) : null}
      {preview.phase === "ready" &&
      preview.data.change_log_effect === "delete_expired" ? (
        <Text size="sm">{t("entities.publish.confirmDeleteExpired")}</Text>
      ) : null}
      <PreviewNotice preview={preview} onRetry={retry} />
    </ConfirmActionModal>
  );
}

function PreviewNotice({
  preview,
  onRetry,
}: {
  preview: PreviewState;
  onRetry: () => void;
}) {
  const t = useTranslate();
  if (preview.phase === "loading") {
    return <Text size="sm">{t("entities.publish.previewLoading")}</Text>;
  }
  if (preview.phase === "failed") {
    return (
      <Stack gap="xs">
        <Text size="sm">{t("entities.publish.previewFailed")}</Text>
        <Button size="xs" variant="default" onClick={onRetry} w="fit-content">
          {t("common.retry")}
        </Button>
      </Stack>
    );
  }
  if (preview.data.incompatible_write_nodes.length === 0) {
    return <Text size="sm">{t("entities.publish.noIncompatible")}</Text>;
  }
  return preview.data.incompatible_write_nodes.map((node) => (
    <Text key={`${node.channel_id}-${node.node_id}`} size="sm">
      {node.channel_name} / {node.node_name}: {node.reasons.join(", ")}
    </Text>
  ));
}
