export const METADATA_MCP_PUBLIC_PATH = "/mcp/metadata";
export const ENTITY_MCP_PUBLIC_PATH = "/mcp/entity";

export type McpPublicPath = typeof METADATA_MCP_PUBLIC_PATH | typeof ENTITY_MCP_PUBLIC_PATH;

export function isMcpPublicPath(pathname: string): pathname is McpPublicPath {
  return pathname === METADATA_MCP_PUBLIC_PATH || pathname === ENTITY_MCP_PUBLIC_PATH;
}

export function isEntityResultPath(pathname: string): boolean {
  return /^\/mcp\/entity\/results\/eq_[0-9a-f]{32}$/.test(pathname);
}
