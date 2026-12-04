import { desc, eq } from "drizzle-orm";
import { chatSessions, type ChatSession } from "../drizzle/schema";
import { getDb } from "./db";

type StoredMessage = { id: string; role: "user" | "assistant"; content: string; provider?: string; model?: string; switched?: boolean; attempts?: Array<{ providerId: string; model: string; error: string }>; actualTokens?: number; status?: "loading" | "error" };
export type ChatSessionPayload = { id: string; title: string; pinned: boolean; createdAt: string; updatedAt: string; messages: StoredMessage[] };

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

function serialize(row: ChatSession): ChatSessionPayload {
  return { id: row.id, title: row.title, pinned: row.pinned, createdAt: row.createdAt.toISOString(), updatedAt: row.updatedAt.toISOString(), messages: parseMessages(row.messages) };
}

function normalizeId(id: string) {
  if (!/^[A-Za-z0-9_-]{1,96}$/.test(id)) throw new Error("Invalid chat session id.");
  return id;
}

export async function listChatSessions() {
  const db = await requireDb();
  const rows = await db.select().from(chatSessions).orderBy(desc(chatSessions.pinned), desc(chatSessions.updatedAt));
  return rows.map(serialize);
}

export async function upsertChatSession(input: { id: string; title: string; pinned?: boolean; messages: StoredMessage[] }) {
  const id = normalizeId(input.id);
  const title = input.title.trim().slice(0, 255) || "محادثة جديدة";
  const messages = JSON.stringify(input.messages.slice(-200));
  const pinned = input.pinned === true;
  const db = await requireDb();
  const now = new Date();
  await db.insert(chatSessions).values({ id, title, pinned, messages, createdAt: now, updatedAt: now }).onDuplicateKeyUpdate({ set: { title, pinned, messages, updatedAt: now } });
  const rows = await db.select().from(chatSessions).where(eq(chatSessions.id, id)).limit(1);
  if (!rows[0]) throw new Error("Chat session was not saved.");
  return serialize(rows[0]);
}

export async function deleteChatSession(id: string) {
  const db = await requireDb();
  await db.delete(chatSessions).where(eq(chatSessions.id, normalizeId(id)));
  return { deleted: true };
}
