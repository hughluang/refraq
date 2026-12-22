"use client";

import { useMemo } from "react";

import {
  RECORD_PICKER_LIMIT,
  type PagedRecordPickerAdapter,
  type RecordOption,
} from "@/components/form/recordPickerAdapters";
import { searchAccessSubjects } from "./accessApi";
import type { AccessSubject } from "./accessTypes";

export function subjectOption(subject: AccessSubject): RecordOption {
  const account = subject.type === "user" ? subject.account ?? "" : "";
  return {
    id: subject.id,
    name: subject.display_name?.trim() || account || subject.id,
    key: account,
  };
}

export function pickedSubject(type: AccessSubject["type"], option: RecordOption): AccessSubject {
  return {
    type,
    id: option.id,
    display_name: option.name,
    ...(type === "user" && option.key ? { account: option.key } : {}),
  };
}

export function useAccessSubjectAdapter(entityId: string, type: AccessSubject["type"]) {
  return useMemo<PagedRecordPickerAdapter>(() => ({
    async searchPage(q, offset, signal) {
      const page = await searchAccessSubjects(entityId, {
        type, q, offset, limit: RECORD_PICKER_LIMIT, signal,
      });
      const next = page.offset + page.items.length;
      return {
        items: page.items.map(subjectOption),
        nextOffset: next < page.total ? next : null,
      };
    },
    // Policy labels come from selected options or the access summary. There is no ID lookup.
    async resolve(ids) {
      return ids.map(id => ({ id, error: "unavailable" as const }));
    },
  }), [entityId, type]);
}
