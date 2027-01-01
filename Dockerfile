# One image for the web service, the worker, the parser and the one-off commands.
FROM node:26-alpine@sha256:5f34ae846dc28d3666d2929d94301a3cf79ca946c36f467525ee869dfb171e33 AS portal
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --ignore-scripts --no-audit --no-fund
COPY web ./
RUN npm run build

FROM python:3.15-slim@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a AS build
WORKDIR /src
# Every dependency by exact version and hash, in a layer of its own, so a change to the code does not fetch them again.
# `pip-compile --generate-hashes` writes the list from pyproject.toml.
COPY requirements.txt requirements-build.txt ./
RUN python -m venv /opt/correl8 \
 && /opt/correl8/bin/pip install --no-cache-dir --timeout 30 --retries 5 --require-hashes -r requirements.txt \
 && python -m venv /opt/build \
 && /opt/build/bin/pip install --no-cache-dir --timeout 30 --retries 5 --require-hashes -r requirements-build.txt
COPY pyproject.toml ./
COPY LICENSE NOTICE.md ./
COPY src ./src
COPY --from=portal /web/dist ./src/correl8/static
RUN /opt/build/bin/pip wheel --no-cache-dir --no-deps --no-build-isolation --wheel-dir /tmp/wheel . \
 && /opt/correl8/bin/pip install --no-cache-dir --no-deps --force-reinstall /tmp/wheel/*.whl

FROM python:3.15-slim@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a
# Pango draws the PDF reports; tesseract reads text in pictures.
RUN apt-get update \
 && apt-get install -y --no-install-recommends libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 fonts-dejavu-core \
        tesseract-ocr tesseract-ocr-eng tesseract-ocr-rus \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --system --uid 10001 --user-group --no-create-home correl8 \
 && install -d -o correl8 -g correl8 -m 0700 /var/spool/correl8
COPY --from=build /opt/correl8 /opt/correl8
ENV PATH=/opt/correl8/bin:$PATH PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HOME=/tmp CORREL8_SPOOL_DIR=/var/spool/correl8
WORKDIR /srv
USER 10001:10001
EXPOSE 8080
CMD ["correl8", "serve", "--host", "0.0.0.0"]
