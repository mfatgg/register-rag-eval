"""Download the register-rag-eval sources into work/ (never committed).

Each source goes into its own new, empty subfolder; a folder that already exists
is skipped, never overwritten (delete it to fetch again). Files are untrusted
data: read them only with `python3 -I`. Stops when one file is larger than
MAX_BYTES.

Usage: python3 -I fetch.py [work_dir]          # Victron, SunSpec JSON/SMDX, SMA PDF
       python3 -I fetch.py work_dir sma        # day 6: only the SMA PDF and Fronius zip

A download with a pinned `sha256` must match it, or nothing is written (day 6: the SMA
PDF and the Fronius zip; a new revision under the same URL then needs a new check, see notes/day6.md).
The Victron manual PDF (decision 2026-12-20) is pinned too, but it is a live wiki export
whose bytes change: a mismatch prints a loud WARNING and the file is still written, because
only spotcheck's manual-range notes use it (spotcheck.py warns again on every run).
"""

import datetime
import hashlib
import json
import sys
import urllib.request
from dataclasses import dataclass
from pathlib import Path

MAX_BYTES = 50 * 1024 * 1024
USER_AGENT = "register-rag-eval-fetch/0.1"

# Pinned commits (checked 2026-12-16 via the GitHub API) so the truth is reproducible.
SUNSPEC_REF = "90b4a331dcca1d6eac69c1bead952fddcc5852e0"
VICTRON_REF = "205bf75ecfc4e6263a3d36db5b5c1ee19f38f74d"

SUNSPEC_LIST_URL = ("https://api.github.com/repos/sunspec/models/contents/{folder}?ref="
                    + SUNSPEC_REF)
VICTRON_RAW = f"https://raw.githubusercontent.com/victronenergy/dbus_modbustcp/{VICTRON_REF}"
# "GX Modbus-TCP Manual" is a wiki page; victronenergy.com offers this PDF export of it.
VICTRON_MANUAL_PDF = "https://www.victronenergy.com/live/ccgx:modbustcp_faq?do=export_pdf"
# The copy behind the day-1 spotcheck notes: downloaded 2026-12-16 16:36 UTC, 240025 bytes.
VICTRON_MANUAL_SHA256 = "5e3fb1f2d7539006cedb5c237bca096083d0397539688367b995762b35c53b48"
# Day 6 corpus for the SunSpec questions: SMA Technical Information, version 1.5, from
# SMA's own download host (checked 2026-12-18; Last-Modified 2026-01-20). Never committed.
SMA_PDF_NAME = "STP60_SHP75_STPS60-SunSpec_Modbus-TI-en-15.pdf"
SMA_PDF_URL = f"https://files.sma.de/downloads/{SMA_PDF_NAME}"
SMA_PDF_SHA256 = "90c5ecffb73639024319f1009bcf840e293373109f4a2628294338b9dd14ff89"
# Fronius register maps (xlsx in a zip, v1.1.7-0), from the Fronius download centre
# (checked 2026-12-18). Read in memory by vendordocs.py, never extracted or committed.
FRONIUS_ZIP_NAME = "SE_EI_Modbus_Sunspec_Maps_State_Codes_Events_EN.zip"
FRONIUS_ZIP_URL = ("https://www.fronius.com/en/~/downloads/Solar%20Energy/"
                   f"Operating%20Instructions/{FRONIUS_ZIP_NAME}")
FRONIUS_ZIP_SHA256 = "0a361f65837de2f59afb9b0006a13fc6010a61146a08ad4a592acbdf6e22d5f5"


@dataclass(frozen=True)
class Download:
    folder: str
    name: str
    url: str
    sha256: str = ""        # pinned checksum; "" = not pinned
    warn_only: bool = False # a mismatch warns loudly instead of failing (live export)


def sma_downloads() -> list[Download]:
    """The day-6 vendor documents, pinned by checksum: SMA PDF and Fronius maps."""
    return [Download("sma_pdf", SMA_PDF_NAME, SMA_PDF_URL, SMA_PDF_SHA256),
            Download("fronius_maps", FRONIUS_ZIP_NAME, FRONIUS_ZIP_URL, FRONIUS_ZIP_SHA256)]


