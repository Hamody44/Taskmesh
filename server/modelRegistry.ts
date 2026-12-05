export type ProviderId = "gemini" | "openai" | "groq" | "mistral" | "github" | "openrouter";
export type RoutingPriority = "balanced" | "quality" | "speed" | "quota";
export type AvailabilityStatus = "free-limited" | "unknown" | "paid-api" | "retired";
export type FreeClassificationMode = "official-model-allowlist" | "live-zero-pricing" | "no-verified-free-chat-api" | "retired";

export type ProviderModelPolicy = {
  status: AvailabilityStatus;
  classificationMode: FreeClassificationMode;
  catalogSource: string;
  pricingSource: string;
  verifiedAt: string;
  freeModelIds?: readonly string[];
  summary: string;
};

const REGISTRY_VERIFIED_AT = "2026-12-05";
const POLICY_MAX_AGE_DAYS = 30;

export const MODEL_POLICY_REGISTRY: Record<ProviderId, ProviderModelPolicy> = {
  gemini: {
    status: "free-limited",
    classificationMode: "official-model-allowlist",
    catalogSource: "https://ai.google.dev/api/models",
    pricingSource: "https://ai.google.dev/gemini-api/docs/pricing",
    verifiedAt: REGISTRY_VERIFIED_AT,
    freeModelIds: [
      "gemini-4-hydrogen",
      "gemini-3.8-flash",
      "gemini-3.6-flash",
      "gemini-3.5-flash-lite",
      "gemini-3.1-flash-lite",
      "gemini-3-flash-preview",
    ],
    summary: "تُعرض فقط المعرّفات المدرجة صراحةً في جدول Google لأسعار Free Tier. الحصة محدودة، وقد تتغير حسب المشروع أو الميزة؛ الميزات الإضافية مثل grounding قد تكون مدفوعة.",
  },
  openai: {
    status: "paid-api",
    classificationMode: "no-verified-free-chat-api",
    catalogSource: "https://platform.openai.com/docs/api-reference/models/list",
    pricingSource: "https://openai.com/api/pricing/",
    verifiedAt: REGISTRY_VERIFIED_AT,
    summary: "قائمة /v1/models لا تعلن السعر أو المجانية. لم يُثبت وجود حصة مجانية عامة لواجهة Chat Completions؛ اشتراك ChatGPT لا يغطي فواتير API.",
  },
  groq: {
    status: "free-limited",
    classificationMode: "official-model-allowlist",
    catalogSource: "https://console.groq.com/docs/models",
    pricingSource: "https://console.groq.com/docs/rate-limits",
    verifiedAt: REGISTRY_VERIFIED_AT,
    freeModelIds: [
      "openai/gpt-oss-120b",
      "openai/gpt-oss-20b",
      "qwen/qwen3.8-27b",
    ],
    summary: "المعرّفات المختارة ظاهرة ضمن جدول Free Plan الرسمي، وتبقى الحصص حسب الحساب وقد تتغير. يُستبعد النموذج إن لم يعد نشطًا في كتالوج المفتاح.",
  },
  mistral: {
    status: "paid-api",
    classificationMode: "no-verified-free-chat-api",
    catalogSource: "https://docs.mistral.ai/api/endpoint/models",
    pricingSource: "https://docs.mistral.ai/inference/pricing",
    verifiedAt: REGISTRY_VERIFIED_AT,
    summary: "اكتشاف النموذج لا يثبت مجانية API. توثيق الخطط الحالي لا يثبت حصة API مجانية عامة؛ Moderation المجاني ليس نموذج محادثة.",
  },
  github: {
    status: "retired",
    classificationMode: "retired",
    catalogSource: "https://docs.github.com/en/rest/models/catalog",
    pricingSource: "https://docs.github.com/en/github-models",
    verifiedAt: REGISTRY_VERIFIED_AT,
    summary: "GitHub Models وواجهة الكتالوج والاستدلال متقاعدة منذ 2026-07-30 وفق وثائق GitHub الرسمية.",
  },
  openrouter: {
    status: "free-limited",
    classificationMode: "live-zero-pricing",
    catalogSource: "https://openrouter.ai/docs/api_reference/models",
    pricingSource: "https://openrouter.ai/docs/api_reference/limits",
    verifiedAt: "live",
    summary: "يُصنّف النموذج مجانيًا فقط عندما تعيد الواجهة الحية متغير :free وسعرَي الإدخال والإخراج بصفر. الحصة محدودة والتوفر ليس مضمونًا.",
  },
};

export type RoutingProfile = { quality: number; speed: number; basis: string };

