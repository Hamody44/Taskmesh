# Model catalog and free-tier policy

Taskmesh treats model discovery and free eligibility as separate facts. A provider catalog can prove that a model is visible to a key; it does not necessarily prove that requests are free. Automatic chat routing therefore accepts only models with a current, source-backed free signal. It never infers free access from a model name.

## Current implementation

- **Gemini:** Taskmesh intersects the live Gemini model list and `generateContent` support with an exact-ID allowlist reviewed against Google's pricing table. The allowlist is limited to text-chat models; audio, speech, and other task-specific models are excluded. Google describes the free tier as limited access, and model features such as grounding may have separate prices.
- **Groq:** Taskmesh intersects the live model list with exact model IDs currently shown in Groq's Free Plan limits table. The provider's exact organization limits can differ from the high-level table; the account Limits page and live rate-limit headers are more authoritative for a particular account.
- **OpenRouter:** eligibility is evaluated from the live catalog response, and requires both the `:free` variant and zero prompt and completion pricing. Dynamic router prices such as `-1` are not treated as free. The catalog request is limited to text output and chat-completion endpoints.
- **OpenAI and Mistral:** their model lists do not establish free chat API usage, so no model is automatically classified as free based on those catalogs. ChatGPT subscriptions do not by themselves cover API usage. Mistral's free moderation model is not a chat-completion model.
- **GitHub Models:** the provider adapter is marked retired and is not used for routing. GitHub's current documentation says the catalog and inference service were retired on 2026-07-30. This does not affect Taskmesh's separate GitHub repository integration.

Curated free-policy records include the official catalog URL, pricing/limits URL, verification date, and a short explanation. They expire after 30 days; if they are not reviewed and refreshed, Taskmesh marks the policy unknown and stops selecting those models automatically. OpenRouter eligibility comes from live price metadata instead of the curated allowlist. Catalog data is fetched from the provider when Taskmesh syncs or validates a configured provider; it is not a guarantee of future availability or remaining quota.

## Routing preferences

The chat toolbar offers **Balanced**, **Quality**, **Speed**, and **Quota**. Quality and speed rankings are transparent editorial hints based on provider descriptions and published information; they are not the result of a shared benchmark. Quota routing prefers live remaining-request headers when a provider returns them. Otherwise, it chooses the model with the lowest request count recorded by Taskmesh for the current user and explicitly labels that as a local estimate, not the provider's actual quota. The selected model and the reason are included with the assistant message.

All modes remain within the verified-free candidate set. Automatic fallback does not silently switch to a paid model. Provider availability, quotas, and pricing may change independently of Taskmesh's policy review.

## Fallback safety

Fallback receives the same routing preference as the initial route. Its candidate pool is sorted by quality, speed, quota, or the balanced score before any provider call is attempted. Per-model providers may use another verified-free model from that provider; shared-quota providers skip sibling models and then continue to other configured providers. No fallback candidate is admitted unless it passes the current free-model verification.

Retryable `429`, `5xx`, and timeout failures create a short process-local cooldown for the authenticated owner, provider, and model. The attempt metadata records the reason and `cooldownUntil`; a successful call removes that model's cooldown. Authentication and invalid-key failures do not create a provider-wide outage. Cooldowns are temporary memory only and are never written to the database or shared between accounts or workers; durable usage remains in the owner-scoped `provider_usage` table.

The HTTP request owns an `AbortController`. Client disconnects and request cancellation propagate through fallback into the active provider `fetch` call. Cancellation is terminal: it is recorded as cancelled and cannot start another fallback attempt.

## Multi-file Chat and GitHub updates

Chat accepts up to 20 text files per request, with a 200 KB limit per file and a 700 KB aggregate attachment limit so the request remains within the HTTP body bound. The browser reads the files locally and sends their bounded contents as request context; no file is persisted as a shared server-side upload. Sensitive key and certificate filenames are rejected. Attachments are cleared after a successful Chat request and can be removed individually before sending.

When an assistant response contains multiple fenced blocks with explicit names such as ```` ```tsx path=src/App.tsx ```` and ```` ```ts path=server/index.ts `````, the Chat UI offers a multi-file upload action. The server validates the paths and creates one atomic GitHub commit using a Git tree, so the files move together or the operation fails without a partial Contents API update. The endpoint accepts 2–50 files, rejects traversal, sensitive, binary, duplicate, and oversized paths, and requires the authenticated user's GitHub credential.

## Review procedure

Review this file and `server/modelRegistry.ts` against each official pricing/limits source at least every 30 days, or sooner when a provider announces pricing, quota, model-availability, or retirement changes. Confirm the exact model IDs against each live catalog, update `verifiedAt` and the ID list, add or remove routing-profile hints only when the source supports them, and run `pnpm check` and `pnpm test`. Do not extend a free allowlist based only on model-family names or a live catalog entry.

## Official sources reviewed on 2026-12-05

- Google model discovery: https://ai.google.dev/api/models
- Google Gemini API pricing and model-level Free Tier column: https://ai.google.dev/gemini-api/docs/pricing
- Google Gemini rate limits: https://ai.google.dev/gemini-api/docs/rate-limits
- OpenAI model list: https://platform.openai.com/docs/api-reference/models/list
- OpenAI API pricing: https://openai.com/api/pricing/
- OpenAI promotional API-credit eligibility: https://help.openai.com/en/articles/20001626-api-credits-benefit-for-eligible-chatgpt-subscriptions
- Groq supported model catalog and published performance/pricing data: https://console.groq.com/docs/models
- Groq Free Plan rate limits and response headers: https://console.groq.com/docs/rate-limits
- Mistral model-list endpoint: https://docs.mistral.ai/api/endpoint/models
- Mistral API pricing: https://docs.mistral.ai/inference/pricing
- Mistral plan and usage limits: https://docs.mistral.ai/admin/billing-usage/usage-limits
- GitHub Models service status: https://docs.github.com/en/github-models
- GitHub Models catalog API: https://docs.github.com/en/rest/models/catalog
- OpenRouter model catalog, pricing metadata, and free variants: https://openrouter.ai/docs/api_reference/models
- OpenRouter limits and free model quotas: https://openrouter.ai/docs/api_reference/limits
- OpenRouter FAQ: https://openrouter.ai/docs/faq
