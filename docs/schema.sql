
CREATE TABLE members (
	username VARCHAR(80) NOT NULL,
	display_name VARCHAR(100) NOT NULL,
	password_hash TEXT NOT NULL,
	role VARCHAR(20) NOT NULL,
	active BOOLEAN NOT NULL,
	must_change_password BOOLEAN DEFAULT 'false' NOT NULL,
	failed_logins INTEGER NOT NULL,
	locked_until TIMESTAMP WITH TIME ZONE,
	id VARCHAR(36) NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (username)
)

;


CREATE TABLE sources (
	name VARCHAR(250) NOT NULL,
	url TEXT NOT NULL,
	kind VARCHAR(40) NOT NULL,
	language VARCHAR(20) NOT NULL,
	id VARCHAR(36) NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (url)
)

;


CREATE TABLE events (
	event_key VARCHAR(500) NOT NULL,
	title TEXT NOT NULL,
	category VARCHAR(40) NOT NULL,
	id VARCHAR(36) NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (event_key)
)

;


CREATE TABLE collection_budgets (
	day DATE NOT NULL,
	reserved INTEGER NOT NULL,
	PRIMARY KEY (day)
)

;


CREATE TABLE digest_issues (
	kind VARCHAR(20) NOT NULL,
	edition VARCHAR(20) DEFAULT 'scheduled' NOT NULL,
	window_start TIMESTAMP WITH TIME ZONE NOT NULL,
	window_end TIMESTAMP WITH TIME ZONE NOT NULL,
	timezone VARCHAR(40) NOT NULL,
	status VARCHAR(24) NOT NULL,
	revision INTEGER NOT NULL,
	published_version INTEGER,
	first_published_at TIMESTAMP WITH TIME ZONE,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	id VARCHAR(36) NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_digest_period UNIQUE (kind, window_start, window_end)
)

;

CREATE INDEX ix_digest_issues_window_end ON digest_issues (window_end);


CREATE TABLE login_sessions (
	token_hash VARCHAR(64) NOT NULL,
	member_id VARCHAR(36) NOT NULL,
	csrf_token VARCHAR(64) NOT NULL,
	expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
	id VARCHAR(36) NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (token_hash),
	FOREIGN KEY(member_id) REFERENCES members (id)
)

;


CREATE TABLE documents (
	source_id VARCHAR(36) NOT NULL,
	canonical_url TEXT NOT NULL,
	title TEXT NOT NULL,
	id VARCHAR(36) NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(source_id) REFERENCES sources (id),
	UNIQUE (canonical_url)
)

;


CREATE TABLE articles (
	event_id VARCHAR(36) NOT NULL,
	title TEXT NOT NULL,
	category VARCHAR(40) NOT NULL,
	status VARCHAR(24) NOT NULL,
	revision INTEGER NOT NULL,
	published_version INTEGER,
	first_published_at TIMESTAMP WITH TIME ZONE,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	id VARCHAR(36) NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (event_id),
	FOREIGN KEY(event_id) REFERENCES events (id)
)

;

CREATE INDEX ix_articles_status ON articles (status);

CREATE INDEX ix_articles_category ON articles (category);


CREATE TABLE audit_entries (
	member_id VARCHAR(36) NOT NULL,
	action VARCHAR(80) NOT NULL,
	target_id VARCHAR(36) NOT NULL,
	details JSON NOT NULL,
	id VARCHAR(36) NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(member_id) REFERENCES members (id)
)

;


CREATE TABLE collection_plans (
	name VARCHAR(200) NOT NULL,
	config JSON NOT NULL,
	enabled BOOLEAN NOT NULL,
	requested_by VARCHAR(36) NOT NULL,
	next_check_at TIMESTAMP WITH TIME ZONE NOT NULL,
	last_success_at TIMESTAMP WITH TIME ZONE,
	consecutive_failures INTEGER NOT NULL,
	id VARCHAR(36) NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (name),
	FOREIGN KEY(requested_by) REFERENCES members (id)
)

;

CREATE INDEX ix_collection_plans_next_check_at ON collection_plans (next_check_at);


