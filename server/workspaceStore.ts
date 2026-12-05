import { and, asc, eq } from "drizzle-orm";
import { randomUUID } from "node:crypto";
import { users, workspaceMembers, workspaces, type WorkspaceRole } from "../drizzle/schema";
import { getDb } from "./db";
import { hasWorkspacePermission, mayManageMember, requireWorkspacePermission, WorkspaceAccessError } from "./workspaceAuthorization";
import { personalWorkspaceId, type WorkspaceDataScope } from "./workspaceIdentity";

export type WorkspaceSummary = {
  id: string;
  name: string;
  role: WorkspaceRole;
  ownerOpenId: string;
  createdAt: string;
};

async function requireDb() {
  const db = await getDb();
  if (!db) throw new WorkspaceAccessError("قاعدة البيانات غير متاحة لمساحات العمل.", 503);
  return db;
}

/** Idempotently creates the isolated personal workspace for every authenticated account. */
export async function ensurePersonalWorkspace(openId: string): Promise<void> {
  const db = await requireDb();
  const id = personalWorkspaceId(openId);
  await db.insert(workspaces).values({ id, ownerOpenId: openId, name: "Personal workspace" })
    .onDuplicateKeyUpdate({ set: { ownerOpenId: openId } });
  await db.insert(workspaceMembers).values({ workspaceId: id, openId, role: "owner", invitedBy: openId })
    .onDuplicateKeyUpdate({ set: { invitedBy: openId } });
}

export async function listWorkspaces(openId: string): Promise<WorkspaceSummary[]> {
  const db = await requireDb();
  const rows = await db.select({ id: workspaces.id, name: workspaces.name, ownerOpenId: workspaces.ownerOpenId, createdAt: workspaces.createdAt, role: workspaceMembers.role })
    .from(workspaceMembers)
    .innerJoin(workspaces, eq(workspaces.id, workspaceMembers.workspaceId))
    .where(eq(workspaceMembers.openId, openId))
    .orderBy(asc(workspaces.createdAt));
  return rows.map((row) => ({ ...row, createdAt: row.createdAt.toISOString() }));
}

export async function createWorkspace(openId: string, rawName: unknown): Promise<WorkspaceSummary> {
  const name = typeof rawName === "string" ? rawName.trim().slice(0, 255) : "";
  if (!name) throw new WorkspaceAccessError("أدخل اسمًا لمساحة العمل.", 400);
  const db = await requireDb();
  const id = `ws_${randomUUID().replace(/-/g, "")}`;
  const createdAt = new Date();
  await db.transaction(async (tx) => {
    await tx.insert(workspaces).values({ id, ownerOpenId: openId, name, createdAt, updatedAt: createdAt });
    await tx.insert(workspaceMembers).values({ workspaceId: id, openId, role: "owner", invitedBy: openId, createdAt });
  });
  return { id, name, role: "owner", ownerOpenId: openId, createdAt: createdAt.toISOString() };
}

export async function getWorkspaceScope(openId: string, requestedWorkspaceId?: string | null): Promise<WorkspaceDataScope> {
  const db = await requireDb();
  const effectiveWorkspaceId = requestedWorkspaceId || personalWorkspaceId(openId);
  const rows = await db.select({ id: workspaces.id, ownerOpenId: workspaces.ownerOpenId, role: workspaceMembers.role })
    .from(workspaceMembers)
    .innerJoin(workspaces, eq(workspaces.id, workspaceMembers.workspaceId))
    .where(and(eq(workspaceMembers.openId, openId), eq(workspaceMembers.workspaceId, effectiveWorkspaceId)))
    .limit(1);
  const row = rows[0];
  if (!row) throw new WorkspaceAccessError("لا تملك عضوية في مساحة العمل المطلوبة.", 403);
  return { workspaceId: row.id, ownerOpenId: openId, keyOwnerOpenId: row.ownerOpenId, role: row.role };
}

async function authorizeMember(openId: string, workspaceId: string, permission: "members:read" | "members:manage") {
  const db = await requireDb();
  const rows = await db.select({ role: workspaceMembers.role })
    .from(workspaceMembers)
    .where(and(eq(workspaceMembers.workspaceId, workspaceId), eq(workspaceMembers.openId, openId)))
    .limit(1);
  if (!rows[0]) throw new WorkspaceAccessError("لا تملك عضوية في مساحة العمل المطلوبة.", 403);
  requireWorkspacePermission(rows[0].role, permission);
  return { db, role: rows[0].role };
}

