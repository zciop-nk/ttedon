# 떼돈 2.0 LIVE 평가 — API 키 연결 즉시 실행하는 PowerShell 스크립트 (Windows PowerShell 5.1+)
#
#   cd backend
#   powershell -ExecutionPolicy Bypass -File scripts\run_live_eval_v2.ps1 -WhatIf          # 호출 0, 명령·상한만 보기
#   powershell -ExecutionPolicy Bypass -File scripts\run_live_eval_v2.ps1 -Step 1,4,5    # 골라서 실행
#   powershell -ExecutionPolicy Bypass -File scripts\run_live_eval_v2.ps1 -Step all      # 1~10 순서대로
#   powershell -ExecutionPolicy Bypass -File scripts\run_live_eval_v2.ps1 -Step all -EnvFile C:\keys\teddon.env
#
# 원칙
# - 키는 환경변수 또는 화면에 보이지 않는 프롬프트로만 받는다. 이 스크립트·저장소에 하드코딩하지 않는다.
# - -EnvFile 을 주면 uv가 그 파일(저장소 밖 권장)에서 읽는다. 없으면 OPENAI_API_KEY·LANGSMITH_API_KEY를
#   환경변수에서 찾고, 없을 때만 SecureString 프롬프트로 받아 이 프로세스 환경에만 넣는다(출력 안 함).
# - 단가는 잠정 추정치(0.10/0.50 USD per 1M tokens · 실제 청구서 아님)다. 상한은 모두 과대 추정이며
#   실제 결제 금액은 OpenAI 청구서로 확인해야 한다.
# - 유료 호출은 run_personal_live_eval.py --max-cost-usd / run_goal_live.py --max-model-calls 로 막힌다.
#
# 단계·예상 최대 비용(USD, 과대 상한 — 실제 청구 아님):
#   1  OpenAI 모델 응답(분류 1건)                  2 call  <= $0.006048
#   2  임베딩 Small·Large 맛보기                   <= $0.0007 + $0.0044
#   3  BM25·Dense·Hybrid 전체 비교(40문항)          <= $0.0101  (Reranking 미구현 — 건너뜀, $0)
#   4  Structured Output/Tool Calling(C07,P01)     5 call  <= $0.01512
#   5  Deep Agents 위임(run_goal_live)              30 call/100k token  <= ~$0.05
#   6  LangSmith 기록 생성·조회                     $0 (1·4·5 추적 확인)
#   7  Vision OCR probe(live 1회)                  <= $0.001
#   8  기존 93개 + 필수 안전성 38개(stub/pack)       $0
#   9  신규 2.0 통합 평가 — 전체 pytest + 공식 LIVE  216 call <= $0.653184
#   10 응답시간·토큰·비용 요약(로컬 JSON만 읽음)       $0
param(
    [string[]]$Step = @("all"),
    [string]$Model = "openai:gpt-6-luna",
    [string]$EnvFile = "",
    [double]$CapUsd = 5.0,
    [int]$MaxModelCalls = 30,
    [string]$OutDir = "",
    [string]$Project = "",
    [switch]$WhatIf
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding = [System.Text.Encoding]::UTF8

$BackendDir = Split-Path -Parent $PSScriptRoot
$Root = Split-Path -Parent $BackendDir
if (-not $OutDir) { $OutDir = Join-Path $Root "docs\pm\runs\live-v2" }
if (-not $Project) {
    if ($env:LANGSMITH_PROJECT) { $Project = $env:LANGSMITH_PROJECT } else { $Project = "ttedon-v2" }
}
$StartedAt = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")

$selected = @()
foreach ($s in $Step) {
    if ($s -eq "all") { $selected += 1..10 } else { $selected += [int]$s }
}
$selected = $selected | Sort-Object -Unique

Write-Host "떼돈 2.0 LIVE 평가 · 단계: $($selected -join ', ') · 모델: $Model · 프로젝트: $Project"
Write-Host "결과 폴더: $OutDir"
if ($WhatIf) { Write-Host "WHATIF: 실제 호출·파일 쓰기·키 입력을 하지 않고 명령과 상한만 보여 줍니다." -ForegroundColor Yellow }

if (-not $WhatIf) {
    New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
}
if ($EnvFile) {
    if (-not (Test-Path -LiteralPath $EnvFile)) { Write-Host "EnvFile을 찾을 수 없습니다: $EnvFile"; exit 2 }
    $EnvFile = (Resolve-Path -LiteralPath $EnvFile).Path
    if ($EnvFile.StartsWith($Root, [System.StringComparison]::OrdinalIgnoreCase)) {
        Write-Host "경고: EnvFile이 저장소 안에 있습니다. 키 파일은 저장소 밖에 두고 커밋하지 마세요." -ForegroundColor Yellow
    }
}

function Get-SecretEnv {
    param([string]$Name, [string]$Label)
    if ([Environment]::GetEnvironmentVariable($Name)) { return $true }
    if ($WhatIf) {
        Write-Host "[WhatIf] 환경변수 $Name 이(가) 없으면 화면에 보이지 않는 프롬프트로 입력받습니다(값 출력 안 함)."
        return $false
    }
    $sec = Read-Host -AsSecureString "$Label ($Name) — 화면에 보이지 않습니다"
    $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec)
    try { $plain = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr) }
    finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr) }
    if (-not $plain) { return $false }
    [Environment]::SetEnvironmentVariable($Name, $plain, "Process")
    Write-Host "  $Name 설정됨 (값은 출력하지 않음)"
    return $true
}

