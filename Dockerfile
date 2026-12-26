FROM python:3.12-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 STATE_DB=/data/posted_jobs.db
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY job_poster.py piitrade_status.py status_server.py sources.json ./
COPY jobbot ./jobbot
RUN mkdir -p /data
# STATUS_PASSWORD set: serve the status page and run the scheduler. Otherwise one job run and one listing run (cron).
CMD ["sh", "-c", "if [ -n \"$STATUS_PASSWORD\" ]; then exec python status_server.py; else python job_poster.py; j=$?; python piitrade_status.py; p=$?; exit $((j > p ? j : p)); fi"]
