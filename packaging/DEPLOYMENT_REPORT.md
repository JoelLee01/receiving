# Setup 0.2.1 재패키징 보고 (backend/app 전체 동기화)

**판정: 설치 파일 게시 완료 — 신규 PC 검증 전이라 배포 성공으로 보지 않음.**

## 기록

| 항목 | 값 |
|------|-----|
| 버전 | 0.2.1 |
| Release | https://github.com/JoelLee01/receiving/releases/tag/v0.2.1-agent |
| Setup SHA-256 | `9e7f8e0f3ca2538d67df29b165dce8de13d3016296d76872a2541e175ead8572` |
| Size | 734112059 |
| Vercel manifest | available=true, 동일 SHA |
| 사이트 | https://ocr-receiving.vercel.app/ |

## 패키지 수정

- portable ZIP: repo `backend/app/*.py` **37개 SHA 일치** 검증 통과
- 빌드 가드: `verify-staged-backend-app.ps1`, `verify-portable-app-modules.ps1`
- Setup 후처리: ZipFile 안전 추출 (`install-from-setup.ps1`)
- 수동 PC 동기화에 의존하지 않도록 정식 ZIP/Setup에 포함

## 데이터 보호

- repo `backend/storage` 수정·삭제 없음
- purge/reset 실행 없음
- 기존 백업 `dist/install-test-0.2.1/backup-*` 유지

## 아직 미완 (완료로 표시하지 않음)

- 재부팅 후 자동 실행 E2E
- OCR 실사용 (PDF → CSV/XLSX)
- **다른 신규 Windows PC**에서의 설치·페어링 합격

신규 PC 절차: [NEW-PC-INSTALL-CHECKLIST.md](NEW-PC-INSTALL-CHECKLIST.md)
