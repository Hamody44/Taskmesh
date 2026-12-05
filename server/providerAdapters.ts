import { and, eq, gte, sql } from "drizzle-orm";
import { providerUsage, providerUsageEvents } from "../drizzle/schema";
import { getDb } from "./db";
import { getProviderSecret, isProviderSecretDisabled, providerSecretMetadata, removeProviderSecret, setProviderSecret } from "./keyVault";
import { AvailabilityStatus, MODEL_POLICY_REGISTRY, ProviderId, RoutingPriority, classifyModel, getRoutingProfile, isCuratedPolicyFresh, policyFreshUntil, quotaRoutingScore, routingScore } from "./modelRegistry";
import { personalWorkspaceId, resolveWorkspaceDataScope, type WorkspaceScopeInput } from "./workspaceIdentity";
import { isRecordInScope } from "./workspaceAuthorization";

type ModelInfo = {
  id: string;
  name: string;
  free: boolean;
  availability: AvailabilityStatus;
  source: "live" | "registry";
  classificationSource: string;
  classificationCheckedAt: string;
  classificationFreshUntil: string | null;
  classificationSummary: string;
  qualityRank?: number;
  speedRank?: number;
  profileBasis?: string;
  contextWindow?: number;
};

type QuotaSnapshot = Record<string, string | null>;

export type FallbackAttempt = {
  providerId: string;
  model: string;
  status?: number;
  error: string;
  reason: "provider-error" | "cooldown" | "cancelled";
  result: "failed" | "skipped";
  cooldownUntil?: string;
};

type CooldownEntry = { until: number; reason: string };
// Process-local and temporary by design. Usage remains durable in provider_usage.
const providerCooldowns = new Map<string, CooldownEntry>();
const COOLDOWN_MS = { rateLimit: 30_000, server: 15_000, timeout: 10_000 } as const;
const cooldownKey = (ownerOpenId: string, providerId: string, model: string, workspaceId?: string) => `${ownerOpenId}\u0000${workspaceId ?? personalWorkspaceId(ownerOpenId)}\u0000${providerId}\u0000${model}`;

export function resetProviderCooldowns() { providerCooldowns.clear(); }

export function getProviderCooldown(ownerOpenId: string, providerId: string, model: string, now = Date.now(), workspaceId?: string) {
  const entry = providerCooldowns.get(cooldownKey(ownerOpenId, providerId, model, workspaceId));
  if (!entry) return null;
  if (entry.until <= now) { providerCooldowns.delete(cooldownKey(ownerOpenId, providerId, model, workspaceId)); return null; }
  return { ...entry, until: new Date(entry.until).toISOString() };
}

function isAbortError(error: unknown) {
  return error instanceof Error && (error.name === "AbortError" || error.message.toLowerCase().includes("aborted"));
}

export function classifyProviderError(error: unknown): "cancelled" | "retryable-rate-limit" | "retryable-server" | "retryable-timeout" | "non-retryable" {
  const status = (error as { status?: number }).status;
  const message = error instanceof Error ? error.message.toLowerCase() : String(error).toLowerCase();
  if (status === 429) return "retryable-rate-limit";
  if (typeof status === "number" && status >= 500) return "retryable-server";
  if (status === 408 || (error instanceof Error && error.name === "TimeoutError") || message.includes("timeout") || message.includes("timed out")) return "retryable-timeout";
  if (isAbortError(error)) return "cancelled";
  return "non-retryable";
}

function startCooldown(ownerOpenId: string, providerId: string, model: string, classification: ReturnType<typeof classifyProviderError>, now = Date.now(), workspaceId?: string) {
  const duration = classification === "retryable-rate-limit" ? COOLDOWN_MS.rateLimit : classification === "retryable-server" ? COOLDOWN_MS.server : classification === "retryable-timeout" ? COOLDOWN_MS.timeout : 0;
  if (!duration) return null;
  const entry = { until: now + duration, reason: classification };
  providerCooldowns.set(cooldownKey(ownerOpenId, providerId, model, workspaceId), entry);
  return { ...entry, until: new Date(entry.until).toISOString() };
}

function clearCooldown(ownerOpenId: string, providerId: string, model: string, workspaceId?: string) { providerCooldowns.delete(cooldownKey(ownerOpenId, providerId, model, workspaceId)); }

export type ProviderDefinition = {
  id: ProviderId;
  name: string;
  envKey: string;
  quota: "per-model" | "shared";
  quotaLabel: string;
  keyUrl: string;
  unit: "tokens" | "requests" | "credits";
  baseUrl: string;
  retired?: boolean;
};

