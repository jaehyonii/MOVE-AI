import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "MOVE Insight | Global Logistics Risk Copilot",
  description:
    "글로벌 물류 위기 뉴스를 실제 항차·화물 영향과 근거 기반 보고서로 연결하는 AI 코파일럿",
};

const socialDescription =
  "글로벌 물류 위기 뉴스를 실제 항차·화물 영향과 근거 기반 보고서로 연결하는 AI 코파일럿";

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="ko">
      <head>
        <meta property="og:type" content="website" />
        <meta property="og:title" content="MOVE Insight | Global Logistics Risk Copilot" />
        <meta property="og:description" content={socialDescription} />
        <meta property="og:image" content="/og.png" />
        <meta name="twitter:card" content="summary_large_image" />
        <meta name="twitter:title" content="MOVE Insight | Global Logistics Risk Copilot" />
        <meta name="twitter:description" content={socialDescription} />
        <meta name="twitter:image" content="/og.png" />
      </head>
      <body>{children}</body>
    </html>
  );
}
