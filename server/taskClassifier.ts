export const TASK_TYPES = [
  "coding",
  "research",
  "writing",
  "data-analysis",
  "debugging",
  "translation",
  "general",
] as const;

export type TaskType = (typeof TASK_TYPES)[number];
export type RoutingPriority = "balanced" | "quality" | "speed" | "quota";
export type TaskClassification = {
  taskType: TaskType;
  confidence: number;
  reason: string;
  routingPriority: RoutingPriority;
  routeCapabilities: readonly string[];
  overridden: boolean;
};

type TaskRule = {
  type: Exclude<TaskType, "general">;
  priority: RoutingPriority;
  capabilities: readonly string[];
  keywords: readonly string[];
};

const RULES: readonly TaskRule[] = [
  {
    type: "debugging",
    priority: "quality",
    capabilities: ["error-analysis", "step-by-step", "code-context"],
    keywords: ["debug", "debugging", "bug", "error", "stack trace", "fix", "broken", "عطل", "خطأ", "تصحيح", "إصلاح"],
  },
  {
    type: "data-analysis",
    priority: "quality",
    capabilities: ["structured-data", "calculations", "evidence"],
    keywords: ["data analysis", "analyze data", "dataset", "csv", "excel", "spreadsheet", "sql", "statistics", "تحليل البيانات", "بيانات", "إحصاء", "جدول"],
  },
  {
    type: "coding",
    priority: "quality",
    capabilities: ["code-generation", "technical-reasoning", "file-aware"],
    keywords: ["code", "coding", "program", "implement", "function", "api", "typescript", "javascript", "python", "write a script", "برمج", "كود", "دالة", "تنفيذ", "واجهة برمجة"],
  },
  {
    type: "research",
    priority: "quality",
    capabilities: ["source-synthesis", "fact-checking", "citations"],
    keywords: ["research", "sources", "cite", "citations", "compare studies", "investigate", "بحث", "مصادر", "مراجع", "دراسة", "تحقق"],
  },
  {
    type: "translation",
    priority: "speed",
    capabilities: ["language-preservation", "meaning-preservation"],
    keywords: ["translate", "translation", "localize", "in arabic", "in english", "ترجم", "ترجمة", "تعريب", "باللغة العربية", "بالإنجليزية"],
  },
  {
    type: "writing",
    priority: "balanced",
    capabilities: ["style-control", "structure", "editing"],
    keywords: ["write", "rewrite", "draft", "essay", "article", "email", "copy", "summarize", "اكتب", "صياغة", "مسودة", "مقال", "رسالة", "لخص", "تلخيص"],
  },
];

const VALID_OVERRIDES = new Set<TaskType>(TASK_TYPES);

function normalize(value: string) {
  return value.toLocaleLowerCase().replace(/[\u064B-\u065F\u0670]/g, " ").replace(/\s+/g, " ").trim();
}

function confidenceFor(score: number, totalMatches: number) {
  if (score === 0) return 0.2;
  return Math.min(0.98, 0.55 + Math.min(0.35, score * 0.12) + Math.min(0.08, Math.max(0, totalMatches - 1) * 0.04));
}

function generalClassification(reason: string, overridden = false): TaskClassification {
  return { taskType: "general", confidence: overridden ? 1 : 0.2, reason, routingPriority: "balanced", routeCapabilities: ["general-purpose", "safe-fallback"], overridden };
}

export function classifyTask(input: string, override?: TaskType | null): TaskClassification {
  const normalized = normalize(input);
  if (override && VALID_OVERRIDES.has(override)) {
    if (override === "general") return generalClassification("تم تجاوز التصنيف يدويًا إلى general.", true);
    const rule = RULES.find((candidate) => candidate.type === override)!;
    return { taskType: override, confidence: 1, reason: `تم اختيار ${override} يدويًا.`, routingPriority: rule.priority, routeCapabilities: rule.capabilities, overridden: true };
  }

  const ranked = RULES.map((rule) => {
    const matches = rule.keywords.filter((keyword) => normalized.includes(normalize(keyword)));
    return { rule, matches, score: matches.reduce((sum, keyword) => sum + (keyword.includes(" ") ? 2 : 1), 0) };
  }).sort((a, b) => b.score - a.score || RULES.indexOf(a.rule) - RULES.indexOf(b.rule));
  const best = ranked[0];
  const second = ranked[1];
  if (!best || best.score === 0 || (second && best.score === second.score)) {
    return generalClassification("لم تظهر إشارات كافية أو كان النص متداخلًا؛ تم استخدام general بأولوية متوازنة.");
  }
  const confidence = confidenceFor(best.score, best.matches.length);
  if (confidence < 0.65) return generalClassification("الثقة منخفضة؛ تم استخدام general بأولوية متوازنة.");
  return {
    taskType: best.rule.type,
    confidence,
    reason: `تطابقت إشارات تصنيفية مع ${best.rule.type} (${best.matches.length} إشارة).`,
    routingPriority: best.rule.priority,
    routeCapabilities: best.rule.capabilities,
    overridden: false,
  };
}

export function selectRoutingPriority(requested: RoutingPriority | "auto" | undefined, classification: TaskClassification): RoutingPriority {
  if (requested === "auto") return classification.routingPriority;
  if (requested === "balanced" || requested === "quality" || requested === "speed" || requested === "quota") return requested;
  return "balanced";
}
