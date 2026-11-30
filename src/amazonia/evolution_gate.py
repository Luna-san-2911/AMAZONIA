"""Verify independently certified evolution budget and isolation enforcement.

A wrapper path, environment flag, or ShinkaEvolve's soft cost target is NOT
proof of hard budget metering. The trusted operator must register a public
Ed25519 verifier key in Home's private Store, and an independent external
enforcement service must sign a bounded, exact launch contract. This module
verifies the attestation; it does not itself meter paid provider requests.
A missing, expired, or mismatched certificate always prevents launch.
"""
from __future__ import annotations

import base64
import binascii
import math
import time
from pathlib import Path
from dataclasses import asdict

from .storage import Blocked, Store, canonical, checksum, digest

REQUIRED_CAPABILITIES = frozenset({
    "hard_provider_spend_limit",
    "network_egress_restricted_to_meter",
    "credential_isolation",
    "filesystem_process_isolation",
})
MAX_ATTESTATION_SECONDS = 24 * 60 * 60


def verify_gate(store: Store, *, policy, model: str, wrapper: Path,
                seed_sha256: str, evaluator_sha256: str, now: float | None = None) -> str:
    """Verify an external operator-trusted enforcement attestation for one policy.

    The trust anchor must have been independently enrolled by the operator;
    there is intentionally no chat action, model tool, or environment flag to
    register a trust key. This attestation alone cannot prove that a given
    provider offers a hard usage ceiling: the independent signer is responsible
    for verifying provider/gateway enforcement and OS sandbox properties.
    """
    trust = store.get("evolution_gate_trust", "operator")
    receipt = store.get("evolution_gate_attestations", policy.id)
    if not isinstance(trust, dict) or not isinstance(receipt, dict):
        raise Blocked("Certified hard-budget evolution gateway is not configured")
    if set(trust) != {"ed25519_public_key_b64", "signer"}:
        raise Blocked("Evolution gateway trust anchor is invalid")
    if not isinstance(trust.get("signer"), str) or not trust["signer"].strip():
        raise Blocked("Evolution gateway signer identity is missing")
    contract, signature = receipt.get("contract"), receipt.get("signature_b64")
    if not isinstance(contract, dict) or not isinstance(signature, str):
        raise Blocked("Missing signed evolution gate contract")
    expected_fields = {
        "policy_id", "policy_sha256", "model", "wrapper_sha256",
        "seed_sha256", "evaluator_sha256", "max_api_cost_usd",
        "max_evaluations", "issued_at", "expires_at", "signer",
        "capabilities",
    }
    if set(contract) != expected_fields:
        raise Blocked("Evolution gate contract has unexpected or missing fields")
    wrapper = Path(wrapper)
    if wrapper.is_symlink() or not wrapper.is_file() or wrapper.stat().st_nlink != 1:
        raise Blocked("Evolution wrapper must be an ordinary, non-linked executable")
    if not isinstance(contract["capabilities"], list) or any(
            type(capability) is not str for capability in contract["capabilities"]):
        raise Blocked("Invalid signed evolution gate capability list")
    if (contract["policy_id"] != policy.id
            or contract["policy_sha256"] != digest(asdict(policy))
            or contract["model"] != model
            or contract["wrapper_sha256"] != checksum(Path(wrapper))
            or contract["seed_sha256"] != seed_sha256
            or contract["evaluator_sha256"] != evaluator_sha256
            or contract["signer"] != trust["signer"]
            or type(contract["max_evaluations"]) is not int
            or contract["max_evaluations"] != policy.max_evaluations
            or type(contract["max_api_cost_usd"]) not in (int, float)
            or not math.isfinite(contract["max_api_cost_usd"])
            or contract["max_api_cost_usd"] != policy.max_api_cost
            or type(contract["capabilities"]) is not list
            or set(contract["capabilities"]) != REQUIRED_CAPABILITIES
            or len(contract["capabilities"]) != len(REQUIRED_CAPABILITIES)):
        raise Blocked("Evolution gateway certificate does not match the approved launch")
    issued = contract["issued_at"]
    expires = contract["expires_at"]
    current = time.time() if now is None else now
    if (type(issued) not in (int, float) or type(expires) not in (int, float)
            or not all(map(math.isfinite, (issued, expires, current)))
            or issued > current + 60 or expires <= current
            or expires <= issued or expires - issued > MAX_ATTESTATION_SECONDS):
        raise Blocked("Evolution gateway certificate has expired or invalid timestamps")
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        public_key = base64.b64decode(trust["ed25519_public_key_b64"], validate=True)
        proof = base64.b64decode(signature, validate=True)
        if len(public_key) != 32 or len(proof) != 64:
            raise ValueError("Invalid Ed25519 key/signature size")
        Ed25519PublicKey.from_public_bytes(public_key).verify(proof, canonical(contract))
    except InvalidSignature as exc:
        raise Blocked("Invalid independent evolution gate signature") from exc
    except (ValueError, TypeError, binascii.Error, ImportError) as exc:
        raise Blocked("Evolution gateway certificate cannot be verified") from exc
    return digest(receipt)
