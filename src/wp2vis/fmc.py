"""Query the latest patched firmware metadata from the FMC community store."""

from dataclasses import dataclass
import json
import urllib.request

FMC_FIRMWARE_URL = "https://fmc.freethinkel.dev/api/collections/firmwares/records/kqbnulphohzw2wb"


@dataclass(frozen=True)
class FmcFirmware:
    version: str
    stub: int
    base: str
    source: str
    updated: str
    image: str

    @property
    def tag(self) -> str:
        return f"{self.version}-patched"


def parse_record(rec: dict) -> FmcFirmware:
    version = str(rec.get("version") or "").strip()
    stub = rec.get("stub")
    if not version or not isinstance(stub, int) or stub <= 0:
        raise ValueError(f"invalid FMC firmware record: {rec!r}")
    return FmcFirmware(
        version=version,
        stub=stub,
        base=str(rec.get("base") or ""),
        source=str(rec.get("source") or "https://github.com/cmf-tech-community/cmf-watch-sdk"),
        updated=str(rec.get("updated") or ""),
        image=str(rec.get("image") or ""),
    )


def fetch_latest(url: str = FMC_FIRMWARE_URL, timeout: float = 15.0) -> FmcFirmware:
    # Cloudflare blocks the default Python-urllib User-Agent with 403.
    req = urllib.request.Request(url, headers={"User-Agent": "cmf-watch-menu-visibility"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        rec = json.loads(resp.read().decode("utf-8"))
    return parse_record(rec)


if __name__ == "__main__":
    fw = fetch_latest()
    print(json.dumps({
        "version": fw.version,
        "stub": fw.stub,
        "tag": fw.tag,
        "base": fw.base,
        "source": fw.source,
        "updated": fw.updated,
        "image": fw.image,
    }))
