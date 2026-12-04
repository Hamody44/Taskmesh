
## Product architecture
TaskMesh is a React/Vite dashboard served by the Express server. Provider discovery and execution remain server-only so API keys never enter frontend bundles, browser responses, logs, or chat telemetry.

## Durable provider credentials
Provider credentials are encrypted with AES-256-GCM using the project secret `TASKMESH_KEY_ENCRYPTION_KEY`; only ciphertext, IV, auth tag, disabled tombstone, and timestamp are stored in the managed MySQL `provider_secrets` table. Database migrations are committed under `drizzle/`, and the legacy ciphertext file is read only by the explicit one-time migration command, never by request handling. A disabled database row prevents fallback to an older environment key after Remove.

## Chat AI and routing
The task bar is a Chat AI workspace with local conversation state, automatic or manual free-model selection, provider/model metadata, loading and stop controls, and an in-chat fallback/handoff notice. `/api/chat` resolves a currently available free model and reuses the bounded fallback executor, preserving the existing per-model and shared-quota routing rules. Each response returns only provider/model, output, usage, and non-secret attempt metadata.

## Fallback execution
The execution route builds a bounded candidate pool from the primary provider and other configured providers. Retryable statuses and timeouts trigger the next candidate; per-model providers are exhausted locally before cross-provider routing, while shared-quota providers move directly to another provider. Each switch receives a structured handoff prompt and the response returns attempts, selected provider/model, and switch metadata for the UI log.