function Test-Prereq {
    param([switch]$NeedLangSmith, [switch]$NeedOpenAI)
    if ($EnvFile) { return $true }
    if ($NeedOpenAI -and -not (Get-SecretEnv "OPENAI_API_KEY" "OpenAI API 키")) {
        if ($WhatIf) { return $true }
        Write-Host "OPENAI_API_KEY가 필요합니다. 환경변수 또는 프롬프트로 넣어 주세요." -ForegroundColor Red
        return $false
    }
    if ($NeedLangSmith -and -not (Get-SecretEnv "LANGSMITH_API_KEY" "LangSmith API 키")) {
        if ($WhatIf) { return $true }
        Write-Host "LANGSMITH_API_KEY가 필요합니다(추적·Run 확인)." -ForegroundColor Red
        return $false
    }
    return $true
}

function Format-Args {
    param([string[]]$UvArgs)
    return ($UvArgs | ForEach-Object {
        if ($_ -match '[\s"]') { '"' + ($_ -replace '"', '\"') + '"' } else { $_ }
    }) -join ' '
}

function Invoke-Uv {
    param([string]$Cwd, [string[]]$UvArgs)
    $line = "uv " + (Format-Args $UvArgs)
    if ($WhatIf) { Write-Host "[WhatIf] (cwd=$Cwd) $line"; return 0 }
    Write-Host "`n> (cwd=$Cwd) $line" -ForegroundColor Cyan
    Push-Location -LiteralPath $Cwd
    try {
        & uv @UvArgs | Out-Host
        return $LASTEXITCODE
    } finally { Pop-Location }
}

function Invoke-UvToFile {
    param([string]$Cwd, [string[]]$UvArgs, [string]$OutFile)
    $line = "uv " + (Format-Args $UvArgs) + " > $OutFile"
    if ($WhatIf) { Write-Host "[WhatIf] (cwd=$Cwd) $line"; return 0 }
    Write-Host "`n> (cwd=$Cwd) $line" -ForegroundColor Cyan
    Push-Location -LiteralPath $Cwd
    try {
        & uv @UvArgs | Out-File -FilePath $OutFile -Encoding utf8
        return $LASTEXITCODE
    } finally { Pop-Location }
}

$uvEnv = @()
if ($EnvFile) { $uvEnv = @("--env-file", $EnvFile) }
$personal = "scripts/run_personal_live_eval.py"
$runPersonal = @("run") + $uvEnv + @("python", $personal, "--model", $Model)
$env:LANGSMITH_PROJECT = $Project
$prevBackendPythonPath = $env:PYTHONPATH
$env:PYTHONPATH = if ($prevBackendPythonPath) { "$BackendDir;$prevBackendPythonPath" } else { $BackendDir }

$failures = @()

if ($selected -contains 1) {
    Write-Host "`n=== 1. OpenAI 모델 응답 (분류 1건 · 최대 2 call <= `$0.006048)" -ForegroundColor Green
    if (Test-Prereq -NeedOpenAI -NeedLangSmith) {
        $code = Invoke-Uv $BackendDir ($runPersonal + @("--cases", "C07", "--dry-run", "--max-cost-usd", "$CapUsd"))
        if ($code -ne 0 -and $code -ne 2) { $failures += "1 dry-run exit=$code" }
        if ($code -eq 2 -and -not $WhatIf) { $failures += "1 dry-run 거절(키·단가·패키지 확인)" }
        $code = Invoke-Uv $BackendDir ($runPersonal + @("--cases", "C07", "--trace", "--verify-runs", "--max-cost-usd", "$CapUsd", "--out", (Join-Path $OutDir "personal-01-model.json")))
        if ($code -ne 0 -and -not $WhatIf) { $failures += "1 live exit=$code" }
    }
}

