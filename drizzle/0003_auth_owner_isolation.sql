CREATE TABLE `provider_usage` (
	`ownerOpenId` varchar(64) NOT NULL,
	`providerId` varchar(64) NOT NULL,
	`model` varchar(255) NOT NULL,
	`requests` int NOT NULL DEFAULT 0,
	`tokens` int NOT NULL DEFAULT 0,
	`lastUsedAt` timestamp,
	CONSTRAINT `provider_usage_ownerOpenId_providerId_model_pk` PRIMARY KEY(`ownerOpenId`,`providerId`,`model`)
);
--> statement-breakpoint
ALTER TABLE `provider_secrets` ADD `ownerOpenId` varchar(64) NOT NULL DEFAULT '__legacy__';
--> statement-breakpoint
ALTER TABLE `provider_secrets` DROP PRIMARY KEY;
--> statement-breakpoint
ALTER TABLE `provider_secrets` ADD PRIMARY KEY(`ownerOpenId`,`providerId`);
--> statement-breakpoint
ALTER TABLE `provider_secrets` ALTER COLUMN `ownerOpenId` DROP DEFAULT;
--> statement-breakpoint
ALTER TABLE `chat_sessions` ADD `ownerOpenId` varchar(64) NOT NULL DEFAULT '__legacy__';
--> statement-breakpoint
ALTER TABLE `chat_sessions` DROP PRIMARY KEY;
--> statement-breakpoint
ALTER TABLE `chat_sessions` ADD PRIMARY KEY(`ownerOpenId`,`id`);
--> statement-breakpoint
ALTER TABLE `chat_sessions` ALTER COLUMN `ownerOpenId` DROP DEFAULT;
