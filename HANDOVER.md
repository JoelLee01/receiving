# 인수인계: 동대문 영수증 로컬 OCR

작성 시각: 2026-12-04
프로젝트 루트: `C:\Users\byelle\Desktop\project\안쓰는 프로젝트\temp-project`

## 현재 상태

OCR 3단계는 **미완료**입니다. 엔진은 설치되고 한국어 모델이 초기화됐지만, API 통합 테스트, OCR UI, 실제 영수증 평가는 남아 있습니다. 이 문서에 없는 기능은 완료된 것으로 가정하지 마세요.

- 기존 기능을 다시 만들거나 루트 프로젝트 구조를 교체하지 마세요. Git에는 이전 작업의 staged/unstaged 사용자 변경이 섞여 있습니다.
- PDF/이미지 추론은 로컬에서만 합니다. 외부 OCR/AI API, OpenAI, 유료 API 사용 금지.
- OCR raw 결과는 보존하고, 사용자 수정값은 별도 파일로 저장합니다. OCR 결과를 임의로 보정하거나 신뢰도 점수를 정확도로 간주하지 마세요.
- 실제 PDF 6종은 대화에 이미지 첨부로 제공됐지만 프로젝트 파일 시스템에는 없습니다. 첨부 이미지를 OCR 테스트 완료로 간주하지 마세요.

## 구조

```text
.git/                         기존 Git 저장소
data/returns.json             기존 사용자 거래 데이터
data/backups/*.json           거래 데이터 백업
src/                           이전 루트 앱 경로; Git에서 다수 삭제/수정 표시
backend/
  .venv/                       Python 가상환경
  app/main.py                  FastAPI PDF, 렌더, 전처리 및 OCR API
  app/ocr.py                   PaddleOCR 배치 실행 및 결과 저장
  requirements.txt             기본 Python 패키지
  requirements-cpu.txt         공식 CPU PaddlePaddle 설치 옵션
  requirements-gpu.txt         공식 CUDA 12.6 GPU 설치 옵션
  storage/                     originals, temporary/rendered, results/*
frontend/
  package.json                 Next.js 앱
  src/app/page.tsx             PDF 작업대; OCR 타입/overlay 일부만 추가
  src/app/globals.css          반응형 스타일
  src/app/layout.tsx           한글 메타데이터
```

`frontend/`와 `backend/`가 신규 앱의 소유 경로입니다. 루트의 기존 `package.json`, `src/`, `data/`와 혼동하지 말고, 유사 파일을 자동으로 덮어쓰지 마세요.

## 완료 기능

### 2단계

- 여러 PDF 업로드, 파일명/페이지 수/크기 표시, 삭제
- PyMuPDF 150/200/300/400 DPI 페이지 렌더
- 원본/전처리 비교, 확대/축소, 페이지 이동
- OpenCV 옵션 6개: 그레이스케일, 명암 조정, 노이즈 제거, 선명화, 기울기 보정, 이진화
- 원본, 임시 렌더, 전처리 결과 저장 분리
- 합성 PDF로 업로드/중복 파일명/원본 해시/렌더/전처리/삭제를 확인
- 이전 검증: 프론트엔드 빌드/lint, 브라우저 200/300 DPI·전처리·삭제, 모바일 가로 넘침 없음

### 3단계 부분 구현

