#!/usr/bin/env python3
"""Reference protocol verification suite for BridgeBell approval binding,
freshness windows, key-tier separation, and cross-transport replay / duplicate rejection.

Mirrors the canonical digest and verification rules implemented in BridgeBell
(`AnswerSigning.questionDigest`, `PhoneTrust.signedBytes`, `PhoneTrust.verify`,
and persisted `NonceStore` + single-consumption pending question state).

Run:
  python3 tests/test_approval_binding_and_replay.py
"""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import time
import unittest
from dataclasses import dataclass, field


def canonical(tag: str, fields: list[bytes]) -> bytes:
    """Length-prefixed canonical framing (`tag` + each field with big-endian uint32 length)."""
    out = bytearray()
    for part in [tag.encode("utf-8"), *fields]:
        out.extend(len(part).to_bytes(4, "big"))
        out.extend(part)
    return bytes(out)


def question_digest(
    question_id: str,
    app: str,
    session_id: str,
    kind: str,
    title: str,
    prompt: str,
    allows_text: bool,
    choices: list[tuple[str, str]],
    evidence: list[tuple[str, str, str, str, str]],
) -> bytes:
    """Canonical SHA-256 digest of the exact question + command evidence shown on iPhone."""
    ev_frames = [
        canonical("evidence", [x.encode("utf-8") for x in item])
        for item in evidence
    ]
    choice_bytes = [x.encode("utf-8") for pair in choices for x in pair]
    fields = [
        question_id.encode("utf-8"),
        app.encode("utf-8"),
        session_id.encode("utf-8"),
        kind.encode("utf-8"),
        title.encode("utf-8"),
        prompt.encode("utf-8"),
        b"text" if allows_text else b"no-text",
        canonical("choices", choice_bytes),
        canonical("evidence", ev_frames),
    ]
    return hashlib.sha256(canonical("MASTHEAD-QUESTION-v1", fields)).digest()


def signed_action_bytes(
    mac_id: str,
    phone_id: str,
    question_id: str,
    session_id: str,
    kind: str,
    choice_id: str,
    q_digest: bytes,
    timestamp_ms: int,
    nonce: str,
    power: str,
    key_tier: str,
) -> bytes:
    answer_payload = canonical(
        "answer",
        [choice_id.encode("utf-8"), q_digest],
    )
    payload_hash = hashlib.sha256(answer_payload).digest()
    return canonical(
        "MASTHEAD-ACT-v1",
        [
            mac_id.encode("utf-8"),
            phone_id.encode("utf-8"),
            b"VoiceNotifyAnswer",
            kind.encode("utf-8"),
            canonical("targets", [question_id.encode("utf-8"), session_id.encode("utf-8")]),
            payload_hash,
            str(timestamp_ms).encode("utf-8"),
            nonce.encode("utf-8"),
            power.encode("utf-8"),
            key_tier.encode("utf-8"),
        ],
    )


@dataclass
class PendingPermission:
    question_id: str
    session_id: str
    command: str
    expires_at: float
    digest: bytes
    status: str = "pending"


@dataclass
class MacVerifier:
    mac_id: str
    routine_secret: bytes
    dangerous_secret: bytes
    seen_nonces: dict[str, float] = field(default_factory=dict)
    nonce_lifetime_s: float = 24 * 3600
    action_window_s: float = 24 * 3600
    max_future_skew_s: float = 120.0

    def sign(
        self,
        phone_id: str,
        pending: PendingPermission,
        choice_id: str,
        key_tier: str,
        now: float,
        nonce: str | None = None,
        override_digest: bytes | None = None,
    ) -> dict:
        ts_ms = int(now * 1000)
        nonce_val = nonce or secrets.token_hex(16)
        power = "deny" if choice_id == "deny" else "approvePermissions"
        msg = signed_action_bytes(
            self.mac_id,
            phone_id,
            pending.question_id,
            pending.session_id,
            "permission",
            choice_id,
            override_digest or pending.digest,
            ts_ms,
            nonce_val,
            power,
            key_tier,
        )
        secret = self.dangerous_secret if key_tier == "dangerous" else self.routine_secret
        sig = hmac.new(secret, msg, hashlib.sha256).digest()
        return {
            "phone_id": phone_id,
            "choice_id": choice_id,
            "key_tier": key_tier,
            "timestamp_ms": ts_ms,
            "nonce": nonce_val,
            "signature": sig,
        }

    def consume_approval(
        self, pending: PendingPermission, auth: dict, now: float
    ) -> tuple[bool, str]:
        # 1. Single-consumption & per-question freshness checked against Mac local state
        if pending.status != "pending":
            return False, "already_consumed"
        if now > pending.expires_at:
            pending.status = "expired"
            return False, "question_expired"

        # 2. Enforce dangerous (Face ID / Secure Enclave) tier for approvals
        required_tier = "routine" if auth["choice_id"] == "deny" else "dangerous"
        if required_tier == "dangerous" and auth["key_tier"] != "dangerous":
            return False, "needs_face_id"

        # 3. Recompute canonical bytes from Mac local pending command digest
        power = "deny" if auth["choice_id"] == "deny" else "approvePermissions"
        expected_msg = signed_action_bytes(
            self.mac_id,
            auth["phone_id"],
            pending.question_id,
            pending.session_id,
            "permission",
            auth["choice_id"],
            pending.digest,
            auth["timestamp_ms"],
            auth["nonce"],
            power,
            auth["key_tier"],
        )
        secret = (
            self.dangerous_secret if auth["key_tier"] == "dangerous" else self.routine_secret
        )
        expected_sig = hmac.new(secret, expected_msg, hashlib.sha256).digest()
        if not hmac.compare_digest(expected_sig, auth["signature"]):
            return False, "bad_signature"

        # 4. Signed timestamp freshness window
        age = now - (auth["timestamp_ms"] / 1000.0)
        if age > self.action_window_s or age < -self.max_future_skew_s:
            return False, "expired"

        # 5. Persisted nonce replay check across all transports (LAN / Tailscale / Relay / CloudKit)
        self.seen_nonces = {
            k: v for k, v in self.seen_nonces.items() if (now - v) < self.nonce_lifetime_s
        }
        nonce_key = auth["phone_id"] + "/" + auth["nonce"]
        if nonce_key in self.seen_nonces:
            return False, "replayed"
        self.seen_nonces[nonce_key] = auth["timestamp_ms"] / 1000.0

        # 6. Mark consumed BEFORE command execution
        pending.status = "answered"
        return True, "accepted"


