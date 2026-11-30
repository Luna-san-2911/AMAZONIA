"""Hard budget certification is independent of a wrapper path or model claims."""
import base64
import time
from dataclasses import asdict

import pytest

from amazonia.evolution import EvolutionPolicy
from amazonia.evolution_gate import REQUIRED_CAPABILITIES, verify_gate
from amazonia.storage import Blocked, Store, checksum, digest, canonical


def fixture_contract(tmp_path):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    store = Store(tmp_path / "home")
    policy = EvolutionPolicy(id="certified", target="code",
                             objective="Improve correctness with fixed evaluator",
                             interval_hours=24, max_generations=1,
                             max_api_cost=1.25, max_evaluations=1)
    wrapper = tmp_path / "verified-wrapper"
    wrapper.write_text("#!/bin/sh\nexit 0\n")
    private_key = Ed25519PrivateKey.generate()
    public = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw, format=serialization.PublicFormat.Raw)
    store.put("evolution_gate_trust", "operator", {
        "signer": "independent-auditor",
        "ed25519_public_key_b64": base64.b64encode(public).decode("ascii"),
    })
    now = time.time()
    contract = {
        "policy_id": policy.id,
        "policy_sha256": digest(asdict(policy)),
        "model": "ollama-cloud:approved",
        "wrapper_sha256": checksum(wrapper),
        "seed_sha256": "a" * 64,
        "evaluator_sha256": "b" * 64,
        "max_api_cost_usd": policy.max_api_cost,
        "max_evaluations": policy.max_evaluations,
        "issued_at": now - 2,
        "expires_at": now + 120,
        "signer": "independent-auditor",
        "capabilities": sorted(REQUIRED_CAPABILITIES),
    }
    def sign(value):
        store.put("evolution_gate_attestations", policy.id, {
            "contract": value,
            "signature_b64": base64.b64encode(private_key.sign(canonical(value))).decode("ascii"),
        })
    sign(contract)
    return store, policy, wrapper, contract, sign


def test_signed_hard_budget_and_sandbox_gate_accepts_exact_short_lived_contract(tmp_path):
    store, policy, wrapper, contract, sign = fixture_contract(tmp_path)
    args = dict(policy=policy, wrapper=wrapper, model="ollama-cloud:approved",
                seed_sha256="a" * 64, evaluator_sha256="b" * 64)
    receipt = verify_gate(store, **args)
    assert len(receipt) == 64
    with pytest.raises(Blocked, match="does not match"):
        verify_gate(store, **{**args, "model": "ollama-cloud:another"})
    with pytest.raises(Blocked, match="does not match"):
        verify_gate(store, **{**args, "evaluator_sha256": "c" * 64})
    wrapper.write_text("#!/bin/sh\necho tampered\n")
    with pytest.raises(Blocked, match="does not match"):
        verify_gate(store, **args)


def test_untrusted_or_expired_gate_cannot_launch(tmp_path):
    store, policy, wrapper, contract, sign = fixture_contract(tmp_path)
    args = dict(policy=policy, wrapper=wrapper, model="ollama-cloud:approved",
                seed_sha256="a" * 64, evaluator_sha256="b" * 64)
    store.path("evolution_gate_trust", "operator").unlink()
    with pytest.raises(Blocked, match="not configured"):
        verify_gate(store, **args)
    store, policy, wrapper, contract, sign = fixture_contract(tmp_path / "new")
    args["wrapper"] = wrapper
    # An unsigned edit to the approved dollar limit is rejected cryptographically.
    row = store.get("evolution_gate_attestations", policy.id)
    row["contract"]["max_api_cost_usd"] = 100
    store.put("evolution_gate_attestations", policy.id, row)
    with pytest.raises(Blocked, match="does not match"):
        verify_gate(store, **args)
    contract["expires_at"] = time.time() - 1
    sign(contract)
    with pytest.raises(Blocked, match="expired"):
        verify_gate(store, **args)


def test_signature_and_capability_forgery_rejected(tmp_path):
    store, policy, wrapper, contract, sign = fixture_contract(tmp_path)
    args = dict(policy=policy, wrapper=wrapper, model="ollama-cloud:approved",
                seed_sha256="a" * 64, evaluator_sha256="b" * 64)
    row = store.get("evolution_gate_attestations", policy.id)
    row["signature_b64"] = base64.b64encode(b"x" * 64).decode()
    store.put("evolution_gate_attestations", policy.id, row)
    with pytest.raises(Blocked, match="signature"):
        verify_gate(store, **args)
    contract["capabilities"] = sorted(REQUIRED_CAPABILITIES - {"hard_provider_spend_limit"})
    sign(contract)
    with pytest.raises(Blocked, match="does not match"):
        verify_gate(store, **args)
