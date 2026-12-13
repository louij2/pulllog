FROM python:3.12-slim
LABEL org.opencontainers.image.title="PullLog" \
      org.opencontainers.image.description="Tuning-log checks and Grafana dashboards for car datalogs" \
      org.opencontainers.image.licenses="MIT"
# TZ = the time zone your logging phone's clock is in (log filenames carry local time)
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TZ=UTC DATA_DIR=/data PULLLOG_PROFILE=vag-simos18
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY pulllog ./pulllog
# Plotly for the charts, served locally so the page works with no internet access.
# Pinned by hash (matches cdnjs' published SRI for 2.27.0); a changed file fails the build.
ARG PLOTLY_SHA256=7f4930eba8f8541dbec28dca5bd5f787f8eef1cde0369ac9657b70bed230b3e0
RUN python -c "import urllib.request,hashlib,sys;d=urllib.request.urlopen('https://cdnjs.cloudflare.com/ajax/libs/plotly.js/2.27.0/plotly.min.js').read();h=hashlib.sha256(d).hexdigest();sys.exit('plotly hash mismatch: '+h) if h!='${PLOTLY_SHA256}' else open('pulllog/static/plotly.min.js','wb').write(d)"
EXPOSE 8080
HEALTHCHECK --interval=60s --timeout=5s --start-period=30s \
  CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8080/healthz',timeout=4)"
# one worker: the inbox thread lives in it; threads cover concurrent uploads
CMD ["gunicorn", "-b", "0.0.0.0:8080", "-w", "1", "--threads", "8", "--timeout", "120", "pulllog.wsgi:app"]
