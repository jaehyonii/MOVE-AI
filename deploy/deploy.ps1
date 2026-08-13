<#
.SYNOPSIS
    PCTC 진단 시스템을 Cloud Run 에 배포한다 (chatbot + web 두 서비스).

.DESCRIPTION
    두 서비스는 각자의 HTTPS 엔드포인트를 갖고 서로 REST 로 통신한다.
    chatbot 은 비공개이고, web 의 서비스 계정만 호출할 수 있다.

        브라우저 --(공개)--> web --(ID 토큰)--> chatbot --> Vertex AI
                                                    |
                                                    +--> GCS (커버리지 로그)

    권한을 서비스 계정 두 개로 나눈 이유: 기본 Compute 서비스 계정을 쓰면
    web 도 Vertex 와 GCS 에 접근할 수 있게 된다. web 은 chatbot 을 부르는 것
    말고는 아무 권한도 필요 없다.

.PARAMETER ProjectId
    GCP 프로젝트 ID. 생략하면 gcloud 의 현재 설정을 쓴다.

.EXAMPLE
    .\deploy\deploy.ps1 -ProjectId my-project -Region us-central1
#>

[CmdletBinding()]
param(
    [string]$ProjectId,
    [string]$Region = "us-central1",
    # 합성 데이터의 시각축이 2026-07~08 에 고정돼 있다. 실제 시계가 그 축을
    # 지나면 향후 전망(OUTLOOK_*)이 항상 0건이 된다. 데이터를 미래로 밀지
    # 말고 여기서 옮긴다 — 데이터를 고치면 run_cq.py 의 B4 비교와 골든셋
    # 기대값까지 흔들린다.
    [string]$AsOf = "2026-08-13T09:00:00",
    [switch]$SkipSetup   # API/서비스계정/버킷 생성을 건너뛰고 배포만
)

$ErrorActionPreference = "Stop"

function Invoke-Step {
    param([string]$Name, [scriptblock]$Body)
    Write-Host "`n=== $Name" -ForegroundColor Cyan
    & $Body
    if ($LASTEXITCODE -ne 0) { throw "$Name 실패 (exit $LASTEXITCODE)" }
}

if (-not $ProjectId) {
    $ProjectId = (gcloud config get-value project 2>$null)
    if (-not $ProjectId -or $ProjectId -eq "(unset)") {
        throw "ProjectId 를 넘기거나 'gcloud config set project' 를 먼저 하라"
    }
}

$RepoRoot     = Split-Path -Parent $PSScriptRoot
$ChatbotSa    = "pctc-chatbot"
$WebSa        = "pctc-web"
$ChatbotSaFull = "$ChatbotSa@$ProjectId.iam.gserviceaccount.com"
$WebSaFull     = "$WebSa@$ProjectId.iam.gserviceaccount.com"
# 버킷 이름은 전역 고유해야 한다. 프로젝트 ID 를 접두사로 붙인다.
$LogBucket    = "$ProjectId-pctc-eval"

Write-Host "프로젝트 : $ProjectId"
Write-Host "리전     : $Region"
Write-Host "로그 버킷: gs://$LogBucket"
Write-Host "기준 시각: $AsOf"

