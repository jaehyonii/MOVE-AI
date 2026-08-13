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
    # Cloud Run 서비스가 뜨는 리전.
    [string]$Region = "us-central1",
    # Vertex AI 리전. Cloud Run 리전과 **같을 필요가 없고, 섞으면 안 된다.**
    # KNOWN_MODELS 는 us-central1 에서 실호출로 확인한 목록이다. 다른 리전은
    # 모델 가용성이 다르고, 그 차이는 "list_models 에 뜨는데 404"로 나온다.
    # Cloud Run 을 서울에 두고 싶어도 이 값은 그대로 둔다.
    [string]$VertexLocation = "us-central1",
    # 합성 데이터의 시각축이 2026-07~08 에 고정돼 있다. 실제 시계가 그 축을
    # 지나면 향후 전망(OUTLOOK_*)이 항상 0건이 된다. 데이터를 미래로 밀지
    # 말고 여기서 옮긴다 — 데이터를 고치면 run_cq.py 의 B4 비교와 골든셋
    # 기대값까지 흔들린다.
    [string]$AsOf = "2026-08-13T09:00:00",
    # web 은 Next.js 코드가 들어온 뒤에야 배포할 수 있다(package.json 필요).
    [ValidateSet("both", "chatbot", "web")]
    [string]$Service = "both",
    # 검증된 뉴스 운영 그래프 갱신 주기(기본 30분).
    [string]$NewsSchedule = "*/30 * * * *",
    [switch]$SkipInitialNewsRefresh,
    [switch]$SkipSetup   # API/서비스계정/버킷 생성을 건너뛰고 배포만
)

$ErrorActionPreference = "Stop"

function Invoke-Step {
    param([string]$Name, [scriptblock]$Body)
    Write-Host "`n=== $Name" -ForegroundColor Cyan
    & $Body
    if ($LASTEXITCODE -ne 0) { throw "$Name 실패 (exit $LASTEXITCODE)" }
}

function Test-Exists {
    <#
    리소스가 이미 있는지 본다. 없으면 $false 이지 오류가 아니다.

    이 함수가 따로 있는 이유: PowerShell 5.1 은 네이티브 명령이 stderr 로
    뭔가를 쓰면 `2>$null` 로 눌러도 NativeCommandError 로 승격시키고,
    $ErrorActionPreference='Stop' 과 만나면 스크립트를 종료시킨다. 그래서
    "없으면 만든다" 패턴이 "없으면 죽는다"가 된다 — 실제로 겪었다.
    종료 코드만 보고 판단한다.
    #>
    param([scriptblock]$Body)
    $previous = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        & $Body 2>&1 | Out-Null
        return ($LASTEXITCODE -eq 0)
    } finally {
        $ErrorActionPreference = $previous
    }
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
$DataBucket   = "$ProjectId-pctc-data"

Write-Host "프로젝트 : $ProjectId"
Write-Host "Run 리전 : $Region"
Write-Host "Vertex   : $VertexLocation"
Write-Host "대상     : $Service"
Write-Host "로그 버킷: gs://$LogBucket"
Write-Host "데이터 버킷: gs://$DataBucket"
Write-Host "기준 시각: $AsOf"
Write-Host "뉴스 갱신: $NewsSchedule (Asia/Seoul)"

