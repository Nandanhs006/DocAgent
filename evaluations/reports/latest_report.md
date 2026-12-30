# Evaluation Report — eval-20261230-210102

- **LLM Mode:** `mock` (local-heuristic-mock (Bedrock Claude Opus 4.8 adapter ready))
- **Textract Mode:** `mock`
- **Judge Mode:** `local_rubric`
- **Documents Evaluated:** 9

## Summary Metrics

| Metric | Value |
| --- | --- |
| Classification Accuracy | 100.0% |
| Document Type Accuracy | 100.0% |
| Extraction Method Accuracy | 100.0% |
| Field Extraction Accuracy | 100.0% |
| Required Field Completeness | 100.0% |
| Tool Selection Accuracy | 100.0% |
| Tool Argument Correctness | 100.0% |
| Schema Validity Rate | 100.0% |
| Average Judge Score | 100.0% |
| End-to-End Success Rate | 100.0% |

## Per-Document Results

| Document | Method | Domain | Tool | Field Acc | Judge | Product | E2E |
| --- | --- | --- | --- | --- | --- | --- | --- |
| hr_offer_letter_001.pdf | native | hr_onboarding | create_employee | 100% | 1.00 | hr-data-product | PASS |
| hr_onboarding_form_002.docx | native | hr_onboarding | create_employee | 100% | 1.00 | hr-data-product | PASS |
| hr_scanned_offer_003.pdf | textract | hr_onboarding | create_employee | 100% | 1.00 | hr-data-product | PASS |
| procurement_po_001.pdf | native | procurement | create_purchase_order | 100% | 1.00 | procurement-data-product | PASS |
| procurement_vendor_reg_002.docx | native | procurement | create_vendor | 100% | 1.00 | procurement-data-product | PASS |
| procurement_po_scan_003.png | textract | procurement | create_purchase_order | 100% | 1.00 | procurement-data-product | PASS |
| finance_invoice_001.pdf | native | finance | create_invoice | 100% | 1.00 | finance-data-product | PASS |
| finance_invoice_scan_002.pdf | textract | finance | create_invoice | 100% | 1.00 | finance-data-product | PASS |
| finance_receipt_003.png | textract | finance | record_expense | 100% | 1.00 | finance-data-product | PASS |
