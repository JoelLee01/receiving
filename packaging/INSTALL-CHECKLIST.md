# 고객사 PC 설치 체크리스트 (1차 구현 기준)

## 사전 요구

- Windows 10/11
- Python 3.11–3.13 (venv용)
- Node.js 20 LTS 이상 (`node`가 PATH에 있어야 standalone 실행 가능)
- 디스크 여유 10GB+
- GPU 불필요

## 설치 (배포 ZIP)

1. ZIP을 로컬 경로에 압축 해제 (예: `C:\Apps\DongdaemunReceiving\`)  
   OneDrive/클라우드 동기화 폴더 비권장
2. 한 번에 설치
   ```bat
   powershell -ExecutionPolicy Bypass -File packaging\install.ps1
   ```
   - `backend\.venv` 생성 + `vendor\wheels` 오프라인 pip (없으면 온라인)
   - `vendor\paddlex-models` → `%USERPROFILE%\.paddlex\official_models\`
   - 바탕화면 바로가기 생성
3. `packaging\start.bat` 실행
4. 확인
   - `http://127.0.0.1:18000/health` → `{"status":"ok"}`
   - `http://127.0.0.1:3000` 작업대 표시

## 설치 (개발 폴더에서 수동)

1. 배포 폴더를 로컬 경로에 복사
2. 백엔드
   ```bat
   cd backend
   python -m venv .venv
   .venv\Scripts\python.exe -m pip install -r requirements-cpu.txt
   ```
3. 프론트
   ```bat
   cd frontend
   npm install
   npm run build
   ```
   성공 시 `frontend\.next\standalone\server.js` 존재
4. (권장) PaddleOCR 모델 배치
5. 바로가기 + `start.bat`

## 종료

- `packaging\stop.bat`  
  → `packaging\runtime\*.pid`에 기록된 프로세스만 종료

## 업데이트 (데이터 보존)

1. `stop.bat`으로 종료
2. **`backend\storage` 폴더는 그대로 둔다**
3. `backend\app`, `frontend`, `packaging` 코드만 교체
4. 필요 시 `frontend`에서 `npm install` + `npm run build`
5. `start.bat`

## 백업

백업 대상: `backend\storage\` 전체  
(원본 PDF, OCR JSON, review, 발주 원본, 별칭, export 포함)

## 금지

- 외부 OCR/LLM API 연결
- 원본 발주 엑셀·OCR JSON 덮어쓰기
- 업데이트 zip으로 `storage` 삭제
