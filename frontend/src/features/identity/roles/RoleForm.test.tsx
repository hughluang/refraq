/** @vitest-environment jsdom */
import { MantineProvider } from "@mantine/core";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, it, vi, expect } from "vitest";
import { RoleForm } from "./RoleForm";

const mocks = vi.hoisted(() => ({
  update: vi.fn(),
  push: vi.fn(),
  guard: vi.fn(),
  api: vi.fn(),
  original: {
    id: "r",
    key: "r",
    name: "Ops",
    user_count: 3,
    permissions: ["users:read"],
    revision: 1,
    locked: false,
  },
  refetch: vi.fn(),
}));
vi.mock("@refinedev/core", () => ({
  useOne: () => ({ query: { refetch: mocks.refetch }, result: mocks.original }),
  useTranslate: () => (key: string, _options?: unknown, fallback?: string) => fallback ?? key,
  useUpdate: () => ({ mutate: mocks.update }),
  useCreate: () => ({ mutate: vi.fn() }),
  useNotification: () => ({ open: vi.fn() }),
}));
vi.mock("@/lib/api", () => ({ apiClient: mocks.api, ApiError: Error }));
vi.mock("@/providers/auth-provider", () => ({ reloadIdentity: vi.fn() }));
vi.mock("@/providers/session-store", () => ({ getCurrentUser: () => ({ roles: [{ id: "other" }] }) }));
vi.mock("@/components/navigation/useConsoleNavigation", () => ({
  useConsoleNavigation: () => ({ push: mocks.push }),
}));
vi.mock("@/components/navigation/leaveGuard", () => ({
  useLeaveGuardRegistration: mocks.guard,
  suppressLeaveGuard: vi.fn(),
  releaseLeaveGuardSuppression: vi.fn(),
}));
vi.mock("@/components/navigation/ConsoleLink", () => ({ ConsoleLink: "a" }));
vi.mock("@/components/layout/PageChrome", () => ({
  PageChrome: ({ actions, children }: { actions: ReactNode; children: ReactNode }) => (
    <>
      {actions}
      {children}
    </>
  ),
}));
vi.mock("@/components/feedback/presentProblemNotification", () => ({
  presentProblemNotification: vi.fn(),
}));
const catalog = {
  catalog_revision: "c1",
  items: ["users:read", "roles:read", "jobs:read"].map((key) => ({
    key,
    description: key,
    group: key.split(":")[0],
    scope: ["site"],
    access_level: "read",
    privileged: key === "jobs:read",
    read_preset: true,
    data_access: false,
    requires: [],
  })),
};
beforeEach(() => {
  Object.defineProperty(window, "matchMedia", {
    configurable: true,
    value: () => ({ matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() }),
  });
  mocks.api.mockImplementation((url: string) => {
    if (String(url).includes("/preview")) {
      return Promise.resolve({
        user_count: 3,
        high_impact: [],
        actor_self_risk: false,
      });
    }
    if (String(url).includes("effective-permissions")) {
      return Promise.resolve({ items: [] });
    }
    return Promise.resolve(catalog);
  });
});
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});
function renderRole() {
  return render(
    <MantineProvider env="test">
      <RoleForm mode="edit" roleId="r" />
    </MantineProvider>,
  );
}
it("keeps the dirty draft on cancel and sends both revisions only after review", async () => {
  renderRole();
  fireEvent.click(await screen.findByRole("checkbox", { name: "jobs:read" }));
  fireEvent.change(screen.getByRole("textbox", { name: "roles.permissions.filter" }), {
    target: { value: "users" },
  });
  fireEvent.click(screen.getByText("roles.edit.submit"));
  expect((await screen.findByRole("dialog")).textContent).toContain("jobs:read");
  fireEvent.click(screen.getByRole("dialog").querySelector("[data-autofocus]")!);
  expect(mocks.update).not.toHaveBeenCalled();
  expect(mocks.guard).toHaveBeenLastCalledWith(true);
  fireEvent.click(screen.getByText("roles.edit.submit"));
  fireEvent.click(await screen.findByText("common.confirm"));
  await waitFor(() => expect(mocks.update).toHaveBeenCalledTimes(1));
  expect(mocks.update.mock.calls[0][0].values).toEqual({
    name: "Ops",
    permissions: ["users:read", "jobs:read"],
    base_revision: 1,
    catalog_revision: "c1",
  });
});
it("rebases only on explicit request and leaves a fresh review before retry", async () => {
  mocks.api.mockImplementation((url: string) => {
    if (String(url).includes("/preview")) {
      return Promise.resolve({
        user_count: 3,
        high_impact: [],
        actor_self_risk: false,
      });
    }
    if (String(url) === "/roles/r") {
      return Promise.resolve({
        role: {
          ...mocks.original,
          revision: 2,
          name: "Renamed",
          permissions: ["users:read", "jobs:read"],
        },
      });
    }
    if (String(url).includes("effective-permissions")) {
      return Promise.resolve({ items: [] });
    }
    return Promise.resolve(catalog);
  });
  mocks.update.mockImplementationOnce((_, callbacks) =>
    callbacks.onError({ code: "ROLE_REVISION_CONFLICT" }),
  );
  renderRole();
  fireEvent.click(await screen.findByRole("checkbox", { name: "roles:read" }));
  fireEvent.click(screen.getByText("roles.edit.submit"));
  await waitFor(() => expect(mocks.update).toHaveBeenCalledTimes(1));
  fireEvent.click(await screen.findByText("roles.reapply"));
  expect(mocks.update).toHaveBeenCalledTimes(1);
  expect(mocks.guard).toHaveBeenLastCalledWith(true);
  fireEvent.click(screen.getByText("roles.edit.submit"));
  await waitFor(() => expect(mocks.update).toHaveBeenCalledTimes(2));
  expect(mocks.update.mock.calls[1][0].values).toEqual({
    name: "Renamed",
    permissions: ["users:read", "jobs:read", "roles:read"],
    base_revision: 2,
    catalog_revision: "c1",
  });
});

