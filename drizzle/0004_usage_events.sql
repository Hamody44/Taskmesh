CREATE TABLE `provider_usage_events` (
	`id` int AUTO_INCREMENT NOT NULL,
	`ownerOpenId` varchar(64) NOT NULL,
	`providerId` varchar(64) NOT NULL,
	`model` varchar(255) NOT NULL,
	`requests` int NOT NULL DEFAULT 1,
	`tokens` int NOT NULL DEFAULT 0,
	`createdAt` timestamp NOT NULL DEFAULT (now()),
	CONSTRAINT `provider_usage_events_id` PRIMARY KEY(`id`)
);
--> statement-breakpoint
CREATE INDEX `provider_usage_events_owner_created_idx` ON `provider_usage_events` (`ownerOpenId`,`createdAt`);
--> statement-breakpoint
CREATE INDEX `provider_usage_events_owner_provider_created_idx` ON `provider_usage_events` (`ownerOpenId`,`providerId`,`createdAt`);
