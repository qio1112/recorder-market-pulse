FROM python:3.12-slim@sha256:57cd7c3a7a273101a6485ba99423ee568157882804b1124b4dd04266317710de AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends libseccomp2 \
    && rm -rf /var/lib/apt/lists/* \
    && install -d -m 0700 -o 10001 -g 10001 /run/reader
COPY requirements.txt .
RUN pip install --no-cache-dir --only-binary=:all: --no-deps -r requirements.txt && pip check
COPY main/ main/
USER 10001:10001
CMD ["python", "-m", "main.server"]

FROM runtime AS test
USER root
RUN pip install --no-cache-dir pytest==9.0.2
COPY tests/ tests/
USER 10001:10001
RUN --network=none python -m pytest -q -p no:cacheprovider

FROM runtime AS reader
