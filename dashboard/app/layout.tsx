import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "DocAgent — Document Intelligence Platform",
  description:
    "Event-driven pipeline: S3, SNS, SQS, Textract, Bedrock Claude Opus 4.8, standalone MCP router, and domain data products.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
