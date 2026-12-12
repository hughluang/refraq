"use client";

import { Divider, NavLink, Stack, Text, Tooltip } from "@mantine/core";
import { useTranslate } from "@refinedev/core";

import { moduleIcon } from "@/components/icons";
import { ConsoleLink } from "@/components/navigation/ConsoleLink";
import type { NavigationSection } from "@/features/console/navigation/types";

type ConsoleSideNavProps = {
  sections: NavigationSection[];
  activeWorkspaceId?: string;
  pathname: string;
  rail: boolean;
  onNavItemClick: (isCurrent: boolean) => void;
};

export function ConsoleSideNav({
  sections,
  activeWorkspaceId,
  pathname,
  rail,
  onNavItemClick,
}: ConsoleSideNavProps) {
  const t = useTranslate();

  return (
    <>
      {sections.map((section, index) => (
        <Stack key={section.id} gap={2} mb="md">
          {rail ? (
            index > 0 ? <Divider mb={4} /> : null
          ) : section.label_key ? (
            <Text size="xs" c="dimmed" px="sm" mb={4} fw={600}>
              {t(section.label_key)}
            </Text>
          ) : null}
          {section.workspaces.map((workspace) => {
            const label = t(workspace.label_key);
            const current = workspace.id === activeWorkspaceId;
            const Icon = moduleIcon(workspace.icon);
            return (
              <Tooltip
                key={workspace.id}
                label={label}
                position="right"
                disabled={!rail}
              >
                <NavLink
                  component={ConsoleLink}
                  href={workspace.route}
                  label={rail ? undefined : label}
                  aria-label={label}
                  aria-current={current ? "location" : undefined}
                  active={current}
                  leftSection={<Icon />}
                  onClick={() => onNavItemClick(pathname === workspace.route)}
                />
              </Tooltip>
            );
          })}
        </Stack>
      ))}
    </>
  );
}
