# 실뉴스 운영 그래프

운영 모드에서는 합성 사건을 사용하지 않는다. 뉴스 갱신 Job이 검증한 그래프가
없으면 `/events`는 빈 목록을 반환한다.

## 처리 흐름

1. `refresh_news.py`가 GDELT에서 후보 기사를 수집한다.
2. 가능한 경우 원문 페이지의 설명과 본문 문단을 보강한다.
3. LLM 또는 규칙 추출기가 사건 후보를 구조화한다.
4. E1 개체 매핑과 E2 전파유형 정합성 검사를 통과한 후보만 그래프에 들어간다.
5. 공식 출처 1건 또는 서로 다른 매체 도메인 2건 중 2등급 이상 출처가 있는
   사건만 `verificationState=verified`가 된다. 후보 사건은 운영 TTL에는 보존해
   다음 보도를 합칠 수 있지만 API 질의 그래프에서는 제거한다.
6. E1/E2/A3 게이트가 모두 통과하면 GCS의 `graphs/production.ttl`을 교체한다.
7. API는 GCS 세대를 주기적으로 확인하고 새 그래프를 원자적으로 교체한다.

## 로컬 확인

```powershell
$env:PCTC_DATA_MODE = "production"
$env:PCTC_PRODUCTION_TTL = "C:\temp\production.ttl"
python refresh_news.py --timespan 1d --limit 20 --fetch-body --dry-run
```

실제 게시까지 하려면 `--dry-run`을 뺀다. GCS를 쓰려면 다음 환경변수를 설정한다.

```text
PCTC_GRAPH_BUCKET=<프로젝트 데이터 버킷>
PCTC_GRAPH_OBJECT=graphs/production.ttl
PCTC_GRAPH_REFRESH_SECONDS=300
PCTC_EVENT_STALE_HOURS=72
```

Cloud Run 배포는 `deploy/deploy.ps1`이 서비스, 갱신 Job, 30분 Scheduler를 함께
구성한다. 뉴스 사건은 실제 출처를 사용하지만 항차·화물 데이터는 아직 합성이다.
