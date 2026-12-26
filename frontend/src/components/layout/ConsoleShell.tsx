"use client";

import {
  AppShell,
  Anchor,
  Burger,
  Button,
  Group,
  Menu,
  Modal,
  Skeleton,
  Stack,
  Text,
  Title,
  Tooltip,
} from "@mantine/core";
import { useDisclosure } from "@mantine/hooks";
import { NavigationProgress } from "@mantine/nprogress";
import {
  useGetIdentity,
  useLogout,
  useTranslate,
} from "@refinedev/core";
import { useChangeLanguage } from "next-i18next/client";
import type { ReactNode } from "react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { usePathname } from "next/navigation";
import { useTranslation } from "react-i18next";

import { ColorSchemeControl } from "@/components/ColorSchemeControl";
import { BrandMark } from "@/components/display/BrandMark";
import { ForbiddenState } from "@/components/feedback/ForbiddenState";
import { PageError } from "@/components/feedback/PageError";
import { moduleIcon, NavCollapseIcon, NavExpandIcon, UserIcon } from "@/components/icons";
import { CommandPalette } from "@/components/layout/CommandPalette";
import { ConsolePaletteTrigger } from "@/components/layout/ConsolePaletteTrigger";
import { ConsoleSideNav } from "@/components/layout/ConsoleSideNav";
import { WorkspaceNav } from "@/components/layout/WorkspaceNav";
import { ConsoleSkipLink } from "@/components/layout/ConsoleSkipLink";
import {
  CONSOLE_MAIN_ID,
  NAV_EXPANDED_WIDTH,
  NAV_RAIL_WIDTH,
} from "@/components/layout/consoleNav";
import {
  useNavMode,
  useNavOverlay,
  usePageHeadingFocus,
} from "@/components/layout/useConsoleChrome";
import { LangSwitcher } from "@/components/LangSwitcher";
import { ConsoleLink } from "@/components/navigation/ConsoleLink";
import { confirmLeave } from "@/components/navigation/leaveGuard";
import { useNavigationProgress } from "@/components/layout/useNavigationProgress";
import { useConsoleNavigation } from "@/components/navigation/useConsoleNavigation";
import { matchPath, useModuleIdentityStore } from "@/features/console/module-identity";
import { fetchConsoleNavigation, type NavigationResult } from "@/features/console/navigation/api";
import type { NavigationResponse } from "@/features/console/navigation/types";
import { useBranding } from "@/features/platform/branding/BrandingProvider";
import { problemMessage } from "@/lib/problem";
import { reloadIdentity } from "@/providers/auth-provider";
import {
  isLocale,
  LOCALE_COOKIE_NAME,
} from "@/providers/locale-catalog";
import {
  useSessionStore,
  type CurrentUser,
} from "@/providers/session-store";

import { MirrorServiceProvider } from "@/features/metadata/mirrors/ServiceStatus";
import "./ConsoleShell.css";

type ConsoleShellProps = { children: ReactNode };

const EMPTY_NAVIGATION: NavigationResponse = { sections: [], utilities: [] };

function NavSkeleton({ rail }: { rail: boolean }) {
  if (rail) {
    // NavLink row is 8px padding around a 16px icon.
    return (
      <Stack gap="sm" align="center">
        {Array.from({ length: 4 }, (_, index) => (
          <Skeleton key={index} height={32} width={32} radius="sm" />
        ))}
      </Stack>
    );
  }
  return (
    <Stack gap="sm" px="sm">
      <Skeleton height={10} width="40%" />
      <Skeleton height={28} radius="sm" />
      <Skeleton height={28} radius="sm" />
      <Skeleton height={10} width="35%" mt="sm" />
      <Skeleton height={28} radius="sm" />
      <Skeleton height={28} radius="sm" />
    </Stack>
  );
}

function NavWidthToggle({
  rail,
  onToggle,
}: {
  rail: boolean;
  onToggle: () => void;
}) {
  const t = useTranslate();
  const label = rail ? t("layout.nav.expand") : t("layout.nav.collapse");
  return (
    <Tooltip label={label} position="right" disabled={!rail}>
      <Button
        variant="subtle"
        size="compact-sm"
        fullWidth
        justify={rail ? "center" : "flex-start"}
        aria-label={label}
        aria-pressed={rail}
        leftSection={rail ? <NavExpandIcon /> : <NavCollapseIcon />}
        onClick={onToggle}
      >
        {rail ? null : label}
      </Button>
    </Tooltip>
  );
}