CREATE TABLE digest_tasks (
	issue_id VARCHAR(36) NOT NULL,
	requested_by VARCHAR(36) NOT NULL,
	automatic BOOLEAN NOT NULL,
	status VARCHAR(24) NOT NULL,
	attempts INTEGER NOT NULL,
	provider VARCHAR(20) DEFAULT 'codex' NOT NULL,
	model VARCHAR(100) NOT NULL,
	reasoning_effort VARCHAR(20) NOT NULL,
	prompt_version VARCHAR(80) NOT NULL,
	source_hash VARCHAR(64) NOT NULL,
	source_snapshot JSON NOT NULL,
	prompt_hash VARCHAR(64) NOT NULL,
	prompt TEXT NOT NULL,
	output_schema JSON NOT NULL,
	usage JSON,
	validation JSON,
	error TEXT,
	error_code VARCHAR(80),
	started_at TIMESTAMP WITH TIME ZONE,
	finished_at TIMESTAMP WITH TIME ZONE,
	id VARCHAR(36) NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(issue_id) REFERENCES digest_issues (id),
	FOREIGN KEY(requested_by) REFERENCES members (id)
)

;

CREATE INDEX ix_digest_tasks_status ON digest_tasks (status);

CREATE INDEX ix_digest_tasks_issue_id ON digest_tasks (issue_id);


CREATE TABLE digest_schedule (
	id VARCHAR(20) NOT NULL,
	enabled BOOLEAN NOT NULL,
	config JSON NOT NULL,
	requested_by VARCHAR(36) NOT NULL,
	next_daily TIMESTAMP WITH TIME ZONE NOT NULL,
	next_weekly TIMESTAMP WITH TIME ZONE NOT NULL,
	last_error TEXT,
	PRIMARY KEY (id),
	FOREIGN KEY(requested_by) REFERENCES members (id)
)

;


CREATE TABLE reader_preferences (
	member_id VARCHAR(36) NOT NULL,
	daily BOOLEAN NOT NULL,
	major BOOLEAN NOT NULL,
	weekly BOOLEAN NOT NULL,
	PRIMARY KEY (member_id),
	FOREIGN KEY(member_id) REFERENCES members (id)
)

;


CREATE TABLE topic_follows (
	member_id VARCHAR(36) NOT NULL,
	topic_id VARCHAR(120) NOT NULL,
	topic JSON NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (member_id, topic_id),
	FOREIGN KEY(member_id) REFERENCES members (id)
)

;


CREATE TABLE wechat_bindings (
	member_id VARCHAR(36) NOT NULL,
	openid VARCHAR(128) NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (member_id),
	FOREIGN KEY(member_id) REFERENCES members (id),
	UNIQUE (openid)
)

;


CREATE TABLE notification_grants (
	member_id VARCHAR(36) NOT NULL,
	kind VARCHAR(20) NOT NULL,
	template_id VARCHAR(128) NOT NULL,
	status VARCHAR(20) NOT NULL,
	expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
	id VARCHAR(36) NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(member_id) REFERENCES members (id)
)

;

CREATE INDEX ix_notification_grants_member_id ON notification_grants (member_id);


CREATE TABLE discovery_searches (
	query VARCHAR(300) NOT NULL,
	category VARCHAR(40) NOT NULL,
	provider VARCHAR(30) NOT NULL,
	enabled BOOLEAN NOT NULL,
	requested_by VARCHAR(36) NOT NULL,
	next_check_at TIMESTAMP WITH TIME ZONE NOT NULL,
	checked_at TIMESTAMP WITH TIME ZONE,
	status VARCHAR(24) NOT NULL,
	error TEXT,
	failures INTEGER NOT NULL,
	id VARCHAR(36) NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (query),
	FOREIGN KEY(requested_by) REFERENCES members (id)
)

;


CREATE TABLE document_versions (
	parser_version VARCHAR(30) DEFAULT 'v1' NOT NULL,
	document_id VARCHAR(36) NOT NULL,
	content_hash VARCHAR(64) NOT NULL,
	final_url TEXT NOT NULL,
	title TEXT NOT NULL,
	published_date DATE,
	media_type VARCHAR(100) NOT NULL,
	raw_path TEXT NOT NULL,
	blocks JSON NOT NULL,
	warnings JSON NOT NULL,
	id VARCHAR(36) NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_document_version_parser UNIQUE (document_id, content_hash, parser_version),
	FOREIGN KEY(document_id) REFERENCES documents (id)
)

