FROM python:3.11-slim
ENV TZ=Asia/Shanghai PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
RUN apt-get update && apt-get install -y --no-install-recommends tzdata \
    && rm -rf /var/lib/apt/lists/* \
    && useradd -m -u 1000 trader
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY cta ./cta
COPY backtest ./backtest
COPY scripts ./scripts
COPY config ./config
COPY frozen ./frozen
USER trader
CMD ["sh", "-c", "python -m cta.app --mode $MODE --frozen $FROZEN"]
