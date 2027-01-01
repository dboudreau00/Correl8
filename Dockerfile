# One image for the web service, the worker, the parser and the one-off commands.
FROM node:24-alpine@sha256:deb5d6677935319519001805859a80efb24b45a7e9e291f574809f3b938eba6f AS portal
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --ignore-scripts --no-audit --no-fund
COPY web ./
RUN npm run build

FROM python:3.12-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76 AS build
WORKDIR /src
# Every dependency by exact version and hash, in a layer of its own, so a change to the code does not fetch them again.
# `pip-compile --generate-hashes` writes the list from pyproject.toml.
COPY requirements.txt ./
RUN python -m venv /opt/correl8 \
 && /opt/correl8/bin/pip install --no-cache-dir --timeout 30 --retries 5 --require-hashes -r requirements.txt
COPY pyproject.toml ./
COPY LICENSE NOTICE.md ./
COPY src ./src
COPY --from=portal /web/dist ./src/correl8/static
RUN /opt/correl8/bin/pip install --no-cache-dir --no-deps --force-reinstall .

FROM python:3.12-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76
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
