"use client";

import { useParams } from "next/navigation";

import { IdentityProviderRecord } from "@/features/identity/identity-providers/IdentityProviderRecord";

export default function IdentityProviderShowPage() {
  const params = useParams<{ id: string }>();
  return <IdentityProviderRecord mode="show" providerId={params.id} />;
}
