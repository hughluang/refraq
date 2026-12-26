/** @type {import("next").NextConfig} */
const apiUpstream =
  process.env.REFRAQ_API_UPSTREAM || "http://127.0.0.1:8000";

const extraDevOrigins = (process.env.REFRAQ_DEV_ORIGINS ?? "")
  .split(",")
  .map((item) => item.trim())
  .filter(Boolean);

const nextConfig = {
  output: "standalone",
  reactStrictMode: true,
  logging: { incomingRequests: { ignore: [/^\/mcp\/entity\/results\//] } },
  // Dev HMR is origin-locked; biztest/curl often use 127.0.0.1 while `next dev`
  // prints localhost — allow both so client hydration is not left half-broken.
  // REFRAQ_DEV_ORIGINS adds this machine's LAN address without changing the
  // default loopback bind.
  allowedDevOrigins: ["127.0.0.1", "localhost", ...extraDevOrigins],
  experimental: {
    // Leave room above the 16 MiB hook limit so the API can reject oversized streams.
    proxyClientMaxBodySize: 20 * 1024 * 1024,
    useTypeScriptCli: true,
    // Next 16 turns this on by default. On this machine the dev cache grows
    // to many gigabytes and its compaction writes starve Postgres WAL reads.
    turbopackFileSystemCacheForDev: false,
  },
  async rewrites() {
    return [
      {
        // Swagger UI on the web origin (canonical /docs, including
        // /docs/oauth2-redirect). Spec stays same-origin; FastAPI loads
        // Swagger assets from CDN.
        source: "/docs/:path*",
        destination: `${apiUpstream}/docs/:path*`,
      },
      {
        source: "/openapi.json",
        destination: `${apiUpstream}/openapi.json`,
      },
      {
        source: "/.well-known/:path*",
        destination: `${apiUpstream}/.well-known/:path*`,
      },
      {
        source: "/api/:path*",
        destination: `${apiUpstream}/:path*`,
      },
    ];
  },
};

export default nextConfig;