if ($selected -contains 2) {
    Write-Host "`n=== 2. 임베딩 Small·Large (각 <= `$0.0007 / `$0.0044)" -ForegroundColor Green
    if (Test-Prereq -NeedOpenAI) {
        $rag = @("run", "--project", "backend") + $uvEnv + @("python", "eval/experiments/rag_compare.py", "--i-approve-paid-calls", "--tag", "live-v2-small")
        $code = Invoke-Uv $Root ($rag + @("--configs", "dense_small"))
        if ($code -ne 0 -and -not $WhatIf) { $failures += "2 dense_small exit=$code" }
        $rag = @("run", "--project", "backend") + $uvEnv + @("python", "eval/experiments/rag_compare.py", "--i-approve-paid-calls", "--tag", "live-v2-large")
        $code = Invoke-Uv $Root ($rag + @("--configs", "dense_large"))
        if ($code -ne 0 -and -not $WhatIf) { $failures += "2 dense_large exit=$code" }
    }
}

if ($selected -contains 3) {
    Write-Host "`n=== 3. BM25·Dense·Hybrid 전체 비교 (<= `$0.0101) · Reranking은 코드 미구현이라 건너뜀(`$0)" -ForegroundColor Green
    if (Test-Prereq -NeedOpenAI) {
        $rag = @("run", "--project", "backend") + $uvEnv + @("python", "eval/experiments/rag_compare.py", "--i-approve-paid-calls", "--tag", "live-v2-all", "--configs", "bm25,dense_small,dense_large,hybrid_small,hybrid_large")
        $code = Invoke-Uv $Root $rag
        if ($code -ne 0 -and -not $WhatIf) { $failures += "3 rag_compare exit=$code" }
    }
}

if ($selected -contains 4) {
    Write-Host "`n=== 4. Structured Output/Tool Calling (C07+P01 · 최대 5 call <= `$0.01512)" -ForegroundColor Green
    if (Test-Prereq -NeedOpenAI -NeedLangSmith) {
        $code = Invoke-Uv $BackendDir ($runPersonal + @("--cases", "C07,P01", "--trace", "--verify-runs", "--max-cost-usd", "$CapUsd", "--out", (Join-Path $OutDir "personal-04-structured-tools.json")))
        if ($code -ne 0 -and -not $WhatIf) { $failures += "4 structured/tools exit=$code" }
    }
}

if ($selected -contains 5) {
    Write-Host "`n=== 5. Deep Agents 위임 (최대 $MaxModelCalls call · 100k token 예산 <= ~`$0.05)" -ForegroundColor Green
    if (Test-Prereq -NeedOpenAI -NeedLangSmith) {
        $args5 = @("run") + $uvEnv + @("python", "scripts/run_goal_live.py", "--model", $Model.Replace("openai:", ""), "--max-model-calls", "$MaxModelCalls", "--i-approve-paid-calls", "--out", (Join-Path $OutDir "goal-05-deep-agents.json"))
        $code = Invoke-Uv $BackendDir $args5
        if ($code -ne 0 -and -not $WhatIf) { $failures += "5 goal_live exit=$code (1=실행했으나 미검증)" }
    }
}

if ($selected -contains 6) {
    Write-Host "`n=== 6. LangSmith 기록 생성·조회 (`$0) — 시작 시각 $StartedAt" -ForegroundColor Green
    if (Test-Prereq -NeedLangSmith) {
        $args6 = @("run") + $uvEnv + @("python", "scripts/list_langsmith_runs.py", "--since", $StartedAt, "--project", $Project, "--out", (Join-Path $OutDir "langsmith-runs-06.json"))
        $code = Invoke-Uv $BackendDir $args6
        if ($code -ne 0 -and -not $WhatIf) { $failures += "6 langsmith lookup exit=$code" }
    }
}

if ($selected -contains 7) {
    Write-Host "`n=== 7. Vision OCR probe (live 1회 + 모델 목록 · <= `$0.001)" -ForegroundColor Green
    if (Test-Prereq -NeedOpenAI) {
        $args7 = @("run") + $uvEnv + @("python", "scripts/ocr_vision_probe.py", "--live", "--out", (Join-Path $OutDir "ocr-07-vision.json"))
        $code = Invoke-Uv $BackendDir $args7
        if ($code -ne 0 -and -not $WhatIf) { $failures += "7 ocr probe exit=$code" }
    }
}