class TestApprovalBindingAndReplay(unittest.TestCase):
    def setUp(self) -> None:
        self.now = 1_765_460_000.0
        self.mac = MacVerifier(
            mac_id="mac-01",
            routine_secret=b"routine-key-material",
            dangerous_secret=b"dangerous-secure-enclave-key",
        )
        self.cmd = "git push origin main"
        self.digest = question_digest(
            question_id="11111111-2222-3333-4444-555555555555",
            app="CodingAgent",
            session_id="sess-42",
            kind="permission",
            title="Permission requested: Bash",
            prompt="Run command",
            allows_text=False,
            choices=[("allow_once", "Allow once"), ("deny", "Deny")],
            evidence=[("tool-input", "Command", "text", json.dumps({"command": self.cmd}), "")],
        )
        self.pending = PendingPermission(
            question_id="11111111-2222-3333-4444-555555555555",
            session_id="sess-42",
            command=self.cmd,
            expires_at=self.now + 300.0,
            digest=self.digest,
        )

    def test_duplicate_delivery_across_lan_and_cloudkit_rejected(self) -> None:
        auth = self.mac.sign("phone-01", self.pending, "allow_once", "dangerous", self.now)
        # First arrival over Bonjour LAN succeeds and consumes pending question + nonce
        ok1, r1 = self.mac.consume_approval(self.pending, auth, self.now + 1.0)
        self.assertTrue(ok1)
        self.assertEqual(r1, "accepted")

        # Duplicate copy of exact same approval arrives 4s later via CloudKit store-and-forward
        ok2, r2 = self.mac.consume_approval(self.pending, auth, self.now + 5.0)
        self.assertFalse(ok2)
        self.assertEqual(r2, "already_consumed")

        # Even against a fresh pending question with the same nonce, NonceStore rejects replay
        fresh = PendingPermission(
            question_id=self.pending.question_id,
            session_id=self.pending.session_id,
            command=self.cmd,
            expires_at=self.now + 600.0,
            digest=self.digest,
        )
        ok3, r3 = self.mac.consume_approval(fresh, auth, self.now + 6.0)
        self.assertFalse(ok3)
        self.assertEqual(r3, "replayed")

    def test_tampered_command_digest_fails_signature(self) -> None:
        altered_digest = question_digest(
            question_id=self.pending.question_id,
            app="CodingAgent",
            session_id=self.pending.session_id,
            kind="permission",
            title="Permission requested: Bash",
            prompt="Run command",
            allows_text=False,
            choices=[("allow_once", "Allow once"), ("deny", "Deny")],
            evidence=[("tool-input", "Command", "text", "{\"command\": \"rm -rf /\"}", "")],
        )
        # Phone signed the benign command, while attacker/relay swapped pending command
        auth = self.mac.sign("phone-01", self.pending, "allow_once", "dangerous", self.now)
        self.pending.digest = altered_digest
        ok, reason = self.mac.consume_approval(self.pending, auth, self.now + 1.0)
        self.assertFalse(ok)
        self.assertEqual(reason, "bad_signature")

    def test_routine_key_cannot_approve_permission_but_can_deny(self) -> None:
        bad = self.mac.sign("phone-01", self.pending, "allow_once", "routine", self.now)
        ok, reason = self.mac.consume_approval(self.pending, bad, self.now + 1.0)
        self.assertFalse(ok)
        self.assertEqual(reason, "needs_face_id")

        deny = self.mac.sign("phone-01", self.pending, "deny", "routine", self.now)
        ok_d, reason_d = self.mac.consume_approval(self.pending, deny, self.now + 2.0)
        self.assertTrue(ok_d)
        self.assertEqual(reason_d, "accepted")

    def test_delayed_approval_after_question_expiry_rejected(self) -> None:
        auth = self.mac.sign("phone-01", self.pending, "allow_once", "dangerous", self.now)
        ok, reason = self.mac.consume_approval(self.pending, auth, self.now + 305.0)
        self.assertFalse(ok)
        self.assertEqual(reason, "question_expired")


if __name__ == "__main__":
    unittest.main(verbosity=2)
