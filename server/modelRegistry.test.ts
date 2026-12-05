import { describe, expect, it } from "vitest";
import { classifyModel, getRoutingProfile, isVerifiedFreeModel, quotaRoutingScore, routingScore } from "./modelRegistry";

const verifiedAt = Date.parse("2026-12-05T12:00:00.000Z");

describe("source-backed model availability", () => {
  it("accepts only exact Gemini IDs in the current official Free Tier registry", () => {
    expect(isVerifiedFreeModel("gemini", {}, "gemini-3.8-flash", verifiedAt)).toBe(true);
    expect(isVerifiedFreeModel("gemini", {}, "gemini-2.5-flash", verifiedAt)).toBe(false);
    expect(isVerifiedFreeModel("gemini", {}, "gemini-new-flash-free", verifiedAt)).toBe(false);
  });

  it("accepts only exact Groq IDs documented in the Free Plan limits", () => {
    expect(isVerifiedFreeModel("groq", {}, "openai/gpt-oss-20b", verifiedAt)).toBe(true);
    expect(isVerifiedFreeModel("groq", {}, "meta-llama/llama-3.3-70b-versatile", verifiedAt)).toBe(false);
  });

  it("requires OpenRouter free variant and explicit zero input/output pricing", () => {
    expect(isVerifiedFreeModel("openrouter", { pricing: { prompt: "0", completion: "0" } }, "vendor/model:free", verifiedAt)).toBe(true);
    expect(isVerifiedFreeModel("openrouter", { pricing: { prompt: "0", completion: "0.000001" } }, "vendor/model:free", verifiedAt)).toBe(false);
    expect(isVerifiedFreeModel("openrouter", { pricing: { prompt: "-1", completion: "-1" } }, "openrouter/auto", verifiedAt)).toBe(false);
    expect(isVerifiedFreeModel("openrouter", { pricing: { prompt: "0", completion: "0" } }, "vendor/model", verifiedAt)).toBe(false);
  });

  it("fails closed for providers without a verified free chat API and retired GitHub Models", () => {
    expect(classifyModel("openai", {}, "gpt-4o-mini", verifiedAt)).toBe("paid-api");
    expect(classifyModel("mistral", {}, "mistral-small-latest", verifiedAt)).toBe("paid-api");
    expect(classifyModel("github", { isFree: true }, "meta/llama", verifiedAt)).toBe("retired");
  });

  it("expires curated free policies when the review window passes", () => {
    const afterExpiry = Date.parse("2027-01-10T12:00:00.000Z");
    expect(isVerifiedFreeModel("gemini", {}, "gemini-3.8-flash", afterExpiry)).toBe(false);
    expect(classifyModel("gemini", {}, "gemini-3.8-flash", afterExpiry)).toBe("unknown");
  });
});

describe("routing preference profiles", () => {
  it("provides explainable, advisory ranks for curated models", () => {
    expect(getRoutingProfile("openai/gpt-oss-20b:free")?.speed).toBe(5);
    expect(routingScore("gemini-4-hydrogen", "quality")).toBe(5);
    expect(routingScore("unlisted/model:free", "speed")).toBe(0);
  });

  it("prefers positive observed quota and ranks known-zero quota below unknown local estimates", () => {
    expect(quotaRoutingScore(10, 500)).toBeGreaterThan(quotaRoutingScore(null, 0));
    expect(quotaRoutingScore(null, 0)).toBeGreaterThan(quotaRoutingScore(0, 0));
    expect(quotaRoutingScore(0, 10)).toBeGreaterThan(quotaRoutingScore(0, 20));
  });
});
