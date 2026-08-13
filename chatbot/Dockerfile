# 빌드 컨텍스트는 이 디렉터리(chatbot/)다.
#   docker build -t pctc-chatbot .
#
# 베이스를 3.12 로 고정한 이유: 로컬 venv 가 3.12 이고 전 검증 스위트를
# 통과한 조합이 그것이다. 3.13 으로 올리면 바이너리 휠이 전부 바뀌는데,
# 그 차이는 "설치는 됐는데 임포트가 안 된다"로 늦게 드러난다(실제로 겪었다).
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# 의존성을 먼저 깐다. 코드만 바뀔 때 이 레이어를 다시 만들지 않는다.
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# 산출물 경로를 명시한다. paths.py 의 기본값과 같지만, 여기 적어 두면
# 볼륨으로 무엇을 빼야 하는지가 이미지 정의에 남는다.
ENV PCTC_DATA_DIR=/app/data \
    PCTC_EVAL_DIR=/app/eval \
    PCTC_OUT_DIR=/app/out

# 커버리지 로그(jsonl)는 이 서비스의 핵심 산출물이라 쓰기가 가능해야 한다.
# 로그가 없으면 '온톨로지에 없는 개체'와 '없는 템플릿' 목록이 사라진다.
RUN mkdir -p /app/data/articles /app/eval /app/out \
    && useradd --create-home --uid 10001 pctc \
    && chown -R pctc:pctc /app
USER pctc

EXPOSE 8000

# 그래프가 올라오기 전에는 503 이다. 헬스체크가 이걸 구분해 준다.
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4)"]

# 워커 1개로 둔다. 그래프는 워커마다 사본이 생기고, 커버리지 로그에
# 여러 프로세스가 동시에 append 하면 줄이 섞인다. 처리량이 필요해지면
# 워커를 늘리기 전에 로그를 프로세스별 파일로 나누는 게 먼저다.
CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
