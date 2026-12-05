# TaskMesh secrets inventory

This file intentionally contains **names and setup locations only**. It must never contain API keys, GitHub tokens, database URLs, encryption keys, or token-like values.

## Provider fallback variables

These variables may be configured in the server environment as fallback values. The application UI stores provider keys encrypted in the managed database instead.

- `TASKMESH_GOOGLE_GEMINI_API_KEY` — Google AI Studio.
- `TASKMESH_OPENAI_API_KEY` — OpenAI.
- `TASKMESH_GROQ_API_KEY` — Groq.
- `TASKMESH_MISTRAL_API_KEY` — Mistral.
- `TASKMESH_GITHUB_MODELS_TOKEN` — GitHub Models.
- `TASKMESH_OPENROUTER_API_KEY` — OpenRouter.

## Application security and database

- `TASKMESH_KEY_ENCRYPTION_KEY` — 32-byte server-side key used to encrypt provider credentials. Keep stable across redeploys; changing it makes encrypted credentials unreadable.
- `DATABASE_URL` — managed MySQL connection string. Keep stable across redeploys so chat history and encrypted provider credentials remain available.
- `DRIZZLE_DATABASE_URL` — optional tooling alias if used by the deployment environment.
- `OWNER_OPEN_ID` — optional Manus account `openId` that receives the application administrator role and may claim legacy shared workspace data after an explicit migration.

## Platform runtime variables

These are normally provided by the Manus/WebDev runtime and should not be copied between projects manually:

- `MANUS_API_URL`
- `MANUS_API_KEY`
- `MANUS_API_BROWSER_KEY`
- `MANUS_PROJECT_ID`
- `MANUS_JWT_SECRET`
- `MANUS_OAUTH_PORTAL_URL`
- `MANUS_OAUTH_API_URL`
- `MANUS_STORAGE_GATEWAY_MODE`
- `MANUS_ANALYTICS_ENDPOINT`
- `MANUS_ANALYTICS_WEBSITE_ID`

## GitHub account connection

The GitHub Personal Access Token entered in the TaskMesh UI is stored server-side in the encrypted `provider_secrets` record with provider id `github-account`. It is intentionally **not** an environment variable and must never be committed to this repository.

## Safe setup rules

1. Copy `.env.example` to `.env.local` only for local development.
2. Fill secrets through the deployment secret manager or the TaskMesh key-management UI.
3. Never commit `.env`, `.env.local`, provider vault files, shell history, screenshots containing secrets, or pasted tokens.
4. If a secret was exposed, revoke and rotate it immediately.
5. Keep `TASKMESH_KEY_ENCRYPTION_KEY` and `DATABASE_URL` stable when redeploying the same application.
