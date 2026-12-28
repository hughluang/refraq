import { expect, it } from "vitest";
import en from "@/locales/en-US/common.json";
import zh from "@/locales/zh-CN/common.json";
import { CAPTURE_FAULTS } from "./captureFault";
import { setupHref, setupStepForReadiness } from "./setupLinks";

it("sends each capture fault to its setup step and keeps locale copy", () => {
  expect(setupStepForReadiness("source_tls_hostname")).toBe("source");
  expect(setupHref("src-1", "source", "source_tls_hostname")).toBe("/console/mirrors/setup?source_id=src-1&step=source");
  expect(setupStepForReadiness("unconfirmed")).toBe("site");
  expect(setupHref("src-1", "site", "unconfirmed")).toBe("/console/mirrors/setup?source_id=src-1&step=site&node=runtime");
  expect(setupStepForReadiness("connect_credential_unreadable")).toBe("site");
  for (const code of Object.keys(CAPTURE_FAULTS)) {
    for (const suffix of ["title", "reason", "action"]) {
      expect((en as Record<string, string>)[`cdc.fault.${code}.${suffix}`]).toBeTruthy();
      expect((zh as Record<string, string>)[`cdc.fault.${code}.${suffix}`]).toBeTruthy();
    }
  }
});
