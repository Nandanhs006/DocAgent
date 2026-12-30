"""Upload sample documents to the running ingestion service and trace completion."""

import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
SAMPLES = [
    "hr_offer_letter_001.pdf",
    "hr_onboarding_form_002.docx",
    "procurement_po_001.pdf",
    "procurement_po_scan_003.png",
    "finance_invoice_001.pdf",
    "finance_invoice_scan_002.pdf",
]
INGESTION_URL = "http://localhost:8001"


def main() -> None:
    doc_ids: list[tuple[str, str]] = []
    with httpx.Client(timeout=20.0) as client:
        for name in SAMPLES:
            path = ROOT / "documents" / "samples" / name
            if not path.exists():
                print(f"Missing sample: {path}")
                continue
            with path.open("rb") as f:
                resp = client.post(
                    f"{INGESTION_URL}/documents",
                    files={"file": (name, f, "application/octet-stream")},
                )
            resp.raise_for_status()
            data = resp.json()
            doc_ids.append((name, data["document_id"]))
            print(f"Uploaded {name:30s} -> {data['document_id']} ({data['status']})")

        print("\nPolling asynchronous pipeline...")
        pending = dict(doc_ids)
        deadline = time.monotonic() + 45.0
        terminal = {
            "PERSISTED",
            "FAILED_EXTRACTION",
            "FAILED_VALIDATION",
            "FAILED_MCP",
            "FAILED_PERSISTENCE",
        }
        while pending and time.monotonic() < deadline:
            for name, doc_id in list(pending.items()):
                r = client.get(f"{INGESTION_URL}/documents/{doc_id}/status")
                if r.status_code != 200:
                    continue
                st = r.json()
                if st["status"] in terminal:
                    print(
                        f"  [{st['status']:17s}] {name:30s} | "
                        f"method={st.get('extraction_method') or '-':8s} | "
                        f"domain={st.get('domain') or '-':13s} | "
                        f"tool={st.get('selected_mcp_tool') or '-':21s} | "
                        f"score={st.get('evaluation_score')}"
                    )
                    del pending[name]
            if pending:
                time.sleep(0.5)

        if pending:
            print(f"Timed out waiting for: {list(pending.keys())}")
            sys.exit(1)


if __name__ == "__main__":
    main()
