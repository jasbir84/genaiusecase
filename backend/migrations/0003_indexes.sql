-- Retrieval indexes (design.md: HNSW on embedding, GIN on tsv, B-tree on document filters).
CREATE INDEX passages_embedding_hnsw ON passages
    USING hnsw (embedding vector_cosine_ops);
CREATE INDEX passages_tsv_gin ON passages USING gin (tsv);
CREATE INDEX passages_document_idx ON passages (document_id);

CREATE INDEX knowledge_documents_filter_idx
    ON knowledge_documents (status, category, industry, technology);
CREATE UNIQUE INDEX knowledge_documents_active_hash_idx
    ON knowledge_documents (content_hash) WHERE status <> 'FAILED';

CREATE INDEX requirements_project_idx ON requirements (project_id);
CREATE INDEX requirements_assignee_idx ON requirements (assignee_id);
CREATE INDEX draft_responses_requirement_idx ON draft_responses (requirement_id);
CREATE INDEX draft_versions_draft_idx ON draft_versions (draft_id, created_at);
CREATE INDEX sections_file_idx ON sections (file_id, sort_order);
CREATE INDEX jobs_project_idx ON jobs (project_id);

CREATE INDEX audit_log_actor_idx ON audit_log (actor_id, ts);
CREATE INDEX audit_log_action_idx ON audit_log (action, ts);
CREATE INDEX audit_log_target_idx ON audit_log (target_type, target_id);
CREATE INDEX audit_log_ts_idx ON audit_log (ts);
