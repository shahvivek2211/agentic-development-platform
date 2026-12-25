/** @type {import('next').NextConfig} */
const nextConfig = {
  output: "standalone", // small container image for Azure Container Apps
  poweredByHeader: false,
  // Don't forward browser console output to the dev server: each forwarded line is written under .next/dev,
  // and on this Windows setup that write was picked up as a change and caused an endless reload loop.
  logging: { browserToTerminal: false },
};
export default nextConfig;