export function ConsoleShell({ children }: ConsoleShellProps) {
  const t = useTranslate();
  const pathname = usePathname();
  const { push } = useConsoleNavigation();
  const { rail, toggle: toggleRail } = useNavMode();
  const overlay = useNavOverlay(pathname);
  usePageHeadingFocus(pathname);
  useNavigationProgress();
  const [aboutOpened, { open: openAbout, close: closeAbout }] = useDisclosure();
  const branding = useBranding();
  const { data: identity } = useGetIdentity<CurrentUser>();
  const sessionUser = useSessionStore((s) => s.user);
  const identityError = useSessionStore((s) => s.identityError);
  const permissionsReady = useSessionStore((s) => s.permissionsReady);
  const identityModules = useModuleIdentityStore((state) => state.modules);
  const user = identity ?? sessionUser;
  const accountLocale = useSessionStore((s) => s.user?.locale);
  const { mutate: logout, isPending } = useLogout();
  const changeLanguage = useChangeLanguage(LOCALE_COOKIE_NAME);
  const { i18n } = useTranslation();
  const [nav, setNav] = useState<NavigationResult | { status: "loading" }>({ status: "loading" });
  const navigation = nav.status === "ready" ? nav.navigation : EMPTY_NAVIGATION;

  const activeModule = useMemo(
    () => matchPath(pathname, identityModules)?.resource,
    [pathname, identityModules],
  );
  const workspace = navigation.sections
    .flatMap((section) => section.workspaces)
    .find((item) => item.modules.some((module) => module.id === activeModule));

  const loadNavigation = useCallback(async () => {
    setNav({ status: "loading" });
    setNav(await fetchConsoleNavigation());
  }, []);

  useEffect(() => {
    void loadNavigation();
  }, [loadNavigation]);

  // Apply persisted account locale on identity restore / profile updates.
  // Read from session store (updated by setUser), not Refine identity cache —
  // the latter stays stale across LangSwitcher patches and would race-revert
  // an in-flight changeLanguage when this effect re-runs.
  useEffect(() => {
    if (!accountLocale || !isLocale(accountLocale)) {
      return;
    }
    const current = i18n.resolvedLanguage ?? i18n.language;
    if (current === accountLocale) {
      return;
    }
    void changeLanguage(accountLocale);
    // Only react to account locale changes — not changeLanguage identity churn.
    // eslint-disable-next-line react-hooks/exhaustive-deps -- intentional
  }, [accountLocale]);

  if (nav.status === "expired") return null;

  const mainContent =
    nav.status === "forbidden" ? (
      <ForbiddenState reason="console:access" />
    ) : identityError && !permissionsReady ? (
      <PageError
        message={
          identityError === "identity_load_failed"
            ? t("common.error.loadFailed")
            : identityError
        }
        onRetry={() => void reloadIdentity()}
      />
    ) : (
      children
    );

  return (
    <AppShell
      header={{ height: 56 }}
      navbar={{
        width: rail ? NAV_RAIL_WIDTH : NAV_EXPANDED_WIDTH,
        breakpoint: "sm",
        collapsed: { mobile: !overlay.opened },
      }}
      padding="md"
      h="100dvh"
      style={{ overflow: "hidden" }}
    >
      <NavigationProgress aria-label={t("common.loading")} />
      <CommandPalette navigation={navigation} toggleNavigation={toggleRail} />
      <ConsoleSkipLink />
      <AppShell.Header>
        <Group h="100%" px={{ base: "xs", sm: "md" }} gap="xs" justify="space-between" wrap="nowrap">
          <Group gap="xs" wrap="nowrap" miw={0} className="console-brand">
            <Burger
              ref={overlay.menuRef}
              opened={overlay.opened}
              onClick={overlay.toggle}
              hiddenFrom="sm"
              size="sm"
              aria-label={t("layout.nav.label")}
            />
            {branding.logoUrl ? (
              <BrandMark src={branding.logoUrl} alt={branding.brandName} height={28} />
            ) : null}
            {branding.raw.show_brand_name_with_logo ? (
              <Title order={4} lineClamp={1}>{branding.brandName}</Title>
            ) : null}
          </Group>
          <Group gap="xs" wrap="nowrap" className="console-tools">
            <ConsolePaletteTrigger />
            {navigation.utilities.map((utility) => {
              const Icon = moduleIcon(identityModules.find((item) => item.id === utility.id)?.icon);
              const active = utility.id === activeModule;
              return (
                <Button
                  key={utility.id}
                  component={ConsoleLink}
                  href={utility.route}
                  size="compact-sm"
                  variant={active ? "light" : "subtle"}
                  aria-current={active ? "location" : undefined}
                  leftSection={<Icon />}
                >
                  {t(utility.label_key)}
                </Button>
              );
            })}
            <ColorSchemeControl />
            <LangSwitcher />
            {user ? (
              <Menu position="bottom-end" withinPortal>
                <Menu.Target>
                  <Button
                    size="xs"
                    variant="subtle"
                    className="console-user-menu"
                    aria-label={user.account}
                    leftSection={<UserIcon />}
                  >
                    <Text component="span" size="xs" truncate inherit>
                      {user.account}
                      {user.roles.length
                        ? ` (${user.roles.map((role) => role.name).join(", ")})`
                        : ""}
                    </Text>
                  </Button>
                </Menu.Target>
                <Menu.Dropdown>
                  <Menu.Item onClick={() => push("/console/account")}>
                    {t("account.title")}
                  </Menu.Item>
                  <Menu.Item onClick={openAbout}>
                    {t("branding.about")}
                  </Menu.Item>
                  <Menu.Divider />
                  <Menu.Item
                    color="red"
                    disabled={isPending}
                    onClick={() => {
                      void confirmLeave().then((allowed) => {
                        if (!allowed) return;
                        logout(undefined, {
                          onSuccess: (result) => {
                            if (!result.success) {
                              return;
                            }
                            window.location.assign("/login");
                          },
                        });
                      });
                    }}
                  >
                    {t("auth.logout")}
                  </Menu.Item>
                </Menu.Dropdown>
              </Menu>
            ) : (
              <Skeleton height={28} width={96} radius="sm" />
            )}
          </Group>
        </Group>
      </AppShell.Header>

      <AppShell.Navbar className="console-navbar" p={0}>
        <AppShell.Section
          grow
          p="sm"
          style={{ overflowY: "auto" }}
          component="nav"
          aria-label={t("layout.nav.label")}
        >
          {nav.status === "loading" ? <NavSkeleton rail={rail} /> : null}
          {nav.status === "failed" ? (
            <PageError
              message={problemMessage(t, nav.error, t("layout.nav.error"))}
              onRetry={() => void loadNavigation()}
            />
          ) : null}
          {nav.status === "ready" ? (
            <ConsoleSideNav
              sections={navigation.sections}
              activeWorkspaceId={workspace?.id}
              pathname={pathname}
              rail={rail}
              onNavItemClick={overlay.onNavItemClick}
            />
          ) : null}
        </AppShell.Section>
        <AppShell.Section
          p="sm"
          style={{ borderTop: "1px solid var(--mantine-color-default-border)" }}
        >
          <NavWidthToggle rail={rail} onToggle={toggleRail} />
        </AppShell.Section>
      </AppShell.Navbar>

      <AppShell.Main
        id={CONSOLE_MAIN_ID}
        tabIndex={-1}
        display="flex"
        h="100dvh"
        mih={0}
        style={{ flexDirection: "column", overflow: "hidden" }}
      >
        {workspace && activeModule ? (
          <WorkspaceNav workspace={workspace} moduleId={activeModule} />
        ) : null}
        <MirrorServiceProvider key={user?.id} reloadNavigation={loadNavigation}>{mainContent}</MirrorServiceProvider>
      </AppShell.Main>
      <Modal
        opened={aboutOpened}
        onClose={closeAbout}
        title={t("branding.about")}
        centered
      >
        <Text size="sm">
          Refraq
        </Text>
        <Anchor
          href="https://github.com/hughluang/refraq"
          target="_blank"
          rel="noreferrer"
          size="sm"
        >
          github.com/hughluang/refraq
        </Anchor>
      </Modal>
    </AppShell>
  );
}
