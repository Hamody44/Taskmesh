import { boolean, int, mysqlEnum, mysqlTable, primaryKey, text, timestamp, varchar } from "drizzle-orm/mysql-core";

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
 * One encrypted provider credential per user and provider. The plaintext secret never enters
 * this table: ciphertext, IV and auth tag are all base64-encoded AES-256-GCM fields.
 * A disabled row is a durable per-user tombstone that prevents fallback to an older environment key.
 */
export const providerSecrets = mysqlTable("provider_secrets", {
  ownerOpenId: varchar("ownerOpenId", { length: 64 }).notNull(),
  providerId: varchar("providerId", { length: 64 }).notNull(),
  ciphertext: text("ciphertext"),
  iv: varchar("iv", { length: 64 }),
  authTag: varchar("authTag", { length: 64 }),
  updatedAt: timestamp("updatedAt").defaultNow().onUpdateNow().notNull(),
  disabled: boolean("disabled").default(false).notNull(),
}, (table) => [primaryKey({ columns: [table.ownerOpenId, table.providerId] })]);

/** Chat history is private to its authenticated owner; ids are scoped within each workspace. */
export const chatSessions = mysqlTable("chat_sessions", {
  ownerOpenId: varchar("ownerOpenId", { length: 64 }).notNull(),
  id: varchar("id", { length: 96 }).notNull(),
  title: varchar("title", { length: 255 }).notNull(),
  pinned: boolean("pinned").default(false).notNull(),
  messages: text("messages").notNull(),
  createdAt: timestamp("createdAt").defaultNow().notNull(),
  updatedAt: timestamp("updatedAt").defaultNow().onUpdateNow().notNull(),
}, (table) => [primaryKey({ columns: [table.ownerOpenId, table.id] })]);

/** Aggregate usage belongs to the user who made the provider request. */
export const providerUsage = mysqlTable("provider_usage", {
  ownerOpenId: varchar("ownerOpenId", { length: 64 }).notNull(),
  providerId: varchar("providerId", { length: 64 }).notNull(),
  model: varchar("model", { length: 255 }).notNull(),
  requests: int("requests").default(0).notNull(),
  tokens: int("tokens").default(0).notNull(),
  lastUsedAt: timestamp("lastUsedAt"),
}, (table) => [primaryKey({ columns: [table.ownerOpenId, table.providerId, table.model] })]);

/** Immutable request-level usage events used for account-scoped time-series reporting. */
export const providerUsageEvents = mysqlTable("provider_usage_events", {
  id: int("id").autoincrement().primaryKey(),
  ownerOpenId: varchar("ownerOpenId", { length: 64 }).notNull(),
  providerId: varchar("providerId", { length: 64 }).notNull(),
  model: varchar("model", { length: 255 }).notNull(),
  requests: int("requests").default(1).notNull(),
  tokens: int("tokens").default(0).notNull(),
  createdAt: timestamp("createdAt").defaultNow().notNull(),
});

export type User = typeof users.$inferSelect;
export type InsertUser = typeof users.$inferInsert;
export type ProviderSecret = typeof providerSecrets.$inferSelect;
export type InsertProviderSecret = typeof providerSecrets.$inferInsert;
export type ChatSession = typeof chatSessions.$inferSelect;
export type InsertChatSession = typeof chatSessions.$inferInsert;
export type ProviderUsage = typeof providerUsage.$inferSelect;
export type ProviderUsageEvent = typeof providerUsageEvents.$inferSelect;
