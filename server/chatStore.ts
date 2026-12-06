import { and, desc, eq } from "drizzle-orm";
import { chatSessions, type ChatSession } from "../drizzle/schema";
import { getDb } from "./db";
import { personalWorkspaceId } from "./workspaceIdentity";
import { isRecordInScope } from "./workspaceAuthorization";

type StoredMessage = { id: string; role: "user" | "assistant"; content: string; provider?: string; model?: string; switched?: boolean; attempts?: Array<{ providerId: string; model: string; error: string }>; actualTokens?: number; status?: "loading" | "error"; taskType?: string; taskConfidence?: number; taskClassificationReason?: string; taskTypeOverridden?: boolean; branches?: Array<{ content: string; continuation: StoredMessage[] }>; activeBranch?: number; comparisonResults?: Array<{ providerId: string; provider?: string; model: string; content: string; actualTokens?: number; status?: "loading" | "error"; error?: string }> };
export type ChatSessionPayload = { id: string; title: string; pinned: boolean; createdAt: string; updatedAt: string; messages: StoredMessage[] };
const MAX_MESSAGES = 200;
const MAX_MESSAGE_CHARS = 50_000;

async function requireDb() {
  const db = await getDb();
  if (!db) throw new Error("Database is not available for chat history.");
  return db;
}

function parseMessages(value: string): StoredMessage[] {
  try {
    const parsed = JSON.parse(value);
    return Array.isArray(parsed) ? parsed.filter((item): item is StoredMessage => item && (item.role === "user" || item.role === "assistant") && typeof item.content === "string") : [];
  } catch { return []; }
}

function normalizeMessages(value: unknown, depth = 0): StoredMessage[] {
  if (!Array.isArray(value)) throw new Error("messages must be an array.");
  return value.slice(-MAX_MESSAGES).map((item, index) => {
    if (!item || (item.role !== "user" && item.role !== "assistant") || typeof item.content !== "string") {
      throw new Error(`messages[${index}] is invalid.`);
    }
    const message: StoredMessage = {
      id: typeof item.id === "string" ? item.id.slice(0, 128) : `message-${index}`,
      role: item.role,
      content: item.content.slice(0, MAX_MESSAGE_CHARS),
    };
    if (typeof item.provider === "string") message.provider = item.provider.slice(0, 128);
    if (typeof item.model === "string") message.model = item.model.slice(0, 255);
    if (item.switched === true) message.switched = true;
    if (typeof item.actualTokens === "number" && Number.isFinite(item.actualTokens) && item.actualTokens >= 0) message.actualTokens = Math.floor(item.actualTokens);
    if (item.status === "error") message.status = "error";
    if (typeof item.taskType === "string" && /^[a-z-]{1,32}$/.test(item.taskType)) message.taskType = item.taskType;
    if (typeof item.taskConfidence === "number" && Number.isFinite(item.taskConfidence) && item.taskConfidence >= 0 && item.taskConfidence <= 1) message.taskConfidence = item.taskConfidence;
    if (typeof item.taskClassificationReason === "string") message.taskClassificationReason = item.taskClassificationReason.slice(0, 300);
    if (item.taskTypeOverridden === true) message.taskTypeOverridden = true;
    if (Array.isArray(item.attempts)) {
      message.attempts = item.attempts.slice(0, 8).flatMap((attempt: unknown) => {
        if (!attempt || typeof attempt !== "object") return [];
        const candidate = attempt as Record<string, unknown>;
        if (typeof candidate.providerId !== "string" || typeof candidate.model !== "string" || typeof candidate.error !== "string") return [];
        return [{ providerId: candidate.providerId.slice(0, 64), model: candidate.model.slice(0, 255), error: candidate.error.slice(0, 500) }];
      });
    }
    if (depth < 4 && Array.isArray(item.branches)) {
      const normalizedBranches = item.branches.slice(0, 20).flatMap((branch: unknown) => {
        if (!branch || typeof branch !== "object") return [];
        const candidate = branch as Record<string, unknown>;
        if (typeof candidate.content !== "string" || !Array.isArray(candidate.continuation)) return [];
        return [{ content: candidate.content.slice(0, MAX_MESSAGE_CHARS), continuation: normalizeMessages(candidate.continuation, depth + 1) }];
      });
      message.branches = normalizedBranches;
      if (normalizedBranches.length && typeof item.activeBranch === "number" && Number.isInteger(item.activeBranch)) message.activeBranch = Math.min(Math.max(item.activeBranch, 0), normalizedBranches.length - 1);
    }
    if (Array.isArray(item.comparisonResults)) {
      message.comparisonResults = item.comparisonResults.slice(0, 2).flatMap((result: unknown) => {
        if (!result || typeof result !== "object") return [];
        const candidate = result as Record<string, unknown>;
        if (typeof candidate.providerId !== "string" || typeof candidate.model !== "string" || typeof candidate.content !== "string") return [];
        return [{ providerId: candidate.providerId.slice(0, 64), provider: typeof candidate.provider === "string" ? candidate.provider.slice(0, 128) : undefined, model: candidate.model.slice(0, 255), content: candidate.content.slice(0, MAX_MESSAGE_CHARS), actualTokens: typeof candidate.actualTokens === "number" && Number.isFinite(candidate.actualTokens) && candidate.actualTokens >= 0 ? Math.floor(candidate.actualTokens) : undefined, status: candidate.status === "loading" || candidate.status === "error" ? candidate.status : undefined, error: typeof candidate.error === "string" ? candidate.error.slice(0, 500) : undefined }];
      });
    }
    return message;
  });
}

