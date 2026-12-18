"use client";

import {
  Badge,
  Button,
  Checkbox,
  Group,
  Modal,
  Pagination,
  ScrollArea,
  Skeleton,
  Stack,
  Text,
  TextInput,
  UnstyledButton,
} from "@mantine/core";
import { useTranslate } from "@refinedev/core";
import { useEffect, useMemo, useState } from "react";

import { SearchIcon } from "@/components/icons";
import { listChannels } from "@/features/channels/definitions/api";
import type { Channel } from "@/features/channels/definitions/types";
import { DomainIcon } from "@/features/domains/DomainIcon";
import type { DomainRef } from "@/features/domains/types";
import { listEntities } from "@/features/entities/definitions/api";
import type { BusinessEntity } from "@/features/entities/definitions/types";
import { useSearchDebounce } from "@/hooks/useSearchDebounce";

export type AssetCandidate = {
  id: string;
  name: string;
  secondary: string;
  domain: DomainRef | null;
};

/**
 * Order picker candidates: Uncategorized records first, then records in other
 * domains, then records already directly in the target domain.
 */
export function orderAssetCandidates(
  allItems: readonly AssetCandidate[],
  targetDomainId: string,
): AssetCandidate[] {
  const seen = new Set<string>();
  const uncategorized: AssetCandidate[] = [];
  const otherDomain: AssetCandidate[] = [];
  const alreadyInTarget: AssetCandidate[] = [];

  const pushUnique = (item: AssetCandidate) => {
    if (seen.has(item.id)) return;
    seen.add(item.id);
    if (!item.domain) {
      uncategorized.push(item);
    } else if (item.domain.id === targetDomainId) {
      alreadyInTarget.push(item);
    } else {
      otherDomain.push(item);
    }
  };

  for (const item of allItems) pushUnique(item);

  return [...uncategorized, ...otherDomain, ...alreadyInTarget];
}

function toEntityCandidate(entity: BusinessEntity): AssetCandidate {
  return {
    id: entity.id,
    name: entity.name,
    secondary: entity.table_name,
    domain: entity.domain ?? null,
  };
}

function toChannelCandidate(channel: Channel): AssetCandidate {
  return {
    id: channel.id,
    name: channel.name,
    secondary: channel.id,
    domain: channel.domain ?? null,
  };
}

type Props = {
  opened: boolean;
  kind: "entity" | "channel";
  domainId: string;
  domainName: string;
  saving?: boolean;
  onClose: () => void;
  onConfirm: (ids: string[]) => Promise<void> | void;
};

