import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

const site = new URL(process.env.VITE_SITE_ORIGIN || "https://gitaffinity.kdxgautam.tech");
if (!["https:", "http:"].includes(site.protocol)) throw new Error("Expected an HTTP(S) site origin");
const pages = ["index.html", "privacy.html", "terms.html"];
const analyticsSnippet =
  process.env.VITE_SITE_ORIGIN === "https://gitaffinity.kdxgautam.tech"
    ? `<!-- Cloudflare Web Analytics --><script type='module' src='https://static.cloudflareinsights.com/beacon.min.js' data-cf-beacon='{"token": "e4827c6ca5a54c409d4eaaa469c03185"}'></script><!-- End Cloudflare Web Analytics -->`
    : "";

export default defineConfig({
  plugins: [
    react(),
    {
      name: "public-pages",
      transformIndexHtml(html) {
        return html
          .replaceAll("__SITE_ORIGIN__", site.origin)
          .replaceAll("<!-- __CLOUDFLARE_ANALYTICS__ -->", analyticsSnippet);
      },
      generateBundle() {
        this.emitFile({
          type: "asset",
          fileName: "robots.txt",
          source: `User-agent: *\nDisallow: /api/\nDisallow: /auth/\nSitemap: ${site.origin}/sitemap.xml\n`,
        });
        const urls = pages.map((page) => `<url><loc>${site.origin}/${page === "index.html" ? "" : page}</loc></url>`);
        this.emitFile({
          type: "asset",
          fileName: "sitemap.xml",
          source: `<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n${urls.join("\n")}\n</urlset>\n`,
        });
      },
    },
  ],
  build: { rollupOptions: { input: pages } },
  server: { proxy: { "/api": "http://127.0.0.1:8080", "/auth": "http://127.0.0.1:8080" } },
});
