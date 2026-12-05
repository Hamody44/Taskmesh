import { describe, expect, it } from "vitest";
import { hasWorkspacePermission, isRecordInScope, isWorkspaceMemberOf, mayManageMember } from "./workspaceAuthorization";
import { filterChatSessionsByScope } from "./chatStore";

describe("workspace role permissions", () => {
  const permissions = ["members:read", "members:manage", "providers:read", "providers:manage", "usage:read", "conversations:read", "conversations:write", "execution:run", "github:read", "github:write"] as const;

  it.each([
    ["owner", permissions],
    ["admin", permissions],
    ["member", ["members:read", "providers:read", "usage:read", "conversations:read", "conversations:write", "execution:run", "github:read"]],
    ["viewer", ["members:read", "usage:read", "conversations:read"]],
  ] as const)("applies only the documented permissions to %s", (role, allowed) => {
    for (const permission of permissions) expect(hasWorkspacePermission(role, permission)).toBe((allowed as readonly string[]).includes(permission));
  });

  it("prevents viewers from changing keys, GitHub settings, conversations, or running work", () => {
    expect(hasWorkspacePermission("viewer", "providers:manage")).toBe(false);
    expect(hasWorkspacePermission("viewer", "github:write")).toBe(false);
    expect(hasWorkspacePermission("viewer", "conversations:write")).toBe(false);
    expect(hasWorkspacePermission("viewer", "execution:run")).toBe(false);
  });

  it("does not allow an actor's membership in one workspace to authorize another", () => {
    const memberships = [{ workspaceId: "ws-a", openId: "member-a" }, { workspaceId: "ws-b", openId: "member-b" }];
    expect(isWorkspaceMemberOf(memberships, "ws-a", "member-a")).toBe(true);
    expect(isWorkspaceMemberOf(memberships, "ws-b", "member-a")).toBe(false);
    expect(isWorkspaceMemberOf(memberships, "ws-a", "member-b")).toBe(false);
  });

  it("prevents cross-workspace and cross-owner data from entering summaries", () => {
    const scope = { workspaceId: "ws-a", ownerOpenId: "owner-a" };
    expect(isRecordInScope({ workspaceId: "ws-a", ownerOpenId: "owner-a" }, scope)).toBe(true);
    expect(isRecordInScope({ workspaceId: "ws-b", ownerOpenId: "owner-a" }, scope)).toBe(false);
    expect(isRecordInScope({ workspaceId: "ws-a", ownerOpenId: "owner-b" }, scope)).toBe(false);
  });

  it("does not return conversations belonging to another owner or workspace", () => {
    const sessions = [
      { workspaceId: "ws-a", ownerOpenId: "owner-a", id: "session-a" },
      { workspaceId: "ws-b", ownerOpenId: "owner-a", id: "session-b" },
      { workspaceId: "ws-a", ownerOpenId: "owner-b", id: "session-c" },
    ];
    expect(filterChatSessionsByScope(sessions, { workspaceId: "ws-a", ownerOpenId: "owner-a" }).map((item) => item.id)).toEqual(["session-a"]);
  });

  it("prevents admins from assigning elevated roles and all roles from removing owners", () => {
    expect(mayManageMember("admin", "member", "viewer")).toBe(true);
    expect(mayManageMember("admin", "member", "admin")).toBe(false);
    expect(mayManageMember("admin", "admin", "member")).toBe(false);
    expect(mayManageMember("owner", "owner", "member")).toBe(false);
  });
});
