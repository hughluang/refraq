"use client";

import { Button, Drawer, Group, Stack, Text } from "@mantine/core";
import { useTranslate } from "@refinedev/core";
import { useState } from "react";
import { BoxIcon, DatabaseIcon, PlugConnectedIcon, ShieldLockIcon, TopologyIcon } from "@/components/icons";
import classes from "./MirrorSetup.module.css";
import { endpointText, type SetupSelection } from "./setupModel";

export function SetupTopology({ selection }: { selection: SetupSelection }) {
  const t = useTranslate();
  const [opened, setOpened] = useState(false);
  const { guide, sourceId, access, site } = selection;
  const title = t("mirrorSetup.topology.title");
  const nodes = [
    {
      id: "source",
      Icon: DatabaseIcon,
      values: [sourceId ? endpointText(access) || t("mirrorSetup.endpointUnknown") : t("mirrorSetup.noSource")],
    },
    { id: "transport", Icon: PlugConnectedIcon, values: [site.CONNECT_ORIGIN, site.KAFKA_BOOTSTRAP_SERVERS] },
    { id: "runtime", Icon: BoxIcon, values: [site.RUNTIME_INSTANCE_ID, site.CONFIG_DIRECTORY] },
    { id: "target", Icon: DatabaseIcon, values: [`${guide.target.schemas.join(", ")} · v${guide.target.schema_version}`] },
  ];

  return (
    <>
      <Button size="sm" variant="default" leftSection={<TopologyIcon />} aria-haspopup="dialog" onClick={() => setOpened(true)}>
        {title}
      </Button>
      <Drawer
        opened={opened}
        onClose={() => setOpened(false)}
        position="right"
        size="md"
        title={title}
        closeButtonProps={{ "aria-label": t("mirrors.closeDrawer") }}
      >
        <div role="group" aria-label={t("mirrorSetup.topology.dataPlaneLabel")}>
          {nodes.map(({ id, Icon, values }) => (
            <div key={id} className={classes.flowNode}>
              <Icon size={20} aria-hidden="true" />
              <Stack gap={4} miw={0}>
                <Text fw={600} size="sm">{t(`mirrorSetup.topology.node.${id}.title`)}</Text>
                {values.map((value, index) => value && (
                  <Text key={index} size="xs" ff="monospace" c="dimmed">{value}</Text>
                ))}
                {id === "runtime" && (
                  <div className={classes.controlLink} role="group" aria-label={t("mirrorSetup.topology.controlPlaneLabel")}>
                    <Group gap={6}>
                      <ShieldLockIcon aria-hidden="true" />
                      <Text size="sm" fw={500}>{t("mirrorSetup.topology.node.gateway.title")}</Text>
                      <Text size="xs" c="dimmed">mTLS</Text>
                    </Group>
                    {site.GATEWAY_ORIGIN && <Text size="xs" ff="monospace" c="dimmed">{site.GATEWAY_ORIGIN}</Text>}
                  </div>
                )}
              </Stack>
            </div>
          ))}
        </div>
      </Drawer>
    </>
  );
}
