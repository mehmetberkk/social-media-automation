// Offline local Inter font weights (zero external CDN requests)
import "@fontsource/inter/latin-400.css";
import "@fontsource/inter/latin-ext-400.css";
import "@fontsource/inter/latin-600.css";
import "@fontsource/inter/latin-ext-600.css";
import "@fontsource/inter/latin-700.css";
import "@fontsource/inter/latin-ext-700.css";
import "@fontsource/inter/latin-700-italic.css";
import "@fontsource/inter/latin-ext-700-italic.css";
import "@fontsource/inter/latin-800.css";
import "@fontsource/inter/latin-ext-800.css";
import "@fontsource/inter/latin-800-italic.css";
import "@fontsource/inter/latin-ext-800-italic.css";
import "@fontsource/inter/latin-900.css";
import "@fontsource/inter/latin-ext-900.css";
import "@fontsource/inter/latin-900-italic.css";
import "@fontsource/inter/latin-ext-900-italic.css";

import React from "react";
import { createRoot } from "react-dom/client";
import { AgencyPosterPost } from "../concepts/AgencyPosterPost";
import { BrandOverlayPost } from "../concepts/BrandOverlayPost";
import { EditorialCardPost } from "../concepts/EditorialCardPost";
import { ExamSchedulePost } from "../concepts/ExamSchedulePost";
import { ScholarshipExamPost } from "../concepts/ScholarshipExamPost";
import type { ConceptRenderProps } from "../types";
import { StudioEditorApp } from "./StudioEditorApp";

const EDITOR_COMPOSITIONS: Record<string, React.FC<ConceptRenderProps>> = {
  AgencyPosterPost,
  EditorialCardPost,
  ExamSchedulePost,
  BrandOverlayPost,
  ScholarshipExamPost,
};

function mountStudioEditor(): void {
  const rootEl = document.getElementById("studio-editor-root");
  if (!rootEl) {
    return;
  }
  const rawJobId = rootEl.getAttribute("data-job-id");
  const jobId = rawJobId ? Number.parseInt(rawJobId, 10) : Number.NaN;
  if (!Number.isFinite(jobId) || jobId <= 0) {
    rootEl.innerHTML =
      '<div class="alert alert-error">Geçersiz iş kimliği (data-job-id).</div>';
    return;
  }

  const root = createRoot(rootEl);
  root.render(
    <React.StrictMode>
      <StudioEditorApp jobId={jobId} compositions={EDITOR_COMPOSITIONS} />
    </React.StrictMode>
  );
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", mountStudioEditor);
} else {
  mountStudioEditor();
}
