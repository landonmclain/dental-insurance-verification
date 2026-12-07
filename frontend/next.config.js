/** @type {import('next').NextConfig} */
const nextConfig = {
  // SSE streams must not be buffered by response compression.
  compress: false,
  // Proxy API + SSE through Next to the backend: :8000 by default, or
  // BACKEND_URL when that port is taken (e.g. BACKEND_URL=http://localhost:8010).
  async rewrites() {
    const backend = process.env.BACKEND_URL || "http://localhost:8000";
    return [{ source: "/api/:path*", destination: `${backend}/:path*` }];
  },
};

module.exports = nextConfig;
