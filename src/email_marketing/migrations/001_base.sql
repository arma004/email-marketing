-- All times are UTC. Every statement can be repeated, because MariaDB cannot roll back a CREATE TABLE.

CREATE TABLE IF NOT EXISTS contacts (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    email VARCHAR(254) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
    first_name VARCHAR(255) NULL,
    last_name VARCHAR(255) NULL,
    language VARCHAR(20) NULL,
    country CHAR(2) NULL,
    properties JSON NULL,
    consent_state ENUM('pending', 'subscribed', 'unsubscribed') NULL,
    consent_at DATETIME NULL,
    double_opt_in BOOLEAN NOT NULL DEFAULT 0,
    created_at DATETIME NOT NULL DEFAULT (UTC_TIMESTAMP()),
    updated_at DATETIME NOT NULL DEFAULT (UTC_TIMESTAMP()),
    UNIQUE KEY contact_email (email),
    KEY contact_consent (consent_state, double_opt_in)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS contact_sources (
    source VARCHAR(50) NOT NULL,
    external_id VARCHAR(191) NOT NULL,
    contact_id BIGINT UNSIGNED NOT NULL,
    PRIMARY KEY (source, external_id),
    KEY source_contact (contact_id),
    CONSTRAINT source_contact FOREIGN KEY (contact_id) REFERENCES contacts (id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS consent_log (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    contact_id BIGINT UNSIGNED NOT NULL,
    state ENUM('pending', 'subscribed', 'unsubscribed') NOT NULL,
    double_opt_in BOOLEAN NOT NULL DEFAULT 0,
    source VARCHAR(100) NOT NULL,
    wording TEXT NULL,
    happened_at DATETIME NULL,
    recorded_at DATETIME NOT NULL DEFAULT (UTC_TIMESTAMP()),
    KEY consent_contact (contact_id, source, state),
    CONSTRAINT consent_contact FOREIGN KEY (contact_id) REFERENCES contacts (id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS suppressions (
    email_hash CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL PRIMARY KEY,
    reason ENUM('unsubscribed', 'hard_bounce', 'complaint', 'invalid', 'deleted', 'manual') NOT NULL,
    created_at DATETIME NOT NULL DEFAULT (UTC_TIMESTAMP())
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS products (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    source VARCHAR(50) NOT NULL,
    external_id VARCHAR(191) NOT NULL,
    title VARCHAR(500) NOT NULL,
    url VARCHAR(2000) NULL,
    image_url VARCHAR(2000) NULL,
    price DECIMAL(12, 2) NULL,
    currency CHAR(3) NULL,
    active BOOLEAN NOT NULL DEFAULT 1,
    UNIQUE KEY product_source (source, external_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS orders (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    source VARCHAR(50) NOT NULL,
    external_id VARCHAR(191) NOT NULL,
    contact_id BIGINT UNSIGNED NULL,
    number VARCHAR(100) NOT NULL,
    placed_at DATETIME NOT NULL,
    paid BOOLEAN NOT NULL,
    cancelled_at DATETIME NULL,
    total DECIMAL(12, 2) NOT NULL,
    refunded DECIMAL(12, 2) NOT NULL DEFAULT 0,
    currency CHAR(3) NOT NULL,
    attribution_checked BOOLEAN NOT NULL DEFAULT 0,
    message_id BIGINT UNSIGNED NULL,
    UNIQUE KEY order_source (source, external_id),
    KEY order_contact (contact_id, placed_at),
    KEY order_attribution (attribution_checked, placed_at),
    KEY order_message (message_id),
    CONSTRAINT order_contact FOREIGN KEY (contact_id) REFERENCES contacts (id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS order_items (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    order_id BIGINT UNSIGNED NOT NULL,
    product_external_id VARCHAR(191) NULL,
    title VARCHAR(500) NOT NULL,
    variant VARCHAR(500) NULL,
    quantity INT NOT NULL,
    unit_price DECIMAL(12, 2) NOT NULL,
    KEY item_product (product_external_id),
    CONSTRAINT item_order FOREIGN KEY (order_id) REFERENCES orders (id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS checkouts (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    source VARCHAR(50) NOT NULL,
    external_id VARCHAR(191) NOT NULL,
    contact_id BIGINT UNSIGNED NOT NULL,
    recovery_url TEXT NOT NULL,
    started_at DATETIME NOT NULL,
    completed_at DATETIME NULL,
    total DECIMAL(12, 2) NOT NULL,
    currency CHAR(3) NOT NULL,
    items JSON NOT NULL,
    UNIQUE KEY checkout_source (source, external_id),
    KEY checkout_contact (contact_id, started_at),
    CONSTRAINT checkout_contact FOREIGN KEY (contact_id) REFERENCES contacts (id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS mail_versions (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    mail_id BIGINT UNSIGNED NULL,
    content_hash CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    kind ENUM('blocks', 'html') NOT NULL,
    content JSON NOT NULL,
    created_at DATETIME NOT NULL DEFAULT (UTC_TIMESTAMP()),
    UNIQUE KEY version_content (content_hash)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS messages (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    contact_id BIGINT UNSIGNED NOT NULL,
    mail_key VARCHAR(191) NOT NULL,
    kind ENUM('campaign', 'flow', 'confirmation', 'test') NOT NULL,
    campaign_id BIGINT UNSIGNED NULL,
    flow_id BIGINT UNSIGNED NULL,
    step_id VARCHAR(50) NULL,
    variant CHAR(1) NULL,
    version_id BIGINT UNSIGNED NOT NULL,
    language VARCHAR(20) NULL,
    context JSON NULL,
    ignore_limit BOOLEAN NOT NULL DEFAULT 0,
    state ENUM('queued', 'sending', 'sent', 'failed', 'unclear', 'skipped') NOT NULL DEFAULT 'queued',
    detail VARCHAR(500) NULL,
    attempts INT NOT NULL DEFAULT 0,
    message_ref VARCHAR(191) CHARACTER SET ascii COLLATE ascii_bin NULL,
    provider_id VARCHAR(191) CHARACTER SET ascii COLLATE ascii_bin NULL,
    created_at DATETIME NOT NULL DEFAULT (UTC_TIMESTAMP()),
    due_at DATETIME NOT NULL DEFAULT (UTC_TIMESTAMP()),
    sent_at DATETIME NULL,
    bounced_at DATETIME NULL,
    complained_at DATETIME NULL,
    unsubscribed_at DATETIME NULL,
    opened_at DATETIME NULL,
    clicked_at DATETIME NULL,
    UNIQUE KEY message_once (contact_id, mail_key),
    KEY message_due (state, due_at),
    KEY message_sent (sent_at),
    KEY message_campaign (campaign_id, variant, state),
    KEY message_flow (flow_id, step_id, state),
    KEY message_ref (message_ref),
    KEY message_provider (provider_id),
    CONSTRAINT message_contact FOREIGN KEY (contact_id) REFERENCES contacts (id) ON DELETE CASCADE,
    CONSTRAINT message_version FOREIGN KEY (version_id) REFERENCES mail_versions (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS events (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    source VARCHAR(50) NOT NULL,
    external_id VARCHAR(191) NOT NULL,
    contact_id BIGINT UNSIGNED NOT NULL,
    message_id BIGINT UNSIGNED NULL,
    type VARCHAR(100) NOT NULL,
    happened_at DATETIME NOT NULL,
    recorded_at DATETIME NOT NULL DEFAULT (UTC_TIMESTAMP()),
    imported BOOLEAN NOT NULL DEFAULT 0,
    properties JSON NULL,
    UNIQUE KEY event_source (source, external_id),
    KEY event_contact (contact_id, type, happened_at),
    KEY event_type (type, happened_at),
    KEY event_message (message_id),
    CONSTRAINT event_contact FOREIGN KEY (contact_id) REFERENCES contacts (id) ON DELETE CASCADE,
    CONSTRAINT event_message FOREIGN KEY (message_id) REFERENCES messages (id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS sync_state (
    source VARCHAR(50) NOT NULL,
    kind VARCHAR(50) NOT NULL,
    synced_until DATETIME NOT NULL,
    PRIMARY KEY (source, kind)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
