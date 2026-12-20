// Production is one origin. During development Next proxies the same paths to Uvicorn.
export default {
  ...(process.env.NODE_ENV === 'development' ? {
    experimental: {
      // Match the video limit plus FastAPI's 64 KiB multipart allowance.
      proxyClientMaxBodySize: 2 * 1024 ** 3 + 65536,
      proxyTimeout: 30 * 60 * 1000,
    },
    async rewrites() {
      return [{source: '/api/:path*', destination: 'http://127.0.0.1:8000/api/:path*'}]
    },
  } : {output:'export'}),
  images: {unoptimized:true},
  devIndicators:false,
}
