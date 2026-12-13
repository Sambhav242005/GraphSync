import type { NextConfig } from "next";

const config: NextConfig = {
  devIndicators: false,
  agentRules: false,
  ...(process.env.GRAPHSYNC_PACKAGE === "1" && { output: "standalone" }),
};

export default config;