def check_sha256(body: bytes, expected: str) -> str:
    """The body's SHA-256; raises if a pinned checksum does not match."""
    digest = hashlib.sha256(body).hexdigest()
    if expected and digest != expected:
        raise ValueError(f"checksum {digest} is not the pinned {expected}")
    return digest


def check_pinned(body: bytes, expected: str) -> bool:
    """True if the body's SHA-256 is the pinned one."""
    return hashlib.sha256(body).hexdigest() == expected


def pin_warning(path: str, digest: str, expected: str) -> str:
    return (f"WARNING: {path} has SHA-256 {digest}, not the pinned {expected}. "
            "The live export changed since 2026-12-16; spotcheck's manual-range notes may "
            "differ from notes/day1.md.")


def victron_downloads() -> list[Download]:
    """Victron register list, attributes and the manual PDF export."""
    return [
        Download("victron_repo", "CCGX-Modbus-TCP-register-list.xlsx",
                 f"{VICTRON_RAW}/CCGX-Modbus-TCP-register-list.xlsx"),
        Download("victron_repo", "attributes.csv", f"{VICTRON_RAW}/attributes.csv"),
        Download("victron_manual", "GX-Modbus-TCP-manual.pdf", VICTRON_MANUAL_PDF,
                 VICTRON_MANUAL_SHA256, warn_only=True),
    ]


def sunspec_downloads(listing: list[dict], folder: str, suffix: str) -> list[Download]:
    """Turn a GitHub contents listing of a sunspec/models folder into downloads."""
    return [
        Download(folder, entry["name"], entry["download_url"])
        for entry in listing
        if entry.get("type") == "file" and entry["name"].endswith(suffix)
    ]


def fetch_bytes(url: str, limit: int = MAX_BYTES) -> bytes:
    """GET a URL; raise if the body is larger than limit."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=60) as response:
        length = response.headers.get("Content-Length")
        if length and int(length) > limit:
            raise ValueError(f"{url}: {length} bytes is over the limit")
        body = response.read(limit + 1)
    if len(body) > limit:
        raise ValueError(f"{url}: body is over the limit")
    return body


def main(work_dir: Path, only_sma: bool = False) -> None:
    downloads = sma_downloads()
    if not only_sma:
        downloads += victron_downloads()
        for repo_folder, suffix in (("json", ".json"), ("smdx", ".xml")):
            listing = json.loads(fetch_bytes(SUNSPEC_LIST_URL.format(folder=repo_folder)))
            downloads += sunspec_downloads(listing, f"sunspec_{repo_folder}", suffix)
    manifest_path = work_dir / "manifest.json"
    old = json.loads(manifest_path.read_text())["files"] if manifest_path.exists() else []
    folders = sorted({d.folder for d in downloads if not (work_dir / d.folder).exists()})
    for folder in folders:
        (work_dir / folder).mkdir(parents=True)
    manifest = [m for m in old if m["path"].split("/")[0] not in folders]
    for item in downloads:
        if item.folder not in folders:
            continue
        body = fetch_bytes(item.url)
        if item.warn_only:
            digest = check_sha256(body, "")
            if not check_pinned(body, item.sha256):
                print(pin_warning(f"{item.folder}/{item.name}", digest, item.sha256),
                      file=sys.stderr)
        else:
            digest = check_sha256(body, item.sha256)
        target = work_dir / item.folder / item.name
        target.write_bytes(body)
        manifest.append({
            "url": item.url,
            "path": f"{item.folder}/{item.name}",
            "bytes": len(body),
            "sha256": digest,
        })
    stamp = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    manifest_path.write_text(json.dumps({"fetched_utc": stamp, "files": manifest}, indent=1))
    total = sum(m["bytes"] for m in manifest)
    print(f"{len(manifest)} files, {total} bytes, new folders: {', '.join(folders) or 'none'}")


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).parent / "work",
         len(sys.argv) > 2 and sys.argv[2] == "sma")