const ROUTING_PROFILES: Record<string, RoutingProfile> = {
  "gemini-4-hydrogen": { quality: 5, speed: 2, basis: "ملف ترتيبي تحريري من وصف Google؛ ليس نتيجة benchmark مستقل." },
  "gemini-3.8-flash": { quality: 4, speed: 4, basis: "ملف ترتيبي تحريري من وصف Google؛ ليس نتيجة benchmark مستقل." },
  "gemini-3.6-flash": { quality: 3, speed: 4, basis: "ملف ترتيبي تحريري من وصف Google؛ ليس نتيجة benchmark مستقل." },
  "gemini-3.5-flash-lite": { quality: 2, speed: 5, basis: "فئة Flash-Lite مصممة للسرعة والكفاءة بحسب تسمية/وصف Google؛ ترتيب تقريبي." },
  "gemini-3.1-flash-lite": { quality: 2, speed: 5, basis: "فئة Flash-Lite مصممة للسرعة والكفاءة بحسب تسمية/وصف Google؛ ترتيب تقريبي." },
  "gemini-3-flash-preview": { quality: 3, speed: 4, basis: "وصف Google الرسمي؛ نموذج Preview قد يتغير أو يتوقف سريعًا." },
  "openai/gpt-oss-120b": { quality: 5, speed: 4, basis: "الترتيب تقريبي بحسب حجم النموذج وسرعة Groq المنشورة؛ ليس مقياس جودة مستقلًا." },
  "openai/gpt-oss-20b": { quality: 4, speed: 5, basis: "الترتيب تقريبي بحسب حجم النموذج وسرعة Groq المنشورة؛ ليس مقياس جودة مستقلًا." },
  "qwen/qwen3.8-27b": { quality: 4, speed: 4, basis: "الترتيب تقريبي بحسب حجم النموذج وسرعة Groq المنشورة؛ ليس مقياس جودة مستقلًا." },
};

function normalizedProfileId(modelId: string) {
  const id = modelId.replace(/:free$/i, "");
  return ROUTING_PROFILES[id] ? id : (id.split("/").at(-1) ?? id);
}

export function getRoutingProfile(modelId: string): RoutingProfile | undefined {
  return ROUTING_PROFILES[normalizedProfileId(modelId)];
}

export function isCuratedPolicyFresh(providerId: ProviderId, now = Date.now()) {
  const policy = MODEL_POLICY_REGISTRY[providerId];
  if (policy.verifiedAt === "live") return true;
  const verified = Date.parse(`${policy.verifiedAt}T00:00:00.000Z`);
  return Number.isFinite(verified) && now >= verified && now - verified <= POLICY_MAX_AGE_DAYS * 24 * 60 * 60 * 1000;
}

function hasZeroPrice(value: unknown) {
  if (typeof value !== "string" && typeof value !== "number") return false;
  const parsed = Number(value);
  return Number.isFinite(parsed) && parsed === 0;
}

export function isVerifiedFreeModel(providerId: ProviderId, raw: Record<string, unknown>, modelId: string, now = Date.now()) {
  const policy = MODEL_POLICY_REGISTRY[providerId];
  if (policy.status === "retired" || policy.status === "paid-api") return false;
  if (providerId === "openrouter") {
    const pricing = raw.pricing as Record<string, unknown> | undefined;
    return modelId.toLowerCase().endsWith(":free")
      && Boolean(pricing)
      && hasZeroPrice(pricing?.prompt)
      && hasZeroPrice(pricing?.completion);
  }
  if (!isCuratedPolicyFresh(providerId, now)) return false;
  return policy.freeModelIds?.includes(modelId) ?? false;
}

export function classifyModel(providerId: ProviderId, raw: Record<string, unknown>, modelId: string, now = Date.now()): AvailabilityStatus {
  const policy = MODEL_POLICY_REGISTRY[providerId];
  if (policy.status === "retired") return "retired";
  if (isVerifiedFreeModel(providerId, raw, modelId, now)) return "free-limited";
  if (policy.status === "paid-api") return "paid-api";
  return "unknown";
}

export function routingScore(modelId: string, priority: RoutingPriority) {
  const profile = getRoutingProfile(modelId);
  if (priority === "quality") return profile?.quality ?? 0;
  if (priority === "speed") return profile?.speed ?? 0;
  if (priority === "balanced") return profile ? profile.quality * 0.55 + profile.speed * 0.45 : 0;
  return 0;
}

export function quotaRoutingScore(remainingRequests: number | null, usedRequests: number) {
  if (remainingRequests === null) return -usedRequests;
  return remainingRequests > 0 ? 1_000_000 + remainingRequests : -1_000_000 - usedRequests;
}

export function policyFreshUntil(providerId: ProviderId) {
  const policy = MODEL_POLICY_REGISTRY[providerId];
  if (policy.verifiedAt === "live") return null;
  return new Date(Date.parse(`${policy.verifiedAt}T00:00:00.000Z`) + POLICY_MAX_AGE_DAYS * 24 * 60 * 60 * 1000).toISOString();
}
