"use client";

import { Suspense } from "react";
import { PageBodySkeleton } from "@/components/feedback/PageBodySkeleton";
import { MirrorInventory } from "@/features/metadata/mirrors/MirrorInventory";

export default function MirrorsPage() {
  return <Suspense fallback={<PageBodySkeleton />}><MirrorInventory /></Suspense>;
}
