import { and, eq, inArray } from "drizzle-orm";
import { chatSessions, providerSecrets, users } from "../drizzle/schema";
import { getDb } from "./db";
import { personalWorkspaceId } from "./workspaceIdentity";

const LEGACY_OWNER = "__legacy__";

async function main() {
  const ownerOpenId = process.argv[2]?.trim() || process.env.OWNER_OPEN_ID?.trim();
  if (!ownerOpenId || ownerOpenId.length > 64 || ownerOpenId === LEGACY_OWNER) {
    throw new Error("Pass the verified administrator openId or configure OWNER_OPEN_ID.");
  }
  if (process.env.OWNER_OPEN_ID && process.env.OWNER_OPEN_ID !== ownerOpenId) {
    throw new Error("The requested account does not match OWNER_OPEN_ID.");
  }

  const db = await getDb();
  if (!db) throw new Error("DATABASE_URL is required to claim legacy data.");
  const workspaceId = personalWorkspaceId(ownerOpenId);
  const accounts = await db.select({ openId: users.openId, role: users.role }).from(users).where(eq(users.openId, ownerOpenId)).limit(1);
  if (accounts[0]?.role !== "admin") {
    throw new Error("The target account must exist and have administrator role. Set OWNER_OPEN_ID to its openId and sign in first.");
  }

  const [legacyProviders, legacyChats] = await Promise.all([
    db.select({ providerId: providerSecrets.providerId }).from(providerSecrets).where(eq(providerSecrets.ownerOpenId, LEGACY_OWNER)),
    db.select({ id: chatSessions.id }).from(chatSessions).where(eq(chatSessions.ownerOpenId, LEGACY_OWNER)),
  ]);

  await db.transaction(async (tx) => {
    if (legacyProviders.length) {
      const conflicts = await tx.select({ providerId: providerSecrets.providerId }).from(providerSecrets).where(and(
        eq(providerSecrets.workspaceId, workspaceId),
        eq(providerSecrets.ownerOpenId, ownerOpenId),
        inArray(providerSecrets.providerId, legacyProviders.map((row) => row.providerId)),
      ));
      if (conflicts.length) {
        throw new Error(`Cannot claim legacy keys because this account already has provider records: ${conflicts.map((row) => row.providerId).join(", ")}. Resolve those conflicts first.`);
      }
    }
    if (legacyChats.length) {
      const conflicts = await tx.select({ id: chatSessions.id }).from(chatSessions).where(and(
        eq(chatSessions.workspaceId, workspaceId),
        eq(chatSessions.ownerOpenId, ownerOpenId),
        inArray(chatSessions.id, legacyChats.map((row) => row.id)),
      ));
      if (conflicts.length) {
        throw new Error(`Cannot claim legacy chats because this account already has session ids: ${conflicts.map((row) => row.id).join(", ")}. Resolve those conflicts first.`);
      }
    }

    await tx.update(providerSecrets).set({ ownerOpenId, workspaceId }).where(eq(providerSecrets.ownerOpenId, LEGACY_OWNER));
    await tx.update(chatSessions).set({ ownerOpenId, workspaceId }).where(eq(chatSessions.ownerOpenId, LEGACY_OWNER));
  });

  console.log(`Claimed ${legacyProviders.length} provider credential records and ${legacyChats.length} chat sessions for verified administrator ${ownerOpenId}.`);
  console.log("Legacy usage.json totals and unscoped browser-local chat backups were intentionally not imported.");
}

main().catch((error) => {
  console.error("Legacy data claim failed:", error instanceof Error ? error.message : error);
  process.exitCode = 1;
});
