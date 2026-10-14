import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // Keep local browser requests on the web origin. This avoids cross-origin
  // failures when the browser cannot reach the Docker-published API port.
  async rewrites() {
    if (process.env.NODE_ENV !== "development") return [];

    const apiOrigin = (process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000").replace(/\/$/, "");
    return [
      {
        source: "/backend-api/:path*",
        destination: `${apiOrigin}/:path*`,
      },
    ];
  },
};

export default nextConfig;
