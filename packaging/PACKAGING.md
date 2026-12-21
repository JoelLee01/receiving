# 고객사 PC 독립 실행 패키징 (1차 구현)

Local-first OCR 입고 MVP를 **폴더 배포 + 런처**로 실행한다.  
단일 EXE / Inno Setup은 이번 범위 밖이다.

## 원칙

- 외부 클라우드·유료 API 없음
- CPU 기본 (`PADDLEOCR_DEVICE=cpu`)
- 고객사별 `backend/storage` 완전 독립
- 원본 PDF / OCR JSON / manifest / 발주 원본 덮어쓰기 금지
- 앱 업데이트 시 **storage는 삭제·교체하지 않음**

## 구성

```text
OCR/
  packaging/
    start.bat / start.ps1     # API 헬스체크 → UI → 브라우저
    stop.bat / stop.ps1       # 런처가 기록한 PID만 종료
    create-desktop-shortcut.ps1
    runtime/                  # pid·로그 (사용자 업무 데이터 아님)
    PACKAGING.md
    INSTALL-CHECKLIST.md
    OFFLINE-ZIP-LAYOUT.md
  backend/                    # FastAPI + venv + storage
  frontend/                   # Next.js (standalone 빌드)
```

## 프론트엔드 (standalone)

- `frontend/next.config.ts` → `output: "standalone"`
- `npm run build` → Next 빌드 후 `scripts/prepare-standalone.mjs`가
  - `.next/static` → `.next/standalone/.next/static`
  - `public` → `.next/standalone/public`
- 런타임: `node frontend/.next/standalone/server.js` (HOST 127.0.0.1 / PORT 3000)
- 개발: `npm run dev` 그대로 사용 가능 (standalone과 병행)

## 런처 동작

1. 기존 `packaging/runtime/*.pid`가 살아 있고 응답하면 **중복 기동 안 함**
2. 백엔드 `uvicorn` 기동 → `GET http://127.0.0.1:18000/health` 성공 대기
3. 프론트 standalone 기동 → `http://127.0.0.1:3000` 응답 대기
4. 브라우저 자동 실행
5. 실패 시 로그: `packaging/runtime/logs/*.err.log`
6. `stop`은 **pid 파일에 기록된 프로세스 트리만** 종료 (다른 Python/Node 미대상)

## 로컬 데이터 경로

| 구분 | 경로 | 업데이트 시 |
|---|---|---|
| 사용자 데이터 | `backend/storage/**` | **보존** (교체 금지) |
| 런처 상태 | `packaging/runtime/**` | 재생성 가능 |
| 앱 코드 | `backend/app`, `frontend` | 교체 가능 |

기본 저장 위치는 기존과 동일하게 `backend/storage`이다.  
경로를 옮기지 않으므로 기존 OCR/발주/검수 데이터와 호환된다.

## 오프라인 ZIP

```bat
set SKIP_FRONTEND_BUILD=1
powershell -ExecutionPolicy Bypass -File packaging\build-offline-zip.ps1
```

- 산출: `dist\DongdaemunReceiving-offline-win-x64-v*.zip`
- 대상 PC: `packaging\install.ps1` → `start.bat`
- 레이아웃: `OFFLINE-ZIP-LAYOUT.md`
- 고객 `storage` 데이터는 ZIP에 넣지 않음
