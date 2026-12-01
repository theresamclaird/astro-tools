# astro-dashboard as a read-only viewer of a backup copy of the archive.
# Build from the repository root:
#   docker build -f tools/dashboard/Dockerfile -t astro-dashboard .
# Run with the archive mounted read-only at /archive and a writable /cache (previews, weather, satellite tiles);
# see tools/dashboard/compose.example.yaml.
FROM python:3.12-slim

# numpy + Pillow: previews of FITS/TIFF stacks; tzdata: site time zones for the Sky page
RUN pip install --no-cache-dir "numpy>=1.21" "pillow>=9" tzdata

WORKDIR /app
COPY tools/dashboard/ /app/tools/dashboard/

ENV XDG_CACHE_HOME=/cache \
    XDG_STATE_HOME=/cache/state \
    HOME=/cache/home \
    PYTHONUNBUFFERED=1
EXPOSE 8765
USER 1000:1000

HEALTHCHECK --interval=60s --timeout=5s --start-period=120s \
  CMD python -c "import urllib.request as u; u.urlopen(u.Request('http://127.0.0.1:8765/', headers={'Host': '127.0.0.1:8765'}), timeout=4)"

# Extra arguments (e.g. --allow-host astro.example.net) come from the compose file's command.
ENTRYPOINT ["python", "/app/tools/dashboard/server.py", "--archive", "/archive", "--host", "0.0.0.0", "--port", "8765", "--backup-copy"]
