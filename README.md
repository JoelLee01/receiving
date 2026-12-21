# 동대문 사입 입고 관리 시스템

## 프로젝트 개요

영수증 기반 자동 입고 기능을 단계적으로 개발하기 위한 프로젝트입니다. 현재 단계에서는 프론트엔드와 FastAPI 서버 실행 환경만 구성되어 있으며, OCR·AI 분석·Excel 대조 기능은 아직 구현하지 않았습니다.

cd frontend
npm install
npm run dev
```

브라우저에서 <http://localhost:3000>을 엽니다.

## 백엔드 실행

별도의 터미널에서 프로젝트 루트 기준:

```powershell
cd backend
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 18000
```

상태 확인 API는 <http://localhost:18000/health>이며, API 문서는 <http://localhost:18000/docs>에서 확인할 수 있습니다.

macOS/Linux에서는 가상환경 생성 후 활성화하고 `pip install -r requirements.txt`, `uvicorn app.main:app --reload --port 18000`을 실행하면 됩니다.

## 현재 설치된 범위

프론트엔드는 Next.js, React, TypeScript, Tailwind CSS를 사용합니다. 백엔드는 FastAPI와 Uvicorn만 포함합니다. OpenAI API, OpenPyXL, PyMuPDF, OpenCV는 해당 기능을 검증하고 구현하는 다음 단계에서 추가합니다.

First, run the development server:

```bash
npm run dev
# or
# 동대문 사입 영수증 전처리 작업대

영수증 및 거래명세서 PDF를 로컬에서 보관하고 페이지 이미지로 변환해 전처리하는 도구입니다. OCR이나 AI 분석, 외부 API 호출은 포함하지 않습니다.

## 구성

- `frontend/`: Next.js App Router, TypeScript, Tailwind CSS
- `backend/`: FastAPI, PyMuPDF, OpenCV
- `backend/storage/originals/`: 업로드한 원본 PDF
- `backend/storage/temporary/rendered/`: DPI별 페이지 렌더 이미지
- `backend/storage/results/preprocessed/`: OpenCV 전처리 결과 이미지

원본과 파생 이미지는 UUID가 포함된 경로에 저장되어 같은 이름의 파일도 구분됩니다. PDF는 1 MiB 단위로 저장하고 페이지를 하나씩 변환합니다. PDF를 삭제하면 해당 PDF의 렌더링 및 전처리 결과도 함께 삭제됩니다.

## 준비 사항

- Node.js 20.9 이상 및 npm
- Python 3.10 이상

## 실행 방법

프로젝트 루트에서 프론트엔드를 실행합니다.

```powershell
cd frontend
npm install
npm run dev
```

별도 터미널에서 프로젝트 루트의 백엔드를 실행합니다.

```powershell
cd backend
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --host 127.0.0.1 --port 18000
```

- 작업대: <http://localhost:3000>
- FastAPI 문서: <http://127.0.0.1:18000/docs>
- 상태 확인: <http://127.0.0.1:18000/health>

macOS/Linux에서는 백엔드 가상환경을 `python3 -m venv .venv`로 만들고 `source .venv/bin/activate`, `pip install -r requirements.txt`, `uvicorn app.main:app --reload --host 127.0.0.1 --port 18000` 순서로 실행합니다.

## 사용 흐름

1. 왼쪽의 `PDF 추가`에서 파일을 여러 개 선택합니다. 이름, 페이지 수, 크기가 목록에 표시됩니다.
2. 파일을 선택하고 상단에서 150, 200, 300, 400 DPI 중 하나를 골라 `페이지 변환`을 누릅니다. 이전에 변환한 DPI는 다시 선택해 비교할 수 있습니다.
3. 페이지 이동 버튼으로 페이지를 확인하고 확대/축소 컨트롤로 미리보기 크기를 바꿉니다.
4. 전처리 옵션을 각각 선택해 `결과 생성`을 누르면 오른쪽에 결과가 표시됩니다. 체크를 모두 해제하면 변환된 원본과 동일한 결과를 만들 수 있습니다.

## 현재 범위

그레이스케일, 명암 대비, 노이즈 제거, 선명도 개선, 기울기 보정, 이진화를 선택적으로 적용합니다. 입력 이미지는 수정하지 않고 결과를 별도 폴더에 저장합니다. 현재 워크스페이스에는 거래처 PDF 샘플이 없어 합성 PDF로 기능을 검증했으며, 실제 6종 영수증은 작업대에서 업로드해 비교해야 합니다.

