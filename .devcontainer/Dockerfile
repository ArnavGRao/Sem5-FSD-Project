FROM mcr.microsoft.com/devcontainers/base:trixie

RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        ca-certificates \
        curl \
        gnupg \
        npm \
        python3 \
        python3-pip \
        python3-venv \
    && curl -fsSL https://pgp.mongodb.com/server-9.asc \
        | gpg --dearmor -o /usr/share/keyrings/mongodb-server-9.gpg \
    && echo "deb [ signed-by=/usr/share/keyrings/mongodb-server-9.gpg ] https://repo.mongodb.org/apt/debian trixie/mongodb-org/9.0 main" \
        > /etc/apt/sources.list.d/mongodb-org-9.0.list \
    && apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        mongodb-org \
    && rm -rf /var/lib/apt/lists/*
