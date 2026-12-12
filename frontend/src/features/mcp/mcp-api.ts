import { isMcpPublicPath } from "@/lib/mcp-paths";

export type McpCatalogTool = {
  name: string;
  permission: string;
  description: string;
  execution?: string;
};

export type McpCatalog = {
  tools: McpCatalogTool[];
};

export function mcpCatalogPath(publicPath: string): string {
  if (!isMcpPublicPath(publicPath)) throw new Error("Unknown MCP endpoint");
  return `${publicPath}/catalog`;
}

/** Secret-free client configuration. The placeholder is not a live PAT. */
export function mcpClientConfig(origin: string, publicPath: string): string {
  return JSON.stringify(
    {
      url: `${origin}${publicPath}`,
      headers: {
        Authorization: "Bearer <YOUR_TOKEN>",
      },
    },
    null,
    2,
  );
}
