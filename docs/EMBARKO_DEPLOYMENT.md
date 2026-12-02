# Embarko deployment

Run commands from the repository root.

Run `pwsh -File deploy/embarko/package.ps1 -OutputPath graphsync.tar.gz` to package the committed revision. Upload the archive to one Embarko app and set `GRAPHSYNC_PUBLIC_ORIGIN` to its HTTPS app origin. Embarko supplies `PORT` and `DATA_DIR`. The app exposes Next.js, starts the Python API on loopback with a process-generated token, and stores projects under `DATA_DIR`. The repository manifest uses `lock: false` so a later deploy cannot re-lock the app.

The Embarko app's Private/Public setting is the access control. **Private** requires a sign-in with an authorized workspace account. **Public** gives anyone with the app URL full workspace access, including repository imports, plan approvals and runs, task changes, and source commits; do not publish a Public app backed by sensitive projects. The workspace proxy only requires requests to arrive at the configured app host, because Embarko does not supply member identity headers on a Public app.

To enable hosted skill ranking, set `GRAPHSYNC_ENABLE_CLOUDFLARE_DECISIONS=1`, `GRAPHSYNC_CLOUDFLARE_ACCOUNT_ID`, and `GRAPHSYNC_CLOUDFLARE_API_TOKEN` in the backend environment. Select **Ask Cloudflare Workers AI** when ranking. The default model is Clef Flash. Set `GRAPHSYNC_CLOUDFLARE_DECISION_MODEL=jev` to use pinned Jev 1.14 through Cloudflare. The project page reports the model or local fallback used for the decision. [Clef Flash](https://developers.cloudflare.com/workers-ai/models/clef-flash/) · [Jev 1.14](https://developers.cloudflare.com/ai/models/typesafe/jev-1.14.0/)

[Local development and integrations](../README.md#development)
