"use client";

import { useParams } from "next/navigation";

import { CatalogObjectDetail } from "@/features/metadata/catalog/detail/CatalogObjectDetail";

export default function CatalogObjectPage() {
  const params = useParams<{ id: string }>();
  return <CatalogObjectDetail objectId={decodeURIComponent(params.id)} />;
}
