# MinIO no longer publishes a Docker Hub image (pull is denied) and
# dl.min.io returns 410. The server is still the upstream MinIO binary,
# built from the module the project tells operators to install.
FROM golang:1.22-bookworm AS build
ENV GOTOOLCHAIN=auto
RUN go install github.com/minio/minio@RELEASE.2025-10-15T17-29-55Z

FROM debian:bookworm-slim
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates \
    && rm -rf /var/lib/apt/lists/*
COPY --from=build /go/bin/minio /usr/local/bin/minio
EXPOSE 9000 9001
ENTRYPOINT ["minio"]
CMD ["server", "/data", "--console-address", ":9001"]
