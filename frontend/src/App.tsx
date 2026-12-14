import { Route, Routes } from 'react-router-dom'
import { Layout } from './components/Layout'
import { RequireAction } from './auth/RequireAction'
import { AuditLog } from './pages/AuditLog'
import { DraftReview } from './pages/DraftReview'
import { Matrix } from './pages/Matrix'
import { ProposalExport } from './pages/ProposalExport'
import { QualityReport } from './pages/QualityReport'
import { KbAdmin } from './pages/KbAdmin'
import { KbSearch } from './pages/KbSearch'
import { ProjectDetail } from './pages/ProjectDetail'
import { ProjectList } from './pages/ProjectList'
import { Requirements } from './pages/Requirements'
import { RfpSummary } from './pages/RfpSummary'

export function App() {
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route path="/" element={<ProjectList />} />
        <Route path="/projects/:projectId" element={<ProjectDetail />} />
        <Route path="/projects/:projectId/requirements" element={<Requirements />} />
        <Route path="/projects/:projectId/summary" element={<RfpSummary />} />
        <Route path="/projects/:projectId/matrix" element={<Matrix />} />
        <Route path="/projects/:projectId/proposal" element={<ProposalExport />} />
        <Route path="/drafts/:draftId" element={<DraftReview />} />
        <Route path="/audit" element={<RequireAction action="VIEW_AUDIT_LOG"><AuditLog /></RequireAction>} />
        <Route path="/quality" element={<RequireAction action="VIEW_QUALITY_REPORT"><QualityReport /></RequireAction>} />
        <Route path="/knowledge/search" element={<KbSearch />} />
        <Route path="/knowledge/admin" element={<RequireAction action="MANAGE_KNOWLEDGE_BASE"><KbAdmin /></RequireAction>} />
        <Route path="*" element={<p>Page not found.</p>} />
      </Route>
    </Routes>
  )
}
