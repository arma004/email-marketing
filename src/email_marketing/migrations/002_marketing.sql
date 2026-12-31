CREATE TABLE IF NOT EXISTS lists (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    name VARCHAR(191) NOT NULL,
    description VARCHAR(500) NULL,
    source VARCHAR(50) NULL,
    external_id VARCHAR(191) NULL,
    created_at DATETIME NOT NULL DEFAULT (UTC_TIMESTAMP()),
    UNIQUE KEY list_source (source, external_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS list_members (
    list_id BIGINT UNSIGNED NOT NULL,
    contact_id BIGINT UNSIGNED NOT NULL,
    joined_at DATETIME NOT NULL DEFAULT (UTC_TIMESTAMP()),
    PRIMARY KEY (list_id, contact_id),
    KEY member_contact (contact_id),
    CONSTRAINT member_list FOREIGN KEY (list_id) REFERENCES lists (id) ON DELETE CASCADE,
    CONSTRAINT member_contact FOREIGN KEY (contact_id) REFERENCES contacts (id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS segments (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    name VARCHAR(191) NOT NULL,
    description VARCHAR(500) NULL,
    definition JSON NOT NULL,
    source VARCHAR(50) NULL,
    external_id VARCHAR(191) NULL,
    notes TEXT NULL,
    created_at DATETIME NOT NULL DEFAULT (UTC_TIMESTAMP()),
    updated_at DATETIME NOT NULL DEFAULT (UTC_TIMESTAMP()),
    UNIQUE KEY segment_source (source, external_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS mails (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    name VARCHAR(191) NOT NULL,
    kind ENUM('blocks', 'html') NOT NULL DEFAULT 'blocks',
    content JSON NOT NULL,
    source VARCHAR(50) NULL,
    external_id VARCHAR(191) NULL,
    notes TEXT NULL,
    created_at DATETIME NOT NULL DEFAULT (UTC_TIMESTAMP()),
    updated_at DATETIME NOT NULL DEFAULT (UTC_TIMESTAMP()),
    UNIQUE KEY mail_source (source, external_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS campaigns (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    name VARCHAR(191) NOT NULL,
    state ENUM('draft', 'scheduled', 'sending', 'sent', 'cancelled', 'archived') NOT NULL DEFAULT 'draft',
    audience JSON NOT NULL,
    mail_id BIGINT UNSIGNED NULL,
    mail_b_id BIGINT UNSIGNED NULL,
    ab_percent INT NOT NULL DEFAULT 20,
    ab_metric ENUM('clicks', 'opens', 'revenue') NOT NULL DEFAULT 'clicks',
    ab_hours INT NOT NULL DEFAULT 4,
    ab_winner CHAR(1) NULL,
    ab_clear BOOLEAN NULL,
    version_a_id BIGINT UNSIGNED NULL,
    version_b_id BIGINT UNSIGNED NULL,
    ignore_limit BOOLEAN NOT NULL DEFAULT 0,
    scheduled_at DATETIME NULL,
    started_at DATETIME NULL,
    enqueued_at DATETIME NULL,
    finished_at DATETIME NULL,
    source VARCHAR(50) NULL,
    external_id VARCHAR(191) NULL,
    created_at DATETIME NOT NULL DEFAULT (UTC_TIMESTAMP()),
    updated_at DATETIME NOT NULL DEFAULT (UTC_TIMESTAMP()),
    UNIQUE KEY campaign_source (source, external_id),
    KEY campaign_state (state, scheduled_at),
    CONSTRAINT campaign_mail FOREIGN KEY (mail_id) REFERENCES mails (id) ON DELETE SET NULL,
    CONSTRAINT campaign_mail_b FOREIGN KEY (mail_b_id) REFERENCES mails (id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS campaign_recipients (
    campaign_id BIGINT UNSIGNED NOT NULL,
    contact_id BIGINT UNSIGNED NOT NULL,
    part ENUM('a', 'b', 'rest') NOT NULL,
    PRIMARY KEY (campaign_id, contact_id),
    KEY recipient_contact (contact_id),
    CONSTRAINT recipient_campaign FOREIGN KEY (campaign_id) REFERENCES campaigns (id) ON DELETE CASCADE,
    CONSTRAINT recipient_contact FOREIGN KEY (contact_id) REFERENCES contacts (id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS flows (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    name VARCHAR(191) NOT NULL,
    state ENUM('draft', 'live', 'paused') NOT NULL DEFAULT 'draft',
    definition JSON NOT NULL,
    preset VARCHAR(50) NULL,
    live_since DATETIME NULL,
    last_event_id BIGINT UNSIGNED NOT NULL DEFAULT 0,
    checked_at DATETIME NULL,
    source VARCHAR(50) NULL,
    external_id VARCHAR(191) NULL,
    notes TEXT NULL,
    created_at DATETIME NOT NULL DEFAULT (UTC_TIMESTAMP()),
    updated_at DATETIME NOT NULL DEFAULT (UTC_TIMESTAMP()),
    UNIQUE KEY flow_source (source, external_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS flow_seen (
    flow_id BIGINT UNSIGNED NOT NULL,
    contact_id BIGINT UNSIGNED NOT NULL,
    PRIMARY KEY (flow_id, contact_id),
    KEY seen_contact (contact_id),
    CONSTRAINT seen_flow FOREIGN KEY (flow_id) REFERENCES flows (id) ON DELETE CASCADE,
    CONSTRAINT seen_contact FOREIGN KEY (contact_id) REFERENCES contacts (id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS flow_runs (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    flow_id BIGINT UNSIGNED NOT NULL,
    contact_id BIGINT UNSIGNED NOT NULL,
    trigger_key VARCHAR(191) NOT NULL,
    event_id BIGINT UNSIGNED NULL,
    context JSON NULL,
    step_id VARCHAR(50) NULL,
    state ENUM('active', 'done', 'left', 'failed') NOT NULL DEFAULT 'active',
    reason VARCHAR(191) NULL,
    started_at DATETIME NOT NULL,
    wake_at DATETIME NOT NULL,
    finished_at DATETIME NULL,
    UNIQUE KEY run_once (flow_id, contact_id, trigger_key),
    KEY run_wake (state, wake_at),
    KEY run_contact (contact_id, flow_id, started_at),
    CONSTRAINT run_flow FOREIGN KEY (flow_id) REFERENCES flows (id) ON DELETE CASCADE,
    CONSTRAINT run_contact FOREIGN KEY (contact_id) REFERENCES contacts (id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS forms (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    name VARCHAR(191) NOT NULL,
    public_id CHAR(16) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    active BOOLEAN NOT NULL DEFAULT 0,
    list_id BIGINT UNSIGNED NULL,
    settings JSON NOT NULL,
    views BIGINT UNSIGNED NOT NULL DEFAULT 0,
    created_at DATETIME NOT NULL DEFAULT (UTC_TIMESTAMP()),
    updated_at DATETIME NOT NULL DEFAULT (UTC_TIMESTAMP()),
    UNIQUE KEY form_public (public_id),
    CONSTRAINT form_list FOREIGN KEY (list_id) REFERENCES lists (id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS coupons (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    pool VARCHAR(100) NOT NULL,
    code VARCHAR(100) NOT NULL,
    contact_id BIGINT UNSIGNED NULL,
    given_at DATETIME NULL,
    UNIQUE KEY coupon_code (pool, code),
    UNIQUE KEY coupon_contact (pool, contact_id),
    KEY coupon_person (contact_id),
    CONSTRAINT coupon_person FOREIGN KEY (contact_id) REFERENCES contacts (id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS consent_outbox (
    contact_id BIGINT UNSIGNED NOT NULL PRIMARY KEY,
    attempts INT NOT NULL DEFAULT 0,
    next_at DATETIME NOT NULL DEFAULT (UTC_TIMESTAMP()),
    CONSTRAINT outbox_contact FOREIGN KEY (contact_id) REFERENCES contacts (id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS users (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    email VARCHAR(254) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
    password_hash VARCHAR(255) NOT NULL,
    role ENUM('admin', 'editor', 'viewer') NOT NULL,
    language VARCHAR(20) NOT NULL DEFAULT 'en',
    totp_secret VARBINARY(255) NULL,
    totp_last_step BIGINT NULL,
    active BOOLEAN NOT NULL DEFAULT 1,
    created_at DATETIME NOT NULL DEFAULT (UTC_TIMESTAMP()),
    UNIQUE KEY user_email (email)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS sessions (
    token_hash CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL PRIMARY KEY,
    user_id BIGINT UNSIGNED NOT NULL,
    csrf CHAR(43) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    created_at DATETIME NOT NULL DEFAULT (UTC_TIMESTAMP()),
    seen_at DATETIME NOT NULL DEFAULT (UTC_TIMESTAMP()),
    KEY session_user (user_id),
    CONSTRAINT session_user FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS audit_log (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    user_email VARCHAR(254) NOT NULL,
    action VARCHAR(100) NOT NULL,
    target VARCHAR(191) NULL,
    happened_at DATETIME NOT NULL DEFAULT (UTC_TIMESTAMP()),
    KEY audit_time (happened_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS state (
    name VARCHAR(100) NOT NULL PRIMARY KEY,
    value JSON NOT NULL,
    updated_at DATETIME NOT NULL DEFAULT (UTC_TIMESTAMP())
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
