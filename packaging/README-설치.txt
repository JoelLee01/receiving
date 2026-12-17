동대문 사입입고 — Windows 독립 실행 안내
=====================================

1) 설치
   - 배포 ZIP을 로컬 경로에 압축 해제 (예: C:\Apps\DongdaemunReceiving)
   - OneDrive/클라우드 동기화 폴더는 비권장
   - PowerShell:
     powershell -ExecutionPolicy Bypass -File packaging\install.ps1

2) 실행
   - 바탕화면 "동대문 사입입고" 바로가기
   - 또는 packaging\start.bat
   - 브라우저가 http://127.0.0.1:3000 으로 열립니다

3) 종료
   - packaging\stop.bat
   - 런처가 기록한 API/UI 프로세스만 종료합니다

4) 데이터 보존
   - 모든 업무 데이터: backend\storage
   - 업데이트 시 storage 폴더는 절대 삭제/교체하지 마세요

5) 포트 충돌
   - API 8000 / UI 3000
   - 실패 시 packaging\runtime\logs\*.err.log 확인
   - 필요 시 stop.bat 후 재실행

6) 사전 요구
   - Windows 10/11
   - Python 3.11–3.13 (PATH)
   - Node.js 20+ (PATH, standalone 실행용)
   - vendor\wheels 가 있으면 오프라인 pip 설치
   - vendor\paddlex-models 가 있으면 OCR 모델 오프라인 배치
