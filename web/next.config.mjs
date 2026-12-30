/** @type {import('next').NextConfig} */
const nextConfig = {
  output: "standalone",
  outputFileTracingIncludes: { "/*": ["./address.mjs"] },      // the image starts the server with it (Dockerfile)
};

export default nextConfig;
