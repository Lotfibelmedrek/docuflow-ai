import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  /* config options here */
  // Docker/compose.prod.yaml uses standalone; Vercel builds the native Next.js
  // output and does not need the standalone server bundle.
  output: process.env.VERCEL ? undefined : "standalone",
  cacheComponents: true,
  partialPrefetching: true,
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
};

export default nextConfig;
