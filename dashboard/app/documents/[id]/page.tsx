"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useState } from "react";
import { ArrowLeft, CheckCircle2, XCircle, Clock } from "lucide-react";
import { API, DocumentRecord } from "@/lib/api";

export default function DocumentDetailPage() {
  const params = useParams<{ id: string }>();
  const docId = params?.id;
  const [doc, setDoc] = useState<DocumentRecord | null>(null);
  const [error, setError] = useState<string | null>(null);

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
        <Link href="/" className="btn" style={{ marginBottom: 16 }}>
          <ArrowLeft size={14} /> Back
        </Link>
        <div className="card" style={{ color: "var(--rose)" }}>
          Error loading {docId}: {error}
        </div>
      </div>
    );
  }

  if (!doc) {
    return (
      <div className="shell">
        <div className="card" style={{ color: "var(--muted)" }}>
          Loading document trace...
        </div>
      </div>
    );
  }

  const reached = new Set(doc.status_history.map((h) => h.status));
  const stages = [
    {
      label: "1. S3 / SNS / SQS",
      detail: doc.source_uri,
      state: reached.has("QUEUED") || reached.has("UPLOADED") ? "done" : "pending",
    },
    {
      label: "2. Extraction",
      detail: doc.extraction_method ? `${doc.extraction_method} (${doc.page_count ?? 1}p)` : "waiting",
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
      label: "3. Claude Opus 4.8",
      detail: doc.domain ? `${doc.domain} / ${doc.document_type}` : "waiting",
      state: reached.has("STRUCTURED") ? "done" : reached.has("CLASSIFIED") ? "active" : "pending",
    },
    {
      label: "4. Eval & Judge",
      detail:
        typeof doc.evaluation_score === "number"
          ? `${(doc.evaluation_score * 100).toFixed(1)}% (${doc.evaluation_passed ? "PASS" : "FAIL"})`
          : "waiting",
      state:
        doc.status === "FAILED_VALIDATION"
          ? "failed"
          : reached.has("EVALUATED")
          ? "done"
          : "pending",
    },
    {
      label: "5. MCP Tool",
      detail: doc.selected_mcp_tool || "waiting",
      state:
        doc.status === "FAILED_MCP" ? "failed" : reached.has("MCP_ROUTED") ? "done" : "pending",
    },
    {
      label: "6. Data Product",
      detail: doc.downstream_record_id
        ? `${doc.target_data_product} (${doc.downstream_record_id})`
        : doc.target_data_product || "waiting",
      state:
        doc.status === "PERSISTED"
          ? "done"
          : doc.status === "FAILED_PERSISTENCE"
          ? "failed"
          : "pending",
    },
  ];

  return (
    <div className="shell">
      <div className="topbar">
        <div>
          <Link href="/" className="btn" style={{ marginBottom: 10 }}>
            <ArrowLeft size={14} /> Dashboard
          </Link>
          <h1 style={{ fontSize: 20, marginTop: 6 }}>{doc.filename}</h1>
          <p className="mono" style={{ fontSize: 12, color: "var(--muted)", marginTop: 4 }}>
            correlation_id={doc.document_id} &middot; sha256={doc.content_hash.slice(0, 16)}... &middot; retries={doc.retry_count}
          </p>
        </div>
        <span
          className={`badge ${
            doc.status === "PERSISTED"
              ? "badge-green"
              : doc.status.startsWith("FAILED")
              ? "badge-rose"
              : "badge-blue"
          }`}
          style={{ fontSize: 13, padding: "6px 12px" }}
        >
          {doc.status}
        </span>
      </div>

      <div className="flow">
        {stages.map((st) => (
          <div key={st.label} className={`flow-step ${st.state}`}>
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: 6 }}>
              <span style={{ fontSize: 12, fontWeight: 700 }}>{st.label}</span>
              {st.state === "done" && <CheckCircle2 size={15} color="var(--green)" />}
              {st.state === "failed" && <XCircle size={15} color="var(--rose)" />}
              {(st.state === "active" || st.state === "pending") && (
                <Clock size={15} color="var(--muted)" />
              )}
            </div>
            <div className="mono" style={{ fontSize: 11, color: "var(--muted)", wordBreak: "break-all" }}>
              {st.detail}
            </div>
          </div>
        ))}
      </div>

      {doc.error_message && (
        <div className="card" style={{ borderColor: "var(--rose)", marginBottom: 16 }}>
          <div className="section-title" style={{ color: "var(--rose)" }}>
            Error Details
          </div>
          <div className="mono" style={{ fontSize: 12 }}>
            {doc.error_message}
          </div>
        </div>
      )}

      <div className="detail-grid">
        <div className="card">
          <div className="section-title">Extracted Structured Data</div>
          <pre>{JSON.stringify(doc.extracted_data, null, 2)}</pre>
          <div className="section-title" style={{ marginTop: 14 }}>
            Model Metadata
          </div>
          <div className="mono" style={{ fontSize: 12, color: "var(--muted)" }}>
            model={doc.model_used || "—"} | confidence=
            {typeof doc.confidence === "number" ? `${(doc.confidence * 100).toFixed(1)}%` : "—"}
          </div>
        </div>

        <div className="card">
          <div className="section-title">Evaluation &amp; Judge Output</div>
          <pre>{JSON.stringify(doc.evaluation_details, null, 2)}</pre>
        </div>

        <div className="card">
          <div className="section-title">MCP Tool Response</div>
          <pre>{JSON.stringify(doc.mcp_response, null, 2)}</pre>
        </div>

        <div className="card">
          <div className="section-title">Status Transition Timeline</div>
          <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
            {doc.status_history.map((h, i) => (
              <div
                key={`${h.status}-${i}`}
                style={{
                  borderLeft: "2px solid var(--border)",
                  paddingLeft: 10,
                  fontSize: 12,
                }}
              >
                <div style={{ fontWeight: 600 }}>{h.status}</div>
                <div className="mono" style={{ color: "var(--muted)", fontSize: 11 }}>
                  {h.timestamp}
                </div>
                {h.note && <div style={{ color: "var(--muted)", marginTop: 2 }}>{h.note}</div>}
              </div>
            ))}
          </div>
        </div>
      </div>

      {doc.normalized_preview && (
        <div className="card" style={{ marginTop: 16 }}>
          <div className="section-title">Normalized Document Preview</div>
          <pre>{doc.normalized_preview}</pre>
        </div>
      )}
    </div>
  );
}