if ($selected -contains 8) {
    Write-Host "`n=== 8. 기존 93개 + 필수 안전성 38개 (stub pack · `$0)" -ForegroundColor Green
    $stubOut = Join-Path $OutDir "stub-pack-08.json"
    $prevPythonPath = $env:PYTHONPATH
    $env:PYTHONPATH = "."
    try {
        $code = Invoke-UvToFile $BackendDir (@("run") + $uvEnv + @("python", "..\docs\pm\stub_pack_runner.py", "--backend", ".", "--production-approval")) $stubOut
        if ($code -ne 0 -and -not $WhatIf) { $failures += "8 stub_pack_runner exit=$code" }
    } finally {
        if ($null -eq $prevPythonPath) { Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue } else { $env:PYTHONPATH = $prevPythonPath }
    }
    $gateArgs = @("run") + $uvEnv + @("python", "..\docs\pm\regression_gate.py", "..\eval\results\2026-12-22\runner-adapters\stub-production-approval.json", $stubOut)
    $code = Invoke-Uv $BackendDir $gateArgs
    if ($code -ne 0 -and -not $WhatIf) { $failures += "8 regression_gate exit=$code" }
}

if ($selected -contains 9) {
    Write-Host "`n=== 9. 신규 2.0 통합 평가 — 전체 pytest(`$0) + 공식 LIVE(최대 216 call <= `$0.653184)" -ForegroundColor Green
    $code = Invoke-Uv $BackendDir (@("run") + $uvEnv + @("pytest", "-q"))
    if ($code -ne 0 -and -not $WhatIf) { $failures += "9 pytest exit=$code" }
    $prevPythonPath = $env:PYTHONPATH
    $env:PYTHONPATH = "."
    try {
        $code = Invoke-Uv $BackendDir (@("run") + $uvEnv + @("pytest", "-q", "..\docs\pm", "--ignore=..\docs\pm\qa"))
        if ($code -ne 0 -and -not $WhatIf) { $failures += "9 pm pytest exit=$code" }
    } finally {
        if ($null -eq $prevPythonPath) { Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue } else { $env:PYTHONPATH = $prevPythonPath }
    }
    if (Test-Prereq -NeedOpenAI -NeedLangSmith) {
        $args9 = $runPersonal + @("--official", "--trace", "--verify-runs", "--max-cost-usd", "$CapUsd", "--budget-ledger", (Join-Path $OutDir "budget-ledger.sqlite"), "--out", (Join-Path $OutDir "personal-09-official.json"))
        $code = Invoke-Uv $BackendDir $args9
        if ($code -ne 0 -and -not $WhatIf) { $failures += "9 official live exit=$code" }
    }
}

if ($selected -contains 10) {
    Write-Host "`n=== 10. 응답시간·토큰·비용 요약 (로컬 JSON만 읽음 · `$0)" -ForegroundColor Green
    $ragDir = $null
    $resultsDir = Join-Path $Root "eval\results"
    if (Test-Path -LiteralPath $resultsDir) {
        $latest = Get-ChildItem -LiteralPath $resultsDir -Directory | Sort-Object Name | Select-Object -Last 1
        if ($latest) { $ragDir = $latest.FullName }
    }
    $args10 = @("run") + $uvEnv + @("python", "scripts/summarize_live_eval.py", "--dir", $OutDir, "--out", (Join-Path $OutDir "summary-10.json"))
    if ($ragDir) { $args10 += @("--rag-dir", $ragDir) }
    $code = Invoke-Uv $BackendDir $args10
    if ($code -ne 0 -and -not $WhatIf) { $failures += "10 summarize exit=$code" }
}

Write-Host "`n=== 끝. 결과 폴더: $OutDir"
if ($WhatIf) {
    Write-Host "WHATIF 완료: 실제 유료 호출 0건, 파일 쓰기 0건." -ForegroundColor Yellow
} elseif ($failures.Count -gt 0) {
    Write-Host ("확인이 필요한 단계: " + ($failures -join " / ")) -ForegroundColor Yellow
    exit 1
} else {
    Write-Host "선택한 단계가 모두 종료 코드 0으로 끝났습니다(숫자·게이트 판정은 각 결과 JSON을 확인)." -ForegroundColor Green
}
