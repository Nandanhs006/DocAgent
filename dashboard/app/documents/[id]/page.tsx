"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useState } from "react";
import { ArrowLeft, Check, X, Clock, AlertCircle } from "lucide-react";
import { API, DocumentRecord } from "@/lib/api";

function sealColor(status: string) {
  if (status === "PERSISTED") return "var(--forest)";
  if (status.startsWith("FAILED")) return "var(--crimson)";
  if (status === "UPLOADED" || status === "QUEUED") return "var(--ochre)";
  return "var(--cobalt)";
}

export default function DocumentDetailPage() {
  const params = useParams<{ id: string }>();
  const docId = params?.id;
  const [doc, setDoc] = useState<DocumentRecord | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [showRawJson, setShowRawJson] = useState(false);

  useEffect(() => {
    if (!docId) return;
    let active = true;
    const fetchDoc = async () => {
      try {
        const res = await fetch(`${API.ingestion}/documents/${docId}`);
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const json = await res.json();
        if (active) {
          setDoc(json);
          setError(null);
        }
      } catch (e) {
        if (active) setError(e instanceof Error ? e.message : "Failed to load document");
      }
    };
    fetchDoc();
    const timer = setInterval(fetchDoc, 2500);
    return () => {
      active = false;
      clearInterval(timer);
    };
  }, [docId]);

  if (error) {
    return (
      <div className="shell">
        <Link href="/" className="btn btn-sm" style={{ marginBottom: 18 }}>
          <ArrowLeft size={13} /> Back to desk
        </Link>
        <div className="alert-banner">
          <AlertCircle size={16} />
          <span>
            Could not load <span className="mono">{docId}</span>: {error}
          </span>
        </div>
      </div>
    );
  }

  if (!doc) {
    return (
      <div className="shell">
        <div className="card" style={{ color: "var(--ink-muted)" }}>
          Pulling routing slip...
        </div>
      </div>
    );
  }

  const reached = new Set(doc.status_history.map((h) => h.status));
  const stages = [
    {
      index: "Step 01",
      label: "S3 / SNS / SQS",
      detail: doc.source_uri || "queued",
      state: reached.has("QUEUED") || reached.has("UPLOADED") ? "done" : "pending",
    },
    {
      index: "Step 02",
      label: "Extraction",
      detail: doc.extraction_method
        ? `${doc.extraction_method} (${doc.page_count ?? 1}p)`
        : "waiting",
      state:
        doc.status === "FAILED_EXTRACTION"
          ? "failed"
          : doc.extraction_method
          ? "done"
          : reached.has("EXTRACTING")
          ? "active"
          : "pending",
    },
    {
      index: "Step 03",
      label: "Claude Opus 4.8",
      detail: doc.domain ? `${doc.domain} / ${doc.document_type}` : "waiting",
      state: reached.has("STRUCTURED")
        ? "done"
        : reached.has("CLASSIFIED")
        ? "active"
        : "pending",
    },
    {
      index: "Step 04",
      label: "Eval & Judge",
      detail:
        typeof doc.evaluation_score === "number"
          ? `${(doc.evaluation_score * 100).toFixed(1)}% · ${doc.evaluation_passed ? "PASS" : "FAIL"}`
          : "waiting",
      state:
        doc.status === "FAILED_VALIDATION"
          ? "failed"
          : reached.has("EVALUATED")
          ? "done"
          : "pending",
    },
    {
      index: "Step 05",
      label: "MCP Router",
      detail: doc.selected_mcp_tool || "waiting",
      state:
        doc.status === "FAILED_MCP" ? "failed" : reached.has("MCP_ROUTED") ? "done" : "pending",
    },
    {
      index: "Step 06",
      label: "Data Product",
      detail: doc.downstream_record_id
        ? `${doc.target_data_product} -> ${doc.downstream_record_id}`
        : doc.target_data_product || "waiting",
      state:
        doc.status === "PERSISTED"
          ? "done"
          : doc.status === "FAILED_PERSISTENCE"
          ? "failed"
          : "pending",
    },
  ];

  const entries = Object.entries(doc.extracted_data || {});
  const judgeIssues = doc.evaluation_details?.judge?.issues || [];

  return (
    <div className="shell">
      <div className="docket-head">
        <div>
          <Link href="/" className="btn btn-sm btn-ghost">
            <ArrowLeft size={13} /> Back to intake ledger
          </Link>
          <h1 className="docket-title">{doc.filename}</h1>
          <div className="docket-meta">
            <span>id: {doc.document_id}</span>
            <span>&middot;</span>
            <span>sha256: {doc.content_hash.slice(0, 14)}…</span>
            <span>&middot;</span>
            <span>attempts: {doc.retry_count + 1}</span>
            {doc.extraction_method && (
              <>
                <span>&middot;</span>
                <span>parser: {doc.extraction_method}</span>
              </>
            )}
          </div>
        </div>
        <div
          className="seal-large"
          style={{ color: sealColor(doc.status), marginTop: 10 }}
        >
          {doc.status}
        </div>
      </div>

      <section className="flow-rail" aria-label="Pipeline trace">
        {stages.map((st) => (
          <div key={st.index} className={`flow-step ${st.state}`}>
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between" }}>
              <span className="flow-index">{st.index}</span>
              {st.state === "done" && <Check size={14} color="var(--forest)" strokeWidth={2.5} />}
              {st.state === "failed" && <X size={14} color="var(--crimson)" strokeWidth={2.5} />}
              {(st.state === "active" || st.state === "pending") && (
                <Clock size={13} color="var(--ink-muted)" />
              )}
            </div>
            <div className="flow-label">{st.label}</div>
            <div className="flow-detail">{st.detail}</div>
          </div>
        ))}
      </section>

      {doc.error_message && (
        <div className="alert-banner">
          <AlertCircle size={16} />
          <div>
            <strong>Pipeline halted:</strong>{" "}
            <span className="mono">{doc.error_message}</span>
          </div>
        </div>
      )}

      <div className="detail-grid">
        <div className="card">
          <div className="section-header">
            <h2 className="section-title">Extracted fields</h2>
            <button
              className="btn btn-sm btn-ghost"
              onClick={() => setShowRawJson((v) => !v)}
            >
              {showRawJson ? "Table view" : "Raw JSON"}
            </button>
          </div>
          {showRawJson || entries.length === 0 ? (
            <pre>{JSON.stringify(doc.extracted_data, null, 2)}</pre>
          ) : (
            <table className="kv-table">
              <tbody>
                {entries.map(([k, v]) => (
                  <tr key={k}>
                    <td className="kv-key">{k}</td>
                    <td className="kv-val">
                      {typeof v === "object" && v !== null ? (
                        <span className="mono" style={{ fontSize: 11 }}>
                          {JSON.stringify(v)}
                        </span>
                      ) : (
                        String(v)
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          <div className="docket-meta" style={{ marginTop: 12 }}>
            <span>model: {doc.model_used || "—"}</span>
            <span>&middot;</span>
            <span>
              confidence:{" "}
              {typeof doc.confidence === "number"
                ? `${(doc.confidence * 100).toFixed(1)}%`
                : "—"}
            </span>
          </div>
        </div>

        <div className="card">
          <div className="section-header">
            <h2 className="section-title">Evaluation &amp; Judge</h2>
            <span className="section-kicker">
              {doc.evaluation_details?.judge?.judge_mode || "rubric"}
            </span>
          </div>
          <table className="kv-table" style={{ marginBottom: 12 }}>
            <tbody>
              <tr>
                <td className="kv-key">overall_score</td>
                <td className="kv-val mono">
                  {typeof doc.evaluation_score === "number"
                    ? `${(doc.evaluation_score * 100).toFixed(1)}%`
                    : "—"}
                </td>
              </tr>
              <tr>
                <td className="kv-key">schema_valid</td>
                <td className="kv-val">
                  {doc.evaluation_details?.deterministic?.schema_valid ? "Yes" : "No"}
                </td>
              </tr>
              <tr>
                <td className="kv-key">judge_verdict</td>
                <td className="kv-val">
                  {doc.evaluation_details?.judge?.reason || "Pending evaluation."}
                </td>
              </tr>
            </tbody>
          </table>
          {judgeIssues.length > 0 && (
            <ul className="issue-list">
              {judgeIssues.map((issue, idx) => (
                <li key={idx}>{issue}</li>
              ))}
            </ul>
          )}
        </div>

        <div className="card">
          <div className="section-header">
            <h2 className="section-title">MCP routing envelope</h2>
            <span className="section-kicker">{doc.selected_mcp_tool || "—"}</span>
          </div>
          <pre>{JSON.stringify(doc.mcp_response, null, 2)}</pre>
        </div>

        <div className="card">
          <div className="section-header">
            <h2 className="section-title">Audit log</h2>
            <span className="section-kicker">{doc.status_history.length} events</span>
          </div>
          <div className="timeline">
            {doc.status_history.map((h, i) => {
              const cls = h.status.startsWith("FAILED")
                ? "fail"
                : h.status === "PERSISTED"
                ? "ok"
                : "";
              return (
                <div key={`${h.status}-${i}`} className="timeline-item">
                  <span className={`timeline-dot ${cls}`} />
                  <div>
                    <div className="mono" style={{ fontWeight: 600, fontSize: 11.5 }}>
                      {h.status}
                    </div>
                    <div className="mono" style={{ color: "var(--ink-muted)", fontSize: 10.5 }}>
                      {h.timestamp}
                    </div>
                    {h.note && (
                      <div style={{ fontSize: 12.5, color: "var(--ink-soft)", marginTop: 2 }}>
                        {h.note}
                      </div>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      </div>

      {doc.normalized_preview && (
        <div className="card" style={{ marginTop: 18 }}>
          <div className="section-header">
            <h2 className="section-title">Normalized text preview</h2>
            <span className="section-kicker">
              {doc.extraction_method || "extracted"} output
            </span>
          </div>
          <pre>{doc.normalized_preview}</pre>
        </div>
      )}
    </div>
  );
}
