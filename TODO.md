
## Truthful telemetry correction
- Removed seeded provider quotas, model counts, completed steps, and execution log entries from the initial dashboard state.
- Provider cards now use live model discovery and local usage counters only.
- Remaining quota is shown only when a provider returns a numeric rate-limit header; otherwise the UI explicitly shows `Not exposed` and does not infer a balance.
- Pre-flight estimates are calculated from the current task text, while actual token counts appear only after a real provider response.

## Durable API-key storage
- Managed database is enabled with `server: true`, and the committed Drizzle migration creates a durable `provider_secrets` table containing `providerId`, encrypted `ciphertext`, `iv`, `authTag`, `updatedAt`, and `disabled`.
- Add and Change encrypt secrets with AES-256-GCM before writing to MySQL; Remove writes a durable disabled tombstone, and request handling never falls back to an older environment key after that tombstone exists.
- The old local ciphertext file is not read by normal application requests. The explicit migration command inspects it once; the current file contained no provider secret, only an unrelated synthetic disabled record.
- API responses and browser telemetry do not expose a full key or a key fragment.

## Chat AI task bar
- The task bar is now a Chat AI conversation with user/assistant messages, Arabic composer controls, loading state, stop, clear, and Enter-to-send behavior.
- Chat requests resolve available free models automatically or honor a selected configured provider/model, then reuse the existing bounded fallback and handoff route.
- The assistant message displays the selected provider/model and fallback handoff status instead of requiring a separate execution log; execution telemetry remains available below the conversation.
- `/api/chat` returns provider/model/output/usage and non-secret attempt metadata while preserving `/api/orchestrator/execute` for compatibility.
