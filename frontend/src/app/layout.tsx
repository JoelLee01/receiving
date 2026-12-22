import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "사입 입고",
  description: "장끼 중심 로컬 사입 입고 작업대",
  icons: {
    icon: [{ url: "/favicon.ico", sizes: "any" }],
    shortcut: "/favicon.ico",
  },
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="ko">
      <body>{children}</body>
    </html>
  );
}