export async function listWorkspaceMembers(actorOpenId: string, workspaceId: string) {
  const { db } = await authorizeMember(actorOpenId, workspaceId, "members:read");
  const rows = await db.select({ openId: workspaceMembers.openId, role: workspaceMembers.role, invitedBy: workspaceMembers.invitedBy, joinedAt: workspaceMembers.createdAt, name: users.name, email: users.email })
    .from(workspaceMembers)
    .leftJoin(users, eq(users.openId, workspaceMembers.openId))
    .where(eq(workspaceMembers.workspaceId, workspaceId))
    .orderBy(asc(workspaceMembers.createdAt));
  return rows.map((row) => ({ ...row, joinedAt: row.joinedAt.toISOString() }));
}

function validateManageTarget(actorRole: WorkspaceRole, targetRole: WorkspaceRole, nextRole?: WorkspaceRole) {
  if (!mayManageMember(actorRole, targetRole, nextRole)) {
    throw new WorkspaceAccessError("لا تملك صلاحية تغيير دور هذا العضو أو إزالته.");
  }
}

export async function inviteWorkspaceMember(actorOpenId: string, workspaceId: string, inviteeOpenId: unknown, role: unknown) {
  const targetOpenId = typeof inviteeOpenId === "string" ? inviteeOpenId.trim() : "";
  if (!targetOpenId || targetOpenId.length > 64) throw new WorkspaceAccessError("أدخل openId صالحًا للعضو.", 400);
  if (targetOpenId === actorOpenId) throw new WorkspaceAccessError("أنت عضو بالفعل في مساحة العمل.", 409);
  if (role !== "admin" && role !== "member" && role !== "viewer") throw new WorkspaceAccessError("الدور المطلوب غير صالح.", 400);
  const { db, role: actorRole } = await authorizeMember(actorOpenId, workspaceId, "members:manage");
  if (!mayManageMember(actorRole, "member", role)) throw new WorkspaceAccessError("يمكن للمسؤول دعوة أعضاء أو مشاهدين فقط.");
  const invitee = await db.select({ openId: users.openId }).from(users).where(eq(users.openId, targetOpenId)).limit(1);
  if (!invitee[0]) throw new WorkspaceAccessError("لم يتم العثور على حساب Manus بهذا openId.", 404);
  const existing = await db.select({ openId: workspaceMembers.openId }).from(workspaceMembers)
    .where(and(eq(workspaceMembers.workspaceId, workspaceId), eq(workspaceMembers.openId, targetOpenId))).limit(1);
  if (existing[0]) throw new WorkspaceAccessError("هذا الحساب عضو بالفعل في مساحة العمل.", 409);
  await db.insert(workspaceMembers).values({ workspaceId, openId: targetOpenId, role, invitedBy: actorOpenId });
  return { invited: true, openId: targetOpenId, role };
}

export async function changeWorkspaceMemberRole(actorOpenId: string, workspaceId: string, targetOpenId: string, nextRole: unknown) {
  if (nextRole !== "admin" && nextRole !== "member" && nextRole !== "viewer") throw new WorkspaceAccessError("الدور المطلوب غير صالح.", 400);
  const { db, role: actorRole } = await authorizeMember(actorOpenId, workspaceId, "members:manage");
  const targetRows = await db.select({ role: workspaceMembers.role }).from(workspaceMembers)
    .where(and(eq(workspaceMembers.workspaceId, workspaceId), eq(workspaceMembers.openId, targetOpenId))).limit(1);
  const target = targetRows[0];
  if (!target) throw new WorkspaceAccessError("العضو غير موجود في مساحة العمل.", 404);
  validateManageTarget(actorRole, target.role, nextRole);
  await db.update(workspaceMembers).set({ role: nextRole }).where(and(eq(workspaceMembers.workspaceId, workspaceId), eq(workspaceMembers.openId, targetOpenId)));
  return { updated: true, openId: targetOpenId, role: nextRole };
}

export async function removeWorkspaceMember(actorOpenId: string, workspaceId: string, targetOpenId: string) {
  const { db, role: actorRole } = await authorizeMember(actorOpenId, workspaceId, "members:manage");
  const targetRows = await db.select({ role: workspaceMembers.role }).from(workspaceMembers)
    .where(and(eq(workspaceMembers.workspaceId, workspaceId), eq(workspaceMembers.openId, targetOpenId))).limit(1);
  const target = targetRows[0];
  if (!target) throw new WorkspaceAccessError("العضو غير موجود في مساحة العمل.", 404);
  validateManageTarget(actorRole, target.role);
  await db.delete(workspaceMembers).where(and(eq(workspaceMembers.workspaceId, workspaceId), eq(workspaceMembers.openId, targetOpenId)));
  return { removed: true };
}

export function canManageMembers(role: WorkspaceRole) {
  return hasWorkspacePermission(role, "members:manage");
}
