ARG PYTHON_IMAGE=python:3.14.5-slim-trixie@sha256:c845af9399020c7e562969a13689e929074a10fd057acd1b1fad06a2fb068e97
FROM ${PYTHON_IMAGE}
ARG EPUBCHECK_SHA256=33350c61038e71dfb3d45a76aed04bf5481e6d5500cb780f6e98db8bbd15a28c
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
RUN sed -i 's|http://deb.debian.org|https://deb.debian.org|g' /etc/apt/sources.list.d/debian.sources \
    && apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends calibre ca-certificates curl default-jre-headless libgl1 libgomp1 unzip \
    && rm -rf /var/lib/apt/lists/*
RUN curl --fail --location --silent --show-error --retry 3 \
      https://github.com/w3c/epubcheck/releases/download/v5.4.0/epubcheck-5.4.0.zip -o /tmp/epubcheck.zip \
    && echo "${EPUBCHECK_SHA256}  /tmp/epubcheck.zip" | sha256sum -c - \
    && unzip -q /tmp/epubcheck.zip -d /opt \
    && rm /tmp/epubcheck.zip
COPY requirements-workbench.lock requirements-mineru-cpu.lock /opt/
RUN python -m pip install --no-cache-dir -r /opt/requirements-workbench.lock \
    && python -m venv /opt/mineru \
    && /opt/mineru/bin/python -m pip install --no-cache-dir -r /opt/requirements-mineru-cpu.lock
WORKDIR /app
COPY bookforge /app/bookforge
COPY workbench /app/workbench
RUN groupadd --gid 10001 bookforge \
    && useradd --uid 10001 --gid bookforge --home-dir /data --no-create-home bookforge \
    && mkdir -p /data/tmp /models \
    && chown -R bookforge:bookforge /data /models
ENV TMPDIR=/data/tmp HOME=/data
USER 10001:10001
CMD ["uvicorn", "workbench.api:app", "--host", "0.0.0.0", "--port", "8080"]
