import { execSync } from "node:child_process";
import react from "@vitejs/plugin-react";
import { defineConfig, type Plugin } from "vite";

// What a built page may do. Each loads its own files; the page of the published studies also asks its
// own server for them, and the page for the reader's own files can connect to nothing at all, not even
// to the server it came from: a file opened there stays in the browser. Plotly writes styles into the
// page, hence style-src.
const policy = (connect: "'self'" | "'none'") =>
  [
    "default-src 'none'",
    "script-src 'self'",
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data: blob:",
    "font-src 'self'",
    `connect-src ${connect}`,
    "form-action 'none'",
    "base-uri 'none'",
  ].join("; ");

const contentSecurityPolicy: Plugin = {
  name: "content-security-policy",
  apply: "build", // the development server needs a connection to reload the page
  transformIndexHtml: (_, { filename }) => [
    {
      tag: "meta",
      attrs: {
        "http-equiv": "Content-Security-Policy",
        content: policy(filename.endsWith("local.html") ? "'none'" : "'self'"),
      },
      injectTo: "head-prepend",
    },
  ],
};

// where the published studies are, for `npm run dev` and `npm run preview`; a deployment passes them on
// itself (nginx.conf)
const publication = process.env.STUDIO_PUBLICATION ?? "https://k4opt-data.web.cern.ch";

// the catalog of k4OptHub, by the address of the file
const hub = new URL(process.env.STUDIO_HUB ?? "https://key4hep.github.io/k4Opt/hub/hub.json");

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
  assetsInclude: ["**/*.glb"], // the models of the detectors
  json: { namedExports: false, stringify: true },
  server: {
    proxy: {
      "/data/hub.json": {
        target: hub.origin,
        changeOrigin: true,
        rewrite: () => hub.pathname,
      },
      "/data": {
        target: publication,
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/data/, ""),
      },
    },
  },
  build: {
    rollupOptions: { input: ["index.html", "local.html"] },
    modulePreload: { polyfill: false }, // it would fetch, which the policy forbids
    chunkSizeWarningLimit: 1300, // Plotly, loaded beside the page's own code
  },
  test: { include: ["tests/**/*.test.ts"], maxWorkers: 2 },
} as Parameters<typeof defineConfig>[0]);
