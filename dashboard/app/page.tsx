"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { RefreshCw, Upload, ArrowUpRight, AlertTriangle } from "lucide-react";
import { API, DocumentRecord, HealthSummary } from "@/lib/api";

function statusBadge(status: string) {
  if (status === "PERSISTED") return "badge badge-green";
  if (status.startsWith("FAILED")) return "badge badge-rose";
  if (status === "UPLOADED" || status === "QUEUED") return "badge badge-amber";
  return "badge badge-blue";
}

function methodBadge(method: string | null) {
  if (!method) return "badge badge-muted";
  return method === "textract" ? "badge badge-violet" : "badge badge-blue";
}

export default function DashboardPage() {
  const [docs, setDocs] = useState<DocumentRecord[]>([]);
  const [summary, setSummary] = useState<HealthSummary>({
    queueDepth: 0,
    dlqDepth: 0,
    mcpTools: 0,
    employees: 0,
    vendors: 0,
    purchaseOrders: 0,
    invoices: 0,
    expenses: 0,
  });
  const [filter, setFilter] = useState<string>("all");
  const [uploading, setUploading] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [uploadMsg, setUploadMsg] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const loadData = useCallback(async () => {
    try {
      const [docsRes, ingRes, mcpRes, hrRes, procRes, finRes] = await Promise.allSettled([
        fetch(`${API.ingestion}/documents?limit=100`),
        fetch(`${API.ingestion}/health`),
        fetch(`${API.mcp}/health`),
        fetch(`${API.hr}/health`),
        fetch(`${API.procurement}/health`),
        fetch(`${API.finance}/health`),
      ]);

      if (docsRes.status === "fulfilled" && docsRes.value.ok) {
        setDocs(await docsRes.value.json());
        setError(null);
      } else {
        setError("Cannot reach ingestion-service on " + API.ingestion);
      }

      const next: HealthSummary = {
        queueDepth: 0,
        dlqDepth: 0,
        mcpTools: 0,
        employees: 0,
        vendors: 0,
        purchaseOrders: 0,
        invoices: 0,
        expenses: 0,
      };
      if (ingRes.status === "fulfilled" && ingRes.value.ok) {
        const j = await ingRes.value.json();
        next.queueDepth = j.queue_depth ?? 0;
        next.dlqDepth = j.dlq_depth ?? 0;
      }
      if (mcpRes.status === "fulfilled" && mcpRes.value.ok) {
        const j = await mcpRes.value.json();
        next.mcpTools = j.tools_registered ?? 0;
      }
      if (hrRes.status === "fulfilled" && hrRes.value.ok) {
        const j = await hrRes.value.json();
        next.employees = j.employees_count ?? 0;
      }
      if (procRes.status === "fulfilled" && procRes.value.ok) {
        const j = await procRes.value.json();
        next.vendors = j.vendors_count ?? 0;
        next.purchaseOrders = j.purchase_orders_count ?? 0;
      }
      if (finRes.status === "fulfilled" && finRes.value.ok) {
        const j = await finRes.value.json();
        next.invoices = j.invoices_count ?? 0;
        next.expenses = j.expenses_count ?? 0;
      }
      setSummary(next);
    } catch {
      setError("Failed to refresh dashboard data.");
    }
  }, []);

  useEffect(() => {
    loadData();
    const timer = setInterval(loadData, 3000);
    return () => clearInterval(timer);
  }, [loadData]);

  const handleUpload = async (files: FileList | null) => {
    if (!files || files.length === 0) return;
    setUploading(true);
    setUploadMsg(null);
    try {
      const ids: string[] = [];
      for (const file of Array.from(files)) {
        const form = new FormData();
        form.append("file", file);
        const res = await fetch(`${API.ingestion}/documents`, {
          method: "POST",
          body: form,
        });
        if (!res.ok) {
          const detail = await res.text();
          throw new Error(detail);
        }
        const json = await res.json();
        ids.push(json.document_id);
      }
      setUploadMsg(`Queued ${ids.length} document(s): ${ids.join(", ")}`);
      await loadData();
    } catch (e) {
      setUploadMsg(`Upload failed: ${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setUploading(false);
    }
  };

  const persisted = docs.filter((d) => d.status === "PERSISTED").length;
  const textractCount = docs.filter((d) => d.extraction_method === "textract").length;
  const nativeCount = docs.filter((d) => d.extraction_method === "native").length;
  const scored = docs.filter((d) => typeof d.evaluation_score === "number");
  const avgScore =
    scored.length > 0
      ? (scored.reduce((acc, d) => acc + (d.evaluation_score ?? 0), 0) / scored.length) * 100
      : null;

  const filtered = docs.filter((d) => {
    if (filter === "all") return true;
    if (filter === "failed") return d.status.startsWith("FAILED");
    return d.domain === filter;
  });

  return (
    <div className="shell">
      <header className="topbar">
        <div className="brand">
          <div className="brand-mark">DA</div>
          <div>
            <h1>DocAgent</h1>
            <p>S3 &rarr; SNS &rarr; SQS &rarr; Textract/Native &rarr; Claude Opus 4.8 &rarr; Eval &rarr; MCP &rarr; Data Products</p>
          </div>
        </div>
        <button className="btn" onClick={loadData}>
          <RefreshCw size={14} /> Refresh
        </button>
      </header>

      {error && (
        <div className="card" style={{ borderColor: "var(--rose)", marginBottom: 16, display: "flex", alignItems: "center", gap: 8, color: "var(--rose)" }}>
          <AlertTriangle size={16} />
          <span>{error}</span>
        </div>
      )}

      <div className="kpi-grid">
        <div className="card">
          <div className="kpi-label">Documents</div>
          <div className="kpi-value">{docs.length}</div>
          <div className="kpi-sub">{persisted} persisted end-to-end</div>
        </div>
        <div className="card">
          <div className="kpi-label">Extraction Split</div>
          <div className="kpi-value">
            {nativeCount} / {textractCount}
          </div>
          <div className="kpi-sub">native vs textract</div>
        </div>
        <div className="card">
          <div className="kpi-label">Avg Eval Score</div>
          <div className="kpi-value">{avgScore === null ? "—" : `${avgScore.toFixed(1)}%`}</div>
          <div className="kpi-sub">{scored.length} evaluated</div>
        </div>
        <div className="card">
          <div className="kpi-label">SQS / DLQ</div>
          <div className="kpi-value">
            {summary.queueDepth} / {summary.dlqDepth}
          </div>
          <div className="kpi-sub">in-flight / dead-letter</div>
        </div>
        <div className="card">
          <div className="kpi-label">Data Products</div>
          <div className="kpi-value" style={{ fontSize: 16, lineHeight: 1.45 }}>
            HR {summary.employees} &middot; Proc {summary.vendors + summary.purchaseOrders} &middot; Fin{" "}
            {summary.invoices + summary.expenses}
          </div>
          <div className="kpi-sub">{summary.mcpTools} MCP tools live</div>
        </div>
      </div>

      <div
        className={`upload-zone ${dragging ? "dragging" : ""}`}
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDragging(false);
          handleUpload(e.dataTransfer.files);
        }}
      >
        <div>
          <div style={{ fontWeight: 600, fontSize: 14, marginBottom: 4 }}>
            Upload business documents (PDF, DOCX, PNG, JPG)
          </div>
          <div style={{ fontSize: 12, color: "var(--muted)" }}>
            Files land in S3, fan out through SNS to SQS, and run asynchronously through the pipeline.
          </div>
          {uploadMsg && (
            <div style={{ fontSize: 12, color: "var(--accent)", marginTop: 6 }} className="mono">
              {uploadMsg}
            </div>
          )}
        </div>
        <div>
          <input
            ref={fileInputRef}
            type="file"
            multiple
            accept=".pdf,.docx,.png,.jpg,.jpeg"
            style={{ display: "none" }}
            onChange={(e) => handleUpload(e.target.files)}
          />
          <button
            className="btn btn-primary"
            disabled={uploading}
            onClick={() => fileInputRef.current?.click()}
          >
            <Upload size={14} /> {uploading ? "Uploading..." : "Select Files"}
          </button>
        </div>
      </div>

      <div className="tabs">
        {[
          { key: "all", label: "All" },
          { key: "hr_onboarding", label: "HR Onboarding" },
          { key: "procurement", label: "Procurement" },
          { key: "finance", label: "Finance" },
          { key: "failed", label: "Failed / DLQ" },
        ].map((t) => (
          <button
            key={t.key}
            className={`tab ${filter === t.key ? "active" : ""}`}
            onClick={() => setFilter(t.key)}
          >
            {t.label}
          </button>
        ))}
      </div>

      <div className="card table-wrap">
        <table>
          <thead>
            <tr>
              <th>Document</th>
              <th>Status</th>
              <th>Method</th>
              <th>Domain / Type</th>
              <th>MCP Tool</th>
              <th>Eval</th>
              <th>Destination</th>
              <th>Retries</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            {filtered.length === 0 ? (
              <tr>
                <td colSpan={9} style={{ textAlign: "center", color: "var(--muted)", padding: 28 }}>
                  No documents yet. Drop a PDF, DOCX, or PNG above or run <span className="mono">scripts/demo_pipeline.py</span>.
                </td>
              </tr>
            ) : (
              filtered.map((doc) => (
                <tr key={doc.document_id}>
                  <td>
                    <div style={{ fontWeight: 600 }}>{doc.filename}</div>
                    <div className="mono" style={{ color: "var(--muted)", fontSize: 11 }}>
                      {doc.document_id}
                    </div>
                  </td>
                  <td>
                    <span className={statusBadge(doc.status)}>{doc.status}</span>
                  </td>
                  <td>
                    <span className={methodBadge(doc.extraction_method)}>
                      {doc.extraction_method || "—"}
                    </span>
                  </td>
                  <td>
                    <div>{doc.domain || "—"}</div>
                    <div style={{ fontSize: 11, color: "var(--muted)" }}>{doc.document_type || ""}</div>
                  </td>
                  <td className="mono">{doc.selected_mcp_tool || "—"}</td>
                  <td className="mono">
                    {typeof doc.evaluation_score === "number"
                      ? `${(doc.evaluation_score * 100).toFixed(0)}%`
                      : "—"}
                  </td>
                  <td>
                    <div style={{ fontSize: 12 }}>{doc.target_data_product || "—"}</div>
                    {doc.downstream_record_id && (
                      <div className="mono" style={{ fontSize: 11, color: "var(--green)" }}>
                        {doc.downstream_record_id}
                      </div>
                    )}
                  </td>
                  <td className="mono">{doc.retry_count}</td>
                  <td>
                    <Link className="btn" href={`/documents/${doc.document_id}`}>
                      Trace <ArrowUpRight size={13} />
                    </Link>
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}
