# Container Apps job image for the Azure rows (AZURE.md): index -> retrieve -> answer ->
# grade. Only code, the frozen questions and the Victron register list (MIT, pinned to a
# commit and a SHA-256) go into the image; no vendor PDF/xlsx, no work/ data, no keys.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    PYDANTIC_AI_NO_BANNER=1 PYDANTIC_AI_NO_VERSION_CHECK=1
WORKDIR /app

COPY requirements-azure.txt .
RUN pip install --no-cache-dir --only-binary=:all: -r requirements-azure.txt

# victronenergy/dbus_modbustcp at fetch.py's VICTRON_REF; same bytes as work/victron_repo/.
# Downloaded and SHA-256-checked in Python, not with ADD --checksum: the ACR Tasks builder
# rejects that flag (2026-12-20, AZURE.md).
ARG VICTRON_XLSX=https://raw.githubusercontent.com/victronenergy/dbus_modbustcp/205bf75ecfc4e6263a3d36db5b5c1ee19f38f74d/CCGX-Modbus-TCP-register-list.xlsx
ARG VICTRON_SHA256=a72cf4a79a39608f29dca60e658da5541e2f4fbbbef0ac11f8368c843284074c
RUN python -c "import hashlib, pathlib, sys, urllib.request; \
body = urllib.request.urlopen(sys.argv[1], timeout=120).read(); \
digest = hashlib.sha256(body).hexdigest(); \
assert digest == sys.argv[2], 'SHA-256 mismatch: ' + digest; \
out = pathlib.Path('/app/work/victron_repo'); out.mkdir(parents=True); \
(out / 'CCGX-Modbus-TCP-register-list.xlsx').write_bytes(body)" \
    "$VICTRON_XLSX" "$VICTRON_SHA256"

COPY *.py questions.jsonl ./

RUN useradd --uid 10001 --no-create-home eval
USER 10001

ENTRYPOINT ["python", "-I", "azure_eval.py"]
CMD ["all", "/app/work", "/app/questions.jsonl", "/tmp/out", "--reindex"]
