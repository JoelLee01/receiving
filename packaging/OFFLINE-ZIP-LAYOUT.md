# 오프라인 설치 ZIP 구성

생성: `packaging\build-offline-zip.ps1`  
산출물: `dist\DongdaemunReceiving-offline-win-x64-v*.zip`

고객사 PC가 가능한 한 인터넷 없이 설치할 수 있도록 아래를 포함한다.

## 권장 ZIP 이름

`DongdaemunReceiving-offline-win-x64-v0.1.zip`

## 내부 레이아웃

```text
DongdaemunReceiving/
  README-설치.txt                 # INSTALL-CHECKLIST 요약
  packaging/
    start.bat
    stop.bat
    start.ps1
    stop.ps1
    create-desktop-shortcut.ps1
    PACKAGING.md
    INSTALL-CHECKLIST.md
    OFFLINE-ZIP-LAYOUT.md
    runtime/.gitignore
  backend/
    app/                          # 소스
    requirements.txt
    requirements-cpu.txt
    storage/                      # 빈 골격만 (originals/, results/, orders/ …)
      README.txt                  # "이 폴더는 업데이트 시 삭제 금지"
  frontend/
    (소스 + package-lock)
    # 또는 빌드 산출물만:
    # .next/standalone/ …
  vendor/
    python/                       # (선택) embeddable Python 또는 설치 패키지
    node/                         # (선택) Node.js portable / MSI
    wheels/                       # pip download 결과 (paddlepaddle CPU 포함)
    npm-cache/                    # (선택) npm pack / offline mirror
    paddlex-models/
      PP-OCRv5_server_det/
      korean_PP-OCRv5_mobile_rec/
```

## 포함 필수

1. 애플리케이션 소스 (`backend/app`, `frontend/src` 또는 standalone 빌드)
2. `requirements-cpu.txt` + 오프라인 wheel 묶음
3. Node 런타임(또는 사전 설치 안내) + `npm run build` 결과 standalone
4. PaddleOCR 공식 모델 2종 디렉터리
5. 빈 `backend/storage` 골격 (기존 고객 데이터 없음)
6. 런처 스크립트

## 포함 금지

- 개발 PC의 실제 `backend/storage/originals|results|orders` 업무 데이터
- `.venv`를 다른 PC 경로로 강제 복사하는 방식(가능하면 대상 PC에서 venv 생성)
- GPU 전용 paddle 휠을 CPU 패키지에 혼입

## 설치 시 모델 배치

ZIP의 `vendor/paddlex-models/*` →  
`%USERPROFILE%\.paddlex\official_models\` 로 복사

## 빌드/설치

```bat
REM 개발 PC에서 ZIP 생성 (프론트 이미 빌드됨이면)
set SKIP_FRONTEND_BUILD=1
powershell -ExecutionPolicy Bypass -File packaging\build-offline-zip.ps1

REM 대상 PC
powershell -ExecutionPolicy Bypass -File packaging\install.ps1
packaging\start.bat
```

## 아직 미포함 (별도 준비)

- Portable Python / Portable Node 바이너리 동봉 (대상 PC에 Python·Node 사전 설치 가정)
- 설치 마법사(Inno Setup)
- wheel 파일 해시 고정 검증
