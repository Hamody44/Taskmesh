import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("./keyVault", () => ({
  getProviderSecret: vi.fn().mockResolvedValue(null),
  isProviderSecretDisabled: vi.fn().mockResolvedValue(false),
  providerSecretMetadata: vi.fn().mockResolvedValue({}),
  removeProviderSecret: vi.fn(),
  setProviderSecret: vi.fn(),
}));

import {
  classifyProviderError,
  executeWithFallback,
  getProviderCooldown,
  orderFallbackCandidates,
  resetProviderCooldowns,
  summarizeUsageEvents,
} from "./providerAdapters";

afterEach(() => {
  resetProviderCooldowns();
  vi.unstubAllEnvs();
  vi.restoreAllMocks();
});

const candidates = [
  {
    providerId: "gemini",
    model: "slow-quality",
    qualityRank: 5,
    speedRank: 1,
    remainingRequests: 2,
    usedRequests: 1,
  },
  {
    providerId: "groq",
    model: "fast",
    qualityRank: 2,
    speedRank: 5,
    remainingRequests: 20,
    usedRequests: 4,
  },
  {
    providerId: "openrouter",
    model: "balanced",
    qualityRank: 4,
    speedRank: 4,
    remainingRequests: null,
    usedRequests: 0,
  },
];

describe("fallback routing policy", () => {
  it.each([
    ["quality", "slow-quality"],
    ["speed", "fast"],
    ["quota", "fast"],
    ["balanced", "balanced"],
  ] as const)("orders candidates by %s priority", (priority, firstModel) => {
    expect(orderFallbackCandidates(candidates, priority)[0].model).toBe(
      firstModel
    );
  });

  it("does not mix usage events from another owner or workspace", () => {
    const now = Date.parse("2026-12-05T00:00:00.000Z");
    const summary = summarizeUsageEvents("user-a", [
      { ownerOpenId: "user-a", workspaceId: "workspace-a", providerId: "gemini", model: "m1", requests: 2, tokens: 30, createdAt: new Date(now) },
      { ownerOpenId: "user-a", workspaceId: "workspace-b", providerId: "gemini", model: "m1", requests: 9, tokens: 900, createdAt: new Date(now) },
      { ownerOpenId: "user-b", workspaceId: "workspace-a", providerId: "gemini", model: "m1", requests: 7, tokens: 700, createdAt: new Date(now) },
    ], 30, now, "workspace-a");
    expect(summary.total).toEqual({ requests: 2, tokens: 30 });
    expect(summary.byProvider).toEqual([{ providerId: "gemini", requests: 2, tokens: 30 }]);
  });

  it("fails closed when the workspace scope is missing", () => {
    const now = Date.parse("2026-12-05T00:00:00.000Z");
    const events = [{ ownerOpenId: "user-a", workspaceId: "workspace-a", providerId: "gemini", model: "m1", requests: 2, tokens: 30, createdAt: new Date(now) }];
    expect(() => summarizeUsageEvents("user-a", events, 30, now, undefined as unknown as string)).toThrow("workspaceId is required");
  });
});

describe("provider error policy and cooldown scope", () => {
  it("classifies retryable provider failures but not auth failures or cancellation", () => {
    expect(
      classifyProviderError(
        Object.assign(new Error("rate limited"), { status: 429 })
      )
    ).toBe("retryable-rate-limit");
    expect(
      classifyProviderError(
        Object.assign(new Error("upstream"), { status: 503 })
      )
    ).toBe("retryable-server");
    expect(classifyProviderError(new Error("request timeout"))).toBe(
      "retryable-timeout"
    );
    expect(
      classifyProviderError(
        Object.assign(new Error("invalid api key"), { status: 401 })
      )
    ).toBe("non-retryable");
    expect(
      classifyProviderError(
        Object.assign(new Error("aborted"), { name: "AbortError" })
      )
    ).toBe("cancelled");
  });

  it("starts a rate-limit cooldown, expires it, and keeps owners isolated", async () => {
    vi.stubEnv("TASKMESH_GOOGLE_GEMINI_API_KEY", "test-key");
    for (const key of [
      "TASKMESH_OPENAI_API_KEY",
      "TASKMESH_GROQ_API_KEY",
      "TASKMESH_MISTRAL_API_KEY",
      "TASKMESH_OPENROUTER_API_KEY",
    ])
      vi.stubEnv(key, "");
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            models: [
              {
                name: "models/gemini-3.8-flash",
                supportedGenerationMethods: ["generateContent"],
              },
            ],
          }),
          { status: 200 }
        )
      )
      .mockResolvedValueOnce(new Response("rate limited", { status: 429 }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(
      executeWithFallback("owner-a", "gemini", "gemini-3.8-flash", "hello")
    ).rejects.toThrow("429");
    const cooldown = getProviderCooldown(
      "owner-a",
      "gemini",
      "gemini-3.8-flash"
    );
    expect(cooldown).not.toBeNull();
    expect(
      getProviderCooldown("owner-b", "gemini", "gemini-3.8-flash")
    ).toBeNull();
    expect(
      getProviderCooldown(
        "owner-a",
        "gemini",
        "gemini-3.8-flash",
        Date.parse(cooldown!.until) + 1
      )
    ).toBeNull();
  });
});

describe("request cancellation", () => {
  it("passes cancellation to the in-flight provider and does not start fallback", async () => {
    vi.stubEnv("TASKMESH_GOOGLE_GEMINI_API_KEY", "test-key");
    for (const key of [
      "TASKMESH_OPENAI_API_KEY",
      "TASKMESH_GROQ_API_KEY",
      "TASKMESH_MISTRAL_API_KEY",
      "TASKMESH_OPENROUTER_API_KEY",
    ])
      vi.stubEnv(key, "");
    const controller = new AbortController();
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            models: [
              {
                name: "models/gemini-3.8-flash",
                supportedGenerationMethods: ["generateContent"],
              },
            ],
          }),
          { status: 200 }
        )
      )
      .mockImplementationOnce(async (_url: string, init?: RequestInit) => {
        expect(init?.signal).toBeDefined();
        controller.abort();
        throw new DOMException("The operation was aborted", "AbortError");
      });
    vi.stubGlobal("fetch", fetchMock);

    await expect(
      executeWithFallback(
        "owner-a",
        "gemini",
        "gemini-3.8-flash",
        "hello",
        "",
        "balanced",
        controller.signal
      )
    ).rejects.toMatchObject({ name: "AbortError" });
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});

describe("usage summary", () => {
  it("aggregates only the requested owner and exposes no fake cost", () => {
    const now = Date.parse("2026-12-05T12:00:00.000Z");
    const summary = summarizeUsageEvents("owner-a", [
      { ownerOpenId: "owner-a", workspaceId: "workspace-a", providerId: "gemini", model: "flash", requests: 2, tokens: 120, createdAt: new Date("2026-12-05T10:00:00Z") },
      { ownerOpenId: "owner-a", workspaceId: "workspace-a", providerId: "gemini", model: "flash", requests: 1, tokens: 30, createdAt: new Date("2026-12-04T10:00:00Z") },
      { ownerOpenId: "owner-b", workspaceId: "workspace-a", providerId: "openai", model: "gpt", requests: 99, tokens: 9999, createdAt: new Date("2026-12-05T10:00:00Z") },
    ], 7, now, "workspace-a");
    expect(summary.total).toEqual({ requests: 3, tokens: 150 });
    expect(summary.byProvider).toEqual([{ providerId: "gemini", requests: 3, tokens: 150 }]);
    expect(summary.timeseries).toHaveLength(2);
    expect(summary.pricing.status).toBe("unavailable");
  });
});
