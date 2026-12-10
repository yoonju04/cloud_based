FROM python:3.12-slim

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY handoff ./handoff
COPY schema ./schema
COPY fixtures ./fixtures
ENV PYTHONUNBUFFERED=1
EXPOSE 8080
CMD ["python", "-m", "handoff.api"]