export const PROVIDERS: ProviderDefinition[] = [
  {
    id: "gemini",
    name: "Google Gemini",
    envKey: "TASKMESH_GOOGLE_GEMINI_API_KEY",
    quota: "per-model",
    quotaLabel: "Per-model quota",
    keyUrl: "https://aistudio.google.com/app/apikey",
    unit: "requests",
    baseUrl: "https://generativelanguage.googleapis.com/v1beta",
  },
  {
    id: "openai",
    name: "OpenAI",
    envKey: "TASKMESH_OPENAI_API_KEY",
    quota: "shared",
    quotaLabel: "Shared credits",
    keyUrl: "https://platform.openai.com/api-keys",
    unit: "tokens",
    baseUrl: "https://api.openai.com/v1",
  },
  {
    id: "groq",
    name: "Groq",
    envKey: "TASKMESH_GROQ_API_KEY",
    quota: "shared",
    quotaLabel: "Shared provider quota",
    keyUrl: "https://console.groq.com/keys",
    unit: "requests",
    baseUrl: "https://api.groq.com/openai/v1",
  },
  {
    id: "mistral",
    name: "Mistral",
    envKey: "TASKMESH_MISTRAL_API_KEY",
    quota: "per-model",
    quotaLabel: "Per-model quota",
    keyUrl: "https://console.mistral.ai/api-keys",
    unit: "tokens",
    baseUrl: "https://api.mistral.ai/v1",
  },
  {
    id: "github",
    name: "GitHub Models",
    envKey: "TASKMESH_GITHUB_MODELS_TOKEN",
    quota: "per-model",
    quotaLabel: "Per-model quota",
    keyUrl: "https://github.com/settings/tokens/new?scopes=read:user",
    unit: "requests",
    baseUrl: "https://models.github.ai",
    retired: true,
  },
  {
    id: "openrouter",
    name: "OpenRouter",
    envKey: "TASKMESH_OPENROUTER_API_KEY",
    quota: "shared",
    quotaLabel: "Shared provider credits",
    keyUrl: "https://openrouter.ai/settings/keys",
    unit: "credits",
    baseUrl: "https://openrouter.ai/api/v1",
  },
];

async function readUsage(scopeInput: WorkspaceScopeInput): Promise<Record<string, { requests: number; tokens: number; lastUsedAt: string | null }>> {
  const scope = resolveWorkspaceDataScope(scopeInput);
  const db = await getDb();
  if (!db) return {};
  const rows = await db.select().from(providerUsage).where(and(
    eq(providerUsage.workspaceId, scope.workspaceId),
    eq(providerUsage.ownerOpenId, scope.ownerOpenId),
  ));
  return Object.fromEntries(rows.map((row) => [`${row.providerId}:${row.model}`, {
    requests: row.requests,
    tokens: row.tokens,
    lastUsedAt: row.lastUsedAt?.toISOString() ?? null,
  }]));
}

export async function getUsage(scope: WorkspaceScopeInput) {
  return readUsage(scope);
}

async function recordUsage(scopeInput: WorkspaceScopeInput, providerId: ProviderId, model: string, tokens: number, requestCount = 1) {
  const scope = resolveWorkspaceDataScope(scopeInput);
  const db = await getDb();
  if (!db) throw new Error("Database is not available for provider usage.");
  const now = new Date();
  await db.insert(providerUsage).values({ workspaceId: scope.workspaceId, ownerOpenId: scope.ownerOpenId, providerId, model, requests: requestCount, tokens, lastUsedAt: now })
    .onDuplicateKeyUpdate({ set: {
      requests: sql`${providerUsage.requests} + ${requestCount}`,
      tokens: sql`${providerUsage.tokens} + ${tokens}`,
      lastUsedAt: now,
    } });
  await db.insert(providerUsageEvents).values({ workspaceId: scope.workspaceId, ownerOpenId: scope.ownerOpenId, providerId, model, requests: requestCount, tokens, createdAt: now });
}

type UsageEventForSummary = { workspaceId: string; ownerOpenId: string; providerId: string; model: string; requests: number; tokens: number; createdAt: Date };

