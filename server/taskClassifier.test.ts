import { describe, expect, it, vi } from "vitest";
import { classifyTask, selectRoutingPriority, type TaskType } from "./taskClassifier";

describe("deterministic task classification", () => {
  it.each([
    ["coding", "Implement a TypeScript function and API endpoint"],
    ["research", "Research this topic and provide sources and citations"],
    ["writing", "Draft and rewrite an email article"],
    ["data-analysis", "Analyze this CSV dataset with statistics"],
    ["debugging", "Debug this stack trace and fix the error"],
    ["translation", "Translate this paragraph into Arabic"],
  ] as const)("classifies %s", (expected, prompt) => {
    expect(classifyTask(prompt).taskType).toBe(expected);
  });

  it("falls back to general with low confidence for ambiguous text", () => {
    const result = classifyTask("Please help me with this.");
    expect(result.taskType).toBe("general");
    expect(result.confidence).toBeLessThan(0.65);
    expect(result.routingPriority).toBe("balanced");
  });

  it("allows a manual override without including the prompt in the reason", () => {
    const secretPrompt = "Translate this private customer record: 4111-1111-1111-1111";
    const result = classifyTask(secretPrompt, "writing");
    expect(result.taskType).toBe("writing");
    expect(result.overridden).toBe(true);
    expect(result.confidence).toBe(1);
    expect(result.reason).not.toContain(secretPrompt);
  });

  it.each([
    ["coding", "quality"],
    ["research", "quality"],
    ["writing", "balanced"],
    ["data-analysis", "quality"],
    ["debugging", "quality"],
    ["translation", "speed"],
    ["general", "balanced"],
  ] as const)("maps %s to the expected routing priority", (taskType, priority) => {
    const prompt = taskType === "general" ? "something" : `A ${taskType} task`;
    expect(classifyTask(prompt, taskType as TaskType).routingPriority).toBe(priority);
  });

  it("is pure and does not call a real provider", () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch");
    classifyTask("Research sources for a report");
    expect(fetchSpy).not.toHaveBeenCalled();
    fetchSpy.mockRestore();
  });

  it("keeps explicit routing priorities, including balanced, above automatic classification", () => {
    const classification = classifyTask("Translate this report", "translation");
    expect(selectRoutingPriority("auto", classification)).toBe("speed");
    expect(selectRoutingPriority("balanced", classification)).toBe("balanced");
    expect(selectRoutingPriority("quota", classification)).toBe("quota");
  });
});
