import { proxyEntityResult } from "@/lib/entity-result-proxy";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export const GET = proxyEntityResult;
export const HEAD = proxyEntityResult;