if (-not $SkipSetup) {

    Invoke-Step "API 활성화" {
        gcloud services enable `
            run.googleapis.com `
            cloudbuild.googleapis.com `
            artifactregistry.googleapis.com `
            aiplatform.googleapis.com `
            storage.googleapis.com `
            --project $ProjectId
    }

    # 서비스 계정은 이미 있으면 실패한다. 재실행 가능해야 하므로 존재 확인 후 생성.
    foreach ($sa in @(@{ Id = $ChatbotSa; Desc = "PCTC chatbot (Vertex + GCS)" },
                      @{ Id = $WebSa;     Desc = "PCTC web (chatbot 호출만)" })) {
        $full = "$($sa.Id)@$ProjectId.iam.gserviceaccount.com"
        $exists = gcloud iam service-accounts describe $full --project $ProjectId 2>$null
        if (-not $exists) {
            Invoke-Step "서비스 계정 생성: $($sa.Id)" {
                gcloud iam service-accounts create $sa.Id `
                    --display-name $sa.Desc --project $ProjectId
            }
        } else {
            Write-Host "서비스 계정 이미 있음: $full" -ForegroundColor DarkGray
        }
    }

    # chatbot 만 Vertex 를 부른다. web 에는 주지 않는다.
    Invoke-Step "chatbot SA 에 Vertex AI 권한" {
        gcloud projects add-iam-policy-binding $ProjectId `
            --member "serviceAccount:$ChatbotSaFull" `
            --role "roles/aiplatform.user" --condition=None --quiet
    }

    # 커버리지 로그 버킷. 이 로그가 없으면 '온톨로지에 없는 개체'와
    # '없는 템플릿' 목록이 사라진다 — 이 프로젝트에서 다음 할 일을 정하는
    # 근거가 그 로그다.
    $bucketExists = gcloud storage buckets describe "gs://$LogBucket" --project $ProjectId 2>$null
    if (-not $bucketExists) {
        Invoke-Step "로그 버킷 생성" {
            gcloud storage buckets create "gs://$LogBucket" `
                --project $ProjectId --location $Region `
                --uniform-bucket-level-access
        }
    } else {
        Write-Host "버킷 이미 있음: gs://$LogBucket" -ForegroundColor DarkGray
    }

    Invoke-Step "chatbot SA 에 버킷 쓰기 권한" {
        gcloud storage buckets add-iam-policy-binding "gs://$LogBucket" `
            --member "serviceAccount:$ChatbotSaFull" `
            --role "roles/storage.objectAdmin" --project $ProjectId
    }
}

# --- chatbot 배포 --------------------------------------------------------
# --no-allow-unauthenticated: 공개로 두면 누구나 /ask 를 호출할 수 있고,
#   그건 곧 남이 우리 Vertex 호출 비용을 쓴다는 뜻이다.
# --min-instances 1: 0 으로 내려가면 콜드 스타트마다 그래프(1000+ 트리플)를
#   다시 빌드한다. 첫 질문이 눈에 띄게 느려진다.
# --cpu-boost: 시작 구간에만 CPU 를 더 준다. 그래프 빌드가 시작 지연의 전부다.
Invoke-Step "chatbot 배포" {
    gcloud run deploy pctc-chatbot `
        --source (Join-Path $RepoRoot "chatbot") `
        --project $ProjectId --region $Region `
        --service-account $ChatbotSaFull `
        --no-allow-unauthenticated `
        --min-instances 1 --max-instances 4 `
        --cpu 1 --memory 1Gi --cpu-boost `
        --concurrency 20 `
        --timeout 120 `
        --set-env-vars "GOOGLE_CLOUD_PROJECT=$ProjectId,GOOGLE_CLOUD_LOCATION=$Region,PCTC_AS_OF=$AsOf,PCTC_LOG_BUCKET=$LogBucket" `
        --quiet
}

$ChatbotUrl = (gcloud run services describe pctc-chatbot `
    --project $ProjectId --region $Region --format "value(status.url)").Trim()
if (-not $ChatbotUrl) { throw "chatbot URL 을 얻지 못했다" }
Write-Host "chatbot URL: $ChatbotUrl" -ForegroundColor Green

# web 서비스 계정만 chatbot 을 부를 수 있게 한다.
Invoke-Step "web SA 에 chatbot 호출 권한" {
    gcloud run services add-iam-policy-binding pctc-chatbot `
        --project $ProjectId --region $Region `
        --member "serviceAccount:$WebSaFull" `
        --role "roles/run.invoker" --quiet
}

# --- web 배포 ------------------------------------------------------------
# CHATBOT_URL 은 서버에서만 쓴다. NEXT_PUBLIC_ 접두사를 붙이면 번들에 박혀
# 브라우저로 나가고, 비공개로 둔 의미가 없어진다.
Invoke-Step "web 배포" {
    gcloud run deploy pctc-web `
        --source (Join-Path $RepoRoot "web") `
        --project $ProjectId --region $Region `
        --service-account $WebSaFull `
        --allow-unauthenticated `
        --min-instances 0 --max-instances 4 `
        --cpu 1 --memory 512Mi `
        --timeout 120 `
        --set-env-vars "CHATBOT_URL=$ChatbotUrl" `
        --quiet
}

$WebUrl = (gcloud run services describe pctc-web `
    --project $ProjectId --region $Region --format "value(status.url)").Trim()

Write-Host "`n배포 완료" -ForegroundColor Green
Write-Host "  web (공개)      : $WebUrl"
Write-Host "  chatbot (비공개): $ChatbotUrl"
Write-Host "  커버리지 로그   : gs://$LogBucket/eval/"
Write-Host ""
Write-Host "chatbot 을 직접 확인하려면 (비공개라 토큰이 필요하다):"
Write-Host "  curl -H `"Authorization: Bearer `$(gcloud auth print-identity-token)`" $ChatbotUrl/health"
Write-Host ""
Write-Host "로그를 읽으려면:"
Write-Host "  `$env:PCTC_LOG_BUCKET = `"$LogBucket`"; python chatbot\logs.py"