export function DomainAddAssetModal({
  opened,
  kind,
  domainId,
  domainName,
  saving = false,
  onClose,
  onConfirm,
}: Props) {
  const t = useTranslate();
  const [search, setSearch] = useState("");
  const debouncedSearch = useSearchDebounce(search);
  const [loading, setLoading] = useState(false);
  const [page, setPage] = useState(1);
  const [pages, setPages] = useState(1);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [items, setItems] = useState<AssetCandidate[]>([]);
  const [selected, setSelected] = useState<Set<string>>(() => new Set());

  useEffect(() => {
    if (!opened) {
      setPage(1);
      setSearch("");
      setSelected(new Set());
      return;
    }
  }, [opened]);

  useEffect(() => {
    if (!opened) return;
    const controller = new AbortController();
    setLoading(true);
    const q = debouncedSearch.trim() || undefined;

    setFailed(false);
    const load = async () => {
      try {
        const params = { q, limit: 50, offset: (page - 1) * 50, signal: controller.signal };
        const result =
          kind === "entity"
            ? await listEntities(params).then((res) => ({
                total: res.total,
                items: res.items.map(toEntityCandidate),
              }))
            : await listChannels(params).then((res) => ({
                total: res.total,
                items: res.items.map(toChannelCandidate),
              }));
        if (controller.signal.aborted) return;
        setPages(Math.ceil(result.total / params.limit));
        setItems(orderAssetCandidates(result.items, domainId));
      } catch {
        if (!controller.signal.aborted) {
          setFailed(true);
          setItems([]);
        }
      } finally {
        if (!controller.signal.aborted) {
          setLoading(false);
        }
      }
    };

    void load();
    return () => controller.abort();
  }, [opened, kind, domainId, debouncedSearch, page, attempt]);

  const title =
    kind === "entity"
      ? t("domains.addPickerTitleEntities", { domain: domainName })
      : t("domains.addPickerTitleChannels", { domain: domainName });

  const selectedIds = useMemo(() => [...selected], [selected]);

  const toggle = (id: string) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  return (
    <Modal opened={opened} onClose={onClose} title={title} size="lg">
      <Stack gap="sm">
        <TextInput
          size="xs"
          value={search}
          onChange={(e) => {
            setSearch(e.currentTarget.value);
            setPage(1);
            setSelected(new Set());
          }}
          placeholder={t("domains.addPickerSearch")}
          leftSection={<SearchIcon size={14} />}
          aria-label={t("domains.addPickerSearch")}
        />

        <ScrollArea.Autosize mah={360}>
          <Stack gap={4}>
            {loading || search !== debouncedSearch ? (
              Array.from({ length: 5 }, (_, idx) => (
                <Group key={idx} justify="space-between" px="xs" py={6}>
                  <Group gap="sm">
                    <Skeleton height={16} width={16} />
                    <Skeleton height={14} width={160} />
                  </Group>
                  <Skeleton height={14} width={80} />
                </Group>
              ))
            ) : failed ? (
              <Button variant="subtle" onClick={() => setAttempt((n) => n + 1)}>
                {t("domains.actions.retryPicker")}
              </Button>
            ) : items.length === 0 ? (
              <Text size="xs" c="dimmed" ta="center" py="md">
                {t("domains.addPickerEmpty")}
              </Text>
            ) : (
              items.map((item) => {
                const alreadyHere = item.domain?.id === domainId;
                const isChecked = selected.has(item.id);
                return (
                  <UnstyledButton
                    key={item.id}
                    data-picker-item={item.id}
                    disabled={alreadyHere}
                    px="xs"
                    py={6}
                    onClick={() => {
                      if (!alreadyHere) toggle(item.id);
                    }}
                    style={{
                      borderRadius: "var(--mantine-radius-sm)",
                      opacity: alreadyHere ? 0.55 : 1,
                      cursor: alreadyHere ? "not-allowed" : "pointer",
                      backgroundColor: isChecked ? "var(--mantine-color-blue-light)" : undefined,
                    }}
                  >
                    <Group justify="space-between" wrap="nowrap" gap="sm">
                      <Group gap="sm" wrap="nowrap" style={{ minWidth: 0 }}>
                        <Checkbox
                          size="xs"
                          checked={isChecked}
                          disabled={alreadyHere}
                          aria-label={item.name}
                          tabIndex={-1}
                          onChange={() => {}}
                        />
                        <Stack gap={0} style={{ minWidth: 0 }}>
                          <Text size="xs" fw={500} truncate="end">
                            {item.name}
                          </Text>
                          <Text size="xs" c="dimmed" ff="monospace" truncate="end">
                            {item.secondary}
                          </Text>
                        </Stack>
                      </Group>
                      {alreadyHere ? (
                        <Badge size="xs" variant="light" color="gray" tt="none">
                          {t("domains.addPickerAlreadyInDomain")}
                        </Badge>
                      ) : item.domain ? (
                        <Badge
                          size="xs"
                          variant="light"
                          color="orange"
                          tt="none"
                          leftSection={<DomainIcon size={11} />}
                        >
                          {item.domain.path.map((p) => p.name).join(" / ")}
                        </Badge>
                      ) : (
                        <Badge size="xs" variant="outline" color="gray" tt="none">
                          {t("domains.uncategorized")}
                        </Badge>
                      )}
                    </Group>
                  </UnstyledButton>
                );
              })
            )}
          </Stack>
        </ScrollArea.Autosize>

        {pages > 1 && !failed && (
          <Pagination
            size="xs"
            total={pages}
            value={page}
            onChange={(next) => {
              setPage(next);
              setSelected(new Set());
            }}
          />
        )}
        <Group justify="flex-end" gap="xs">
          <Button variant="default" size="xs" onClick={onClose}>
            {t("actions.cancel")}
          </Button>
          <Button
            size="xs"
            disabled={selectedIds.length === 0}
            loading={saving}
            onClick={() => void onConfirm(selectedIds)}
          >
            {t("domains.addPickerSelected", { count: selectedIds.length })}
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}
