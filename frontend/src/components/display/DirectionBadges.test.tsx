/** @vitest-environment jsdom */
import { MantineProvider } from "@mantine/core";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeAll, expect, it } from "vitest";

import { DirectionBadges, type DirectionBadgeItem } from "./DirectionBadges";

beforeAll(() => {
  window.matchMedia = viMatchMedia();
});
afterEach(cleanup);

function viMatchMedia(): typeof window.matchMedia {
  return (query: string) =>
    ({
      matches: false,
      media: query,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
      addListener: () => undefined,
      removeListener: () => undefined,
      dispatchEvent: () => false,
      onchange: null,
    }) as MediaQueryList;
}

const items: DirectionBadgeItem[] = [
  { id: "w1", label: "Orders", href: "/console/entities/e1", direction: "write" },
  { id: "r1", label: "Customers", href: "/console/entities/e2", direction: "read" },
  { id: "w2", label: "Lines", href: "/console/entities/e3", direction: "write" },
  { id: "x1", label: "Restricted entity", direction: "write" },
];

function renderBadges(next: DirectionBadgeItem[] = items) {
  render(
    <MantineProvider>
      <DirectionBadges items={next} />
    </MantineProvider>,
  );
}

it("links the first two targets and opens the rest", () => {
  renderBadges();

  expect(screen.getByRole("link", { name: "Orders" }).getAttribute("href")).toBe(
    "/console/entities/e1",
  );
  expect(screen.getByRole("link", { name: "Customers" }).getAttribute("href")).toBe(
    "/console/entities/e2",
  );
  expect(screen.queryByRole("link", { name: /Lines/ })).toBeNull();
  expect(screen.queryByText(/Restricted entity/)).toBeNull();

  fireEvent.click(screen.getByRole("button", { name: "+2" }));

  expect(screen.getByRole("link", { name: "Lines" }).getAttribute("href")).toBe(
    "/console/entities/e3",
  );
  expect(screen.getByText(/Restricted entity/)).toBeTruthy();
  expect(screen.queryByRole("link", { name: /Restricted entity/ })).toBeNull();
});

it("shows a dash when there are no targets", () => {
  renderBadges([]);
  expect(screen.getByText("—")).toBeTruthy();
});
