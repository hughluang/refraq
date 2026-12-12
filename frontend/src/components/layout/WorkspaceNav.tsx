"use client";

import { useTranslate } from "@refinedev/core";
import { useEffect, useRef } from "react";

import { ConsoleLink } from "@/components/navigation/ConsoleLink";
import type { NavigationWorkspace } from "@/features/console/navigation/types";

export function WorkspaceNav({
  workspace,
  moduleId,
}: {
  workspace: NavigationWorkspace;
  moduleId: string;
}) {
  const translate = useTranslate();
  const current = useRef<HTMLAnchorElement>(null);
  useEffect(() => {
    current.current?.scrollIntoView({ block: "nearest", inline: "nearest" });
  }, [moduleId, workspace]);

  if (workspace.modules.length < 2) return null;
  return (
    <nav className="workspace-nav" aria-label={translate(workspace.label_key)}>
      {workspace.modules.map((module) => (
        <ConsoleLink
          key={module.id}
          href={module.route}
          ref={module.id === moduleId ? current : undefined}
          aria-current={module.id === moduleId ? "page" : undefined}
        >
          {translate(module.label_key)}
        </ConsoleLink>
      ))}
    </nav>
  );
}