export function summarizeUsageEvents(ownerOpenId: string, events: UsageEventForSummary[], days = 30, now = Date.now(), workspaceId: string) {
  if (typeof workspaceId !== "string" || !workspaceId.trim()) throw new Error("workspaceId is required to summarize usage.");
  const boundedDays = Math.min(30, Math.max(7, Math.floor(days) || 30));
  const since = new Date(now - boundedDays * 24 * 60 * 60 * 1000);
  const ownerEvents = events.filter((event) => isRecordInScope(event, { ownerOpenId, workspaceId }) && event.createdAt >= since);
  const byProvider = new Map<string, { providerId: string; requests: number; tokens: number }>();
  const byModel = new Map<string, { providerId: string; model: string; requests: number; tokens: number }>();
  const byDay = new Map<string, { date: string; requests: number; tokens: number }>();
  for (const event of ownerEvents) {
    const provider = byProvider.get(event.providerId) ?? { providerId: event.providerId, requests: 0, tokens: 0 };
    provider.requests += event.requests; provider.tokens += event.tokens; byProvider.set(event.providerId, provider);
    const modelKey = `${event.providerId}:${event.model}`;
    const model = byModel.get(modelKey) ?? { providerId: event.providerId, model: event.model, requests: 0, tokens: 0 };
    model.requests += event.requests; model.tokens += event.tokens; byModel.set(modelKey, model);
    const date = event.createdAt.toISOString().slice(0, 10);
    const day = byDay.get(date) ?? { date, requests: 0, tokens: 0 };
    day.requests += event.requests; day.tokens += event.tokens; byDay.set(date, day);
  }
  return { days: boundedDays, total: { requests: ownerEvents.reduce((sum, event) => sum + event.requests, 0), tokens: ownerEvents.reduce((sum, event) => sum + event.tokens, 0) }, byProvider: [...byProvider.values()].sort((a, b) => b.tokens - a.tokens), byModel: [...byModel.values()].sort((a, b) => b.tokens - a.tokens), timeseries: [...byDay.values()].sort((a, b) => a.date.localeCompare(b.date)), pricing: { status: "unavailable", message: "التكلفة غير متاحة: لا توجد أسعار رسمية موثوقة محفوظة للمزوّدين." } };
}

export async function getUsageSummary(scopeInput: WorkspaceScopeInput, days = 30) {
  const scope = resolveWorkspaceDataScope(scopeInput);
  const db = await getDb();
  if (!db) return summarizeUsageEvents(scope.ownerOpenId, [], days, Date.now(), scope.workspaceId);
  const boundedDays = Math.min(30, Math.max(7, Math.floor(days) || 30));
  const since = new Date(Date.now() - boundedDays * 24 * 60 * 60 * 1000);
  const events = await db.select().from(providerUsageEvents).where(and(
    eq(providerUsageEvents.workspaceId, scope.workspaceId),
    eq(providerUsageEvents.ownerOpenId, scope.ownerOpenId),
    gte(providerUsageEvents.createdAt, since),
  ));
  return summarizeUsageEvents(scope.ownerOpenId, events, boundedDays, Date.now(), scope.workspaceId);
}

function getProvider(providerId: string) {
  return PROVIDERS.find((provider) => provider.id === providerId);
}

async function getKey(scopeInput: WorkspaceScopeInput, provider: ProviderDefinition) {
  if (provider.retired) return null;
  const scope = resolveWorkspaceDataScope(scopeInput);
  if (await isProviderSecretDisabled(scope.keyOwnerOpenId, provider.id, scope.workspaceId)) return null;
  const stored = await getProviderSecret(scope.keyOwnerOpenId, provider.id, scope.workspaceId);
  // Process-wide environment keys are retained for legacy internal callers, never for tenant-scoped API requests.
  return stored ?? (typeof scopeInput === "string" ? process.env[provider.envKey]?.trim() ?? null : null);
}

function redactProviderText(value: string, secrets: string[]) {
  return secrets.filter((secret) => secret.length >= 4).reduce((text, secret) => text.split(secret).join("[redacted]"), value).slice(0, 500);
}

async function fetchJson(url: string, init: RequestInit = {}, secrets: string[] = [], signal?: AbortSignal) {
  const timeout = AbortSignal.timeout(20_000);
  const combinedSignal = signal ? AbortSignal.any([signal, timeout]) : timeout;
  const response = await fetch(url, { ...init, signal: combinedSignal });
  const bodyText = await response.text();
  let body: unknown = null;
  try {
    body = bodyText ? JSON.parse(bodyText) : null;
  } catch {
    body = { message: bodyText.slice(0, 500) };
  }
  if (!response.ok) {
    const rawMessage = typeof body === "object" && body && "error" in body ? JSON.stringify((body as { error: unknown }).error) : `Provider returned ${response.status}`;
    const errorMessage = redactProviderText(rawMessage, secrets);
    const error = new Error(errorMessage);
    Object.assign(error, { status: response.status });
    throw error;
  }
  return { body, headers: response.headers };
}