- PaddleOCR 3.8.0, PaddleX 3.8.0, PaddlePaddle GPU 3.2.0 설치
- 공식 API `PaddleOCR(ocr_version="PP-OCRv5", lang="korean", ...)` 초기화 확인
- 공식 모델 캐시: `C:\Users\byelle\.paddlex\official_models\`
- `OCRResult.json`: 최상위 `res`, 내부 `rec_texts`, `rec_scores`, `dt_polys`, `rec_polys`, `rec_boxes` 확인
- `backend/app/ocr.py`: 순차 페이지 OCR, 200/300/400 DPI, `rendered`/`processed` 입력, 페이지 JSON, confidence/bbox/polygon, 처리 시간/RSS, 별도 편집 저장 및 manifest 코드 작성
- `backend/app/main.py`: `POST /api/ocr/run`, 페이지 결과 조회, 편집 저장, PDF별 OCR 실행 이력 조회 라우트 작성
- `frontend/src/app/page.tsx`: OCR 응답 타입 및 `DetectionOverlay`만 추가. OCR 실행/재실행, 결과 목록/편집/복사 UI는 미구현

## 런타임과 설치 상태

- 시스템 Python 3.13.1; 가상환경 `backend\.venv\Scripts\python.exe`
- Node 앱: Next.js 16.5.0, React 19.3.1, TypeScript `^5`, Tailwind CSS 4.3.3
- FastAPI 0.165.1, Uvicorn 0.55.0, python-multipart 0.0.34
- PyMuPDF 1.28.2, NumPy 2.3.5, psutil 7.2.2
- OpenCV 배포 패키지 두 개가 함께 있음: `opencv-python-headless` 4.14.0.94, `opencv-contrib-python` 4.10.0.84. `cv2`가 실제로 어느 배포본을 로드하는지 및 패키지 충돌을 진단하세요.
- PaddleOCR 3.8.0, PaddleX 3.8.0, PaddlePaddle GPU 3.2.0
- 하드웨어: AMD Ryzen 5 5600, NVIDIA RTX 4060 8 GB, 드라이버 610.88 / CUDA UMD 13.3
- `requirements-gpu.txt`는 공식 `cu126` 인덱스, `requirements-cpu.txt`는 공식 CPU 인덱스를 사용합니다. 앱의 `PADDLEOCR_DEVICE` 기본값은 `cpu`입니다.

## PaddleOCR 모델 및 주의점

- 검증한 버전은 PaddleOCR 3.8.0이며 공식 릴리스/PyPI 기준 Python 3.9+입니다.
- 사용 모델: detection `PP-OCRv5_server_det`, recognition `korean_PP-OCRv5_mobile_rec`, 언어 `korean`.
- 기본 PP-OCRv6로 암묵 전환하지 말고 PP-OCRv5를 명시합니다.
- PaddleOCR 코드 저장소는 Apache-2.0입니다. **한국어 모델 가중치의 별도 라이선스 문구는 확인되지 않았으므로 재배포/상업 사용 전 확인이 필요합니다.**
- 공식 API: https://www.paddleocr.ai/latest/en/version3.x/pipeline_usage/OCR.html
- 한국어 모델/공식 배포 경로: https://www.paddleocr.ai/latest/en/version3.x/algorithm/PP-OCRv5/PP-OCRv5_multi_languages.html
- PaddlePaddle 설치: https://www.paddleocr.ai/latest/en/version3.x/paddlepaddle_installation.html
- Paddle 초기화에서 “compiled with CUDNN 9.9, installed CUDNN 9.5” 경고가 발생했습니다. GPU 결과 구조 확인은 했지만 안전한 운용 확인은 아닙니다. 기본 CPU 유지 권장.
- Paddle 설치 중 실행 중인 FastAPI가 `cv2.pyd`를 점유해 `WinError 5 Access is denied`가 발생했고, 백엔드 종료 후 설치가 완료됐습니다. 네이티브 라이브러리 업데이트 전 서버부터 중지하세요.

## OCR API 초안

- `POST /api/ocr/run`: `{ "document_ids": ["..."], "dpis": [200, 300, 400], "source": "rendered" }`. `source`: `rendered` 또는 `processed`.
- `GET /api/pdfs/{document_id}/ocr/runs`: 문서의 OCR 실행 manifest 목록
- `GET /api/ocr/runs/{run_id}/documents/{document_id}/pages/{page_number}?dpi=200&source=rendered`: 페이지별 원본 OCR JSON 및 수정본
- `PUT /api/ocr/runs/{run_id}/documents/{document_id}/pages/{page_number}/edits?dpi=200&source=rendered`: 원본과 분리된 수정 텍스트 저장
- OCR API 통합/회귀 테스트는 아직 실행되지 않았습니다. 먼저 한 페이지로 확인하세요.

## 실제 데이터와 검증

- 프로젝트 내 `*.pdf` 검색 결과 없음. 대화에 첨부된 거래처: 블랙바나나, 블랙코튼, 깜장콩, 라원, 럭키룸, 레오파드. 이미지 첨부는 로컬 PDF 파일이 아니므로 실제 평가는 아직 못 했습니다.
- `FORMAT CHECK 123` 합성 이미지로 반환 객체/필드만 확인했습니다. 실제 영수증 인식률 테스트가 아닙니다.
- 정답 라벨, 거래처별 텍스트/숫자/색상/옵션/손글씨/마이너스/표 인식률은 미측정입니다.
- 실제 PDF 테스트 후에만 DPI별 시간, peak RSS, 오류 사례와 정확도를 보고하세요. 신뢰도와 정확도는 별개입니다.

## 서버 및 프로세스

- Next 개발 서버 종료됨(마지막 포트 3000).
- FastAPI 서버는 Paddle 설치 전에 종료됨(포트 18000).
- 확인 당시 포트 3000/18000 리스닝 및 `next dev`/`uvicorn`/`pip install` 작업 없음.
- 모델 가중치는 사용자 홈 `.paddlex/official_models`에 캐시됨. 저장소에 넣지 않습니다.

## Git/백업 주의

- Git 저장소 존재, 원격 이름 `origin` 1개 설정됨. 원격 URL은 출력하거나 업로드하지 않았습니다.
- 커밋/push를 하지 않았고 기존 변경을 되돌리지 않았습니다.
- 기존 사용자 staged/unstaged 변경은 `data/returns.json`, `data/backups/*.json`, 루트 `package.json`, 루트 `src/`의 삭제/수정/rename 등을 포함합니다. 현재 `backend/`, `frontend/`는 untracked로 보입니다. `git reset`, `checkout`, `restore`, 자동 stage 금지.
- JSON 정규식 검사에서 전화/이메일/계좌번호 후보는 0건이지만 완전한 개인정보 검사는 아닙니다. 첨부 이미지에는 거래처 연락처와 은행 계좌 정보가 보입니다. 거래 데이터/첨부물을 원격 저장소나 공유 ZIP에 넣지 마세요.
- 백업은 코드 전용 **로컬** 사본을 권장합니다. `data/`, `.venv/`, `node_modules/`, `.next/`, `backend/storage/`, 첨부 영수증은 제외하세요. 명시 승인 없이 커밋/원격 업로드하지 마세요.

## 다음 작업

1. `git status --short`와 staged/unstaged diff를 다시 읽고 사용자 변경을 보존합니다.
2. 서버 없이 가상환경의 Paddle/CUDA/cuDNN/OpenCV를 진단합니다. cuDNN 경고와 중복 OpenCV 배포 패키지를 해결할 때까지 CPU 모드 유지.
3. 실제 PDF를 로컬 작업대에 업로드합니다. 합성 자료로 실물 성능을 주장하지 않습니다.
4. OCR API를 한 PDF·한 페이지로 검증한 다음 다중 파일/전체 페이지, 200/300/400 DPI, `rendered`/`processed` 입력을 확인합니다.
5. 기존 화면에 OCR 실행/재실행, DPI·입력 소스 선택, 영역 클릭/텍스트 강조, 낮은 confidence 표시, 복사, 편집 저장/원본 복구 UI를 연결합니다.
6. 실제 정답 라벨로 한국어 상품명, 색상/옵션, 숫자, 손글씨, 마이너스, 표/구분선, 한 페이지 다중 영수증을 비교하고 정확도/속도/RSS/실패 사례를 기록합니다.
7. `npm run build`, `npm run lint`, API 회귀 테스트를 실행합니다. AI 분석·상품 매칭·Excel 수정은 구현하지 않습니다.

