import type { WorkspaceRole } from "../drizzle/schema";

export type WorkspacePermission =
  | "members:read"
  | "members:manage"
  | "providers:read"
  | "providers:manage"
  | "usage:read"
  | "conversations:read"
  | "conversations:write"
  | "execution:run"
  | "github:read"
  | "github:write";

const permissions: Record<WorkspaceRole, ReadonlySet<WorkspacePermission>> = {
  owner: new Set(["members:read", "members:manage", "providers:read", "providers:manage", "usage:read", "conversations:read", "conversations:write", "execution:run", "github:read", "github:write"]),
  admin: new Set(["members:read", "members:manage", "providers:read", "providers:manage", "usage:read", "conversations:read", "conversations:write", "execution:run", "github:read", "github:write"]),
  member: new Set(["members:read", "providers:read", "usage:read", "conversations:read", "conversations:write", "execution:run", "github:read"]),
  viewer: new Set(["members:read", "usage:read", "conversations:read"]),
};

export class WorkspaceAccessError extends Error {
  constructor(message: string, public readonly status: number = 403) {
    super(message);
    this.name = "WorkspaceAccessError";
  }
}

export function hasWorkspacePermission(role: WorkspaceRole, permission: WorkspacePermission): boolean {
  return permissions[role]?.has(permission) ?? false;
}

export function requireWorkspacePermission(role: WorkspaceRole, permission: WorkspacePermission): void {
  if (!hasWorkspacePermission(role, permission)) {
    throw new WorkspaceAccessError(`صلاحية ${permission} غير متاحة لدور ${role}.`);
  }
}

export function isWorkspaceMemberOf(memberships: ReadonlyArray<{ workspaceId: string; openId: string }>, workspaceId: string, openId: string): boolean {
  return memberships.some((membership) => membership.workspaceId === workspaceId && membership.openId === openId);
}

/** Defense-in-depth predicate used before aggregating owner/workspace-scoped records. */
export function isRecordInScope(record: { workspaceId: string; ownerOpenId: string }, scope: { workspaceId: string; ownerOpenId: string }): boolean {
  return Boolean(scope.workspaceId?.trim()) && record.ownerOpenId === scope.ownerOpenId && record.workspaceId === scope.workspaceId;
}

export function mayManageMember(actorRole: WorkspaceRole, targetRole: WorkspaceRole, nextRole?: WorkspaceRole): boolean {
  if (targetRole === "owner") return false;
  if (actorRole === "owner") return nextRole !== "owner";
  if (actorRole !== "admin" || targetRole === "admin") return false;
  return nextRole === undefined || nextRole === "member" || nextRole === "viewer";
}
