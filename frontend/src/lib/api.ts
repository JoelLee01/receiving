export const API_BASE = (process.env.NEXT_PUBLIC_API_URL ?? "http://127.0.0.1:8000").replace(
  /\/$/,
  "",
);

export const APP_VERSION = "0.2.0";

export async function responseMessage(response: Response): Promise<string> {
  const body = await response.json().catch(() => null);
  return typeof body?.detail === "string"
    ? body.detail
    : `요청에 실패했습니다 (${response.status}).`;
}

export function todayLabel(date: Date): string {
  const week = ["일", "월", "화", "수", "목", "금", "토"][date.getDay()];
  return `${date.getFullYear()}년 ${date.getMonth() + 1}월 ${date.getDate()}일 (${week})`;
}

export function exportDownloadUrl(apiBase: string, exportId: string, kind: string): string {
  return `${apiBase}/api/receiving/exports/${exportId}/${kind}`;
}

/** MMDD stamp for download labels — e.g. 1217. */
export function exportDateStamp(date: Date = new Date()): string {
  const mm = String(date.getMonth() + 1).padStart(2, "0");
  const dd = String(date.getDate()).padStart(2, "0");
  return `${mm}${dd}`;
}
