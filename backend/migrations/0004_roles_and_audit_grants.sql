-- Application role. The migration role owns the tables; the application connects as rfp_app.
-- Set the password out of band (Secret Manager); the role is created without one here.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'rfp_app') THEN
        CREATE ROLE rfp_app LOGIN;
    END IF;
END
$$;

GRANT USAGE ON SCHEMA public TO rfp_app;

-- Ordinary tables: full data access.
GRANT SELECT, INSERT, UPDATE, DELETE ON
    users, projects, project_members, rfp_files, sections, requirements, rfp_summary_items,
    knowledge_documents, passages, draft_responses, draft_versions, citations, comments,
    templates, proposal_drafts, jobs
TO rfp_app;

-- audit_log is append-only for the application: INSERT and SELECT only (Req 13.4).
REVOKE ALL ON audit_log FROM rfp_app;
GRANT SELECT, INSERT ON audit_log TO rfp_app;
GRANT USAGE ON SEQUENCE audit_log_id_seq TO rfp_app;

-- Second line of defence: reject UPDATE, DELETE and TRUNCATE for every role, owner included.
CREATE FUNCTION audit_log_reject_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'audit_log is append-only';
END
$$;

CREATE TRIGGER audit_log_no_update_delete
    BEFORE UPDATE OR DELETE ON audit_log
    FOR EACH ROW EXECUTE FUNCTION audit_log_reject_change();

CREATE TRIGGER audit_log_no_truncate
    BEFORE TRUNCATE ON audit_log
    FOR EACH STATEMENT EXECUTE FUNCTION audit_log_reject_change();
