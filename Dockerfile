# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
FROM python:3.12-slim

WORKDIR /app
ENV POE2BRAIN_NO_UPDATE_CHECK=1

COPY pyproject.toml README.md LICENSE ATTRIBUTION.md TRADEMARKS.md NOTICE plugin.json ./
COPY src ./src
COPY data ./data
COPY .agents/skills/poe2brain ./.agents/skills/poe2brain

RUN pip install --no-cache-dir .

ENTRYPOINT ["poe2brain-mcp"]
