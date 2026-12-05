import { createDecipheriv, createHash } from "node:crypto";
import { readFile } from "node:fs/promises";
import path from "node:path";
import { PROVIDERS, removeManagedProviderKey, setManagedProviderKey } from "./providerAdapters";

type LegacyRecord = {
  ciphertext?: string;
  iv?: string;
  tag?: string;
  updatedAt?: string;
  disabled?: boolean;
};

type LegacyVault = Record<string, LegacyRecord>;
const legacyFile = path.join(process.cwd(), "server", "data", "provider-secrets.enc.json");

function encryptionKey() {
  const raw = process.env.TASKMESH_KEY_ENCRYPTION_KEY?.trim();
  if (!raw) throw new Error("TASKMESH_KEY_ENCRYPTION_KEY is required to migrate encrypted secrets.");
  return createHash("sha256").update(raw, "utf8").digest();
}

function decrypt(record: LegacyRecord) {
  if (!record.ciphertext || !record.iv || !record.tag) return null;
  const decipher = createDecipheriv("aes-256-gcm", encryptionKey(), Buffer.from(record.iv, "base64"));
  decipher.setAuthTag(Buffer.from(record.tag, "base64"));
  return Buffer.concat([decipher.update(Buffer.from(record.ciphertext, "base64")), decipher.final()]).toString("utf8");
}

async function main() {
  const ownerOpenId = process.argv[2]?.trim() || process.env.OWNER_OPEN_ID?.trim();
  if (!ownerOpenId || ownerOpenId.length > 64 || ownerOpenId === "__legacy__") {
    throw new Error("Pass the verified account openId or configure OWNER_OPEN_ID before migrating legacy provider keys.");
  }

  let legacy: LegacyVault;
  try {
    legacy = JSON.parse(await readFile(legacyFile, "utf8")) as LegacyVault;
  } catch {
    console.log("No legacy provider-secret file found; database migration is complete.");
    return;
  }

  let migrated = 0;
  let skipped = 0;
  for (const [envKey, record] of Object.entries(legacy)) {
    const provider = PROVIDERS.find((item) => item.envKey === envKey);
    if (!provider) {
      skipped += 1;
      continue;
    }
    if (record.disabled) {
      await removeManagedProviderKey(ownerOpenId, provider.id);
      migrated += 1;
      continue;
    }
    const secret = decrypt(record);
    if (!secret) {
      skipped += 1;
      continue;
    }
    await setManagedProviderKey(ownerOpenId, provider.id, secret);
    migrated += 1;
  }

  console.log(`Legacy provider-secret migration finished: ${migrated} migrated, ${skipped} skipped.`);
}

main().catch((error) => {
  console.error("Legacy provider-secret migration failed:", error instanceof Error ? error.message : error);
  process.exitCode = 1;
});
