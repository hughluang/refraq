"use client";

import { Badge, Group } from "@mantine/core";
import { useTranslate } from "@refinedev/core";

import type { UserRoleRef } from "@/features/identity/users/types";

type UserRoleBadgeProps = {
  roles: UserRoleRef[];
};

export function UserRoleBadge({ roles }: UserRoleBadgeProps) {
  const t = useTranslate();
  if (roles.length === 0) {
    return (
      <Badge color="gray" variant="light">
        {t("users.roles.none")}
      </Badge>
    );
  }
  return (
    <Group gap={4} wrap="wrap">
      {roles.map((role) => (
        <Badge
          key={role.id}
          tt="none"
          color={role.key === "super_admin" ? "red" : "blue"}
          variant="light"
        >
          {role.name}
        </Badge>
      ))}
    </Group>
  );
}
