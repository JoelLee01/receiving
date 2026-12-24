import type { Metadata } from "next";
import { Noto_Sans_KR } from "next/font/google";
import "./globals.css";
import "./dark.css";

// 빌드할 때 내려받아 함께 배포한다. 실행 중에는 외부 글꼴 서버를 호출하지 않는다.
const notoSansKr = Noto_Sans_KR({
  subsets: ["latin"],
  display: "swap",
  variable: "--font-kr",
});

export const metadata: Metadata = {
  title: "OCR 입고",
  description: "장끼 중심 로컬 사입 입고 작업대",
  icons: {
    icon: [{ url: "/favicon.ico", sizes: "any" }],
    shortcut: "/favicon.ico",
  },
};

/** 첫 화면을 그리기 전에 저장된 테마를 적용한다. 키는 ThemeToggle 과 같아야 한다. */
const THEME_SCRIPT = `(function(){try{if(localStorage.getItem("saip.theme")==="dark")document.documentElement.setAttribute("data-theme","dark")}catch(e){}})()`;

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="ko" className={notoSansKr.variable} suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: THEME_SCRIPT }} />
      </head>
      <body>{children}</body>
    </html>
  );
}
