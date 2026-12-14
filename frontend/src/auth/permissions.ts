import type { Role } from '../api/types'

// Mirrors the permission table in design.md. The backend is the enforcement point.
export type Action =
  | 'CREATE_PROJECT' | 'UPLOAD_RFP' | 'EDIT_REQUIREMENTS' | 'GENERATE_DRAFT' | 'EDIT_DRAFT'
  | 'COMMENT_DRAFT' | 'APPROVE_DRAFT' | 'REJECT_DRAFT' | 'MANAGE_KNOWLEDGE_BASE'
  | 'MANAGE_TEMPLATES' | 'MANAGE_USERS' | 'VIEW_AUDIT_LOG' | 'VIEW_QUALITY_REPORT'

const ALL: Role[] = ['CONSULTANT', 'REVIEWER', 'ADMIN']
const REVIEW: Role[] = ['REVIEWER', 'ADMIN']
const ADMIN: Role[] = ['ADMIN']

export const PERMISSIONS: Record<Action, Role[]> = {
  CREATE_PROJECT: ALL, UPLOAD_RFP: ALL, EDIT_REQUIREMENTS: ALL, GENERATE_DRAFT: ALL,
  EDIT_DRAFT: ALL, COMMENT_DRAFT: ALL, APPROVE_DRAFT: REVIEW, REJECT_DRAFT: REVIEW,
  MANAGE_KNOWLEDGE_BASE: ADMIN, MANAGE_TEMPLATES: ADMIN, MANAGE_USERS: ADMIN,
  VIEW_AUDIT_LOG: ADMIN, VIEW_QUALITY_REPORT: ADMIN,
}

export const can = (role: Role | undefined, action: Action): boolean =>
  role !== undefined && PERMISSIONS[action].includes(role)