function serialize(row: ChatSession): ChatSessionPayload {
  return { id: row.id, title: row.title, pinned: row.pinned, createdAt: row.createdAt.toISOString(), updatedAt: row.updatedAt.toISOString(), messages: parseMessages(row.messages) };
}

function normalizeId(id: string) {
  if (!/^[A-Za-z0-9_-]{1,96}$/.test(id)) throw new Error("Invalid chat session id.");
  return id;
}

export async function listChatSessions(ownerOpenId: string, workspaceId = personalWorkspaceId(ownerOpenId)) {
  const db = await requireDb();
  const rows = await db.select().from(chatSessions)
    .where(and(eq(chatSessions.workspaceId, workspaceId), eq(chatSessions.ownerOpenId, ownerOpenId)))
    .orderBy(desc(chatSessions.pinned), desc(chatSessions.updatedAt));
  return filterChatSessionsByScope(rows, { ownerOpenId, workspaceId }).map(serialize);
}

export function filterChatSessionsByScope<T extends Pick<ChatSession, "ownerOpenId" | "workspaceId">>(rows: readonly T[], scope: { ownerOpenId: string; workspaceId: string }) {
  return rows.filter((row) => isRecordInScope(row, scope));
}

export async function upsertChatSession(ownerOpenId: string, input: { id: string; title: string; pinned?: boolean; messages: unknown }, workspaceId = personalWorkspaceId(ownerOpenId)) {
  const id = normalizeId(input.id);
  const title = input.title.trim().slice(0, 255) || "محادثة جديدة";
  const messages = JSON.stringify(normalizeMessages(input.messages));
  const pinned = input.pinned === true;
  const db = await requireDb();
  const now = new Date();
  await db.insert(chatSessions).values({ workspaceId, ownerOpenId, id, title, pinned, messages, createdAt: now, updatedAt: now })
    .onDuplicateKeyUpdate({ set: { title, pinned, messages, updatedAt: now } });
  const rows = await db.select().from(chatSessions).where(and(
    eq(chatSessions.ownerOpenId, ownerOpenId),
    eq(chatSessions.workspaceId, workspaceId),
    eq(chatSessions.id, id),
  )).limit(1);
  if (!rows[0]) throw new Error("Chat session was not saved.");
  return serialize(rows[0]);
}

export async function deleteChatSession(ownerOpenId: string, id: string, workspaceId = personalWorkspaceId(ownerOpenId)) {
  const db = await requireDb();
  await db.delete(chatSessions).where(and(
    eq(chatSessions.ownerOpenId, ownerOpenId),
    eq(chatSessions.workspaceId, workspaceId),
    eq(chatSessions.id, normalizeId(id)),
  ));
  return { deleted: true };
}
