"use client";

import { useLayoutEffect, useSyncExternalStore } from "react";
import { MoonIcon } from "./Icons";

/** Keep in sync with the inline script in app/layout.tsx. */
const THEME_KEY = "saip.theme";

function subscribe(onChange: () => void) {
  const observer = new MutationObserver(onChange);
  observer.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
  return () => observer.disconnect();
}

function readDark() {
  return document.documentElement.getAttribute("data-theme") === "dark";
}

function applyTheme(dark: boolean) {
  if (dark) document.documentElement.setAttribute("data-theme", "dark");
  else document.documentElement.removeAttribute("data-theme");
}

export default function ThemeToggle() {
  const dark = useSyncExternalStore(subscribe, readDark, () => false);

  // next dev 의 StrictMode 재마운트가 <html> 속성을 지우는 경우를 복구한다.
  useLayoutEffect(() => {
    try {
      if (window.localStorage.getItem(THEME_KEY) === "dark") applyTheme(true);
    } catch {
      // localStorage unavailable — keep light
    }
  }, []);

  function toggle() {
    const next = !readDark();
    applyTheme(next);
    try {
      window.localStorage.setItem(THEME_KEY, next ? "dark" : "light");
    } catch {
      // 저장이 막혀도 이번 화면에서는 전환된다
    }
  }

  return (
    <button type="button" role="switch" aria-checked={dark} className="saip-theme-toggle" onClick={toggle}>
      <MoonIcon />
      <span>다크 모드</span>
      <span className="saip-switch" aria-hidden="true" />
    </button>
  );
}
