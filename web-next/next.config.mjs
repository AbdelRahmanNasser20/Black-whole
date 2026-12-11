/** @type {import('next').NextConfig} */
const PY_SITE_URL = (process.env.PY_SITE_URL || "http://127.0.0.1:8765").replace(/\/+$/, "");

const nextConfig = {
  reactStrictMode: true,
  // Python's routes end with or without "/" as they like; do not normalise.
  skipTrailingSlashRedirect: true,
  async rewrites() {
    return {
      // Fallback = only after every Next.js page and route handler missed.
      // So /admin/<crm tabs>, /admin/login and /api/crm/* are Next.js; the
      // storefront, /admin (site admin), /api/* (site), /deals, /platform ...
      // all go to the Python site unchanged.
      fallback: [{ source: "/:path*", destination: `${PY_SITE_URL}/:path*` }],
    };
  },
};

export default nextConfig;
