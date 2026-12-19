import { execSync } from "node:child_process";
import react from "@vitejs/plugin-react";
import { defineConfig, type Plugin } from "vite";

// What the built page may do. It loads its own files and nothing else, and it can send nothing
// anywhere, not even to the server it came from (connect-src, form-action): a file opened in
// Studio stays in the browser. Plotly writes styles into the page, hence style-src.
const POLICY = [
  "default-src 'none'",
  "script-src 'self'",
  "style-src 'self' 'unsafe-inline'",
  "img-src 'self' data: blob:",
  "font-src 'self'",
  "connect-src 'none'",
  "form-action 'none'",
  "base-uri 'none'",
].join("; ");

const contentSecurityPolicy: Plugin = {
  name: "content-security-policy",
  apply: "build", // the development server needs a connection to reload the page
  transformIndexHtml: () => [
    {
      tag: "meta",
      attrs: { "http-equiv": "Content-Security-Policy", content: POLICY },
      injectTo: "head-prepend",
    },
  ],
};

/** The commit Studio is built from: given to the container's build, asked of git elsewhere. */
function revision(): string {
  if (process.env.STUDIO_REVISION) return process.env.STUDIO_REVISION;
  try {
    return execSync("git rev-parse HEAD", { stdio: ["ignore", "pipe", "ignore"] })
      .toString()
      .trim();
  } catch {
    return "unknown";
  }
}

export default defineConfig({
  base: "./", // served from any path, such as /k4Opt/studio/
  plugins: [react(), contentSecurityPolicy],
  define: { __REVISION__: JSON.stringify(revision()) },
  json: { namedExports: false, stringify: true },
  build: {
    modulePreload: { polyfill: false }, // it would fetch, which the policy forbids
    chunkSizeWarningLimit: 1300, // Plotly, loaded beside the page's own code
  },
  test: { include: ["tests/**/*.test.ts"], maxWorkers: 2 },
} as Parameters<typeof defineConfig>[0]);