function normalizeModelId(value: unknown) {
  return typeof value === "string" ? value.replace(/^models\//, "") : "";
}

function quotaHeaders(headers: Headers): QuotaSnapshot {
  const names = [
    "x-ratelimit-remaining-requests",
    "x-ratelimit-remaining-tokens",
    "x-ratelimit-limit-requests",
    "x-ratelimit-reset-requests",
    "retry-after",
  ];
  return Object.fromEntries(names.map((name) => [name, headers.get(name)]));
}

export async function providerStatus(scopeInput: WorkspaceScopeInput) {
  const scope = resolveWorkspaceDataScope(scopeInput);
  const usage = await readUsage(scope);
  const metadata = await providerSecretMetadata(scope.keyOwnerOpenId, PROVIDERS.map((provider) => provider.id), scope.workspaceId);
  return PROVIDERS.map((provider) => ({
    id: provider.id,
    name: provider.name,
    quota: provider.quota,
    quotaLabel: provider.quotaLabel,
    unit: provider.unit,
    keyUrl: provider.keyUrl,
    configured: !provider.retired && (metadata[provider.id]?.stored ? Boolean(metadata[provider.id]?.configured) : typeof scopeInput === "string" && Boolean(process.env[provider.envKey]?.trim())),
    retired: Boolean(provider.retired),
    modelAvailability: MODEL_POLICY_REGISTRY[provider.id].status === "free-limited" && MODEL_POLICY_REGISTRY[provider.id].classificationMode !== "live-zero-pricing" && !isCuratedPolicyFresh(provider.id) ? "unknown" : MODEL_POLICY_REGISTRY[provider.id].status,
    classificationMode: MODEL_POLICY_REGISTRY[provider.id].classificationMode,
    catalogSource: MODEL_POLICY_REGISTRY[provider.id].catalogSource,
    pricingSource: MODEL_POLICY_REGISTRY[provider.id].pricingSource,
    classificationCheckedAt: MODEL_POLICY_REGISTRY[provider.id].verifiedAt,
    classificationFreshUntil: policyFreshUntil(provider.id),
    classificationFresh: isCuratedPolicyFresh(provider.id),
    freePolicySummary: !isCuratedPolicyFresh(provider.id) && MODEL_POLICY_REGISTRY[provider.id].status === "free-limited"
      ? `${MODEL_POLICY_REGISTRY[provider.id].summary} انتهت مدة المراجعة؛ أوقفنا التوجيه المجاني التلقائي حتى تحديث السجل.`
      : MODEL_POLICY_REGISTRY[provider.id].summary,
    keyUpdatedAt: metadata[provider.id]?.stored ? metadata[provider.id]?.updatedAt ?? null : null,
    usage: Object.entries(usage)
      .filter(([key]) => key.startsWith(`${provider.id}:`))
      .reduce((sum, [, item]) => ({ requests: sum.requests + item.requests, tokens: sum.tokens + item.tokens }), { requests: 0, tokens: 0 }),
  }));
}

export async function listFreeModels(scopeInput: WorkspaceScopeInput, providerId: string, priority: RoutingPriority = "balanced") {
  const provider = getProvider(providerId);
  if (!provider) throw new Error("Unknown provider");
  if (provider.retired) throw Object.assign(new Error(MODEL_POLICY_REGISTRY[provider.id].summary), { status: 410 });
  const key = await getKey(scopeInput, provider);
  if (!key) throw new Error(`Missing ${provider.envKey}`);

  let records: Record<string, unknown>[] = [];
  let responseHeaders: QuotaSnapshot = {};
  if (provider.id === "gemini") {
    const response = await fetchJson(`${provider.baseUrl}/models`, { headers: { "x-goog-api-key": key } }, [key]);
    responseHeaders = quotaHeaders(response.headers);
    const models = (response.body as { models?: Record<string, unknown>[] } | null)?.models ?? [];
    records = models
      .map((model) => ({ ...model, id: normalizeModelId(model.name) }))
      .filter((model) => {
        const methods = (model as Record<string, unknown>).supportedGenerationMethods;
        const id = normalizeModelId((model as Record<string, unknown>).id);
        return Array.isArray(methods) && methods.includes("generateContent") && !/(?:image|tts|transcribe|lyria)/i.test(id);
      });
  } else if (provider.id === "github") {
    const response = await fetchJson(`${provider.baseUrl}/catalog/models`, { headers: { Authorization: `Bearer ${key}`, Accept: "application/json" } }, [key]);
    responseHeaders = quotaHeaders(response.headers);
    const body = response.body as { data?: Record<string, unknown>[]; models?: Record<string, unknown>[] } | Record<string, unknown>[] | null;
    records = Array.isArray(body) ? body : body?.data ?? body?.models ?? [];
  } else {
    const headers: Record<string, string> = { Authorization: `Bearer ${key}`, Accept: "application/json" };
    if (provider.id === "openrouter") headers["HTTP-Referer"] = "https://taskmesh.local";
    const url = new URL(`${provider.baseUrl}/models`);
    if (provider.id === "openrouter") {
      url.searchParams.set("endpoints", "/api/v1/chat/completions");
      url.searchParams.set("output_modalities", "text");
      if (priority === "speed") url.searchParams.set("sort", "latency-low-to-high");
    }
    const response = await fetchJson(url.toString(), { headers }, [key]);
    responseHeaders = quotaHeaders(response.headers);
    const body = response.body as { data?: Record<string, unknown>[] } | null;
    records = body?.data ?? [];
  }

  const models: ModelInfo[] = records
    .map((raw) => {
      const id = normalizeModelId(raw.id ?? raw.name ?? raw.model);
      const availability = classifyModel(provider.id, raw, id);
      const profile = getRoutingProfile(id);
      const policy = MODEL_POLICY_REGISTRY[provider.id];
      return {
        id,
        name: String(raw.name ?? id),
        free: availability === "free-limited",
        availability,
        source: "live" as const,
        classificationSource: provider.id === "openrouter" ? `${policy.catalogSource} (live pricing metadata)` : policy.pricingSource,
        classificationCheckedAt: provider.id === "openrouter" ? new Date().toISOString() : policy.verifiedAt,
        classificationFreshUntil: policyFreshUntil(provider.id),
        classificationSummary: policy.summary,
        qualityRank: profile?.quality,
        speedRank: profile?.speed,
        profileBasis: profile?.basis,
        contextWindow: Number(raw.context_length ?? raw.max_context_length ?? raw.contextWindow) || undefined,
      };
    })
    .filter((model) => model.id && model.free && (provider.id !== "groq" || (records.find((raw) => normalizeModelId(raw.id ?? raw.name ?? raw.model) === model.id)?.active !== false)))
    .sort((a, b) => a.id.localeCompare(b.id));

  return {
    provider: { id: provider.id, name: provider.name, quota: provider.quota, quotaLabel: provider.quotaLabel, keyUrl: provider.keyUrl },
    models,
    modelAvailability: MODEL_POLICY_REGISTRY[provider.id].status === "free-limited" && MODEL_POLICY_REGISTRY[provider.id].classificationMode !== "live-zero-pricing" && !isCuratedPolicyFresh(provider.id) ? "unknown" : MODEL_POLICY_REGISTRY[provider.id].status,
    classificationMode: MODEL_POLICY_REGISTRY[provider.id].classificationMode,
    catalogSource: MODEL_POLICY_REGISTRY[provider.id].catalogSource,
    pricingSource: MODEL_POLICY_REGISTRY[provider.id].pricingSource,
    classificationCheckedAt: provider.id === "openrouter" ? new Date().toISOString() : MODEL_POLICY_REGISTRY[provider.id].verifiedAt,
    classificationFreshUntil: policyFreshUntil(provider.id),
    classificationFresh: isCuratedPolicyFresh(provider.id),
    freePolicySummary: !isCuratedPolicyFresh(provider.id) && MODEL_POLICY_REGISTRY[provider.id].status === "free-limited"
      ? `${MODEL_POLICY_REGISTRY[provider.id].summary} انتهت مدة المراجعة؛ أوقفنا التوجيه المجاني التلقائي حتى تحديث السجل.`
      : MODEL_POLICY_REGISTRY[provider.id].summary,
    quotaHeaders: responseHeaders,
    fetchedAt: new Date().toISOString(),
  };
}

function estimateTokens(text: string) {
  return Math.max(1, Math.ceil(text.length / 4));
}

export async function executeChat(scopeInput: WorkspaceScopeInput, providerId: string, model: string, prompt: string, context = "", signal?: AbortSignal) {
  const provider = getProvider(providerId);
  if (!provider) throw new Error("Unknown provider");
  if (provider.retired) throw Object.assign(new Error(MODEL_POLICY_REGISTRY[provider.id].summary), { status: 410 });
  const key = await getKey(scopeInput, provider);
  if (!key) throw new Error(`Missing ${provider.envKey}`);
  const input = context ? `Context:\n${context}\n\nTask:\n${prompt}` : prompt;
  const estimatedTokens = Math.ceil((estimateTokens(input) + 600) * 1.25);

  if (provider.id === "gemini") {
    const response = await fetchJson(`${provider.baseUrl}/models/${encodeURIComponent(model)}:generateContent`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "x-goog-api-key": key },
      body: JSON.stringify({ contents: [{ role: "user", parts: [{ text: input }] }] }),
    }, [key], signal);
    const body = response.body as { candidates?: { content?: { parts?: { text?: string }[] } }[]; usageMetadata?: { totalTokenCount?: number } };
    const output = body.candidates?.[0]?.content?.parts?.map((part) => part.text ?? "").join("") ?? "";
    const actualTokens = body.usageMetadata?.totalTokenCount ?? estimateTokens(output) + estimateTokens(input);
    await recordUsage(scopeInput, provider.id, model, actualTokens);
    return { output, estimatedTokens, actualTokens, quotaHeaders: quotaHeaders(response.headers) };
  }

  const endpoint = provider.id === "github" ? `${provider.baseUrl}/inference/chat/completions` : `${provider.baseUrl}/chat/completions`;
  const response = await fetchJson(endpoint, {
    method: "POST",
    headers: { Authorization: `Bearer ${key}`, "Content-Type": "application/json", Accept: "application/json" },
    body: JSON.stringify({ model, messages: [{ role: "user", content: input }], temperature: 0.2 }),
  }, [key], signal);
  const body = response.body as { choices?: { message?: { content?: string } }[]; usage?: { total_tokens?: number } };
  const output = body.choices?.[0]?.message?.content ?? "";
  const actualTokens = body.usage?.total_tokens ?? estimateTokens(output) + estimateTokens(input);
  await recordUsage(scopeInput, provider.id, model, actualTokens);
  return { output, estimatedTokens, actualTokens, quotaHeaders: quotaHeaders(response.headers) };
}