if (-not $SkipSetup) {

    Invoke-Step "API 활성화" {
        gcloud services enable `
            run.googleapis.com `
            cloudbuild.googleapis.com `
            artifactregistry.googleapis.com `
            aiplatform.googleapis.com `
            storage.googleapis.com `
            cloudscheduler.googleapis.com `
            --project $ProjectId
    }

    # 서비스 계정은 이미 있으면 실패한다. 재실행 가능해야 하므로 존재 확인 후 생성.
    foreach ($sa in @(@{ Id = $ChatbotSa; Desc = "PCTC chatbot (Vertex + GCS)" },
                      @{ Id = $WebSa;     Desc = "PCTC web (chatbot 호출만)" })) {
        $full = "$($sa.Id)@$ProjectId.iam.gserviceaccount.com"
        $exists = Test-Exists { gcloud iam service-accounts describe $full --project $ProjectId }
        if (-not $exists) {
            Invoke-Step "서비스 계정 생성: $($sa.Id)" {
                gcloud iam service-accounts create $sa.Id `
                    --display-name $sa.Desc --project $ProjectId
            }
        } else {
            Write-Host "서비스 계정 이미 있음: $full" -ForegroundColor DarkGray
        }
    }

    # Cloud Build 가 쓰는 서비스 계정에 권한을 준다.
    #
    # `gcloud run deploy --source` 는 소스를 GCS 버킷에 올린 뒤 **Compute 기본
    # 서비스 계정**으로 빌드한다. 최근 생성된 프로젝트에서는 이 계정에 기본
    # 역할이 붙지 않아서(자동 역할 부여가 꺼져 있다) 빌드가 자기 소스를 못
    # 읽는다. 증상이 권한 이야기가 아니라
    #     could not resolve source ... storage.objects.get denied
    # 로 나와서 원인을 찾기 어렵다. cloudbuild.builds.builder 하나면
    # 소스 읽기·Artifact Registry 쓰기·로그 쓰기가 모두 덮인다.
    $ProjectNumber = (gcloud projects describe $ProjectId `
        --format "value(projectNumber)").Trim()
    $BuildSa = "$ProjectNumber-compute@developer.gserviceaccount.com"
    Invoke-Step "Cloud Build 서비스 계정 권한 ($BuildSa)" {
        gcloud projects add-iam-policy-binding $ProjectId `
            --member "serviceAccount:$BuildSa" `
            --role "roles/cloudbuild.builds.builder" --condition=None --quiet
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
    $bucketExists = Test-Exists { gcloud storage buckets describe "gs://$LogBucket" --project $ProjectId }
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

    $dataBucketExists = Test-Exists { gcloud storage buckets describe "gs://$DataBucket" --project $ProjectId }
    if (-not $dataBucketExists) {
        Invoke-Step "운영 데이터 버킷 생성" {
            gcloud storage buckets create "gs://$DataBucket" `
                --project $ProjectId --location $Region `
                --uniform-bucket-level-access
        }
    } else {
        Write-Host "버킷 이미 있음: gs://$DataBucket" -ForegroundColor DarkGray
    }

    Invoke-Step "chatbot SA 에 운영 데이터 버킷 권한" {
        gcloud storage buckets add-iam-policy-binding "gs://$DataBucket" `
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
if ($Service -in @("both", "chatbot")) {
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
            --set-env-vars "GOOGLE_CLOUD_PROJECT=$ProjectId,GOOGLE_CLOUD_LOCATION=$VertexLocation,PCTC_AS_OF=$AsOf,PCTC_LOG_BUCKET=$LogBucket,PCTC_DATA_MODE=production,PCTC_GRAPH_BUCKET=$DataBucket,PCTC_GRAPH_OBJECT=graphs/production.ttl,PCTC_GRAPH_REFRESH_SECONDS=300" `
            --quiet
    }

    $ChatbotImage = (gcloud run services describe pctc-chatbot `
        --project $ProjectId --region $Region `
        --format "value(spec.template.spec.containers[0].image)").Trim()
    if (-not $ChatbotImage) { throw "chatbot 컨테이너 이미지 URI를 얻지 못했다" }

    Invoke-Step "실뉴스 갱신 Cloud Run Job 배포" {
        gcloud run jobs deploy pctc-news-refresh `
            --image $ChatbotImage `
            --project $ProjectId --region $Region `
            --service-account $ChatbotSaFull `
            --command python `
            --args "refresh_news.py,--timespan,1d,--limit,50,--fetch-body" `
            --cpu 1 --memory 1Gi `
            --task-timeout 20m --max-retries 1 `
            --set-env-vars "GOOGLE_CLOUD_PROJECT=$ProjectId,GOOGLE_CLOUD_LOCATION=$VertexLocation,PCTC_DATA_MODE=production,PCTC_GRAPH_BUCKET=$DataBucket,PCTC_GRAPH_OBJECT=graphs/production.ttl,PCTC_LOG_BUCKET=$LogBucket" `
            --quiet
    }

    Invoke-Step "Scheduler 에 뉴스 갱신 Job 호출 권한" {
        gcloud run jobs add-iam-policy-binding pctc-news-refresh `
            --project $ProjectId --region $Region `
            --member "serviceAccount:$ChatbotSaFull" `
            --role "roles/run.invoker" --quiet
    }

    $SchedulerName = "pctc-news-refresh-schedule"
    $SchedulerUri = "https://run.googleapis.com/v2/projects/$ProjectId/locations/$Region/jobs/pctc-news-refresh`:run"
    $schedulerExists = Test-Exists {
        gcloud scheduler jobs describe $SchedulerName `
            --project $ProjectId --location $Region
    }
    if ($schedulerExists) {
        Invoke-Step "뉴스 갱신 Scheduler 업데이트" {
            gcloud scheduler jobs update http $SchedulerName `
                --project $ProjectId --location $Region `
                --schedule $NewsSchedule --time-zone "Asia/Seoul" `
                --uri $SchedulerUri --http-method POST `
                --oauth-service-account-email $ChatbotSaFull --quiet
        }
    } else {
        Invoke-Step "뉴스 갱신 Scheduler 생성" {
            gcloud scheduler jobs create http $SchedulerName `
                --project $ProjectId --location $Region `
                --schedule $NewsSchedule --time-zone "Asia/Seoul" `
                --uri $SchedulerUri --http-method POST `
                --oauth-service-account-email $ChatbotSaFull --quiet
        }
    }

    if (-not $SkipInitialNewsRefresh) {
        Invoke-Step "최초 실뉴스 운영 그래프 생성" {
            gcloud run jobs execute pctc-news-refresh `
                --project $ProjectId --region $Region --wait
        }
    }
}

