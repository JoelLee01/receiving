import type { NextConfig } from "next";

// Local packaging uses standalone; Vercel uses its own Next runtime.
const isVercel = Boolean(process.env.VERCEL);

const nextConfig: NextConfig = {
  ...(isVercel ? {} : { output: "standalone" as const }),
  cacheComponents: true,
  partialPrefetching: true,
  // next dev cross-origin (LAN IP UI). Standalone packaging does not use this.
  allowedDevOrigins: ["127.0.0.1", "localhost", "192.168.0.192"],
  turbopack: {
    root: process.cwd(),
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
};

export default nextConfig;
