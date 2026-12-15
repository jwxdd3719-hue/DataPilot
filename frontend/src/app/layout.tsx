import type { Metadata } from "next";
import { Providers } from "@/lib/store";
import "./globals.css";

export const metadata: Metadata = {
  title: "DataPilot",
  description: "AI 数据分析学习与实践平台",
};

export default function RootLayout({
  children,
}: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="zh-CN">
      <body className="antialiased">
        <Providers>{children}</Providers>
      </body>
    </html>
  );
}
