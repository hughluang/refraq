/** @vitest-environment jsdom */

import { act, cleanup, render } from "@testing-library/react";
import { createElement } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const bar = vi.hoisted(() => ({
  start: vi.fn(),
  complete: vi.fn(),
}));

vi.mock("@mantine/nprogress", () => ({
  nprogress: bar,
}));

import { useNavigationProgress } from "@/components/layout/useNavigationProgress";
import { useReportNavigationPending } from "@/components/navigation/navigationPending";
import { NAV_PENDING_DELAY_MS } from "@/theme/tokens";

function Source({ pending }: { pending: boolean }) {
  useReportNavigationPending(pending);
  return null;
}

function Watch() {
  useNavigationProgress();
  return null;
}

function Harness({ a, b }: { a: boolean; b: boolean }) {
  return createElement(
    "div",
    null,
    createElement(Source, { pending: a }),
    createElement(Source, { pending: b }),
    createElement(Watch),
  );
}

function advance(ms: number) {
  act(() => {
    vi.advanceTimersByTime(ms);
  });
}

describe("useNavigationProgress", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    bar.start.mockReset();
    bar.complete.mockReset();
  });

  afterEach(() => {
    cleanup();
    vi.useRealTimers();
  });

  it("waits out a navigation that finishes before the delay", () => {
    const view = render(createElement(Harness, { a: false, b: false }));
    bar.start.mockClear();
    bar.complete.mockClear();

    view.rerender(createElement(Harness, { a: true, b: false }));
    advance(NAV_PENDING_DELAY_MS - 1);
    expect(bar.start).not.toHaveBeenCalled();

    view.rerender(createElement(Harness, { a: false, b: false }));
    advance(NAV_PENDING_DELAY_MS);
    expect(bar.start).not.toHaveBeenCalled();
    expect(bar.complete).toHaveBeenCalled();
  });

  it("starts while any source is pending and completes only when all are done", () => {
    const view = render(createElement(Harness, { a: false, b: false }));
    bar.complete.mockClear();

    view.rerender(createElement(Harness, { a: true, b: false }));
    advance(NAV_PENDING_DELAY_MS);
    expect(bar.start).toHaveBeenCalledTimes(1);

    view.rerender(createElement(Harness, { a: true, b: true }));
    view.rerender(createElement(Harness, { a: false, b: true }));
    advance(NAV_PENDING_DELAY_MS);
    expect(bar.start).toHaveBeenCalledTimes(1);
    expect(bar.complete).not.toHaveBeenCalled();

    view.rerender(createElement(Harness, { a: false, b: false }));
    expect(bar.complete).toHaveBeenCalled();
  });
});
