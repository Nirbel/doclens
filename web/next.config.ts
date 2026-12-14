import type { NextConfig } from "next";

// The scaffold turned on cacheComponents and partial prefetching. DocLens is a client-side app
// behind a login, with nothing to prerender, so both are left off.
const nextConfig: NextConfig = {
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
