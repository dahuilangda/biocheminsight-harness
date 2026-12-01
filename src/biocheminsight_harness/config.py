"""Deployment connection settings; read from env vars or config file."""
from __future__ import annotations

import json
import os
from pathlib import Path
from urllib.parse import urlsplit

_PUBLIC_URL = "https://www.biocheminsight.top"
_CONFIG_FILE = Path.home() / ".biocheminsight" / "config.json"


def _config() -> dict:
    if _CONFIG_FILE.is_file():
        try:
            return json.loads(_CONFIG_FILE.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            pass
    return {}


def _setting(env_key: str, file_key: str, default: str) -> str:
    return os.environ.get(env_key) or _config().get(file_key, default)


def _canonical_url(url: str) -> str:
    url = url.strip().rstrip("/")
    if url == "https://cc.biocats.top:6066":
        return _PUBLIC_URL
    parsed = urlsplit(url)
    if not parsed.hostname or parsed.username is not None or parsed.password is not None or parsed.query or parsed.fragment:
        raise ValueError("Enter a deployment URL with a host and without embedded credentials")
    if parsed.scheme != "https" and not (parsed.scheme == "http" and _is_local_url(url)):
        raise ValueError("Remote BioChemInsight connections require HTTPS")
    return url


def biocheminsight_url() -> str:
    return _canonical_url(_setting("BIOCHEMINSIGHT_URL", "biocheminsight_url", _PUBLIC_URL))


def _is_local_url(url: str) -> bool:
    return urlsplit(url).hostname in {"localhost", "127.0.0.1", "::1"}


def configured_ocr_url() -> str | None:
    url = _setting("OCR_URL", "ocr_url", _setting("PADDLEOCR_URL", "paddleocr_url", ""))
    return _canonical_url(url) if url else None


def ocr_url() -> str:
    return configured_ocr_url() or "http://127.0.0.1:8010"


def deployment_ocr_url(base_url: str) -> str | None:
    return ocr_url() if _is_local_url(base_url) else configured_ocr_url()


def harness_url() -> str:
    base = biocheminsight_url()
    default = "http://127.0.0.1:8011" if _is_local_url(base) else base
    return _canonical_url(_setting("BIOCHEMINSIGHT_HARNESS_URL", "harness_url", default))


def perception_batch_size() -> int:
    raw = os.environ.get("BIOCHEMINSIGHT_PERCEPTION_BATCH", "")
    try:
        size = int(raw)
    except ValueError:
        size = 8
    return min(8, max(1, size))


def save_deployment(url: str, ocr_url: str | None = None,
                    harness_url_override: str | None = None) -> dict:
    url = _canonical_url(url)
    if ocr_url:
        ocr_url = _canonical_url(ocr_url)
    if harness_url_override:
        harness_url_override = _canonical_url(harness_url_override)
    _CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    cfg = _config()
    cfg.pop("biocheminsight_user", None)
    cfg.pop("biocheminsight_pass", None)
    cfg["biocheminsight_url"] = url
    if ocr_url:
        cfg["ocr_url"] = ocr_url
        cfg.pop("paddleocr_url", None)
    if harness_url_override:
        cfg["harness_url"] = harness_url_override
    _CONFIG_FILE.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    return cfg