it("requires a catalog refresh and keeps the draft across that refresh", async () => {
  let catalogLoads = 0;
  mocks.api.mockImplementation((url: string) => {
    if (String(url).includes("/preview")) {
      return Promise.resolve({
        user_count: 3,
        high_impact: [],
        actor_self_risk: false,
      });
    }
    if (String(url).includes("effective-permissions")) {
      return Promise.resolve({ items: [] });
    }
    catalogLoads += 1;
    return Promise.resolve(
      catalogLoads > 1 ? { ...catalog, catalog_revision: "c2" } : catalog,
    );
  });
  mocks.update.mockImplementationOnce((_, callbacks) =>
    callbacks.onError({ code: "PERMISSION_CATALOG_CHANGED" }),
  );
  renderRole();
  fireEvent.click(await screen.findByRole("checkbox", { name: "roles:read" }));
  fireEvent.click(screen.getByText("roles.edit.submit"));
  await waitFor(() => expect(mocks.update).toHaveBeenCalledTimes(1));
  fireEvent.click(await screen.findByText("common.retry"));
  expect(
    ((await screen.findByRole("checkbox", { name: "roles:read" })) as HTMLInputElement).checked,
  ).toBe(true);
  expect(mocks.update).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByText("roles.edit.submit"));
  await waitFor(() => expect(mocks.update).toHaveBeenCalledTimes(2));
  expect(mocks.update.mock.calls[1][0].values.catalog_revision).toBe("c2");
});

it("stops submit when role preview fails", async () => {
  mocks.api.mockImplementation((url: string) => {
    if (String(url).includes("/preview")) {
      return Promise.reject(new Error("preview failed"));
    }
    if (String(url).includes("effective-permissions")) {
      return Promise.resolve({ items: [] });
    }
    return Promise.resolve(catalog);
  });
  renderRole();
  fireEvent.click(await screen.findByRole("checkbox", { name: "roles:read" }));
  fireEvent.click(screen.getByText("roles.edit.submit"));
  await waitFor(() => expect(mocks.api).toHaveBeenCalled());
  expect(mocks.update).not.toHaveBeenCalled();
  expect(screen.queryByRole("dialog")).toBeNull();
});
