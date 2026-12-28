const upstream = (process.env.API_UPSTREAM_URL || "http://127.0.0.1:8000").replace(/\/$/, "");

export default {
  output: "standalone",
  reactStrictMode: true,
  async rewrites() {
    return [{ source: "/api/v1/:path*", destination: `${upstream}/api/v1/:path*` }];
  },
};
