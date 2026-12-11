FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 DATA_DIR=/data PORT=8080
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg tesseract-ocr tesseract-ocr-rus ca-certificates unzip && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN --mount=type=secret,id=build_ca if [ -f /run/secrets/build_ca ]; then export PIP_CERT=/run/secrets/build_ca; fi; pip install --no-cache-dir -r requirements.txt
COPY --from=denoland/deno:bin-2.5.6 /deno /usr/local/bin/deno
COPY server.py index.html studio.js icon.png manifest.webmanifest ./
EXPOSE 8080
CMD ["python", "server.py"]
