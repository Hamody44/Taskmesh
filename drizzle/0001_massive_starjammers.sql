CREATE TABLE `provider_secrets` (
	`providerId` varchar(64) NOT NULL,
	`ciphertext` text,
	`iv` varchar(64),
	`authTag` varchar(64),
	`updatedAt` timestamp NOT NULL DEFAULT (now()) ON UPDATE CURRENT_TIMESTAMP,
	`disabled` boolean NOT NULL DEFAULT false,
	CONSTRAINT `provider_secrets_providerId` PRIMARY KEY(`providerId`)
);
