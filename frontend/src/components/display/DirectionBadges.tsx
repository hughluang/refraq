"use client";

import { Anchor, Badge, Group, Popover, Text } from "@mantine/core";

const VISIBLE_LIMIT = 2;

export type DirectionBadgeItem = {
  id: string;
  label: string;
  href?: string;
  direction: "write" | "read";
};

function FlowBadge({ item }: { item: DirectionBadgeItem }) {
  const badge = (
    <Badge
      size="xs"
      variant="light"
      color={item.direction === "write" ? "teal" : "blue"}
      tt="none"
    >
      {item.label}
    </Badge>
  );
  if (!item.href) return badge;
  return <Anchor href={item.href}>{badge}</Anchor>;
}

export function DirectionBadges({ items }: { items: DirectionBadgeItem[] }) {
  if (items.length === 0) {
    return (
      <Text size="xs" c="dimmed">
        —
      </Text>
    );
  }
  const visible = items.slice(0, VISIBLE_LIMIT);
  const rest = items.slice(VISIBLE_LIMIT);
  return (
    <Group gap={4} wrap="wrap">
      {visible.map((item) => (
        <FlowBadge key={item.id} item={item} />
      ))}
      {rest.length > 0 && (
        <Popover
          position="bottom-start"
          withinPortal
          shadow="sm"
          transitionProps={{ duration: 0 }}
        >
          <Popover.Target>
            <Badge
              component="button"
              type="button"
              size="xs"
              variant="light"
              color="gray"
              style={{ cursor: "pointer" }}
            >
              +{rest.length}
            </Badge>
          </Popover.Target>
          <Popover.Dropdown p="xs">
            <Group gap={4} wrap="wrap" maw={280}>
              {rest.map((item) => (
                <FlowBadge key={item.id} item={item} />
              ))}
            </Group>
          </Popover.Dropdown>
        </Popover>
      )}
    </Group>
  );
}
