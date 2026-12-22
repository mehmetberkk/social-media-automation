import { Navigate, Route, Routes } from 'react-router-dom'
import { StudioDialogProvider } from '@/components/StudioDialogProvider'
import { AppShell } from '@/components/layout/AppShell'
import { BatchDetailPage } from '@/pages/BatchDetailPage'
import { BranchesPage } from '@/pages/BranchesPage'
import { DashboardPage } from '@/pages/DashboardPage'
import { NewCampaignPage } from '@/pages/NewCampaignPage'
import { TemplatesPage } from '@/pages/TemplatesPage'

export function App() {
  return (
    <StudioDialogProvider>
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
    </StudioDialogProvider>
  )
}

export default App
