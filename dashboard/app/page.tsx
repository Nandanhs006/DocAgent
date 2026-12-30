"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowRight, RefreshCw, Upload, AlertCircle } from "lucide-react";
import { API, DocumentRecord, HealthSummary } from "@/lib/api";

function statusStamp(status: string) {
  if (status === "PERSISTED") return "stamp stamp-green";
  if (status.startsWith("FAILED")) return "stamp stamp-crimson";
  if (status === "UPLOADED" || status === "QUEUED") return "stamp stamp-ochre";
  return "stamp stamp-cobalt";
}

function methodStamp(method: string | null) {
  if (!method) return "stamp stamp-muted";
  return method === "textract" ? "stamp stamp-cobalt" : "stamp stamp-teal";
}

function shortDomain(domain: string | null) {
  if (!domain) return "—";
  if (domain === "hr_onboarding") return "HR Onboarding";
  if (domain === "procurement") return "Procurement";
  if (domain === "finance") return "Finance";
  return domain;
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
  const [uploadMsg, setUploadMsg] = useState<{ text: string; isErr?: boolean } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [online, setOnline] = useState<boolean>(true);
  const [lastUpdated, setLastUpdated] = useState<string>("");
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
        setOnline(true);
      } else {
        setOnline(false);
        setError(`ingestion-service offline at ${API.ingestion}`);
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
      setLastUpdated(new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" }));
    } catch {
      setOnline(false);
      setError("Could not reach backend services.");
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
          throw new Error(await res.text());
        }
        const json = await res.json();
        ids.push(json.document_id);
      }
      setUploadMsg({ text: `Queued ${ids.length} file(s) -> ${ids.join(", ")}` });
      await loadData();
    } catch (e) {
      setUploadMsg({
        text: `Upload failed: ${e instanceof Error ? e.message : String(e)}`,
        isErr: true,
      });
    } finally {
      setUploading(false);
    }
  };

  const persisted = docs.filter((d) => d.status === "PERSISTED").length;
  const textractCount = docs.filter((d) => d.extraction_method === "textract").length;
  const nativeCount = docs.filter((d) => d.extraction_method === "native").length;
  const failedCount = docs.filter((d) => d.status.startsWith("FAILED")).length;
  const scored = docs.filter((d) => typeof d.evaluation_score === "number");
  const avgScore =
    scored.length > 0
      ? (scored.reduce((acc, d) => acc + (d.evaluation_score ?? 0), 0) / scored.length) * 100
      : null;

  const counts: Record<string, number> = {
    all: docs.length,
    hr_onboarding: docs.filter((d) => d.domain === "hr_onboarding").length,
    procurement: docs.filter((d) => d.domain === "procurement").length,
    finance: docs.filter((d) => d.domain === "finance").length,
    failed: failedCount,
  };

  const filtered = docs.filter((d) => {
    if (filter === "all") return true;
    if (filter === "failed") return d.status.startsWith("FAILED");
    return d.domain === filter;
  });

  return (
    <div className="shell">
      <header className="masthead">
        <div>
          <div className="masthead-eyebrow">
            <span className={`live-dot ${online ? "" : "offline"}`} />
            <span>{online ? "Pipeline live" : "Backend offline"}</span>
            <span>&middot;</span>
            <span>{summary.mcpTools || 11} MCP tools</span>
            {lastUpdated && (
              <>
                <span>&middot;</span>
                <span>synced {lastUpdated}</span>
              </>
            )}
          </div>
          <h1 className="wordmark">
            Doc<em>Agent</em>
          </h1>
          <p className="tagline">Paper in. Checked, routed, and filed records out.</p>
        </div>
        <div className="masthead-actions">
          <button className="btn" onClick={loadData}>
            <RefreshCw size={13} /> Sync desk
          </button>
          <button
            className="btn btn-primary"
            disabled={uploading}
            onClick={() => fileInputRef.current?.click()}
          >
            <Upload size={13} /> {uploading ? "Sending..." : "Upload doc"}
          </button>
        </div>
      </header>

      <div className="pipeline-ribbon">
        <span>S3 ObjectCreated</span>
        <span className="sep">&rarr;</span>
        <span>SNS fan-out</span>
        <span className="sep">&rarr;</span>
        <span>SQS + DLQ</span>
        <span className="sep">&rarr;</span>
        <span>Native / Textract</span>
        <span className="sep">&rarr;</span>
        <span>Claude Opus 4.8</span>
        <span className="sep">&rarr;</span>
        <span>Eval &amp; Judge</span>
        <span className="sep">&rarr;</span>
        <span>MCP Router</span>
        <span className="sep">&rarr;</span>
        <span>HR / Procurement / Finance</span>
      </div>

      {error && (
        <div className="alert-banner">
          <AlertCircle size={16} />
          <span>{error} — run <span className="mono">scripts/run_local.py</span> or <span className="mono">docker compose up</span>.</span>
        </div>
      )}

      <section className="ledger-strip" aria-label="Pipeline metrics">
        <div className="ledger-cell">
          <div className="ledger-label">Total Intake</div>
          <div className="ledger-value serif-num">{docs.length}</div>
          <div className="ledger-sub">{persisted} persisted cleanly</div>
        </div>
        <div className="ledger-cell">
          <div className="ledger-label">Parser Split</div>
          <div className="ledger-value">
            {nativeCount} <span style={{ color: "var(--ink-muted)", fontWeight: 400 }}>/</span>{" "}
            {textractCount}
          </div>
          <div className="ledger-sub">native vs textract OCR</div>
        </div>
        <div className="ledger-cell">
          <div className="ledger-label">Eval Average</div>
          <div className="ledger-value serif-num">
            {avgScore === null ? "—" : `${avgScore.toFixed(0)}%`}
          </div>
          <div className="ledger-sub">{scored.length} scored by judge</div>
        </div>
        <div className="ledger-cell">
          <div className="ledger-label">Queue / DLQ</div>
          <div className="ledger-value">
            {summary.queueDepth}{" "}
            <span style={{ color: "var(--ink-muted)", fontWeight: 400 }}>/</span>{" "}
            <span style={{ color: summary.dlqDepth > 0 ? "var(--crimson)" : "inherit" }}>
              {summary.dlqDepth}
            </span>
          </div>
          <div className="ledger-sub">in-flight vs dead-letter</div>
        </div>
        <div className="ledger-cell">
          <div className="ledger-label">Data Products</div>
          <div className="product-pills">
            <span>
              <em>HR employees</em> <strong>{summary.employees}</strong>
            </span>
            <span>
              <em>Procurement</em> <strong>{summary.vendors + summary.purchaseOrders}</strong>
            </span>
            <span>
              <em>Finance AP</em> <strong>{summary.invoices + summary.expenses}</strong>
            </span>
          </div>
        </div>
      </section>

      <div
        className={`upload-tray ${dragging ? "dragging" : ""}`}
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
          <div className="upload-title">
            Drop documents onto the <em>intake tray</em>
            <span className="format-chips">
              <span className="format-chip">PDF</span>
              <span className="format-chip">DOCX</span>
              <span className="format-chip">PNG</span>
              <span className="format-chip">JPG</span>
            </span>
          </div>
          <div className="upload-meta">
            Uploads return immediately after S3 &rarr; SNS handoff. Processing runs async in the background.
          </div>
          {uploadMsg && (
            <div className={`upload-feedback ${uploadMsg.isErr ? "err" : ""}`}>
              {uploadMsg.text}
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
            className="btn"
            disabled={uploading}
            onClick={() => fileInputRef.current?.click()}
          >
            <Upload size={14} /> {uploading ? "Uploading..." : "Choose files"}
          </button>
        </div>
      </div>

      <div className="tabs-bar">
        <div className="tabs" role="tablist">
          {[
            { key: "all", label: "All filings" },
            { key: "hr_onboarding", label: "HR Onboarding" },
            { key: "procurement", label: "Procurement" },
            { key: "finance", label: "Finance" },
            { key: "failed", label: "Exceptions / DLQ" },
          ].map((t) => (
            <button
              key={t.key}
              role="tab"
              aria-selected={filter === t.key}
              className={`tab ${filter === t.key ? "active" : ""}`}
              onClick={() => setFilter(t.key)}
            >
              {t.label}
              <span className="tab-count">({counts[t.key] ?? 0})</span>
            </button>
          ))}
        </div>
        <div className="table-hint">auto-polling every 3s</div>
      </div>

      <div className="ledger-card">
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Document</th>
                <th>Status</th>
                <th>Extractor</th>
                <th>Classification</th>
                <th>MCP Tool</th>
                <th>Eval</th>
                <th>Filed To</th>
                <th>Tries</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {filtered.length === 0 ? (
                <tr>
                  <td colSpan={9}>
                    <div className="empty-state">
                      <div className="empty-state-title">Nothing in this folder yet.</div>
                      <p style={{ fontSize: 13 }}>
                        Drop a file into the intake tray above or run{" "}
                        <span className="mono">python scripts/demo_pipeline.py</span>.
                      </p>
                    </div>
                  </td>
                </tr>
              ) : (
                filtered.map((doc) => (
                  <tr key={doc.document_id}>
                    <td>
                      <div className="doc-name">{doc.filename}</div>
                      <div className="doc-id">{doc.document_id}</div>
                    </td>
                    <td>
                      <span className={statusStamp(doc.status)}>{doc.status}</span>
                    </td>
                    <td>
                      <span className={methodStamp(doc.extraction_method)}>
                        {doc.extraction_method || "pending"}
                      </span>
                    </td>
                    <td>
                      <div style={{ fontWeight: 500 }}>{shortDomain(doc.domain)}</div>
                      {doc.document_type && (
                        <div className="doc-id">{doc.document_type}</div>
                      )}
                    </td>
                    <td className="mono">{doc.selected_mcp_tool || "—"}</td>
                    <td className="mono" style={{ fontWeight: 600 }}>
                      {typeof doc.evaluation_score === "number"
                        ? `${(doc.evaluation_score * 100).toFixed(0)}%`
                        : "—"}
                    </td>
                    <td>
                      <div style={{ fontSize: 12, color: "var(--ink-soft)" }}>
                        {doc.target_data_product || "—"}
                      </div>
                      {doc.downstream_record_id && (
                        <div className="mono" style={{ fontSize: 11, color: "var(--forest)" }}>
                          {doc.downstream_record_id}
                        </div>
                      )}
                    </td>
                    <td className="mono">{doc.retry_count}</td>
                    <td style={{ textAlign: "right" }}>
                      <Link className="btn btn-sm" href={`/documents/${doc.document_id}`}>
                        Inspect <ArrowRight size={12} />
                      </Link>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>

      <footer className="footer-note">
        <span>DocAgent &middot; Local / AWS Event-Driven Document Desk</span>
        <span>HR :8011 &middot; Procurement :8012 &middot; Finance :8013 &middot; MCP :8005</span>
      </footer>
    </div>
  );
}
