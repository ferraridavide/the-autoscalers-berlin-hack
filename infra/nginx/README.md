# Public Demo Exposure (Nginx + HTTPS + GCP Cloud Endpoints DNS)

This directory contains the Nginx reverse-proxy setup and GCP Cloud Endpoints managed DNS configuration exposing all three SiteCheck Copilot applications under a single public HTTPS domain.

## Public Domain

- **GCP Managed Subdomain:** `https://sitecheck-copilot.endpoints.berlinhack26ber-4183.cloud.goog`
- **Static External IP:** `34.1.166.246` (`europe-west10`)
- **DNS Provider:** GCP Cloud Endpoints (`openapi-dns.yaml`) — Google Cloud's free managed `.endpoints.<project-id>.cloud.goog` A-record mapped directly to the VM external IP.
- **TLS:** Let's Encrypt certificate via Certbot (required for browser microphone/camera access on phones).

## Route Map

| Path | Target |
|---|---|
| `/`, `/messaging`, `/chat` | Homeowner chat frontend (`clientchat-frontend`) |
| `/devblog`, `/devblog/*` | Public standalone Engineering Dev Blog (`devblog.html`, no auth) |
| `/office`, `/office/*`, `/login`, `/home/:token` | Installer backoffice frontend (`backoffice-frontend`) |
| `/api/v1/*` | FastAPI backend (`127.0.0.1:8000`, streaming/SSE & up to 500MB uploads) |
| `/ws/*` | FastAPI WebSockets (`/ws/messaging`, `/ws/platform`) |
| `/health`, `/fixtures/*`, `/docs`, `/openapi.json` | FastAPI backend utility & API docs endpoints |

## Redeploying Frontend Changes

After editing `backoffice-frontend` or `clientchat-frontend`, run:

```bash
./infra/nginx/deploy-frontends.sh
```

Backend edits are picked up automatically by the running FastAPI/Uvicorn process on port `8000`.

## Updating Nginx Config

```bash
sudo cp infra/nginx/sitecheck-copilot.conf /etc/nginx/sites-available/sitecheck-copilot
sudo nginx -t && sudo systemctl reload nginx
```
