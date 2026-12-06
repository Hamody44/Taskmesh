import { afterEach, describe, expect, it, vi } from "vitest";
import type { NextFunction, Request, Response } from "express";
import { currentOwnerOpenId, requireApiAuthentication } from "./apiAuth";
import { sdk, type AuthenticatedUser } from "./sdk";

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllEnvs();
});

function mockRequest(method: string, origin?: string, forwardedHost?: string, forwardedProto?: string) {
  return {
    method,
    get: (name: string) => {
      const header = name.toLowerCase();
      if (header === "origin") return origin;
      if (header === "host") return "taskmesh.example";
      if (header === "x-forwarded-host") return forwardedHost;
      if (header === "x-forwarded-proto") return forwardedProto;
      return undefined;
    },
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

  it("accepts a published request when the proxy forwards the public host and protocol", async () => {
    vi.stubEnv("NODE_ENV", "production");
    vi.spyOn(sdk, "authenticateRequest").mockRejectedValue(new Error("invalid session"));
    const res = mockResponse();
    const next = vi.fn() as NextFunction;

    await requireApiAuthentication(
      mockRequest("PUT", "https://taskmesh.manus.space", "taskmesh.manus.space", "https"),
      res,
      next,
    );

    expect(res.status).toHaveBeenCalledWith(401);
    expect(res.status).not.toHaveBeenCalledWith(403);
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
