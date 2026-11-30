# syntax=docker/dockerfile:1

# ---- Stage 1: install dependencies -----------------------------------------
FROM python:3.12-slim AS build

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /build
RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

COPY requirements.txt .
# Install app dependencies, then remove pip from the venv: it's not needed at runtime
RUN pip install -r requirements.txt && \
    pip uninstall -y pip

# ---- Stage 2: small runtime image ------------------------------------------
FROM python:3.12-slim AS runtime

LABEL org.opencontainers.image.source="https://github.com/darkotechops/k8s-gitops-platform" \
      org.opencontainers.image.description="Shortener API for the k8s-gitops-platform demo"

ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src

# OS security fixes, remove the base image's pip, then create the app user
RUN apt-get update && \
    apt-get upgrade -y && \
    rm -rf /var/lib/apt/lists/* && \
    /usr/local/bin/python -m pip uninstall -y pip && \
    groupadd --system --gid 10001 app && \
    useradd --system --uid 10001 --gid app --no-create-home app

WORKDIR /app
COPY --from=build /opt/venv /opt/venv
COPY src ./src

USER 10001
EXPOSE 8000

CMD ["uvicorn", "shortener.main:app", "--host", "0.0.0.0", "--port", "8000"]