;


CREATE TABLE article_versions (
	article_id VARCHAR(36) NOT NULL,
	number INTEGER NOT NULL,
	content JSON NOT NULL,
	author_id VARCHAR(36) NOT NULL,
	id VARCHAR(36) NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (article_id, number),
	FOREIGN KEY(article_id) REFERENCES articles (id),
	FOREIGN KEY(author_id) REFERENCES members (id)
)

;


CREATE TABLE collection_runs (
	plan_id VARCHAR(36) NOT NULL,
	config JSON NOT NULL,
	status VARCHAR(24) NOT NULL,
	discovered INTEGER NOT NULL,
	duplicates INTEGER NOT NULL,
	raw_path TEXT,
	error TEXT,
	started_at TIMESTAMP WITH TIME ZONE,
	finished_at TIMESTAMP WITH TIME ZONE,
	id VARCHAR(36) NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(plan_id) REFERENCES collection_plans (id)
)

;

CREATE INDEX ix_collection_runs_plan_id ON collection_runs (plan_id);

CREATE INDEX ix_collection_runs_status ON collection_runs (status);


CREATE TABLE digest_versions (
	issue_id VARCHAR(36) NOT NULL,
	number INTEGER NOT NULL,
	task_id VARCHAR(36) NOT NULL,
	content JSON NOT NULL,
	author_id VARCHAR(36) NOT NULL,
	id VARCHAR(36) NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_digest_version UNIQUE (issue_id, number),
	FOREIGN KEY(issue_id) REFERENCES digest_issues (id),
	FOREIGN KEY(task_id) REFERENCES digest_tasks (id),
	FOREIGN KEY(author_id) REFERENCES members (id)
)

;


CREATE TABLE reader_article_states (
	member_id VARCHAR(36) NOT NULL,
	article_id VARCHAR(36) NOT NULL,
	read_at TIMESTAMP WITH TIME ZONE,
	favorite_at TIMESTAMP WITH TIME ZONE,
	PRIMARY KEY (member_id, article_id),
	FOREIGN KEY(member_id) REFERENCES members (id),
	FOREIGN KEY(article_id) REFERENCES articles (id)
)

;


CREATE TABLE notifications (
	member_id VARCHAR(36) NOT NULL,
	kind VARCHAR(20) NOT NULL,
	target_id VARCHAR(36) NOT NULL,
	target_version INTEGER NOT NULL,
	title TEXT NOT NULL,
	page TEXT NOT NULL,
	status VARCHAR(24) NOT NULL,
	grant_id VARCHAR(36),
	next_attempt_at TIMESTAMP WITH TIME ZONE NOT NULL,
	attempts INTEGER NOT NULL,
	error TEXT,
	started_at TIMESTAMP WITH TIME ZONE,
	finished_at TIMESTAMP WITH TIME ZONE,
	id VARCHAR(36) NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_notification_delivery UNIQUE (member_id, kind, target_id),
	FOREIGN KEY(member_id) REFERENCES members (id),
	UNIQUE (grant_id),
	FOREIGN KEY(grant_id) REFERENCES notification_grants (id)
)

;

CREATE INDEX ix_notifications_status ON notifications (status);

CREATE INDEX ix_notifications_member_id ON notifications (member_id);


CREATE TABLE import_tasks (
	url TEXT NOT NULL,
	requested_by VARCHAR(36) NOT NULL,
	request_key VARCHAR(80) NOT NULL,
	status VARCHAR(24) NOT NULL,
	attempts INTEGER NOT NULL,
	version_id VARCHAR(36),
	error TEXT,
	started_at TIMESTAMP WITH TIME ZONE,
	finished_at TIMESTAMP WITH TIME ZONE,
	id VARCHAR(36) NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(requested_by) REFERENCES members (id),
	UNIQUE (request_key),
	FOREIGN KEY(version_id) REFERENCES document_versions (id)
)

;

CREATE INDEX ix_import_tasks_status ON import_tasks (status);


CREATE TABLE evidence (
	document_version_id VARCHAR(36) NOT NULL,
	block_id VARCHAR(40) NOT NULL,
	quote TEXT NOT NULL,
	claim TEXT NOT NULL,
	nature VARCHAR(40) NOT NULL,
	conditions TEXT NOT NULL,
	created_by VARCHAR(36) NOT NULL,
	id VARCHAR(36) NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(document_version_id) REFERENCES document_versions (id),
	FOREIGN KEY(created_by) REFERENCES members (id)
)

