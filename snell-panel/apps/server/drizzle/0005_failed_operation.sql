ALTER TABLE `nodes` ADD `failed_operation` text;--> statement-breakpoint
UPDATE `nodes`
SET `failed_operation` = CASE
  WHEN `protocol` = 'snell' AND `last_error` LIKE 'upgrade failed%' THEN 'upgrade'
  WHEN `last_error` LIKE 'install failed at line %' THEN 'install'
  WHEN `registered_at` IS NULL AND `psk` IS NULL THEN 'install'
END
WHERE `status` = 'failed';
