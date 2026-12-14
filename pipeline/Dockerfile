# Build from the repository root: the experiments use sil-failure-platform.
FROM python:3.12-slim

WORKDIR /app
COPY pipeline/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY sil-failure-platform/fidelity ./sil-failure-platform/fidelity
COPY sil-failure-platform/autonomy ./sil-failure-platform/autonomy
COPY sil-failure-platform/adapters ./sil-failure-platform/adapters
COPY pipeline/handoff ./handoff
COPY pipeline/schema ./schema
COPY pipeline/fixtures ./fixtures
# The SIMPHERA stand-in reads run records from the fidelity folder.
# Reproduction uses the pure-Python simulator in the image; esmini is not bundled.
ENV PYTHONUNBUFFERED=1 \
    HANDOFF_PLATFORM_DIR=/app/sil-failure-platform \
    HANDOFF_SIMPHERA_DIR=/app/sil-failure-platform/fidelity/records \
    HANDOFF_SIM_BACKEND=python
EXPOSE 8080
CMD ["python", "-m", "handoff.api"]