function Get-ServiceUrl {
    param([string]$Name)
    $previous = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $out = gcloud run services describe $Name `
            --project $ProjectId --region $Region --format "value(status.url)" 2>&1
        if ($LASTEXITCODE -ne 0) { return "" }
        return ($out | Out-String).Trim()
    } finally {
        $ErrorActionPreference = $previous
    }
}

$ChatbotUrl = Get-ServiceUrl "pctc-chatbot"
if (-not $ChatbotUrl) { throw "chatbot URL 을 얻지 못했다 (배포됐는지 확인하라)" }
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
$WebUrl = "(미배포)"
if ($Service -in @("both", "web")) {
    $WebSource = Join-Path $RepoRoot "web"
    if (-not (Test-Path (Join-Path $WebSource "package.json"))) {
        # 여기서 멈추지 않고 넘어가면 Cloud Build 가 npm ci 단계에서 죽는데,
        # 로그를 열어봐야 원인이 보인다. 먼저 확인해서 이유를 바로 알린다.
        throw "web/package.json 이 없다. Next.js 코드를 넣은 뒤 다시 실행하라 " +
              "(chatbot 만 올리려면 -Service chatbot)."
    }
    Invoke-Step "web 배포" {
        gcloud run deploy pctc-web `
            --source $WebSource `
            --project $ProjectId --region $Region `
            --service-account $WebSaFull `
            --allow-unauthenticated `
            --min-instances 0 --max-instances 4 `
            --cpu 1 --memory 512Mi `
            --timeout 120 `
            --set-env-vars "CHATBOT_URL=$ChatbotUrl" `
            --quiet
    }
    $WebUrl = Get-ServiceUrl "pctc-web"
}

Write-Host "`n배포 완료" -ForegroundColor Green
Write-Host "  web (공개)      : $WebUrl"
Write-Host "  chatbot (비공개): $ChatbotUrl"
Write-Host "  커버리지 로그   : gs://$LogBucket/eval/"
Write-Host "  운영 그래프      : gs://$DataBucket/graphs/production.ttl"
Write-Host "  뉴스 원문 보관   : gs://$DataBucket/articles/"
Write-Host "  뉴스 갱신 주기   : $NewsSchedule (Asia/Seoul)"
Write-Host ""
Write-Host "chatbot 을 직접 확인하려면 (비공개라 토큰이 필요하다):"
Write-Host '  $t = gcloud auth print-identity-token'
Write-Host ('  Invoke-RestMethod -Uri "' + $ChatbotUrl + '/health" -Headers @{Authorization="Bearer $t"}')
Write-Host ""
Write-Host "로그를 읽으려면:"
Write-Host ('  $env:PCTC_LOG_BUCKET = "' + $LogBucket + '"; python chatbot\logs.py')
