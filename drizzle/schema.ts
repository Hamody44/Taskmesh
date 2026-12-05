import { boolean, index, int, mysqlEnum, mysqlTable, primaryKey, text, timestamp, varchar } from "drizzle-orm/mysql-core";

export const users = mysqlTable("users", {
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

export const workspaces = mysqlTable("workspaces", {
  id: varchar("id", { length: 64 }).primaryKey(),
  ownerOpenId: varchar("ownerOpenId", { length: 64 }).notNull(),
  name: varchar("name", { length: 255 }).notNull(),
  createdAt: timestamp("createdAt").defaultNow().notNull(),
  updatedAt: timestamp("updatedAt").defaultNow().onUpdateNow().notNull(),
}, (table) => [index("workspaces_owner_idx").on(table.ownerOpenId)]);

export const workspaceMembers = mysqlTable("workspace_members", {
  workspaceId: varchar("workspaceId", { length: 64 }).notNull(),
  openId: varchar("openId", { length: 64 }).notNull(),
  role: mysqlEnum("role", ["owner", "admin", "member", "viewer"]).default("member").notNull(),
  invitedBy: varchar("invitedBy", { length: 64 }).notNull(),
  createdAt: timestamp("createdAt").defaultNow().notNull(),
}, (table) => [
  primaryKey({ columns: [table.workspaceId, table.openId] }),
  index("workspace_members_openId_idx").on(table.openId),
]);

/** Credentials are encrypted; each row belongs to both its workspace and owner. */
export const providerSecrets = mysqlTable("provider_secrets", {
  workspaceId: varchar("workspaceId", { length: 64 }).notNull(),
  ownerOpenId: varchar("ownerOpenId", { length: 64 }).notNull(),
  providerId: varchar("providerId", { length: 64 }).notNull(),
  ciphertext: text("ciphertext"),
  iv: varchar("iv", { length: 64 }),
  authTag: varchar("authTag", { length: 64 }),
  updatedAt: timestamp("updatedAt").defaultNow().onUpdateNow().notNull(),
  disabled: boolean("disabled").default(false).notNull(),
}, (table) => [primaryKey({ columns: [table.workspaceId, table.providerId] })]);

/** Chat history remains scoped to both its workspace and authenticated owner. */
export const chatSessions = mysqlTable("chat_sessions", {
  workspaceId: varchar("workspaceId", { length: 64 }).notNull(),
  ownerOpenId: varchar("ownerOpenId", { length: 64 }).notNull(),
  id: varchar("id", { length: 96 }).notNull(),
  title: varchar("title", { length: 255 }).notNull(),
  pinned: boolean("pinned").default(false).notNull(),
  messages: text("messages").notNull(),
  createdAt: timestamp("createdAt").defaultNow().notNull(),
  updatedAt: timestamp("updatedAt").defaultNow().onUpdateNow().notNull(),
}, (table) => [primaryKey({ columns: [table.workspaceId, table.ownerOpenId, table.id] })]);

/** Aggregate usage belongs to its workspace and the user who made the request. */
export const providerUsage = mysqlTable("provider_usage", {
  workspaceId: varchar("workspaceId", { length: 64 }).notNull(),
  ownerOpenId: varchar("ownerOpenId", { length: 64 }).notNull(),
  providerId: varchar("providerId", { length: 64 }).notNull(),
  model: varchar("model", { length: 255 }).notNull(),
  requests: int("requests").default(0).notNull(),
  tokens: int("tokens").default(0).notNull(),
  lastUsedAt: timestamp("lastUsedAt"),
}, (table) => [primaryKey({ columns: [table.workspaceId, table.ownerOpenId, table.providerId, table.model] })]);

/** Immutable request events use the same workspace + owner tenant boundary. */
export const providerUsageEvents = mysqlTable("provider_usage_events", {
  id: int("id").autoincrement().primaryKey(),
  workspaceId: varchar("workspaceId", { length: 64 }).notNull(),
  ownerOpenId: varchar("ownerOpenId", { length: 64 }).notNull(),
  providerId: varchar("providerId", { length: 64 }).notNull(),
  model: varchar("model", { length: 255 }).notNull(),
  requests: int("requests").default(1).notNull(),
  tokens: int("tokens").default(0).notNull(),
  createdAt: timestamp("createdAt").defaultNow().notNull(),
}, (table) => [
  index("provider_usage_events_workspace_owner_created_idx").on(table.workspaceId, table.ownerOpenId, table.createdAt),
  index("provider_usage_events_workspace_provider_created_idx").on(table.workspaceId, table.providerId, table.createdAt),
]);

export type User = typeof users.$inferSelect;
export type InsertUser = typeof users.$inferInsert;
export type Workspace = typeof workspaces.$inferSelect;
export type WorkspaceMember = typeof workspaceMembers.$inferSelect;
export type WorkspaceRole = WorkspaceMember["role"];
export type ProviderSecret = typeof providerSecrets.$inferSelect;
export type InsertProviderSecret = typeof providerSecrets.$inferInsert;
export type ChatSession = typeof chatSessions.$inferSelect;
export type InsertChatSession = typeof chatSessions.$inferInsert;
export type ProviderUsage = typeof providerUsage.$inferSelect;
export type ProviderUsageEvent = typeof providerUsageEvents.$inferSelect;
