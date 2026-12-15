/**
 * 后端 API 类型定义（与 backend/app/schemas 对应，§9.1 契约）。
 */

export interface User {
  id: string;
  email: string;
  created_at: string;
}

export interface AuthResponse {
  token: string;
  user: User;
}

export interface Project {
  id: string;
  name: string;
  description: string;
  status: string;
  created_at: string;
  updated_at: string;
}

export interface DatasetBrief {
  id: string;
  name: string;
  status: string;
  format: string | null;
  row_count: number | null;
}

export interface ColumnProfile {
  name: string;
  type: string;
  missing_count: number;
  missing_rate: number;
  unique_count: number;
  is_constant: boolean;
  p5: number | null;
  p50: number | null;
  p95: number | null;
  mean: number | null;
  min: number | null;
  max: number | null;
  outlier_count: number | null;
}

export interface DatasetProfile {
  row_count: number;
  column_count: number;
  columns: ColumnProfile[];
  full_row_duplicates: number;
  duplicate_example_row_ids: number[];
  warnings: string[];
  dataset_summary: string;
}

export interface DatasetDetail extends DatasetBrief {
  original_filename: string;
  columns: { names: string[]; types: Record<string, string> } | null;
  profile: DatasetProfile | null;
  created_at: string;
}

export interface PreviewPage {
  columns: string[];
  rows: Record<string, unknown>[];
  total: number;
  page: number;
  page_size: number;
}

export interface CodeVersion {
  id: string;
  language: string;
  version: number;
  content: string | null;
  source: string;
  parent_version_id: string | null;
  created_at: string;
}

export interface ExecutionOut {
  id: string;
  kind: string;
  trigger: string;
  status: string;
  started_at: string | null;
  finished_at: string | null;
  duration_ms: number | null;
  error: { stage: string; message: string; line: number | null; stderr_tail: string | null } | null;
  artifact_ids: string[];
  code_version_id?: string;
}

export interface CurrentCodeOut {
  language: string;
  version: number | null;
  content: string | null;
  versions: CodeVersion[];
  latest_execution: ExecutionOut | null;
}

export interface ArtifactOut {
  id: string;
  kind: string;
  uri: string;
  status: string;
  content_hash: string | null;
  meta: Record<string, unknown>;
  produced_by_execution_id: string | null;
  produced_at: string | null;
  created_at: string;
}

export interface RunBrief {
  id: string;
  status: string;
  waiting_on: Record<string, unknown> | null;
  updated_at: string | null;
}

export interface ArtifactPointer {
  kind: string;
  id: string;
  status: string;
  produced_at: string | null;
}

export interface ProjectDetail extends Project {
  datasets: DatasetBrief[];
  current_run: RunBrief | null;
  artifacts: ArtifactPointer[];
}

export interface ProjectListResponse {
  items: Project[];
  total: number;
  page: number;
  page_size: number;
}

export interface ApiError {
  code: string;
  message: string;
}
