# Hosting the API on Render's free tier

The free instance gives 512 MB of RAM and 0.1 CPU, which is enough for the API
and not enough for Chromium: a blank page already costs about 530 MB, so a
browser run on a 512 MB box gets the container OOM-killed and takes the API down
with it. `Dockerfile.render` therefore ships **without browser binaries**.

What works: projects, environments, requirements import and AI extraction,
acceptance criteria and traceability, AI test plans and cases, manual runs,
findings, fix prompts, reports, analytics and exports.

What does not: anything that drives a browser — automated runs, website
exploration, visual regression, automatic fix verification. Those runs are
recorded as `failed` with `Connection closed while reading from the driver`,
which is Playwright reporting that no browser is installed. The API stays up.

For the browser features, run the API locally (`uvicorn app.main:app`) or deploy
`Dockerfile` (the full Playwright image, 4 GB) to a host with 2 GB or more.

## Deploy

1. Make a free Docker Hub account, then create an access token under
   Account settings > Personal access tokens.
2. In a terminal: `docker login -u <your-docker-hub-user>` and paste the token.
3. `./deploy/render.sh <your-docker-hub-user>` — builds and pushes the image.
4. Make a free Render account (no card needed). New > Web Service >
   **Existing image**, paste the image reference the script printed.
5. Instance type **Free**. Health check path `/health`.
6. Add one environment variable: `VERITY_API_TOKEN`, set to a long random
   string. The API refuses every `/api/v1` request without it.
7. Create the service, then point the frontend at it:
   `vercel env add VITE_API_BASE production` with the Render URL, and
   `vercel env add VITE_API_TOKEN production` with the same token, then redeploy.

## Limits to expect

- The service sleeps after 15 idle minutes; the next request waits about a
  minute for it to wake.
- Storage is ephemeral. The SQLite database and every captured screenshot are
  lost on each restart, deploy or sleep cycle.
- Render may restart free services at any time.
- Provider keys are optional: set `VERITY_PROVIDER_*` variables only if you want
  the AI features. Without them the manual features still work.

`space.sh` and `space-README.md` in this folder target Hugging Face Spaces,
which now requires a PRO subscription for Docker Spaces. They are kept for a
host with real memory.
