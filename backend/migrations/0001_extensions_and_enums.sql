-- Extensions and enumerations (design.md, Data Models).
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pgcrypto;  -- gen_random_uuid() on older servers

CREATE TYPE user_role AS ENUM ('CONSULTANT', 'REVIEWER', 'ADMIN');
CREATE TYPE requirement_type AS ENUM
    ('functional', 'non_functional', 'compliance', 'commercial', 'submission_instruction');
CREATE TYPE compliance_status AS ENUM ('COMPLIANT', 'PARTIAL', 'NON_COMPLIANT', 'NOT_ASSESSED');
CREATE TYPE draft_status AS ENUM ('DRAFT', 'IN_REVIEW', 'APPROVED', 'REJECTED', 'FAILED');
CREATE TYPE confidence AS ENUM ('HIGH', 'MEDIUM', 'LOW');
CREATE TYPE doc_category AS ENUM
    ('past_proposal', 'solution_document', 'case_study', 'product_datasheet',
     'security_compliance', 'pricing_guideline');
-- Document status values come from the Knowledge_Ingestor section (5.4, 5.8).
CREATE TYPE document_status AS ENUM ('ACTIVE', 'EXPIRED', 'DEPRECATED', 'FAILED');
