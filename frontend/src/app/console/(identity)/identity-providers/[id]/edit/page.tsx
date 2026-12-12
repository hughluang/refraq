"use client";

import { useParams } from "next/navigation";

import { IdentityProviderRecord } from "@/features/identity/identity-providers/IdentityProviderRecord";

export default function IdentityProviderEditPage() {
  const params = useParams<{ id: string }>();
  return <IdentityProviderRecord mode="edit" providerId={params.id} />;
}
