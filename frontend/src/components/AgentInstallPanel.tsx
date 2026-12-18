"use client";

import { useEffect, useState } from "react";
import { formatBytes, fetchReleaseManifest, type ReleaseManifest } from "../lib/releases";

type Props = {
  installedVersion?: string | null;
  showAlways?: boolean;
};

export default function AgentInstallPanel({ installedVersion, showAlways = true }: Props) {
  const [manifest, setManifest] = useState<ReleaseManifest | null>(null);
  const [loaded, setLoaded] = useState(false);

  useEffect(() => {
    let alive = true;
    void fetchReleaseManifest().then((data) => {
      if (!alive) return;
      setManifest(data);
      setLoaded(true);
    });
    return () => {
      alive = false;
    };
  }, []);

  if (!showAlways && !loaded) return null;

  const available =
    Boolean(manifest?.available) &&
    Boolean(manifest?.installer?.url) &&
    Boolean(manifest?.installer?.sha256);
  const latest = manifest?.latestVersion || "—";
  const outdated =
    Boolean(installedVersion) &&
    Boolean(manifest?.latestVersion) &&
    installedVersion !== manifest?.latestVersion;

  return (
    <section className="saip-install-panel" aria-label="Windows OCR 프로그램 설치">
      <div className="saip-install-head">
        <h2>Windows용 OCR 프로그램</h2>
        <p>
          이 PC에 Local Agent를 설치하면 사이트에서 OCR·매칭·검수를 바로 사용할 수 있습니다.
          Python/Node 설치는 필요 없습니다.
        </p>
      </div>

      <div className="saip-install-meta">
        <div>
          <small>지원 OS</small>
          <strong>{manifest?.os || "Windows 10/11 x64"}</strong>
        </div>
        <div>
          <small>최신 버전</small>
          <strong>v{latest}</strong>
        </div>
        <div>
          <small>파일</small>
          <strong>{manifest?.installer?.fileName || "DongdaemunReceivingSetup.exe"}</strong>
        </div>
        <div>
          <small>용량</small>
          <strong>{formatBytes(manifest?.installer?.sizeBytes)}</strong>
        </div>
        <div>
          <small>내 Agent</small>
          <strong>
            {installedVersion ? `v${installedVersion}` : "미연결"}
            {outdated ? " · 업데이트 권장" : installedVersion ? " · 최신" : ""}
          </strong>
        </div>
      </div>

      <div className="saip-install-actions">
        {available ? (
          <a className="saip-install-download" href={manifest!.installer.url!} download>
            Setup.exe 다운로드
          </a>
        ) : (
          <button type="button" className="saip-install-download is-disabled" disabled>
            Setup.exe 준비 중 (다운로드 비활성)
          </button>
        )}
        {manifest?.installer?.sha256 ? (
          <p className="saip-install-checksum">
            SHA-256: <code>{manifest.installer.sha256}</code>
          </p>
        ) : (
          <p className="saip-install-checksum">
            검증된 설치 파일이 등록되기 전까지 다운로드 버튼은 켜지지 않습니다.
          </p>
        )}
      </div>

      {outdated && available ? (
        <p className="saip-install-update">새 버전이 있습니다. Setup을 다시 설치해도 기존 입고/학습 데이터는 유지됩니다.</p>
      ) : null}

      <div className="saip-install-cols">
        <div>
          <h3>설치 방법</h3>
          <ol>
            {(manifest?.installSteps || []).map((step) => (
              <li key={step}>{step}</li>
            ))}
          </ol>
        </div>
        <div>
          <h3>문제 해결</h3>
          <ul>
            {(manifest?.troubleshooting || []).map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        </div>
      </div>
    </section>
  );
}
