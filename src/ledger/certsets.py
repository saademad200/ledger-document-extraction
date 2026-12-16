"""Certificate sets: which certificate reads a document.

A certificate folder holds two sets. The default set is the folder itself. The native set,
`<folder>/native/`, holds certificates calibrated on documents whose every page had a native
text layer, and a certificate is loaded into it only when its own evidence mix says so. A
document is read under the native set only when `engine.evidence_gap`, the function the
engine's evidence check uses, finds no page kind the native certificate did not see. Every
other document, mixed ones included, is read under the default set, whose engine then applies
its own evidence check. The two populations are disjoint, so no document is covered by both
(D-39).

The HTTP service (`ledger.api.SchemaRegistry`) and `ledger extract --certificate-dir` both
choose through this module, so the two cannot disagree.
"""

from __future__ import annotations

import contextlib
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from ledger.calibrate import CalibrationCertificate
from ledger.confidence import ConfidenceModel
from ledger.engine import NATIVE_SET_DIR, evidence_gap, native_only

if TYPE_CHECKING:  # pragma: no cover - typing only
    from ledger.ingest import IngestResult

__all__ = ["CertificateSet", "choose_set", "load_set", "load_sets"]


@dataclass
class CertificateSet:
    """One folder's certificates: per schema, scalar and line-item, and the scoring model."""

    certificates: dict[str, CalibrationCertificate] = field(default_factory=dict)
    table_certificates: dict[str, CalibrationCertificate] = field(default_factory=dict)
    models: dict[str, ConfidenceModel] = field(default_factory=dict)


def load_sets(
    default: CertificateSet, native: CertificateSet, certificate_dir: Path, sid: str
) -> None:
    """Load schema `sid`'s certificates from `certificate_dir` and its `native/` folder."""
    load_set(default, certificate_dir, sid, native=False)
    native_dir = certificate_dir / NATIVE_SET_DIR
    if native_dir.is_dir():
        load_set(native, native_dir, sid, native=True)


def choose_set(
    default: CertificateSet, native: CertificateSet, schema_id: str, ingested: IngestResult
) -> CertificateSet:
    """The set a document is read under: native when its native certificate covers every
    page kind of the document, else the default set."""
    native_cert = native.certificates.get(schema_id)
    if native_cert is not None and not evidence_gap(native_cert.evidence_mix, ingested):
        return native
    return default


def load_set(target: CertificateSet, folder: Path, sid: str, *, native: bool) -> None:
    log = logging.getLogger(__name__)
    cert_path = folder / f"{sid}.json"
    if cert_path.exists():
        # A corrupt certificate must leave the schema UNCALIBRATED, not crash
        # startup: serving honestly is better than not serving.
        with contextlib.suppress(Exception):
            target.certificates[sid] = CalibrationCertificate.load(cert_path)
    table_cert_path = folder / f"{sid}.line_items.json"
    if table_cert_path.exists():
        with contextlib.suppress(Exception):
            target.table_certificates[sid] = CalibrationCertificate.load(table_cert_path)
    model_path = folder / f"{sid}.model.json"
    if model_path.exists():
        with contextlib.suppress(Exception):
            target.models[sid] = ConfidenceModel.load(model_path)
    if sid in target.certificates and sid not in target.models:
        # The engine would refuse it anyway (hash check); dropping it here makes
        # /schemas advertise the truth -- UNCALIBRATED -- instead of a certificate
        # the service cannot honour.
        log.warning(
            "certificate for %s in %s has no %s beside it; it is not loaded. Re-run "
            "the benchmark with --publish-certs.", sid, folder, model_path.name,
        )
        del target.certificates[sid]
    for registry, label in ((target.certificates, "certificate"),
                            (target.table_certificates, "line-item certificate")):
        legacy = registry.get(sid)
        if legacy is None:
            continue
        if not legacy.binding:
            # Issued before configuration binding: the engine refuses it on every
            # request, so advertising it on /schemas would be advertising a
            # guarantee the service will not honour.
            log.warning(
                "%s for %s predates configuration binding (models, prompts, "
                "switches); the schema is served UNCALIBRATED. Re-issue it with "
                "--publish-certs.", label, sid,
            )
            del registry[sid]
        elif "context_isolation" not in legacy.binding:
            # Calibrated before the CLI calls were isolated: refused the same way.
            log.warning(
                "%s for %s was calibrated before Ledger isolated its Claude CLI "
                "calls; the schema is served UNCALIBRATED. Recalibrate with "
                "--publish-certs.", label, sid,
            )
            del registry[sid]
        elif native and not native_only(legacy.evidence_mix):
            # The native set decides which documents it reads by evidence; a
            # certificate in it that saw other pages would claim documents it was
            # never calibrated on.
            log.warning(
                "%s for %s in %s was not calibrated on native-text pages only "
                "(evidence %s); it is not loaded.", label, sid, folder,
                dict(legacy.evidence_mix),
            )
            del registry[sid]
