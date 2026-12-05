import { createHash } from "node:crypto";
import type { WorkspaceRole } from "../drizzle/schema";

export type WorkspaceDataScope = {
  workspaceId: string;
  ownerOpenId: string;
  keyOwnerOpenId: string;
  role?: WorkspaceRole;
};

export type WorkspaceScopeInput = string | Pick<WorkspaceDataScope, "workspaceId" | "ownerOpenId"> & Partial<Pick<WorkspaceDataScope, "keyOwnerOpenId" | "role">>;

export function personalWorkspaceId(openId: string) {
  return `personal_${createHash("sha256").update(openId).digest("hex").slice(0, 55)}`;
}

export function resolveWorkspaceDataScope(input: WorkspaceScopeInput): WorkspaceDataScope {
  if (typeof input === "string") {
    return { workspaceId: personalWorkspaceId(input), ownerOpenId: input, keyOwnerOpenId: input };
  }
  return {
    workspaceId: input.workspaceId,
    ownerOpenId: input.ownerOpenId,
    keyOwnerOpenId: input.keyOwnerOpenId ?? input.ownerOpenId,
    role: input.role,
  };
}
