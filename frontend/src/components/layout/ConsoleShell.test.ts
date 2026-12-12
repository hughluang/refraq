/** @vitest-environment jsdom */

import { MantineProvider } from "@mantine/core";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { createElement, type ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ConsoleShell } from "@/components/layout/ConsoleShell";
import type { NavigationSection } from "@/features/console/navigation/types";
import { expireClientSession } from "@/lib/session-expiry";

vi.mock("@refinedev/core", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@refinedev/core")>();
  const copy: Record<string, string> = {
    "forbidden.title": "Forbidden",
    "forbidden.description": "No permission",
    "forbidden.module": "You do not have access to {{module}}.",
    "forbidden.back": "Back to home",
    "users.title": "Users",
    "layout.notFound.title": "Page not found",
    "layout.notFound.description": "Missing",
    "layout.notFound.home": "Go to console home",
    "layout.skipToContent": "Skip to content",
    "layout.workspace.workbench": "Workbench",
    "layout.workspace.identity": "Identity & access",
    "layout.section.platform": "Platform",
  };
  return {
    ...actual,
    useGetIdentity: () => ({}),
    useLogout: () => ({ mutate: vi.fn() }),
    useTranslate: () => (key: string, options?: Record<string, unknown>) => {
      const template = copy[key] ?? key;
      if (!options) return template;
      return template.replace(/\{\{(\w+)\}\}/g, (_, name: string) =>
        String(options[name] ?? ""),
      );
    },
  };
});

vi.mock("@/components/layout/CommandPalette", () => ({ CommandPalette: () => null }));
vi.mock("@/components/LangSwitcher", () => ({ LangSwitcher: () => null }));
vi.mock("@/features/platform/branding/BrandingProvider", () => ({
  useBranding: () => ({ raw: {} }),
}));
vi.mock("next-i18next/client", () => ({ useChangeLanguage: () => vi.fn() }));
vi.mock("react-i18next", () => ({ useTranslation: () => ({ i18n: {} }) }));
vi.mock("@/lib/session-expiry", () => ({ expireClientSession: vi.fn() }));

vi.mock("next/link", () => ({
  useLinkStatus: () => ({ pending: false }),
  default: ({
    href,
    children,
    onNavigate: _onNavigate,
    ...props
  }: {
    href: string;
    children: ReactNode;
    onNavigate?: () => void;
    onClick?: () => void;
  }) => createElement("a", { href, ...props }, children),
}));

