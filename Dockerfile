FROM python:3.12-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 STATE_DB=/data/posted_jobs.db
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY job_poster.py piitrade_status.py status_server.py sources.json ./
COPY jobbot ./jobbot
RUN mkdir -p /data
CMD ["python", "job_poster.py"]
