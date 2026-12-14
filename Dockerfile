# Imagem única: freqtrade (bot) + dashboard (UI + proxy autenticado)
# Estágio 1: build do dashboard React/Vite
FROM node:22-alpine AS web
WORKDIR /web
COPY dashboard/package.json dashboard/package-lock.json* ./
RUN npm ci --no-audit --no-fund
COPY dashboard/ ./
RUN npm run build

# Estágio 2: runtime do freqtrade com o dashboard embutido
FROM freqtradeorg/freqtrade:stable

USER root

# O proxy usa fastapi/uvicorn/httpx; a imagem já traz fastapi+uvicorn (api_server).
RUN pip install --no-cache-dir "httpx>=0.27" "fastapi>=0.115" "uvicorn>=0.30"

# WhatsApp (nao oficial, neonize) em venv separado: nao briga com as versoes do freqtrade
RUN python -m venv /opt/wa \
    && /opt/wa/bin/pip install --no-cache-dir -U pip \
    && /opt/wa/bin/pip install --no-cache-dir "neonize>=0.12" "fastapi>=0.115" "uvicorn>=0.30"

COPY --chown=ftuser:ftuser user_data/config.json /freqtrade/user_data/config.json
COPY --chown=ftuser:ftuser user_data/strategies /freqtrade/user_data/strategies
COPY --chown=ftuser:ftuser dashboard/proxy.py /freqtrade/dashboard/proxy.py
COPY --from=web --chown=ftuser:ftuser /web/dist /freqtrade/dashboard/web
COPY --chown=ftuser:ftuser whatsapp /freqtrade/whatsapp
COPY --chown=ftuser:ftuser docker-entrypoint.sh /freqtrade/entrypoint.sh

RUN chmod +x /freqtrade/entrypoint.sh \
    && mkdir -p /freqtrade/user_data/state /freqtrade/user_data/state/wa /freqtrade/user_data/logs \
    && chown -R ftuser:ftuser /freqtrade

USER ftuser
WORKDIR /freqtrade

# 8080 = API do freqtrade (privada) | 8000 = dashboard (pública)
EXPOSE 8000

ENTRYPOINT ["/freqtrade/entrypoint.sh"]
