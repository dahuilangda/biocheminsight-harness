from __future__ import annotations

from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile

import httpx

from .config import _canonical_url

_KEY_ROOT = Path.home() / ".biocheminsight" / "connections"


def connection_headers(base_url: str, *, issuer: httpx.Client | None = None) -> dict[str, str]:
    origin = _canonical_url(base_url)
    path = _KEY_ROOT / sha256(origin.encode()).hexdigest()
    try:
        key = path.read_text(encoding="ascii").strip()
    except FileNotFoundError:
        if issuer is None:
            return {}
        response = issuer.post(f"{origin}/api/task-connections", follow_redirects=False)
        response.raise_for_status()
        key = response.json()["key"]
        if len(key) != 64 or len(bytes.fromhex(key)) != 32:
            raise ValueError("The deployment returned an invalid task connection key")
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with NamedTemporaryFile(mode="w", encoding="ascii", dir=path.parent, delete=False) as handle:
            handle.write(key)
            temporary = Path(handle.name)
        try:
            path.hardlink_to(temporary)
        except FileExistsError:
            key = path.read_text(encoding="ascii").strip()
        finally:
            temporary.unlink()
    if len(key) != 64 or len(bytes.fromhex(key)) != 32:
        raise ValueError("The stored task connection key is invalid")
    return {"Authorization": f"Bearer {key}"}
