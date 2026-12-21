# 신규 Windows PC 설치·검증 절차 (Agent 0.2.1)

> **상태:** 설치 파일은 게시됨. **다른 PC 테스트 완료 전에는 배포 성공으로 판정하지 않음.**  
> 미완: 재부팅 자동 실행 E2E, OCR 실사용(PDF→CSV/XLSX).

## 설치 파일

| 항목 | 값 |
|------|-----|
| 버전 | **0.2.1** |
| 다운로드 | https://ocr-receiving.vercel.app/ (Setup.exe 버튼) 또는 https://github.com/JoelLee01/receiving/releases/tag/v0.2.1-agent |
| 파일명 | `DongdaemunReceivingSetup.exe` |
| SHA-256 | `9e7f8e0f3ca2538d67df29b165dce8de13d3016296d76872a2541e175ead8572` |
| 크기 | 734112059 bytes |

다운로드 후 반드시 SHA-256을 대조하세요.

## 이미 Setup이 깔린 PC용 소형 패치 (~170KB)

풀 Setup 대신 코드/런처만 갱신할 때:

| 항목 | 값 |
|------|-----|
| 파일 | `DongdaemunReceivingAgentPatch-v0.2.1.zip` |
| URL | https://github.com/JoelLee01/receiving/releases/download/v0.2.1-agent/DongdaemunReceivingAgentPatch-v0.2.1.zip |
| SHA-256 | `1d109ad87679e26a9ddef523a294f3d3d843c55ca9ca75b5fed8036c9f5398e7` |
| 크기 | 173914 bytes |

```powershell
# zip 압축 해제 후
powershell -ExecutionPolicy Bypass -File .\apply-agent-patch.ps1
```

- **storage / 학습 데이터는 수정하지 않음**
- 신규 PC 첫 설치는 여전히 전체 Setup.exe 필요


```powershell
Get-FileHash .\DongdaemunReceivingSetup.exe -Algorithm SHA256
```

## 신규 PC 설치 순서

1. Setup.exe 실행 (관리자 권한 불필요, PrivilegesRequired=lowest).
2. 설치 완료 후 바탕화면 **동대문 사입입고 Agent** / **연결코드** 바로가기 확인.
3. Agent가 안 떠 있으면 바탕화면 Agent 바로가기 실행.
4. https://ocr-receiving.vercel.app/ 접속.
5. **최초 1회만** 연결코드 입력해 페어링.
6. PDF 업로드 → OCR → CSV/완료 XLSX 다운로드 스모크.
7. PC 재부팅 → 로그인만 하고 사이트 재접속 → **코드 재입력 없이** 연결되는지 확인.

## 합격 기준

- 수동으로 `backend/app` 파일을 복사할 필요가 **없음**.
- ImportError / `resolve_ocr_device` 오류 **없음**.
- Agent bind = local `127.0.0.1:18000`.
- 기존 storage wipe 없음 (업데이트 PC의 경우 학습 데이터 유지).

## 실패 시

- 임의 패치하지 말고 로그를 남기세요:  
  `%LOCALAPPDATA%\DongdaemunReceiving\payload\DongdaemunReceiving\packaging\runtime\logs\`
- SHA 불일치면 재다운로드.
