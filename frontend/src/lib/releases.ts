export type ReleaseManifest = {
  product: string;
  latestVersion: string;
  available: boolean;
  os: string;
  installer: {
    fileName: string;
    url: string | null;
    sizeBytes: number | null;
    sha256: string | null;
    publishedAt: string | null;
  };
  notes?: string;
  installSteps?: string[];
  troubleshooting?: string[];
};

export async function fetchReleaseManifest(timeoutMs = 5000): Promise<ReleaseManifest | null> {
  try {
    const controller = new AbortController();
    const timer = window.setTimeout(() => controller.abort(), timeoutMs);
    try {
      const response = await fetch("/releases/manifest.json", {
        signal: controller.signal,
        cache: "no-store",
      });
      if (!response.ok) return null;
      return (await response.json()) as ReleaseManifest;
    } finally {
      window.clearTimeout(timer);
    }
  } catch {
    return null;
  }
}

export function formatBytes(bytes: number | null | undefined): string {
  if (bytes == null || !Number.isFinite(bytes) || bytes <= 0) return "—";
  const units = ["B", "KB", "MB", "GB"];
  let value = bytes;
  let i = 0;
  while (value >= 1024 && i < units.length - 1) {
    value /= 1024;
    i += 1;
  }
  return `${value.toFixed(i === 0 ? 0 : 1)} ${units[i]}`;
}
