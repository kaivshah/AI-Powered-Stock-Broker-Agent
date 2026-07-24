/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,
  // Proxy /api/* to the FastAPI backend so the browser never needs CORS
  // configured for arbitrary origins -- just same-origin requests to /api/*.
  // In production, set NEXT_PUBLIC_API_BASE_URL to your Railway URL and
  // this rewrite forwards server-side; client fetches always hit same-origin.
  async rewrites() {
    const backend = process.env.BACKEND_URL || "http://localhost:8000";
    return [
      {
        source: "/api/:path*",
        destination: `${backend}/api/:path*`,
      },
    ];
  },
};

module.exports = nextConfig;