vi.mock("next/navigation", () => ({
  usePathname: () => "/console/users",
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));

const SECTIONS: NavigationSection[] = [
  {
    id: "home",
    label_key: null,
    workspaces: [{
      id: "workbench",
      label_key: "layout.workspace.workbench",
      icon: "layout-dashboard",
      route: "/console",
      modules: [{ id: "dashboard", label_key: "Home", route: "/console" }],
    }],
  },
  {
    id: "platform",
    label_key: "layout.section.platform",
    workspaces: [{
      id: "identity",
      label_key: "layout.workspace.identity",
      icon: "users",
      route: "/console/users",
      modules: [
        { id: "users", label_key: "Users", route: "/console/users" },
        { id: "roles", label_key: "Roles", route: "/console/roles" },
      ],
    }],
  },
];

function stubDomApis() {
  Object.defineProperty(window, "matchMedia", {
    writable: true,
    value: (query: string) => ({
      matches: false,
      media: query,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    }),
  });
  class ResizeObserverStub {
    observe() {}
    unobserve() {}
    disconnect() {}
  }
  globalThis.ResizeObserver = ResizeObserverStub;
  Element.prototype.scrollIntoView = vi.fn();
}

function shell(node: ReactNode) {
  return createElement(MantineProvider, null, node);
}

describe("navigation loading in ConsoleShell", () => {
  const request = vi.fn<typeof fetch>();

  beforeEach(() => {
    stubDomApis();
    window.history.replaceState(null, "", "/console/users");
    vi.stubGlobal("fetch", request.mockReset());
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
    window.history.replaceState(null, "", "/");
  });

  function renderConsole() {
    render(shell(createElement(ConsoleShell, { children: "Protected page" })));
    expect(request).toHaveBeenCalledWith(expect.stringMatching(/\/console\/navigation$/), expect.anything());
  }

  it("stops rendering the shell when the API starts session expiry", async () => {
    request.mockResolvedValueOnce(Response.json({ code: "AUTH_UNAUTHENTICATED" }, { status: 401 }));
    renderConsole();
    await waitFor(() => expect(screen.queryByText("Protected page")).toBeNull());
    expect(expireClientSession).toHaveBeenCalledOnce();
    expect(screen.queryByRole("banner")).toBeNull();
  });

  it("replaces the page with a refusal instead of a retry on 403", async () => {
    request.mockResolvedValueOnce(Response.json({ code: "AUTH_FORBIDDEN" }, { status: 403 }));
    renderConsole();
    expect(await screen.findByText("No permission")).toBeTruthy();
    expect(screen.queryByText("Protected page")).toBeNull();
    expect(screen.queryByText("common.retry")).toBeNull();
  });

  it.each(["network", "server"])("recovers navigation after a %s failure", async (failure) => {
    if (failure === "network") request.mockRejectedValueOnce(new TypeError("offline"));
    else request.mockResolvedValueOnce(Response.json({ code: "UNEXPECTED" }, { status: 500 }));
    request.mockResolvedValueOnce(Response.json({
      sections: SECTIONS,
      utilities: [{ id: "mcp", label_key: "MCP", route: "/console/mcp" }],
    }));
    renderConsole();
    expect(await screen.findByText(failure === "network" ? "layout.nav.error" : "problems.unknown")).toBeTruthy();
    expect(screen.getByText("Protected page")).toBeTruthy();
    fireEvent.click(screen.getByText("common.retry"));
    expect(await screen.findByRole("link", { name: "Workbench" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "MCP" }).getAttribute("href")).toBe("/console/mcp");
    expect(screen.queryByText("common.retry")).toBeNull();
    expect(request).toHaveBeenCalledTimes(2);
  });
});

describe("console shell navigation", () => {
  beforeEach(() => {
    stubDomApis();
    window.localStorage.clear();
  });

  afterEach(() => {
    cleanup();
  });

  it("shows one default link for the workspace of a deep-linked module", async () => {
    const { ConsoleSideNav } = await import("@/components/layout/ConsoleSideNav");
    render(
      shell(
        createElement(ConsoleSideNav, {
          sections: SECTIONS,
          activeWorkspaceId: "identity",
          pathname: "/console/roles/role_1",
          rail: false,
          onNavItemClick: () => undefined,
        }),
      ),
    );

    const identity = screen.getByRole("link", { name: "Identity & access" });
    expect(identity.getAttribute("href")).toBe("/console/users");
    expect(identity.getAttribute("aria-current")).toBe("location");
    expect(screen.getByRole("link", { name: "Workbench" }).getAttribute("aria-current")).toBeNull();
    expect(screen.queryByRole("link", { name: "Roles" })).toBeNull();
    expect(screen.getByText("Platform")).not.toBeNull();
  });

  it("shows links for sibling modules only when there is a choice", async () => {
    const { WorkspaceNav } = await import("@/components/layout/WorkspaceNav");
    const view = render(shell(createElement(WorkspaceNav, {
      workspace: SECTIONS[1].workspaces[0], moduleId: "roles",
    })));
    expect(screen.getByRole("link", { name: "Users" }).getAttribute("href")).toBe("/console/users");
    expect(screen.getByRole("link", { name: "Roles" }).getAttribute("aria-current")).toBe("page");
    view.rerender(shell(createElement(WorkspaceNav, {
      workspace: SECTIONS[0].workspaces[0], moduleId: "dashboard",
    })));
    expect(screen.queryByRole("navigation")).toBeNull();
  });

  it("uses dividers instead of group labels in the rail", async () => {
    const { ConsoleSideNav } = await import("@/components/layout/ConsoleSideNav");
    render(
      shell(
        createElement(ConsoleSideNav, {
          sections: SECTIONS,
          pathname: "/console",
          rail: true,
          onNavItemClick: () => undefined,
        }),
      ),
    );

    expect(screen.queryByText("Workbench")).toBeNull();
    expect(screen.queryByText("Platform")).toBeNull();
    expect(document.querySelector("hr, [role='separator']")).not.toBeNull();
  });

  it("remembers the rail width in this browser", async () => {
    const { NAV_MODE_KEY } = await import("@/components/layout/consoleNav");
    const { useNavMode } = await import("@/components/layout/useConsoleChrome");
    window.localStorage.setItem(NAV_MODE_KEY, "rail");

    function Probe() {
      const { rail, toggle } = useNavMode();
      return createElement(
        "button",
        { type: "button", "data-rail": rail ? "true" : "false", onClick: toggle },
        rail ? "rail" : "expanded",
      );
    }

    const view = render(shell(createElement(Probe)));
    await waitFor(() => {
      expect(screen.getByRole("button").getAttribute("data-rail")).toBe("true");
    });
    fireEvent.click(screen.getByRole("button"));
    expect(window.localStorage.getItem(NAV_MODE_KEY)).toBe("expanded");
    view.unmount();

    render(shell(createElement(Probe)));
    await waitFor(() => {
      expect(screen.getByRole("button").getAttribute("data-rail")).toBe("false");
    });
  });

  it("ignores the navigation shortcut in fields and on the channel canvas", async () => {
    const { NAV_MODE_KEY } = await import("@/components/layout/consoleNav");
    const { useNavMode } = await import("@/components/layout/useConsoleChrome");

    function Probe() {
      const { rail } = useNavMode();
      return createElement("div", { "data-rail": rail ? "rail" : "expanded" });
    }

    render(shell(createElement(Probe)));
    await waitFor(() => {
      expect(document.querySelector("[data-rail]")?.getAttribute("data-rail")).toBe("expanded");
    });

    const input = document.createElement("input");
    document.body.append(input);
    input.focus();
    fireEvent.keyDown(input, { key: "[" });
    expect(window.localStorage.getItem(NAV_MODE_KEY)).not.toBe("rail");

    const canvas = document.createElement("div");
    canvas.className = "react-flow";
    const node = document.createElement("button");
    node.type = "button";
    canvas.append(node);
    document.body.append(canvas);
    node.focus();
    fireEvent.keyDown(node, { key: "[" });
    expect(window.localStorage.getItem(NAV_MODE_KEY)).not.toBe("rail");
    node.blur();

    fireEvent.keyDown(document.body, { key: "[" });
    expect(window.localStorage.getItem(NAV_MODE_KEY)).toBe("rail");
  });

  it("closes the navigation overlay when the pathname changes", async () => {
    const { useNavOverlay } = await import("@/components/layout/useConsoleChrome");

    function Probe({ pathname }: { pathname: string }) {
      const overlay = useNavOverlay(pathname);
      return createElement(
        "div",
        null,
        createElement("button", { ref: overlay.menuRef, type: "button" }, "Menu"),
        createElement("button", { type: "button", onClick: overlay.toggle }, "Open"),
        overlay.opened
          ? createElement("div", { "data-testid": "overlay" }, "Nav")
          : null,
      );
    }

    const view = render(shell(createElement(Probe, { pathname: "/console/users" })));
    fireEvent.click(screen.getByRole("button", { name: "Open" }));
    expect(screen.getByTestId("overlay")).not.toBeNull();
    view.rerender(shell(createElement(Probe, { pathname: "/console/roles" })));
    await waitFor(() => {
      expect(screen.queryByTestId("overlay")).toBeNull();
    });

    fireEvent.click(screen.getByRole("button", { name: "Open" }));
    fireEvent.keyDown(window, { key: "Escape" });
    await waitFor(() => {
      expect(screen.queryByTestId("overlay")).toBeNull();
    });
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Menu" }));
  });

  it("closes the overlay immediately only for the current nav item", async () => {
    const { useNavOverlay } = await import("@/components/layout/useConsoleChrome");

    function Probe() {
      const overlay = useNavOverlay("/console/users");
      return createElement(
        "div",
        null,
        createElement(
          "button",
          { type: "button", onClick: overlay.toggle },
          "Open",
        ),
        createElement(
          "button",
          { type: "button", onClick: () => overlay.onNavItemClick(false) },
          "Other",
        ),
        createElement(
          "button",
          { type: "button", onClick: () => overlay.onNavItemClick(true) },
          "Current",
        ),
        overlay.opened
          ? createElement("div", { "data-testid": "overlay" }, "Nav")
          : null,
      );
    }

    render(shell(createElement(Probe)));
    fireEvent.click(screen.getByRole("button", { name: "Open" }));
    fireEvent.click(screen.getByRole("button", { name: "Other" }));
    expect(screen.getByTestId("overlay")).not.toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Current" }));
    await waitFor(() => {
      expect(screen.queryByTestId("overlay")).toBeNull();
    });
  });

  it("points skip to content at the console main region", async () => {
    const { CONSOLE_MAIN_ID } = await import("@/components/layout/consoleNav");
    const { ConsoleSkipLink } = await import("@/components/layout/ConsoleSkipLink");
    render(
      shell(
        createElement(
          "div",
          null,
          createElement(ConsoleSkipLink),
          createElement("main", { id: CONSOLE_MAIN_ID, tabIndex: -1 }),
        ),
      ),
    );
    expect(screen.getByRole("link", { name: "Skip to content" }).getAttribute("href")).toBe(
      `#${CONSOLE_MAIN_ID}`,
    );
    expect(document.getElementById(CONSOLE_MAIN_ID)?.tabIndex).toBe(-1);
  });
});

describe("not-found and forbidden", () => {
  beforeEach(() => {
    stubDomApis();
  });

  afterEach(() => {
    cleanup();
  });

  it("uses different copy for a missing page and a permission refusal", async () => {
    const { NotFoundState } = await import("@/components/feedback/NotFoundState");
    const { ForbiddenState } = await import("@/components/feedback/ForbiddenState");
    const view = render(shell(createElement(NotFoundState)));
    expect(screen.getByRole("heading", { name: "Page not found" })).not.toBeNull();
    expect(screen.getByRole("link", { name: "Go to console home" }).getAttribute("href")).toBe(
      "/console",
    );
    view.unmount();
    const { useModuleIdentityStore } = await import("@/features/console/module-identity");
    useModuleIdentityStore.setState({
      status: "ready",
      modules: [
        {
          id: "users",
          label_key: "users.title",
          icon: "users",
          routes: {
            list: "/console/users",
            create: "/console/users/new",
            edit: null,
            show: "/console/users/:id",
          },
          actions: {
            list: "users:read",
            create: "users:write",
            edit: "users:write",
            delete: "users:write",
            show: "users:read",
            sample: null,
          },
        },
      ],
    });
    render(shell(createElement(ForbiddenState, { reason: "users:read" })));
    expect(screen.getByText("You do not have access to Users.")).not.toBeNull();
    expect(screen.queryByText(/users:read/)).toBeNull();
    expect(screen.queryByRole("heading", { name: "Page not found" })).toBeNull();
    expect(screen.getByRole("link", { name: "Back to home" }).getAttribute("href")).toBe(
      "/console",
    );
  });
});
