import type { NextConfig } from "next";

/**
 * The prototype's routes end in `.proto.tsx`. Next.js sees them only when TWIGGY_PROTOTYPE=1 (`npm run prototype`), so
 * the app, in development and in production, never compiles them, and neither the sample data nor the screens that use
 * it are in its bundles. scripts/check-bundle.sh proves it.
 */
export default function config(): NextConfig {
  const prototype = process.env.TWIGGY_PROTOTYPE === "1";
  return {
    reactStrictMode: true,
    poweredByHeader: false,
    agentRules: false,
    experimental: { agentUpgrade: false },
    devIndicators: false, // it covers the account button
    turbopack: { root: import.meta.dirname },
    // Apart, so that neither build finds the other's routes or type files.
    distDir: prototype ? ".next-prototype" : ".next",
    typescript: { tsconfigPath: prototype ? "tsconfig.json" : "tsconfig.build.json" },
    pageExtensions: prototype ? ["proto.tsx", "tsx", "ts"] : ["tsx", "ts"],
    // The pictures are ready-made (scripts/pictures.mjs), so nothing is converted on request.
    images: { unoptimized: true },
    // Their names hold a hash: a browser need never ask again. Nothing else in public/ is named like that.
    headers: async () => [{ source: "/food/:file(.+-[0-9a-f]{8}-\\d+\\.(?:avif|webp))", headers: [{ key: "Cache-Control", value: "public, max-age=31536000, immutable" }] }],
    redirects: async () => (prototype ? [{ source: "/", destination: "/prototype", permanent: false }] : []),
  };
}
