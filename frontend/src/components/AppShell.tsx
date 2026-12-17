"use client";

import { useEffect, useState } from "react";
import { APP_VERSION } from "../lib/api";

export type AppSection =
  | "workbench"
  | "orderDesk"
  | "vault"
  | "suppliers"
  | "orders"
  | "misong"
  | "history"
  | "settings"
  | "review";

const NAV: Array<{ id: AppSection; label: string; icon: string }> = [
  { id: "workbench", label: "입고 작업대", icon: "▣" },
  { id: "orderDesk", label: "발주 작업대", icon: "▦" },
  { id: "vault", label: "장끼 보관함", icon: "▤" },
  { id: "suppliers", label: "거래처 관리", icon: "◎" },
  { id: "orders", label: "발주 내역", icon: "☰" },
  { id: "misong", label: "미송·교환", icon: "⇄" },
  { id: "history", label: "처리 이력", icon: "◷" },
  { id: "settings", label: "설정", icon: "⚙" },
];

const BRAND_LABEL_KEY = "saip.localBrandLabel";

type Props = {
  section: AppSection;
  onNavigate: (section: AppSection) => void;
  healthOk: boolean | null;
  children: React.ReactNode;
};

export default function AppShell({ section, onNavigate, healthOk, children }: Props) {
  const activeNav = section === "review" ? "workbench" : section;
  // 입고/발주 작업대는 엑셀·장끼 면적을 위해 좌측 네비 숨김.
  const hideNav = section === "workbench" || section === "orderDesk" || section === "review";
  const deskFocus = section === "orderDesk" || section === "workbench" || section === "review";
  const [brandLabel, setBrandLabel] = useState("이 PC");

  useEffect(() => {
    try {
      const saved = window.localStorage.getItem(BRAND_LABEL_KEY);
      if (saved?.trim()) setBrandLabel(saved.trim());
    } catch {
      // localStorage unavailable — keep default
    }
  }, [section]);

  return (
    <div className={`saip-shell ${deskFocus ? "is-desk-focus" : ""} ${hideNav ? "is-nav-hidden" : ""}`}>
      {!hideNav ? (
        <aside className="saip-sidebar" aria-label="주 메뉴">
          <div className="saip-brand">
            <span className="saip-brand-mark" aria-hidden="true">
              入
            </span>
            <div>
              <strong>사입 입고</strong>
              <small>Local · {brandLabel}</small>
            </div>
          </div>

          <nav className="saip-nav">
            {NAV.map((item) => (
              <button
                key={item.id}
                type="button"
                className={activeNav === item.id ? "is-active" : ""}
                title={item.label}
                onClick={() => onNavigate(item.id)}
              >
                <span className="saip-nav-icon" aria-hidden="true">
                  {item.icon}
                </span>
                {item.label}
              </button>
            ))}
          </nav>

          <div className="saip-sidebar-foot">
            <p className={`saip-health ${healthOk ? "is-ok" : healthOk === false ? "is-bad" : ""}`}>
              <span aria-hidden="true">●</span>
              {healthOk === true
                ? "로컬 PC 실행 중"
                : healthOk === false
                  ? "백엔드 연결 안 됨"
                  : "연결 확인 중…"}
            </p>
            <small>v{APP_VERSION}</small>
          </div>
        </aside>
      ) : null}

      <div className="saip-main">
        {healthOk === false ? (
          <div className="saip-offline-banner" role="status">
            <strong>백엔드 없이 화면만 열림</strong>
            <span>
              입고·OCR·발주 저장은 PC에서 API(:8000)를 켠 로컬 UI에서 사용하세요. 이 클라우드 주소는 미리보기용입니다.
            </span>
          </div>
        ) : null}
        {children}
      </div>
    </div>
  );
}

export function sectionTitle(section: AppSection): string {
  if (section === "review") return "예외 검수";
  return NAV.find((item) => item.id === section)?.label ?? "입고 작업대";
}
