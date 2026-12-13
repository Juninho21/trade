# Freqtrade no Northflank — imagem de deploy
# Base: imagem oficial (multi-arch, já com TA-Lib e dependências)
FROM freqtradeorg/freqtrade:stable

# Config e estratégia entram na imagem (imutáveis, versionadas no git)
COPY --chown=ftuser:ftuser user_data/config.json /freqtrade/user_data/config.json
COPY --chown=ftuser:ftuser user_data/strategies /freqtrade/user_data/strategies

# Só o estado precisa sobreviver a restart/deploy:
#   /freqtrade/user_data/state -> volume persistente (SQLite)
#   /freqtrade/user_data/logs  -> pode ser efêmero
RUN mkdir -p /freqtrade/user_data/state /freqtrade/user_data/logs \
    && chown -R ftuser:ftuser /freqtrade/user_data

WORKDIR /freqtrade
USER ftuser

EXPOSE 8080

CMD ["trade", \
     "--config", "/freqtrade/user_data/config.json", \
     "--strategy", "MomentumRsi"]
