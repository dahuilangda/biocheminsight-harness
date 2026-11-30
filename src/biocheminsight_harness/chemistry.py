"""Deterministic peptide chemistry served by a BioChemInsight deployment."""
from __future__ import annotations

from typing import Any

import httpx

from .config import biocheminsight_url, harness_url


def _post(path: str, payload: dict[str, Any], timeout: float, *, base_url: str | None = None) -> Any:
    response = httpx.post(f"{(base_url or harness_url()).rstrip('/')}{path}",
                          json=payload, timeout=timeout,
                          verify=False)
    response.raise_for_status()
    return response.json()


def parse_notation(notation: str, timeout: float = 60.0) -> Any:
    return _post("/v1/harness/parse-notation", {"notation": notation}, timeout)


def resolve_notation(notation: str, declared_mass: float | None = None,
                     form: str = "", seq_id: str = "",
                     smiles_reading: str = "",
                     ion_mz: float | None = None,
                     ion_charge: int | None = None,
                     timeout: float = 120.0) -> Any:
    payload = {"notation": notation, "form": form, "seq_id": seq_id,
               "smiles_reading": smiles_reading}
    if declared_mass is not None:
        payload["declared_mass"] = declared_mass
    if ion_mz is not None:
        payload["ion_mz"] = ion_mz
    if ion_charge is not None:
        payload["ion_charge"] = ion_charge
    return _post("/v1/harness/resolve-row", payload, timeout)


def fragment_forms(smiles: str, timeout: float = 60.0) -> Any:
    return _post("/v1/harness/fragment-forms", {"smiles": smiles}, timeout)


def mass_arbitration(smiles: str, declared_mass: float | None = None,
                     tolerance: float = 0.8,
                     ion_mz: float | None = None,
                     ion_charge: int | None = None,
                     timeout: float = 60.0) -> Any:
    payload = {"smiles": smiles, "tolerance": tolerance}
    if declared_mass is not None:
        payload["declared_mass"] = declared_mass
    if ion_mz is not None:
        payload["ion_mz"] = ion_mz
    if ion_charge is not None:
        payload["ion_charge"] = ion_charge
    return _post("/v1/harness/mass-arbitration", payload, timeout)


def assemble_peptide(notation: str, notation_format: str = "helm") -> dict:
    return _post("/v1/peptides/assemble", {"notation": notation, "format": notation_format}, 30.0)


def decompose_peptide(smiles: str) -> dict:
    return _post("/v1/peptides/decompose", {"smiles": smiles}, 60.0)


def render_structure(
    smiles: str, molblock: str = "", width: int = 800, height: int = 600, image_format: str = "png",
    structure_type: str = "", preserve_source_pose: bool = False,
) -> dict:
    payload = {"smiles": smiles, "molblock": molblock, "width": width, "height": height, "image_format": image_format}
    if structure_type:
        payload["structure_type"] = structure_type
    if preserve_source_pose:
        payload["preserve_source_pose"] = True
    return _post("/api/chem/render", payload, 30.0, base_url=biocheminsight_url())
