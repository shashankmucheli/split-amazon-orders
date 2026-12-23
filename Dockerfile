FROM node:22-bookworm-slim AS browser-runtime
RUN npm install --prefix /opt/wasm --ignore-scripts --no-audit --no-fund pyodide@0.29.3

FROM python:3.12-slim-bookworm AS hosted
WORKDIR /app
RUN pip install --no-cache-dir 'psycopg[binary]==3.3.2' \
    && mkdir -p /var/lib/hosted-deletions /opt/workspace \
    && chown 10001:10001 /var/lib/hosted-deletions
COPY --from=browser-runtime /opt/wasm/node_modules/pyodide/ /opt/workspace/pyodide/
COPY amazon_splitter/__init__.py amazon_splitter/hosted.py amazon_splitter/hosted_auth.py amazon_splitter/hosted_store.py \
     amazon_splitter/browser_workspace.py amazon_splitter/app.py amazon_splitter/batch.py amazon_splitter/finance.py \
     amazon_splitter/report.py amazon_splitter/product_images.py /app/amazon_splitter/
COPY amazon_splitter/static/ /app/amazon_splitter/static/
RUN python -c 'from zipfile import ZipFile; files = ("__init__", "app", "batch", "finance", "report", "product_images", "browser_workspace"); z = ZipFile("/opt/workspace/browser-engine.zip", "w", compression=8); [z.write(f"amazon_splitter/{module}.py") for module in files]; z.close()'
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOSTED_PYODIDE_DIR=/opt/workspace/pyodide \
    HOSTED_ENGINE_ZIP=/opt/workspace/browser-engine.zip \
    HOSTED_DELETION_DIRECTORY=/var/lib/hosted-deletions
EXPOSE 8080
USER 10001:10001
CMD ["python", "-m", "amazon_splitter.hosted"]

FROM hosted AS database-tests
COPY tests/test_browser_workspace.py tests/test_hosted_http.py tests/test_hosted_reports.py tests/test_hosted_store.py /app/tests/
CMD ["python", "-m", "unittest", "discover", "-s", "tests", "-v"]

FROM mcr.microsoft.com/playwright:v1.56.1-noble AS browser-tests
WORKDIR /test
RUN npm install --prefix /test --ignore-scripts --no-audit --no-fund playwright@1.56.1
COPY tests/hosted_browser.cjs /test/
CMD ["node", "/test/hosted_browser.cjs"]

FROM hosted AS app
ARG IMAGE_SOURCE
ARG IMAGE_REVISION
LABEL org.opencontainers.image.source="$IMAGE_SOURCE" \
      org.opencontainers.image.revision="$IMAGE_REVISION"
