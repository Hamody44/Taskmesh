CREATE TABLE `chat_sessions` (
	`id` varchar(96) NOT NULL,
	`title` varchar(255) NOT NULL,
	`pinned` boolean NOT NULL DEFAULT false,
	`messages` text NOT NULL,
	`createdAt` timestamp NOT NULL DEFAULT (now()),
	`updatedAt` timestamp NOT NULL DEFAULT (now()) ON UPDATE CURRENT_TIMESTAMP,
	CONSTRAINT `chat_sessions_id` PRIMARY KEY(`id`)
);