function retryableError(error: unknown) {
  const classification = classifyProviderError(error);
  return classification === "retryable-rate-limit" || classification === "retryable-server" || classification === "retryable-timeout";
}

type FallbackCandidate = { providerId: string; model: string; qualityRank?: number; speedRank?: number; remainingRequests?: number | null; usedRequests?: number };

export function orderFallbackCandidates(candidates: FallbackCandidate[], priority: RoutingPriority) {
  return [...candidates].sort((a, b) => {
    if (priority === "quota") return quotaRoutingScore(b.remainingRequests ?? null, b.usedRequests ?? 0) - quotaRoutingScore(a.remainingRequests ?? null, a.usedRequests ?? 0) || (a.usedRequests ?? 0) - (b.usedRequests ?? 0);
    const score = (candidate: FallbackCandidate) => priority === "quality" ? candidate.qualityRank ?? 0 : priority === "speed" ? candidate.speedRank ?? 0 : ((candidate.qualityRank ?? 0) + (candidate.speedRank ?? 0)) / 2;
    return score(b) - score(a) || a.providerId.localeCompare(b.providerId) || a.model.localeCompare(b.model);
  });
}

function handoffPrompt(objective: string, context: string, attempts: FallbackAttempt[], nextProvider: string, nextModel: string) {
  const failed = attempts.map((attempt) => `${attempt.providerId}/${attempt.model}: ${attempt.error}`).join("; ");
  return [
    "Overall Objective:",
    objective,
    "",
    "Completed Steps & Context:",
    context || "No completed context was supplied.",
    `Previous execution attempts: ${failed}.`,
    "",
    "Current & Remaining Tasks:",
    `Continue the same task now using ${nextProvider}/${nextModel}. Preserve the objective and all prior context; return the best possible result without repeating failed provider calls.`,
  ].join("\n");
}

