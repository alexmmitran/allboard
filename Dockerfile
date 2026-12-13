# Serviciul Railway „site”: site-ul public de prezentare (pagini statice, fără date reale).
# Aplicația reală (app/allboard_server.py) NU rulează aici: n-are încă login pentru admin.
# Railway îl folosește implicit (railway.json). Instrucțiuni: docs/deploy-railway.md
FROM python:3.12-slim

# Se pot schimba din Railway → Variables (se aplică la următorul build).
# ALLBOARD_DEMO_URL gol = butonul „Încearcă demo-ul” e ascuns; pune linkul serviciului „demo”.
ARG ALLBOARD_DOMENIU=https://allboard.ro
ARG ALLBOARD_DEMO_URL=
ENV ALLBOARD_DOMENIU=${ALLBOARD_DOMENIU} \
    ALLBOARD_DEMO_URL=${ALLBOARD_DEMO_URL} \
    ALLBOARD_SERVICIU=site \
    PYTHONUNBUFFERED=1

WORKDIR /srv
# Doar ce trebuie pentru build; .dockerignore ține deoparte datele reale și backup-urile.
COPY site/ site/
COPY scripts/build_site.py scripts/server_public.py scripts/

RUN python3 scripts/build_site.py && rm -rf site/src

RUN useradd --system --no-create-home allboard
USER allboard

EXPOSE 8080
CMD ["python3", "scripts/server_public.py"]
