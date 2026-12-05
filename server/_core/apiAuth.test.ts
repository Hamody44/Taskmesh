import { afterEach, describe, expect, it, vi } from "vitest";
import type { NextFunction, Request, Response } from "express";
import { currentOwnerOpenId, requireApiAuthentication } from "./apiAuth";
import { sdk, type AuthenticatedUser } from "./sdk";

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllEnvs();
});

function mockRequest(method: string, origin?: string) {
  return {
    method,
    get: (name: string) => name.toLowerCase() === "origin" ? origin : name.toLowerCase() === "host" ? "taskmesh.example" : undefined,
  } as unknown as Request;
}

function mockResponse() {
  const res = {
    locals: {} as Record<string, unknown>,
    status: vi.fn(),
    json: vi.fn(),
  };
  res.status.mockReturnValue(res);
  return res as unknown as Response & { status: ReturnType<typeof vi.fn>; json: ReturnType<typeof vi.fn> };
}

describe("REST API authentication middleware", () => {
  it("rejects a cross-origin write before authenticating", async () => {
    const authenticate = vi.spyOn(sdk, "authenticateRequest");
    const res = mockResponse();
    const next = vi.fn() as NextFunction;

    await requireApiAuthentication(mockRequest("POST", "https://attacker.example"), res, next);

    expect(res.status).toHaveBeenCalledWith(403);
    expect(authenticate).not.toHaveBeenCalled();
    expect(next).not.toHaveBeenCalled();
  });

  it("returns 401 when a same-origin request has no valid session", async () => {
    vi.spyOn(sdk, "authenticateRequest").mockRejectedValue(new Error("invalid session"));
    const res = mockResponse();
    const next = vi.fn() as NextFunction;

    await requireApiAuthentication(mockRequest("POST", "https://taskmesh.example"), res, next);

    expect(res.status).toHaveBeenCalledWith(401);
    expect(next).not.toHaveBeenCalled();
  });

  it("attaches only the authenticated account identity for route ownership", async () => {
    vi.spyOn(sdk, "authenticateRequest").mockResolvedValue({ openId: "account-a" } as AuthenticatedUser);
    const res = mockResponse();
    const next = vi.fn() as NextFunction;

    await requireApiAuthentication(mockRequest("GET"), res, next);

    expect(next).toHaveBeenCalledOnce();
    expect(currentOwnerOpenId(res)).toBe("account-a");
  });
});