export async function executeWithFallback(scopeInput: WorkspaceScopeInput, primaryProviderId: string, primaryModel: string, prompt: string, context = "", priority: RoutingPriority = "balanced", signal?: AbortSignal) {
  const scope = resolveWorkspaceDataScope(scopeInput);
  const ownerOpenId = scope.ownerOpenId;
  const primary = getProvider(primaryProviderId);
  if (!primary) throw new Error("Unknown provider");
  const candidates: FallbackCandidate[] = [{ providerId: primary.id, model: primaryModel }];
  const seen = new Set([`${primary.id}:${primaryModel}`]);
  const addCandidates = (providerId: string, models: ModelInfo[], remainingRequests: number | null = null) => {
    for (const model of models) {
      const key = `${providerId}:${model.id}`;
      if (!seen.has(key)) {
        seen.add(key);
        candidates.push({ providerId, model: model.id, qualityRank: model.qualityRank, speedRank: model.speedRank, remainingRequests, usedRequests: 0 });
      }
    }
  };

  // Per-model quotas can fall back to another free model inside the same provider.
  if (primary.quota === "per-model") {
    try {
      const sameProvider = await listFreeModels(scopeInput, primary.id, priority);
      addCandidates(primary.id, sameProvider.models, Number(sameProvider.quotaHeaders["x-ratelimit-remaining-requests"]));
    } catch {
      // The primary execution error remains the useful diagnostic if discovery fails.
    }
  }

  // Shared quotas skip sibling models and move directly to another configured provider.
  for (const provider of PROVIDERS) {
    if (provider.id === primary.id || !(await getKey(scopeInput, provider))) continue;
    try {
      const available = await listFreeModels(scopeInput, provider.id, priority);
      const remaining = available.quotaHeaders["x-ratelimit-remaining-requests"];
      addCandidates(provider.id, available.models, remaining && /^\d+(?:\.\d+)?$/.test(remaining) ? Number(remaining) : null);
    } catch {
      // An invalid or rate-limited provider is omitted from the fallback pool.
    }
  }

  const [primaryCandidate, ...otherCandidates] = candidates;
  const orderedCandidates = [primaryCandidate, ...orderFallbackCandidates(otherCandidates, priority)].slice(0, 8);
  const attempts: FallbackAttempt[] = [];
  let activeContext = context;
  for (const candidate of orderedCandidates) {
    if (signal?.aborted) throw Object.assign(new Error("Request aborted by client"), { name: "AbortError", attempts });
    const cooldown = getProviderCooldown(ownerOpenId, candidate.providerId, candidate.model, Date.now(), scope.workspaceId);
    if (cooldown) {
      attempts.push({ providerId: candidate.providerId, model: candidate.model, error: `Cooldown active until ${cooldown.until}`, reason: "cooldown", result: "skipped", cooldownUntil: cooldown.until });
      continue;
    }
    try {
      const result = await executeChat(scopeInput, candidate.providerId, candidate.model, prompt, activeContext, signal);
      clearCooldown(ownerOpenId, candidate.providerId, candidate.model, scope.workspaceId);
      return {
        ...result,
        providerId: candidate.providerId,
        model: candidate.model,
        switched: attempts.length > 0,
        attempts,
        handoffPrompt: attempts.length > 0 ? handoffPrompt(prompt, context, attempts, candidate.providerId, candidate.model) : null,
        fallbackReason: attempts[0]?.error ?? null,
      };
    } catch (error) {
      const status = (error as { status?: number }).status;
      const message = error instanceof Error ? error.message : "Provider request failed";
      const classification = classifyProviderError(error);
      if (classification === "cancelled" || signal?.aborted) {
        attempts.push({ providerId: candidate.providerId, model: candidate.model, status, error: message, reason: "cancelled", result: "failed" });
        throw Object.assign(error instanceof Error ? error : new Error(message), { attempts });
      }
      const cooldown = startCooldown(ownerOpenId, candidate.providerId, candidate.model, classification, Date.now(), scope.workspaceId);
      attempts.push({ providerId: candidate.providerId, model: candidate.model, status, error: message, reason: "provider-error", result: "failed", cooldownUntil: cooldown?.until });
      if (!retryableError(error)) throw Object.assign(error instanceof Error ? error : new Error(message), { attempts });
      const next = orderedCandidates[orderedCandidates.indexOf(candidate) + 1];
      if (next) activeContext = handoffPrompt(prompt, context, attempts, next.providerId, next.model);
    }
  }

  const finalAttempt = attempts[attempts.length - 1];
  throw Object.assign(new Error(finalAttempt?.error ?? "No available provider capacity"), { attempts });
}

