# certeza-server en un contenedor (fase 1: 100 a 500 usuarios). Se construye desde la raiz del repositorio:
#   docker build -f servidor/Dockerfile -t certeza-server .
# Datos en /datos (control.sqlite y tenants/<uuid>/memoria.sqlite) y modelos en su propio volumen.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOME=/home/certeza \
    CERTEZA_SERVER_DATOS=/datos \
    MEM_WORKER_IDLE_S=3600

COPY . /src
RUN pip install --no-cache-dir "/src[semantic]" "/src/servidor[jwt]" \
    && rm -rf /src \
    && useradd --create-home --uid 10001 certeza \
    && mkdir -p /datos /home/certeza/.cache/certeza/models \
    && chown -R certeza:certeza /datos /home/certeza

USER certeza
VOLUME ["/datos", "/home/certeza/.cache/certeza/models"]
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/salud', timeout=4)"
CMD ["certeza-server", "servir", "--host", "0.0.0.0", "--puerto", "8080"]
