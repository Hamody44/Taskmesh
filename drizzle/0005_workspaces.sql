CREATE TABLE `workspaces` (
  `id` varchar(64) NOT NULL,
  `ownerOpenId` varchar(64) NOT NULL,
  `name` varchar(255) NOT NULL,
  `createdAt` timestamp NOT NULL DEFAULT (now()),
  `updatedAt` timestamp NOT NULL DEFAULT (now()) ON UPDATE CURRENT_TIMESTAMP,
  CONSTRAINT `workspaces_id` PRIMARY KEY(`id`)
);
--> statement-breakpoint
CREATE TABLE `workspace_members` (
  `workspaceId` varchar(64) NOT NULL,
  `openId` varchar(64) NOT NULL,
  `role` enum('owner','admin','member','viewer') NOT NULL DEFAULT 'member',
  `invitedBy` varchar(64) NOT NULL,
  `createdAt` timestamp NOT NULL DEFAULT (now()),
  CONSTRAINT `workspace_members_workspaceId_openId_pk` PRIMARY KEY(`workspaceId`,`openId`)
);
--> statement-breakpoint
INSERT INTO `workspaces` (`id`, `ownerOpenId`, `name`, `createdAt`, `updatedAt`)
SELECT CONCAT('personal_', LEFT(SHA2(accounts.`ownerOpenId`, 256), 55)), accounts.`ownerOpenId`, 'Personal workspace', NOW(), NOW()
FROM (
  SELECT `openId` AS `ownerOpenId` FROM `users`
  UNION SELECT `ownerOpenId` FROM `provider_secrets`
  UNION SELECT `ownerOpenId` FROM `chat_sessions`
  UNION SELECT `ownerOpenId` FROM `provider_usage`
  UNION SELECT `ownerOpenId` FROM `provider_usage_events`
) AS accounts
GROUP BY accounts.`ownerOpenId`;
--> statement-breakpoint
INSERT INTO `workspace_members` (`workspaceId`, `openId`, `role`, `invitedBy`, `createdAt`)
SELECT `id`, `ownerOpenId`, 'owner', `ownerOpenId`, `createdAt` FROM `workspaces`;
--> statement-breakpoint
ALTER TABLE `chat_sessions` ADD `workspaceId` varchar(64) NOT NULL DEFAULT '';
--> statement-breakpoint
UPDATE `chat_sessions` SET `workspaceId` = CONCAT('personal_', LEFT(SHA2(`ownerOpenId`, 256), 55));
--> statement-breakpoint
ALTER TABLE `chat_sessions` DROP PRIMARY KEY;
--> statement-breakpoint
ALTER TABLE `chat_sessions` ADD PRIMARY KEY(`workspaceId`,`ownerOpenId`,`id`);
--> statement-breakpoint
ALTER TABLE `chat_sessions` ALTER COLUMN `workspaceId` DROP DEFAULT;
--> statement-breakpoint
ALTER TABLE `provider_secrets` ADD `workspaceId` varchar(64) NOT NULL DEFAULT '';
--> statement-breakpoint
UPDATE `provider_secrets` SET `workspaceId` = CONCAT('personal_', LEFT(SHA2(`ownerOpenId`, 256), 55));
--> statement-breakpoint
ALTER TABLE `provider_secrets` DROP PRIMARY KEY;
--> statement-breakpoint
ALTER TABLE `provider_secrets` ADD PRIMARY KEY(`workspaceId`,`providerId`);
--> statement-breakpoint
ALTER TABLE `provider_secrets` ALTER COLUMN `workspaceId` DROP DEFAULT;
--> statement-breakpoint
ALTER TABLE `provider_usage` ADD `workspaceId` varchar(64) NOT NULL DEFAULT '';
--> statement-breakpoint
UPDATE `provider_usage` SET `workspaceId` = CONCAT('personal_', LEFT(SHA2(`ownerOpenId`, 256), 55));
--> statement-breakpoint
ALTER TABLE `provider_usage` DROP PRIMARY KEY;
--> statement-breakpoint
ALTER TABLE `provider_usage` ADD PRIMARY KEY(`workspaceId`,`ownerOpenId`,`providerId`,`model`);
--> statement-breakpoint
ALTER TABLE `provider_usage` ALTER COLUMN `workspaceId` DROP DEFAULT;
--> statement-breakpoint
ALTER TABLE `provider_usage_events` ADD `workspaceId` varchar(64) NOT NULL DEFAULT '';
--> statement-breakpoint
UPDATE `provider_usage_events` SET `workspaceId` = CONCAT('personal_', LEFT(SHA2(`ownerOpenId`, 256), 55));
--> statement-breakpoint
ALTER TABLE `provider_usage_events` ALTER COLUMN `workspaceId` DROP DEFAULT;
--> statement-breakpoint
DROP INDEX `provider_usage_events_owner_created_idx` ON `provider_usage_events`;
--> statement-breakpoint
DROP INDEX `provider_usage_events_owner_provider_created_idx` ON `provider_usage_events`;
--> statement-breakpoint
CREATE INDEX `provider_usage_events_workspace_owner_created_idx` ON `provider_usage_events` (`workspaceId`,`ownerOpenId`,`createdAt`);
--> statement-breakpoint
CREATE INDEX `provider_usage_events_workspace_provider_created_idx` ON `provider_usage_events` (`workspaceId`,`providerId`,`createdAt`);
--> statement-breakpoint
CREATE INDEX `workspace_members_openId_idx` ON `workspace_members` (`openId`);
--> statement-breakpoint
CREATE INDEX `workspaces_owner_idx` ON `workspaces` (`ownerOpenId`);