export async function resolveFreeChatRoute(scopeInput: WorkspaceScopeInput, preferredProviderId?: string, preferredModel?: string, priority: RoutingPriority = "balanced") {
  const scope = resolveWorkspaceDataScope(scopeInput);
  const ownerOpenId = scope.ownerOpenId;
  const orderedProviders = preferredProviderId
    ? [getProvider(preferredProviderId), ...PROVIDERS.filter((provider) => provider.id !== preferredProviderId)]
    : [...PROVIDERS];

  const usage = await readUsage(scopeInput);
  const candidates: Array<{ providerId: ProviderId; model: ModelInfo; remainingRequests: number | null; usedRequests: number }> = [];
  let preferredProviderHadFreeModel = false;
  for (const provider of orderedProviders) {
    if (!provider || provider.retired || !(await getKey(scopeInput, provider))) continue;
    try {
      const available = await listFreeModels(scopeInput, provider.id, priority);
      if (available.models.length && provider.id === preferredProviderId) preferredProviderHadFreeModel = true;
      const remainingRaw = available.quotaHeaders["x-ratelimit-remaining-requests"];
      const remainingRequests = remainingRaw && /^\d+(?:\.\d+)?$/.test(remainingRaw) ? Number(remainingRaw) : null;
      for (const model of available.models) {
        if (priority === "quota" && remainingRequests === 0) continue;
        if (preferredModel && provider.id === preferredProviderId && model.id !== preferredModel) continue;
        candidates.push({ providerId: provider.id, model, remainingRequests, usedRequests: usage[`${provider.id}:${model.id}`]?.requests ?? 0 });
      }
    } catch {
      // A failed discovery call should not prevent the next configured provider from routing.
    }
  }

  if (preferredModel && preferredProviderId && !candidates.some((candidate) => candidate.providerId === preferredProviderId && candidate.model.id === preferredModel)) {
    // An outdated/unknown model selection must never bypass the verified free-model registry.
  }
  if (priority === "quota") {
    candidates.sort((a, b) => {
      if (a.remainingRequests !== null || b.remainingRequests !== null) return quotaRoutingScore(b.remainingRequests, b.usedRequests) - quotaRoutingScore(a.remainingRequests, a.usedRequests);
      return a.usedRequests - b.usedRequests || a.providerId.localeCompare(b.providerId) || a.model.id.localeCompare(b.model.id);
    });
  } else {
    candidates.sort((a, b) => routingScore(b.model.id, priority) - routingScore(a.model.id, priority)
      || a.providerId.localeCompare(b.providerId)
      || a.model.id.localeCompare(b.model.id));
  }
  const selected = candidates[0];
  if (selected) {
    let selectionReason: string;
    if (preferredModel && selected.providerId === preferredProviderId && selected.model.id === preferredModel) {
      selectionReason = "اختير النموذج الذي حددته يدويًا، بعد التحقق من إدراجه في سجل المجانية الحالي.";
    } else if (priority === "quota") {
      selectionReason = selected.remainingRequests !== null
        ? `اختير المسار ذو أكبر رصيد طلبات مرصود من ترويسة المزود (${selected.remainingRequests}). هذا مؤشر لحظي وقد لا يمثل الحصة اليومية كلها.`
        : `اختير الأقل استخدامًا داخل Taskmesh حتى الآن (${selected.usedRequests} طلبات مسجلة). هذا تقدير محلي وليس رصيد الحصة الفعلي لدى المزود.`;
    } else if (priority === "quality" || priority === "speed") {
      const rank = priority === "quality" ? selected.model.qualityRank : selected.model.speedRank;
      selectionReason = rank
        ? `اختير وفق ترتيب ${priority === "quality" ? "الجودة" : "السرعة"} التحريري (${rank}/5). هذا ترتيب تقريبي موثق وليس نتيجة اختبار benchmark موحد.`
        : `لا توجد بيانات ${priority === "quality" ? "جودة" : "سرعة"} قابلة للمقارنة لهذا النموذج؛ اختير من النماذج المجانية المؤكدة بترتيب ثابت.`;
    } else {
      selectionReason = selected.model.qualityRank && selected.model.speedRank
        ? "اختيرت موازنة تقريبية بين ترتيب الجودة والسرعة من سجل Taskmesh الموثق؛ وليست نتيجة benchmark مستقل."
        : "اختير أول نموذج مجاني مؤكد بحسب ترتيب المزودين؛ لا توجد له بيانات سرعة وجودة قابلة للمقارنة.";
    }
    if (preferredModel && selected.providerId !== preferredProviderId) {
      selectionReason = `النموذج الذي اخترته لم يعد متاحًا ضمن النماذج المجانية المؤكدة؛ تم اختيار بديل وفق تفضيلك. ${selectionReason}`;
    } else if (preferredProviderId && selected.providerId !== preferredProviderId) {
      selectionReason = `لم يتوفر نموذج مجاني مؤكد لدى المزود الذي فضّلته؛ ${selectionReason}`;
    } else if (preferredProviderId && !preferredProviderHadFreeModel) {
      selectionReason = `لم يقدّم المزود المختار نموذجًا مجانيًا مؤكدًا متاحًا؛ ${selectionReason}`;
    }
    return { providerId: selected.providerId, model: selected.model.id, priority, selectionReason };
  }

  throw new Error("No configured provider has an available free model. Add or validate a provider key first.");
}

export function getProviderDefinition(providerId: string) {
  return getProvider(providerId);
}

export async function setManagedProviderKey(scopeInput: WorkspaceScopeInput, providerId: string, secret: string) {
  const scope = resolveWorkspaceDataScope(scopeInput);
  const provider = getProvider(providerId);
  if (!provider) throw new Error("Unknown provider");
  await setProviderSecret(scope.keyOwnerOpenId, provider.id, secret, scope.workspaceId);
  return { providerId: provider.id, configured: true };
}

export async function removeManagedProviderKey(scopeInput: WorkspaceScopeInput, providerId: string) {
  const scope = resolveWorkspaceDataScope(scopeInput);
  const provider = getProvider(providerId);
  if (!provider) throw new Error("Unknown provider");
  const removed = await removeProviderSecret(scope.keyOwnerOpenId, provider.id, scope.workspaceId);
  return { providerId: provider.id, removed, configured: false };
}
