const apiOrigin = new URL(process.env.EDUCATOR_API_ORIGIN || 'http://127.0.0.1:8784');

const nextConfig = {
  outputFileTracingIncludes: { '/': ['./frontend/index.html'], '/**/*': ['./frontend/**/*'] },
  experimental: { proxyClientMaxBodySize: '36mb', proxyTimeout: 600_000 },
  async rewrites() {
    return {
      beforeFiles: [
        { source: '/api/:path*', destination: `${apiOrigin.origin}/api/:path*` },
        { source: '/downloads/:path*', destination: `${apiOrigin.origin}/downloads/:path*` },
      ],
    };
  },
};

export default nextConfig;
