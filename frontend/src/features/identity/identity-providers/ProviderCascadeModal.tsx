"use client";

import { Checkbox, Stack, Text } from "@mantine/core";
import { useTranslate } from "@refinedev/core";
import { useEffect, useState } from "react";

import { ConfirmActionModal } from "@/components/feedback/ConfirmActionModal";
import type { IdentityProvider } from "@/features/identity/identity-providers/types";

export function ProviderCascadeModal({
  mode,
  provider,
  opened,
  loading,
  onClose,
  onConfirm,
}: {
  mode: "disable" | "delete";
  provider: IdentityProvider | null;
  opened: boolean;
  loading: boolean;
  onClose: () => void;
  onConfirm: (disableBoundUsers: boolean) => void;
}) {
  const t = useTranslate();
  const [disableBoundUsers, setDisableBoundUsers] = useState(false);

  useEffect(() => {
    if (opened) {
      setDisableBoundUsers(false);
    }
  }, [opened, provider?.id, mode]);

  if (!provider) return null;

  const isDelete = mode === "delete";
  const title = isDelete
    ? t("identityProviders.deleteConfirmTitle")
    : t("identityProviders.disableConfirmTitle");
  const description = isDelete
    ? t("identityProviders.deleteConfirmBody", { name: provider.display_name })
    : t("identityProviders.disableConfirmBody", { name: provider.display_name });
  const confirmLabel = isDelete
    ? t("actions.delete")
    : t("identityProviders.disable");

  return (
    <ConfirmActionModal
      opened={opened}
      onClose={onClose}
      title={title}
      confirmLabel={confirmLabel}
      confirmColor={isDelete ? "red" : "orange"}
      loading={loading}
      onConfirm={() => onConfirm(disableBoundUsers)}
      body={
        <Stack gap="sm">
          <Text size="sm">{description}</Text>
          {provider.bound_user_count > 0 ? (
            <Checkbox
              checked={disableBoundUsers}
              onChange={(event) =>
                setDisableBoundUsers(event.currentTarget.checked)
              }
              label={t("identityProviders.cascadeDisableUsers", {
                count: provider.bound_user_count,
              })}
              description={t("identityProviders.cascadeDisableUsersHint")}
            />
          ) : null}
        </Stack>
      }
    />
  );
}
