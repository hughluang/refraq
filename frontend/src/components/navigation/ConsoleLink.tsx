"use client";

import Link from "next/link";
import { useLinkStatus } from "next/link";
import {
  forwardRef,
  useEffect,
  useState,
  type ComponentPropsWithoutRef,
  type ReactNode,
} from "react";

import { navigationNeedsConfirm } from "@/components/navigation/leaveGuard";
import { useReportNavigationPending } from "@/components/navigation/navigationPending";
import { useConsoleNavigation } from "@/components/navigation/useConsoleNavigation";

import "./ConsoleLink.css";

export type ConsoleLinkProps = Omit<
  ComponentPropsWithoutRef<typeof Link>,
  "href" | "onNavigate"
> & {
  href: string;
  children?: ReactNode;
};

function LinkPendingProbe({
  onPending,
}: {
  onPending: (pending: boolean) => void;
}) {
  const { pending } = useLinkStatus();
  useReportNavigationPending(pending);
  useEffect(() => {
    onPending(pending);
  }, [onPending, pending]);
  return null;
}

export const ConsoleLink = forwardRef<HTMLAnchorElement, ConsoleLinkProps>(
  function ConsoleLink({ href, children, onClick, ...rest }, ref) {
    const navigation = useConsoleNavigation();
    const [linkPending, setLinkPending] = useState(false);
    const pending = linkPending || navigation.pending;

    return (
      <Link
        ref={ref}
        href={href}
        onClick={onClick}
        onNavigate={(event) => {
          if (!navigationNeedsConfirm(href)) return;
          event.preventDefault();
          navigation.push(href);
        }}
        {...rest}
        data-pending={pending ? "true" : undefined}
      >
        {children}
        <LinkPendingProbe onPending={setLinkPending} />
      </Link>
    );
  },
);
