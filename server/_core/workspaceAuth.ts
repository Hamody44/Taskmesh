import type { NextFunction, Request, Response } from "express";
import { WorkspaceAccessError, requireWorkspacePermission as assertPermission, type WorkspacePermission } from "../workspaceAuthorization";
import { getWorkspaceScope } from "../workspaceStore";
import type { WorkspaceDataScope } from "../workspaceIdentity";
import type { WorkspaceRole } from "../../drizzle/schema";
import { currentOwnerOpenId } from "./apiAuth";

export async function requireWorkspaceContext(req: Request, res: Response, next: NextFunction): Promise<void> {
  try {
    const requestedId = req.get("x-workspace-id")?.trim();
    if (requestedId && (requestedId.length > 64 || !/^[A-Za-z0-9_-]+$/.test(requestedId))) {
      throw new WorkspaceAccessError("معرف مساحة العمل غير صالح.", 400);
    }
    res.locals.workspace = await getWorkspaceScope(currentOwnerOpenId(res), requestedId);
    next();
  } catch (error) {
    const status = (error as { status?: number }).status ?? 500;
    res.status(status).json({ error: error instanceof Error ? error.message : "تعذر التحقق من صلاحية مساحة العمل." });
  }
}

export function requireWorkspacePermission(permission: WorkspacePermission) {
  return (_req: Request, res: Response, next: NextFunction): void => {
    try {
      const scope = currentWorkspaceScope(res);
      assertPermission(scope.role, permission);
      next();
    } catch (error) {
      const status = (error as { status?: number }).status ?? 500;
      res.status(status).json({ error: error instanceof Error ? error.message : "لا تملك الصلاحية المطلوبة." });
    }
  };
}

export function workspaceRoutePermission(method: string, rawPath: string): WorkspacePermission | null {
  const path = rawPath.split("?")[0];
  const verb = method.toUpperCase();
  if (path === "/api/providers" && verb === "GET") return "providers:read";
  if (/^\/api\/providers\/[^/]+\/models$/.test(path) && verb === "GET") return "providers:read";
  if (/^\/api\/providers\/[^/]+\/validate$/.test(path) && verb === "POST") return "providers:read";
  if (/^\/api\/providers\/[^/]+\/key$/.test(path) && (verb === "PUT" || verb === "DELETE")) return "providers:manage";
  if ((path === "/api/usage" || path === "/api/usage/summary") && verb === "GET") return "usage:read";
  if (path === "/api/github/status" && verb === "GET") return "github:read";
  if (path === "/api/github/connection" && (verb === "PUT" || verb === "DELETE")) return "github:write";
  if (/^\/api\/github\/repos\/[^/]+\/[^/]+\/(file|files|context)$/.test(path) && verb === "GET") return "github:read";
  if (/^\/api\/github\/repos\/[^/]+\/[^/]+\/(commit|commit-many|pulls)$/.test(path) && verb === "POST") return "github:write";
  if (path === "/api/chat/sessions" && verb === "GET") return "conversations:read";
  if (/^\/api\/chat\/sessions\/[^/]+$/.test(path) && (verb === "PUT" || verb === "DELETE")) return "conversations:write";
  if (path === "/api/chat" && verb === "POST") return "execution:run";
  if (path === "/api/orchestrator/execute" && verb === "POST") return "execution:run";
  return null;
}

/** One central deny-by-default rule table protects every workspace REST endpoint. */
export function requireWorkspaceRoutePermission(req: Request, res: Response, next: NextFunction): void {
  try {
    const permission = workspaceRoutePermission(req.method, req.originalUrl);
    if (!permission) throw new WorkspaceAccessError("هذا المسار غير مسموح ضمن صلاحيات مساحة العمل.");
    assertPermission(currentWorkspaceScope(res).role, permission);
    next();
  } catch (error) {
    const status = (error as { status?: number }).status ?? 500;
    res.status(status).json({ error: error instanceof Error ? error.message : "لا تملك الصلاحية المطلوبة." });
  }
}

export function currentWorkspaceScope(res: Response): WorkspaceDataScope & { role: WorkspaceRole } {
  const scope = res.locals.workspace as WorkspaceDataScope | undefined;
  if (!scope || !scope.role) throw new WorkspaceAccessError("لم يتم التحقق من عضوية مساحة العمل.", 403);
  return { ...scope, role: scope.role as WorkspaceRole };
}
