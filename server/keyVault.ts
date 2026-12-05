import { and, eq } from "drizzle-orm";
import { createCipheriv, createDecipheriv, createHash, randomBytes } from "node:crypto";
import { providerSecrets, type ProviderSecret } from "../drizzle/schema";
import { getDb } from "./db";
import { personalWorkspaceId } from "./workspaceIdentity";

const algorithm = "aes-256-gcm";

type KeyMetadata = {
  configured: boolean;
  stored: boolean;
  disabled: boolean;
  updatedAt: string | null;
};

function encryptionKey() {
  const raw = process.env.TASKMESH_KEY_ENCRYPTION_KEY?.trim();
  if (!raw) throw new Error("Key management is not configured. Set TASKMESH_KEY_ENCRYPTION_KEY.");
  return createHash("sha256").update(raw, "utf8").digest();
}

async function readRecord(ownerOpenId: string, providerId: string, workspaceId = personalWorkspaceId(ownerOpenId)): Promise<ProviderSecret | undefined> {
  const db = await requireDb();
  const rows = await db.select().from(providerSecrets).where(and(
    eq(providerSecrets.workspaceId, workspaceId),
    eq(providerSecrets.ownerOpenId, ownerOpenId),
    eq(providerSecrets.providerId, providerId),
  )).limit(1);
  return rows[0];
}

async function requireDb() {
  const db = await getDb();
  if (!db) throw new Error("Database is not available for key management.");
  return db;
}

export async function getProviderSecret(ownerOpenId: string, providerId: string, workspaceId?: string) {
  const record = await readRecord(ownerOpenId, providerId, workspaceId);
  if (!record || record.disabled || !record.ciphertext || !record.iv || !record.authTag) return null;
  const decipher = createDecipheriv(algorithm, encryptionKey(), Buffer.from(record.iv, "base64"));
  decipher.setAuthTag(Buffer.from(record.authTag, "base64"));
  return Buffer.concat([decipher.update(Buffer.from(record.ciphertext, "base64")), decipher.final()]).toString("utf8");
}

export async function isProviderSecretDisabled(ownerOpenId: string, providerId: string, workspaceId?: string) {
  return (await readRecord(ownerOpenId, providerId, workspaceId))?.disabled === true;
}

export async function setProviderSecret(ownerOpenId: string, providerId: string, secret: string, workspaceId = personalWorkspaceId(ownerOpenId)) {
  const value = secret.trim();
  if (!value) throw new Error("Secret cannot be empty.");
  const iv = randomBytes(12);
  const cipher = createCipheriv(algorithm, encryptionKey(), iv);
  const ciphertext = Buffer.concat([cipher.update(value, "utf8"), cipher.final()]);
  const authTag = cipher.getAuthTag();
  const db = await requireDb();
  const now = new Date();
  await db.insert(providerSecrets).values({
    workspaceId,
    ownerOpenId,
    providerId,
    ciphertext: ciphertext.toString("base64"),
    iv: iv.toString("base64"),
    authTag: authTag.toString("base64"),
    disabled: false,
    updatedAt: now,
  }).onDuplicateKeyUpdate({
    set: {
      ciphertext: ciphertext.toString("base64"),
      iv: iv.toString("base64"),
      authTag: authTag.toString("base64"),
      disabled: false,
      updatedAt: now,
    },
  });
}

export async function removeProviderSecret(ownerOpenId: string, providerId: string, workspaceId = personalWorkspaceId(ownerOpenId)) {
  const existing = await readRecord(ownerOpenId, providerId, workspaceId);
  const db = await requireDb();
  const now = new Date();
  await db.insert(providerSecrets).values({
    workspaceId,
    ownerOpenId,
    providerId,
    ciphertext: null,
    iv: null,
    authTag: null,
    disabled: true,
    updatedAt: now,
  }).onDuplicateKeyUpdate({
    set: { ciphertext: null, iv: null, authTag: null, disabled: true, updatedAt: now },
  });
  return Boolean(existing && !existing.disabled && existing.ciphertext);
}

export async function providerSecretMetadata(ownerOpenId: string, providerIds: string[], workspaceId = personalWorkspaceId(ownerOpenId)): Promise<Record<string, KeyMetadata>> {
  const db = await requireDb();
  const metadata: Record<string, KeyMetadata> = {};
  for (const providerId of providerIds) {
    const rows = await db.select().from(providerSecrets).where(and(
      eq(providerSecrets.workspaceId, workspaceId),
      eq(providerSecrets.ownerOpenId, ownerOpenId),
      eq(providerSecrets.providerId, providerId),
    )).limit(1);
    const record = rows[0];
    metadata[providerId] = {
      configured: Boolean(record && !record.disabled && record.ciphertext && record.iv && record.authTag),
      stored: Boolean(record),
      disabled: record?.disabled === true,
      updatedAt: record?.updatedAt?.toISOString() ?? null,
    };
  }
  return metadata;
}
