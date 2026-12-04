import { boolean, int, mysqlEnum, mysqlTable, text, timestamp, varchar } from "drizzle-orm/mysql-core";

/**
 * Core user table backing auth flow.
 * Extend this file with additional tables as your product grows.
 * Columns use camelCase to match both database fields and generated types.
 */
export const users = mysqlTable("users", {
  /**
   * Surrogate primary key. Auto-incremented numeric value managed by the database.
   * Use this for relations between tables.
   */
  id: int("id").autoincrement().primaryKey(),
  /** Manus OAuth identifier (openId) returned from the OAuth callback. Unique per user. */
  openId: varchar("openId", { length: 64 }).notNull().unique(),
  name: text("name"),
  email: varchar("email", { length: 320 }),
  loginMethod: varchar("loginMethod", { length: 64 }),
  role: mysqlEnum("role", ["user", "admin"]).default("user").notNull(),
  createdAt: timestamp("createdAt").defaultNow().notNull(),
  updatedAt: timestamp("updatedAt").defaultNow().onUpdateNow().notNull(),
  lastSignedIn: timestamp("lastSignedIn").defaultNow().notNull(),
});

/**
 * One encrypted provider credential per provider. The plaintext secret never enters
 * this table: ciphertext, IV and auth tag are all base64-encoded AES-256-GCM fields.
 * A disabled row is a durable tombstone that prevents fallback to an old environment key.
 */
export const providerSecrets = mysqlTable("provider_secrets", {
  providerId: varchar("providerId", { length: 64 }).primaryKey(),
  ciphertext: text("ciphertext"),
  iv: varchar("iv", { length: 64 }),
  authTag: varchar("authTag", { length: 64 }),
  updatedAt: timestamp("updatedAt").defaultNow().onUpdateNow().notNull(),
  disabled: boolean("disabled").default(false).notNull(),
});

/** Chat history for the current TaskMesh workspace. Messages are JSON text so the
 * conversation can be restored without exposing provider credentials. */
export const chatSessions = mysqlTable("chat_sessions", {
  id: varchar("id", { length: 96 }).primaryKey(),
  title: varchar("title", { length: 255 }).notNull(),
  pinned: boolean("pinned").default(false).notNull(),
  messages: text("messages").notNull(),
  createdAt: timestamp("createdAt").defaultNow().notNull(),
  updatedAt: timestamp("updatedAt").defaultNow().onUpdateNow().notNull(),
});

export type User = typeof users.$inferSelect;
export type InsertUser = typeof users.$inferInsert;
export type ProviderSecret = typeof providerSecrets.$inferSelect;
export type InsertProviderSecret = typeof providerSecrets.$inferInsert;
export type ChatSession = typeof chatSessions.$inferSelect;
export type InsertChatSession = typeof chatSessions.$inferInsert;
