import { beforeEach, expect, it, vi } from "vitest";

import { ApiError } from "@/lib/api";

import { fetchGovernanceFeed } from "./api";

const api = vi.hoisted(() => vi.fn());

vi.mock("@/lib/api", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
  return {
    ...actual,
    apiClient: api,
  };
});

const users = {
  total: 1,
  active: 1,
  disabled: 0,
  federated_bound_users: 0,
  pending_identities_active: 0,
};

function requestPath(value: unknown): string {
  return typeof value === "string" ? value : "";
}

beforeEach(() => api.mockReset());

it("returns null events when audit is forbidden and user facets succeed", async () => {
  api.mockImplementation((path: unknown) => {
    if (requestPath(path).startsWith("/users/facets")) return Promise.resolve(users);
    if (requestPath(path).startsWith("/audit/events")) {
      return Promise.reject(new ApiError(403, "AUTH_FORBIDDEN", "denied"));
    }
    return Promise.resolve({ items: [] });
  });

  const feed = await fetchGovernanceFeed(undefined);

  expect(feed.users).toEqual(users);
  expect(feed.events).toBeNull();
});

it("returns an empty event list when audit succeeds with no rows", async () => {
  api.mockImplementation((path: unknown) => {
    if (requestPath(path).startsWith("/users/facets")) return Promise.resolve(users);
    return Promise.resolve({ items: [] });
  });

  const feed = await fetchGovernanceFeed(undefined);

  expect(feed.events).toEqual([]);
});

it("still fails when user facets are forbidden and audit has no rows", async () => {
  api.mockImplementation((path: unknown) => {
    if (requestPath(path).startsWith("/users/facets")) {
      return Promise.reject(new ApiError(403, "AUTH_FORBIDDEN", "denied"));
    }
    return Promise.resolve({ items: [] });
  });

  await expect(fetchGovernanceFeed(undefined)).rejects.toBeInstanceOf(ApiError);
});
