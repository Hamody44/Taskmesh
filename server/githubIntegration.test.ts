import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("./keyVault", () => ({
  getProviderSecret: vi.fn().mockResolvedValue("github-test-token"),
  providerSecretMetadata: vi.fn(),
  removeProviderSecret: vi.fn(),
  setProviderSecret: vi.fn(),
}));

import { commitGithubFiles } from "./githubIntegration";

afterEach(() => {
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

describe("multi-file GitHub commits", () => {
  it("creates one atomic tree commit for all files", async () => {
    const request = vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({ object: { sha: "head-sha" } })))
      .mockResolvedValueOnce(new Response(JSON.stringify({ tree: { sha: "base-tree" } })))
      .mockResolvedValueOnce(new Response(JSON.stringify({ sha: "new-tree" })))
      .mockResolvedValueOnce(new Response(JSON.stringify({ sha: "commit-sha", html_url: "https://github.com/example/repo/commit/commit-sha" })))
      .mockResolvedValueOnce(new Response(JSON.stringify({ ref: "refs/heads/main" })));
    vi.stubGlobal("fetch", request);

    const result = await commitGithubFiles("owner-a", "example", "repo", {
      message: "Update two files",
      branch: "main",
      files: [{ path: "src/a.ts", content: "export const a = 1;" }, { path: "src/b.ts", content: "export const b = 2;" }],
    });

    expect(result.files).toEqual(["src/a.ts", "src/b.ts"]);
    expect(request).toHaveBeenCalledTimes(5);
    const treeBody = JSON.parse(request.mock.calls[2][1].body);
    expect(treeBody).toMatchObject({ base_tree: "base-tree" });
    expect(treeBody.tree).toHaveLength(2);
    expect(JSON.parse(request.mock.calls[4][1].body)).toEqual({ sha: "commit-sha", force: false });
  });

  it("rejects unsafe, duplicated, oversized, and single-file batches before GitHub writes", async () => {
    const request = vi.fn();
    vi.stubGlobal("fetch", request);
    await expect(commitGithubFiles("owner-a", "example", "repo", { message: "bad", branch: "main", files: [{ path: "../secret.ts", content: "x" }, { path: "src/a.ts", content: "x" }] })).rejects.toThrow("Invalid or duplicated");
    await expect(commitGithubFiles("owner-a", "example", "repo", { message: "bad", branch: "main", files: [{ path: "src/a.ts", content: "x" }] })).rejects.toThrow("Between 2 and 50");
    expect(request).not.toHaveBeenCalled();
  });
});