;


CREATE TABLE generation_tasks (
	document_version_id VARCHAR(36) NOT NULL,
	requested_by VARCHAR(36) NOT NULL,
	request_key VARCHAR(80) NOT NULL,
	status VARCHAR(24) NOT NULL,
	attempts INTEGER NOT NULL,
	provider VARCHAR(20) DEFAULT 'codex' NOT NULL,
	model VARCHAR(100) NOT NULL,
	reasoning_effort VARCHAR(20) NOT NULL,
	prompt_version VARCHAR(80) NOT NULL,
	source_hash VARCHAR(64) NOT NULL,
	source_snapshot JSON NOT NULL,
	prompt_hash VARCHAR(64) NOT NULL,
	prompt TEXT NOT NULL,
	output_schema JSON NOT NULL,
	article_id VARCHAR(36),
	usage JSON,
	validation JSON,
	error TEXT,
	error_code VARCHAR(80),
	started_at TIMESTAMP WITH TIME ZONE,
	finished_at TIMESTAMP WITH TIME ZONE,
	id VARCHAR(36) NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(document_version_id) REFERENCES document_versions (id),
	FOREIGN KEY(requested_by) REFERENCES members (id),
	UNIQUE (request_key),
	FOREIGN KEY(article_id) REFERENCES articles (id)
)

;

CREATE INDEX ix_generation_tasks_document_version_id ON generation_tasks (document_version_id);

CREATE INDEX ix_generation_tasks_status ON generation_tasks (status);


CREATE TABLE revision_candidates (
	task_id VARCHAR(36) NOT NULL,
	article_id VARCHAR(36) NOT NULL,
	base_revision INTEGER NOT NULL,
	content JSON,
	applied_version INTEGER,
	PRIMARY KEY (task_id),
	FOREIGN KEY(task_id) REFERENCES generation_tasks (id),
	FOREIGN KEY(article_id) REFERENCES articles (id)
)

;

CREATE INDEX ix_revision_candidates_article_id ON revision_candidates (article_id);


CREATE TABLE collection_items (
	plan_id VARCHAR(36) NOT NULL,
	run_id VARCHAR(36) NOT NULL,
	identity_key VARCHAR(64) NOT NULL,
	url TEXT NOT NULL,
	title TEXT NOT NULL,
	listed_date DATE,
	config JSON NOT NULL,
	status VARCHAR(30) NOT NULL,
	reason TEXT,
	import_id VARCHAR(36),
	generation_id VARCHAR(36),
	duplicate_of VARCHAR(36),
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	id VARCHAR(36) NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(plan_id) REFERENCES collection_plans (id),
	FOREIGN KEY(run_id) REFERENCES collection_runs (id),
	UNIQUE (identity_key),
	FOREIGN KEY(import_id) REFERENCES import_tasks (id),
	FOREIGN KEY(generation_id) REFERENCES generation_tasks (id),
	FOREIGN KEY(duplicate_of) REFERENCES collection_items (id)
)

;

CREATE INDEX ix_collection_items_status ON collection_items (status);

CREATE INDEX ix_collection_items_plan_id ON collection_items (plan_id);


CREATE TABLE discovery_candidates (
	search_id VARCHAR(36) NOT NULL,
	identity_key VARCHAR(64) NOT NULL,
	url TEXT NOT NULL,
	title TEXT NOT NULL,
	listed_date VARCHAR(80),
	status VARCHAR(24) NOT NULL,
	original_url TEXT,
	import_id VARCHAR(36),
	id VARCHAR(36) NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(search_id) REFERENCES discovery_searches (id),
	UNIQUE (identity_key),
	FOREIGN KEY(import_id) REFERENCES import_tasks (id)
)

;


CREATE TABLE collection_content (
	fingerprint VARCHAR(64) NOT NULL,
	item_id VARCHAR(36) NOT NULL,
	PRIMARY KEY (fingerprint),
	UNIQUE (item_id),
	FOREIGN KEY(item_id) REFERENCES collection_items (id)
)

;
