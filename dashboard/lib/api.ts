export const API = {
  ingestion: process.env.NEXT_PUBLIC_INGESTION_API_URL || "http://localhost:8001",
  mcp: process.env.NEXT_PUBLIC_MCP_API_URL || "http://localhost:8005",
  hr: process.env.NEXT_PUBLIC_HR_API_URL || "http://localhost:8011",
  procurement: process.env.NEXT_PUBLIC_PROCUREMENT_API_URL || "http://localhost:8012",
  finance: process.env.NEXT_PUBLIC_FINANCE_API_URL || "http://localhost:8013",
};

export interface StatusHistoryEntry {
  status: string;
  timestamp: string;
  note?: string;
}

export interface DocumentRecord {
  document_id: string;
  filename: string;
  source_uri: string;
  content_hash: string;
  file_type: string;
  status: string;
  retry_count: number;
  extraction_method: string | null;
  model_used: string | null;
  domain: string | null;
  document_type: string | null;
  confidence: number | null;
  selected_mcp_tool: string | null;
  target_data_product: string | null;
  downstream_record_id: string | null;
  evaluation_score: number | null;
  evaluation_passed: boolean | null;
  extracted_data: Record<string, unknown>;
  evaluation_details: {
    passed?: boolean;
    overall_score?: number;
    deterministic?: {
      schema_valid?: boolean;
      schema_errors?: string[];
      missing_required_fields?: string[];
      required_field_completeness?: number;
      field_accuracy?: number;
    };
    judge?: {
      score?: number;
      correct?: boolean;
      issues?: string[];
      reason?: string;
      judge_mode?: string;
      judge_model?: string;
    };
  };
  mcp_response: Record<string, unknown>;
  normalized_preview: string;
  page_count: number | null;
  error_message: string | null;
  status_history: StatusHistoryEntry[];
  created_at: string;
  updated_at: string;
}

export interface HealthSummary {
  queueDepth: number;
  dlqDepth: number;
  mcpTools: number;
  employees: number;
  vendors: number;
  purchaseOrders: number;
  invoices: number;
  expenses: number;
}
