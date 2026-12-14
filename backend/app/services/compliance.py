"""Compliance_Matrix (Req 10), Properties 20 and 21.
One row per Requirement of the project. A row's ``compliance_status`` is the Requirement's own
status (default NOT_ASSESSED, 10.2); the status an LLM suggested is shown beside it as
``suggested_compliance`` and never applied on its own. ``response`` holds the draft text only
when the draft is APPROVED, the same rule as the proposal. The dashboard count is the number of
mandatory Requirements whose status is not COMPLIANT (10.6). A status change is saved and audited
(10.4). The XLSX export (10.5) writes every value as a string cell, so a Requirement text that
starts with ``=`` is never read as a formula; control characters that XLSX cannot store are removed.
"""
import io
import re
from dataclasses import dataclass
from uuid import UUID

from openpyxl import Workbook, load_workbook

from app.services.audit import AuditService
from app.services.drafts import ComplianceStatus, DraftRepository, DraftStatus
from app.services.requirements import Requirement, RequirementNotFound, RequirementRepository

COMPLIANCE_STATUS_CHANGED = "COMPLIANCE_STATUS_CHANGED"
MATRIX_SHEET = "Compliance matrix"
COLUMNS = ("Requirement ID", "Requirement", "Type", "Mandatory", "Compliance status",
           "Suggested compliance", "Response status", "Approved response")


class InvalidStatus(ValueError):
    """``str(exc)`` is shown to the user."""


@dataclass(frozen=True)
class MatrixRow:
    requirement_id: str
    requirement_text: str
    type: str
    mandatory: bool
    compliance_status: str
    suggested_compliance: str = ComplianceStatus.NOT_ASSESSED.value
    response_status: str = ""  # draft status, "" when no draft exists
    response: str = ""  # draft text, only for an APPROVED draft
    draft_id: str = ""  # id of the Requirement's draft, "" when no draft exists


def count_mandatory_not_compliant(rows: list[MatrixRow]) -> int:
    return sum(1 for r in rows if r.mandatory
               and r.compliance_status != ComplianceStatus.COMPLIANT.value)


class ComplianceService:
    def __init__(self, requirements: RequirementRepository, drafts: DraftRepository,
                 audit: AuditService) -> None:
        self.requirements, self.drafts, self.audit = requirements, drafts, audit

    def matrix(self, project_id: UUID) -> list[MatrixRow]:
        rows = []
        for r in self.requirements.list_for_project(project_id):
            d = self.drafts.get_for_requirement(r.id)
            approved = d is not None and d.status is DraftStatus.APPROVED
            rows.append(MatrixRow(
                str(r.id), r.text, r.type.value, r.mandatory, r.compliance_status,
                d.suggested_compliance.value if d else ComplianceStatus.NOT_ASSESSED.value,
                d.status.value if d else "", d.text if approved and d else "",
                str(d.id) if d else ""))
        return rows

    def dashboard_count(self, project_id: UUID) -> int:
        return count_mandatory_not_compliant(self.matrix(project_id))

    def set_status(self, actor: UUID, project_id: UUID, requirement_id: UUID,
                   status: str) -> Requirement:
        try:
            new = ComplianceStatus(status)
        except ValueError:
            raise InvalidStatus("Status must be one of "
                                + ", ".join(s.value for s in ComplianceStatus)) from None
        req = self.requirements.get(requirement_id)
        if req is None or req.project_id != project_id:
            raise RequirementNotFound(str(requirement_id))
        self.requirements.set_compliance_status(requirement_id, new.value)
        self.audit.record(actor, COMPLIANCE_STATUS_CHANGED, ("requirement", str(requirement_id)),
                          {"from": req.compliance_status, "to": new.value}, project_id=project_id)
        return self.requirements.get(requirement_id) or req


# --- XLSX export and reader (10.5) ----------------------------------------------------------------
_ILLEGAL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _clean(text: str) -> str:
    return _ILLEGAL.sub("", text)


def export_matrix_xlsx(rows: list[MatrixRow]) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = MATRIX_SHEET
    ws.append(list(COLUMNS))
    for r in rows:
        values = (r.requirement_id, r.requirement_text, r.type, "Yes" if r.mandatory else "No",
                  r.compliance_status, r.suggested_compliance, r.response_status, r.response)
        ws.append([_clean(v) for v in values])
        for cell in ws[ws.max_row]:
            cell.data_type = "s"  # text, never a formula
    for cell in ws[1]:
        cell.data_type = "s"
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def read_matrix_xlsx(data: bytes) -> list[MatrixRow]:
    ws = load_workbook(io.BytesIO(data), read_only=True)[MATRIX_SHEET]
    it = ws.iter_rows(values_only=True)
    header = next(it, None)
    if header is None or tuple(header[:len(COLUMNS)]) != COLUMNS:
        raise ValueError("not a compliance matrix export")
    rows = []
    for raw in it:
        c = ["" if v is None else str(v) for v in raw[:len(COLUMNS)]]
        rows.append(MatrixRow(c[0], c[1], c[2], c[3] == "Yes", c[4], c[5], c[6], c[7]))
    return rows
