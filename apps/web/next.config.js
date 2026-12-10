/** @type {import('next').NextConfig} */
const nextConfig = {
  async rewrites() {
    // backend/ serves the earlier screens under /legacy and /capsules.
    const legacy = process.env.API_PROXY_TARGET || "http://127.0.0.1:8000";
    // pipeline/handoff serves the failure-handoff screens: `python -m handoff.cli serve`.
    const handoff = process.env.HANDOFF_API_TARGET || "http://127.0.0.1:8088";
    return [
      { source: "/api/:path*", destination: `${legacy}/api/:path*` },
      { source: "/health", destination: `${legacy}/health` },
      { source: "/v1/:path*", destination: `${handoff}/v1/:path*` },
      { source: "/favicon.ico", destination: "/icon.svg" },
    ];
  },
};

module.exports = nextConfig;
