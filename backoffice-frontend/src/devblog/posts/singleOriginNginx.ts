import type { DevBlogPost } from '../types'

export const singleOriginNginxPost: DevBlogPost = {
  slug: 'single-origin-https-nginx-and-split-spa-routing',
  title: 'Single-Origin HTTPS Deployment: GCP Cloud Endpoints DNS, Let’s Encrypt & Split-SPA Nginx Routing',
  date: '2026-11-29',
  summary:
    'Unifying two independent Vite React SPAs (clientchat + backoffice), FastAPI REST/SSE, and WebSockets behind one Let’s Encrypt HTTPS origin via GCP Cloud Endpoints DNS and disjoint asset prefixes.',
  tags: ['infra', 'nginx', 'deployment'],
  readingTimeMinutes: 5,
  coverScreenshot: {
    src: '/devblog/screenshots/dashboard-latest.png',
    alt: 'SiteCheck Backoffice dashboard served under unified navigation including Telemetry & Evals and API Keys',
    caption:
      'Backoffice SPA (/office) with navigation across Dashboard, Map, Telemetry & Evals, and API Keys — served from the same HTTPS origin as /devblog and clientchat-frontend.',
    routeHint: 'https://.../office',
  },
  relatedFiles: [
    'infra/nginx/sitecheck-copilot.conf',
    'infra/nginx/openapi-dns.yaml',
    'infra/nginx/deploy-frontends.sh',
    'backoffice-frontend/vite.config.ts',
    'clientchat-frontend/vite.config.ts',
  ],
  sections: {
    problem: [
      {
        type: 'paragraph',
        text: 'Browser security policies require a valid HTTPS origin before granting `getUserMedia` access to a phone’s microphone and camera — a hard requirement for voice-guided homeowner site checks. During early development, running three separate local ports (`:5173` backoffice, `:5174` clientchat, `:8000` FastAPI) forced engineers to spin up ephemeral `cloudflared` tunnels that broke on restarts, split cookies across origins, and required CORS/WebSocket origin juggling.',
      },
      {
        type: 'paragraph',
        text: 'Serving both `clientchat-frontend` and `backoffice-frontend` behind one Nginx domain introduced a second trap: by default, Vite emits production JS/CSS bundles under `/assets/*` for every app. Mounting two SPAs on the same host without separating asset prefixes causes `/assets/index-*.js` requests from `/office` and `/` to collide.',
      },
    ],
    reasoning: [
      {
        type: 'paragraph',
        text: 'Instead of purchasing a custom domain or merging two intentionally decoupled React codebases into a monolith, `infra/nginx/` combines GCP Cloud Endpoints free managed DNS (`openapi-dns.yaml`) with path-based Nginx routing (`sitecheck-copilot.conf`) and disjoint Vite build directories:',
      },
      {
        type: 'bullets',
        items: [
          '**Free stable HTTPS hostname via Cloud Endpoints:** Deploying `infra/nginx/openapi-dns.yaml` maps `sitecheck-copilot.endpoints.berlinhack26ber-4183.cloud.goog` directly to static IP `34.1.166.246` (`europe-west10`), enabling standard Let’s Encrypt Certbot TLS certificates with ACME HTTP-01 renewal on port 80.',
          "**Disjoint Vite `assetsDir` prefixes:** Setting `build.assetsDir: 'backoffice-assets'` in `backoffice-frontend/vite.config.ts` and `build.assetsDir: 'chat-assets'` in `clientchat-frontend/vite.config.ts` lets Nginx serve both static asset trees with `expires 1y` and `Cache-Control: public, immutable` with zero collisions, while keeping HTML entrypoints on `no-cache`.",
          '**Unbuffered streaming + 500 MB uploads + 1-hour WebSockets:** Because `/api/v1/*` carries both Server-Sent Events and 500 MiB 3DGS walkthrough videos, Nginx sets `client_max_body_size 500M`, `proxy_buffering off`, `proxy_request_buffering off`, and `300s` timeouts, while `/ws/*` upgrades HTTP/1.1 connections with `3600s` read/send timeouts.',
          '**Same-origin `HttpOnly` cookies:** Putting both SPAs and `/api/v1/*` + `/ws/*` on one origin means `SameSite=Lax; Secure; HttpOnly` auth cookies flow cleanly on API and WebSocket handshakes without cross-origin CORS workarounds.',
        ],
      },
      {
        type: 'flowchart',
        flowchart: {
          id: 'single-origin-nginx-flow',
          title: 'Single-Origin HTTPS & Split-SPA Nginx Routing',
          caption:
            'All traffic enters port 443 via GCP Cloud Endpoints DNS + Let’s Encrypt TLS and fans out across FastAPI APIs, WebSockets, and two collision-free static Vite SPA roots.',
          cols: 4,
          rows: 3,
          nodes: [
            {
              id: 'dns',
              label: 'Cloud Endpoints DNS',
              sublabel: '*.cloud.goog -> 34.1.166.246',
              col: 0,
              row: 1,
              tone: 'dark',
              shape: 'pill',
            },
            {
              id: 'nginx',
              label: 'Nginx TLS :443',
              sublabel: 'Certbot + 500M + gzip',
              col: 1,
              row: 1,
              tone: 'amber',
              shape: 'decision',
            },
            {
              id: 'api',
              label: 'FastAPI :8000',
              sublabel: '/api/v1/* & /ws/* (unbuffered)',
              col: 2,
              row: 0,
              colSpan: 2,
              tone: 'sky',
            },
            {
              id: 'office',
              label: 'Backoffice SPA',
              sublabel: '/office, /login, /devblog*',
              col: 2,
              row: 1,
              tone: 'indigo',
            },
            {
              id: 'office_assets',
              label: '/backoffice-assets/*',
              sublabel: '+ /devblog/screenshots/*',
              col: 3,
              row: 1,
              tone: 'indigo',
            },
            {
              id: 'chat',
              label: 'Homeowner Chat SPA',
              sublabel: '/, /messaging, /chat',
              col: 2,
              row: 2,
              tone: 'emerald',
            },
            {
              id: 'chat_assets',
              label: '/chat-assets/*',
              sublabel: 'immutable 1y cache',
              col: 3,
              row: 2,
              tone: 'emerald',
            },
          ],
          edges: [
            { from: 'dns', to: 'nginx', label: 'HTTPS', tone: 'slate' },
            { from: 'nginx', to: 'api', label: '/api/v1, /ws', tone: 'sky' },
            { from: 'nginx', to: 'office', label: '/office, /devblog', tone: 'indigo' },
            { from: 'office', to: 'office_assets', dashed: true, tone: 'indigo' },
            { from: 'nginx', to: 'chat', label: '/ fallback', tone: 'emerald' },
            { from: 'chat', to: 'chat_assets', dashed: true, tone: 'emerald' },
          ],
        },
      },
    ],
    solution: [
      {
        type: 'paragraph',
        text: 'In `infra/nginx/sitecheck-copilot.conf`, backoffice SPA routes (`/office`, `/login`, `/devblog`, `/home`, `/v2`) and `/devblog/screenshots/*` explicitly match before the catch-all `/` location block serves `clientchat-frontend`:',
      },
      {
        type: 'code',
        block: {
          language: 'nginx',
          filename: 'infra/nginx/sitecheck-copilot.conf',
          code: `# --- Backoffice Frontend static assets ---
location ^~ /backoffice-assets/ {
    root /var/www/sitecheck-copilot/backoffice;
    expires 1y;
    add_header Cache-Control "public, immutable";
    try_files $uri =404;
}

location ^~ /devblog/screenshots/ {
    root /var/www/sitecheck-copilot/backoffice;
    expires 7d;
    add_header Cache-Control "public";
    try_files $uri =404;
}

# --- Backoffice Frontend SPA routes ---
location ~ ^/(office|login|devblog|home|v2)(/|$) {
    root /var/www/sitecheck-copilot/backoffice;
    add_header Cache-Control "no-cache";
    try_files /index.html =404;
}`,
        },
      },
      {
        type: 'paragraph',
        text: 'Deployments are automated by `infra/nginx/deploy-frontends.sh`, which builds both Vite projects with `VITE_API_MODE=live` and atomically syncs `dist/` into `/var/www/sitecheck-copilot/backoffice` and `/var/www/sitecheck-copilot/clientchat` via `rsync -a --delete`.',
      },
      {
        type: 'screenshot',
        screenshot: {
          src: '/devblog/screenshots/dashboard-latest.png',
          alt: 'Latest SiteCheck Backoffice dashboard showing unified sidebar navigation',
          caption:
            'The production backoffice SPA served from /office alongside /devblog, /office/eval (Telemetry & Evals), and the homeowner app at /.',
          routeHint: '/office',
        },
      },
      {
        type: 'callout',
        tone: 'info',
        title: 'Limitations & Next Steps',
        text: 'The current single-VM Nginx setup proxies to one local Uvicorn process on `127.0.0.1:8000` with `sudo rsync` static deploys. Adding Nginx `limit_req_zone` rules at the edge, automated systemd supervision for Uvicorn, and a CI deploy step would remove manual VM deploys.',
      },
    ],
  },
}
