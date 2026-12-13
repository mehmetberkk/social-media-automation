import { Navigate, Route, Routes } from 'react-router-dom'
import { AppShell } from '@/components/layout/AppShell'
import { BatchDetailPage } from '@/pages/BatchDetailPage'
import { BranchesPage } from '@/pages/BranchesPage'
import { DashboardPage } from '@/pages/DashboardPage'
import { NewCampaignPage } from '@/pages/NewCampaignPage'
import { TemplatesPage } from '@/pages/TemplatesPage'

export function App() {
  return (
    <Routes>
      <Route path="/studio" element={<AppShell />}>
        <Route index element={<DashboardPage />} />
        <Route path="new" element={<NewCampaignPage />} />
        <Route path="batches/:batchId" element={<BatchDetailPage />} />
        <Route path="templates" element={<TemplatesPage />} />
        <Route path="branches" element={<BranchesPage />} />
      </Route>
      <Route path="*" element={<Navigate to="/studio" replace />} />
    </Routes>
  )
}

export default App
