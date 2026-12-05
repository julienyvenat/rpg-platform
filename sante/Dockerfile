# Collecteur de santé (CDC Page santé, lot 1) : bibliothèque standard Python seulement, aucune dépendance à installer.
FROM python:3.12-slim
ARG SANTE_UID=10001
ARG SANTE_GID=10001
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 SANTE_DATA_DIR=/var/lib/rpg-sante
COPY rpg_sante /app/rpg_sante
RUN groupadd --gid ${SANTE_GID} rpg \
    && useradd --no-create-home --uid ${SANTE_UID} --gid ${SANTE_GID} rpg \
    && mkdir -p /var/lib/rpg-sante && chown rpg:rpg /var/lib/rpg-sante
WORKDIR /app
USER rpg
EXPOSE 8000
VOLUME ["/var/lib/rpg-sante"]
ARG RPG_VERSION=
ENV RPG_VERSION=$RPG_VERSION
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4)"]
CMD ["python", "-m", "rpg_sante", "serve"]
