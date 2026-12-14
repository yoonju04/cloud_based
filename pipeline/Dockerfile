# Build from the repository root: the experiments use sil-failure-platform.

# esmini (Linux demo release): the server films every case and rerun on esmini (handoff.render).
FROM python:3.12-slim AS esmini
ARG ESMINI_VERSION=v3.12.1
ADD https://github.com/esmini/esmini/releases/download/${ESMINI_VERSION}/esmini-demo_Linux.zip /tmp/esmini.zip
RUN python -c "import zipfile; zipfile.ZipFile('/tmp/esmini.zip').extractall('/tmp/x')" \
 && mkdir -p /opt/esmini/bin \
 && cp /tmp/x/esmini-demo/bin/libesminiLib.so /opt/esmini/bin/ \
 && cp -r /tmp/x/esmini-demo/resources /opt/esmini/resources \
 && cp /tmp/x/esmini-demo/version.txt /tmp/x/esmini-demo/LICENSE /opt/esmini/

FROM python:3.12-slim
# Headless rendering on CPU: Xvfb + Mesa (llvmpipe), ffmpeg for H.264, a font for the overlay.
RUN apt-get update && apt-get install -y --no-install-recommends \
      xvfb xauth libgl1 libgl1-mesa-dri libglu1-mesa libgomp1 libxinerama1 libxrandr2 libfontconfig1 \
      ffmpeg fonts-dejavu-core \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY pipeline/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY --from=esmini /opt/esmini /opt/esmini
COPY sil-failure-platform/fidelity ./sil-failure-platform/fidelity
COPY sil-failure-platform/autonomy ./sil-failure-platform/autonomy
COPY sil-failure-platform/adapters ./sil-failure-platform/adapters
# OpenDRIVE roads the esmini runs (and the videos) use.
COPY sil-failure-platform/scenarios ./sil-failure-platform/scenarios
COPY pipeline/handoff ./handoff
COPY pipeline/schema ./schema
# fixtures/videos: the CARLA runner's first recordings, seeded into an empty video store.
COPY pipeline/fixtures ./fixtures
# Reruns stay in the pure-Python simulator. esmini is used to film them (HANDOFF_RENDER_VIDEOS).
ENV PYTHONUNBUFFERED=1 \
    HANDOFF_PLATFORM_DIR=/app/sil-failure-platform \
    HANDOFF_SIMPHERA_DIR=/app/sil-failure-platform/fidelity/records \
    HANDOFF_SIM_BACKEND=python \
    ESMINI_LIB_PATH=/opt/esmini/bin/libesminiLib.so \
    HANDOFF_RENDER_VIDEOS=auto \
    LIBGL_ALWAYS_SOFTWARE=1
EXPOSE 8080
CMD ["python", "-m", "handoff.api"]
