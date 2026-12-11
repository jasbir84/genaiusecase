-- Tables from design.md "Key tables and fields".
-- "order" is a reserved word in SQL, so sections.order is stored as sort_order.
-- Embedding size 768 matches text-embedding-005; change it together with EMBEDDING_DIMENSIONS.

CREATE TABLE users (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    email       text NOT NULL UNIQUE,
    name        text NOT NULL,
    role        user_role NOT NULL
);

CREATE TABLE projects (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name          text NOT NULL,
    customer_name text NOT NULL,
    created_by    uuid NOT NULL REFERENCES users(id),
    created_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE project_members (
    project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    user_id    uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    PRIMARY KEY (project_id, user_id)
);

CREATE TABLE rfp_files (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id     uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name           text NOT NULL,
    storage_key    text NOT NULL,
    format         text NOT NULL,
    size_bytes     bigint NOT NULL CHECK (size_bytes >= 0),
    parse_status   text NOT NULL DEFAULT 'PENDING',
    failure_reason text
);

CREATE TABLE sections (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    file_id       uuid NOT NULL REFERENCES rfp_files(id) ON DELETE CASCADE,
    parent_id     uuid REFERENCES sections(id) ON DELETE CASCADE,
    title         text NOT NULL,
    text          text NOT NULL DEFAULT '',
    page_or_sheet text,
    sort_order    integer NOT NULL
);

CREATE TABLE requirements (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id        uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    section_id        uuid REFERENCES sections(id) ON DELETE SET NULL,
    text              text NOT NULL,
    type              requirement_type NOT NULL,
    mandatory         boolean NOT NULL DEFAULT false,
    source_span       jsonb,
    assignee_id       uuid REFERENCES users(id) ON DELETE SET NULL,
    user_edited       boolean NOT NULL DEFAULT false,
    compliance_status compliance_status NOT NULL DEFAULT 'NOT_ASSESSED',
    needs_review      boolean NOT NULL DEFAULT false
);

CREATE TABLE rfp_summary_items (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id        uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    key               text NOT NULL,
    generated_value   text NOT NULL,           -- 'NOT_FOUND' when the RFP has no such item (4.3)
    edited_value      text,
    source_section_id uuid REFERENCES sections(id) ON DELETE SET NULL,
    UNIQUE (project_id, key)
);

CREATE TABLE knowledge_documents (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name           text NOT NULL,
    category       doc_category NOT NULL,
    industry       text,
    technology     text,
    owner          text,
    effective_date date,
    status         document_status NOT NULL DEFAULT 'ACTIVE',
    content_hash   text NOT NULL,               -- SHA-256 hex, used for duplicate detection (5.5)
    version        integer NOT NULL DEFAULT 1,
    failure_reason text
);

CREATE TABLE passages (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id uuid NOT NULL REFERENCES knowledge_documents(id) ON DELETE CASCADE,
    text        text NOT NULL,
    location    text,
    embedding   vector(768),
    tsv         tsvector GENERATED ALWAYS AS (to_tsvector('english', text)) STORED
);

CREATE TABLE draft_responses (
    id                   uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    requirement_id       uuid NOT NULL REFERENCES requirements(id) ON DELETE CASCADE,
    status               draft_status NOT NULL DEFAULT 'DRAFT',
    current_version_id   uuid,                  -- foreign key added below (circular reference)
    confidence           confidence,
    suggested_compliance compliance_status NOT NULL DEFAULT 'NOT_ASSESSED',
    unsupported_claims   jsonb NOT NULL DEFAULT '[]'::jsonb,
    needs_review         boolean NOT NULL DEFAULT false,
    rating               text CHECK (rating IN ('helpful', 'not_helpful'))
);

CREATE TABLE draft_versions (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    draft_id      uuid NOT NULL REFERENCES draft_responses(id) ON DELETE CASCADE,
    text          text NOT NULL,
    author_id     uuid REFERENCES users(id) ON DELETE SET NULL,
    created_at    timestamptz NOT NULL DEFAULT now(),
    model_id      text,
    edit_distance double precision CHECK (edit_distance IS NULL OR edit_distance BETWEEN 0 AND 1)
);

ALTER TABLE draft_responses
    ADD CONSTRAINT draft_responses_current_version_fk
    FOREIGN KEY (current_version_id) REFERENCES draft_versions(id)
    DEFERRABLE INITIALLY DEFERRED;

CREATE TABLE citations (
    id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    draft_id   uuid NOT NULL REFERENCES draft_responses(id) ON DELETE CASCADE,
    passage_id uuid NOT NULL REFERENCES passages(id) ON DELETE CASCADE,
    UNIQUE (draft_id, passage_id)
);

CREATE TABLE comments (
    id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    draft_id   uuid NOT NULL REFERENCES draft_responses(id) ON DELETE CASCADE,
    author_id  uuid NOT NULL REFERENCES users(id),
    text       text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE templates (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name             text NOT NULL,
    section_order    jsonb NOT NULL DEFAULT '[]'::jsonb,
    style_ref        text,
    standard_content jsonb NOT NULL DEFAULT '{}'::jsonb
);

CREATE TABLE proposal_drafts (
    id                      uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id              uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    template_id             uuid REFERENCES templates(id) ON DELETE SET NULL,
    sections                jsonb NOT NULL DEFAULT '[]'::jsonb,
    pending_requirement_ids jsonb NOT NULL DEFAULT '[]'::jsonb,
    created_at              timestamptz NOT NULL DEFAULT now()
);

-- Task 1.7 may extend this table (for example a resume cursor) in a later migration.
CREATE TABLE jobs (
    id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id uuid REFERENCES projects(id) ON DELETE CASCADE,
    type       text NOT NULL,
    status     text NOT NULL DEFAULT 'QUEUED'
               CHECK (status IN ('QUEUED', 'RUNNING', 'COMPLETED', 'FAILED')),
    progress   integer NOT NULL DEFAULT 0 CHECK (progress >= 0),
    total      integer NOT NULL DEFAULT 0 CHECK (total >= 0),
    error      text,
    created_by uuid REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE audit_log (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    ts          timestamptz NOT NULL DEFAULT now(),
    actor_id    uuid,                            -- no FK: entries must outlive users
    action      text NOT NULL,
    target_type text,
    target_id   text,
    details     jsonb NOT NULL DEFAULT '{}'::jsonb
);
