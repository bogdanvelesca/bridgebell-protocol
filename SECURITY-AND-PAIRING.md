# Bridgebell Pairing, Action Signing & Record Sealing Specification (v1)

## 1. Device Keys

* **Mac (`M`)**: P-256 signing key (`Ms`) and P-256 key-agreement key (`Mka`), stored in Secure Enclave / device-only Keychain. `macID = hex(SHA-256(Ms_pub)[0..<16])`.
* **Phone (`P`)**: Three Secure Enclave P-256 keys in a shared keychain access group (for app + extensions):
  * `Ps_routine`: Routine signing key (ordinary question answers, live handshake, watches).
  * `Ps_dangerous`: Hardware-biometric signing key (`.biometryCurrentSet` / Face ID) for approvals, session chat, terminal input, launches, and deletions.
  * `Pka`: Key-agreement key for unwrapping per-Mac content keys.
  * `phoneID = hex(SHA-256(Ps_routine_pub)[0..<16])`.

## 2. QR Pairing (`masthead://pair`)

The Mac displays a short-lived (5-minute) QR URI:

```
masthead://pair?v=1&mac=<macID>&mpk=<b64url(Ms_pub)>&mka=<b64url(Mka_pub)>&s=<b64url(secret32)>&exp=<unixSeconds>
```

1. Phone scans QR, builds `MastheadPairRequest` containing its public keys, display name, and `HMAC-SHA256(secret32, canonical(...))`.
2. Mac verifies HMAC, expiry, and single-use secret. Both devices display the same 6-digit verification code derived from the keys and secret.
3. Owner confirms on the Mac; Mac writes a signed `MastheadPairAccept` (granting **no powers** by default) and wraps its current epoch content key for `Pka` in `MastheadKeyring`.

## 3. Signed Actions (`MASTHEAD-ACT-v1`)

Every phone-to-Mac command carries an `auth` envelope:

```
signingInput = canonical("MASTHEAD-ACT-v1", [
    macID, phoneID, recordType, kind,
    target0, target1, ...,
    SHA-256(canonicalPayload), timestampSeconds, nonce, power
])
```

Verification rules enforced on the Mac before executing any action:
1. Phone is paired and not revoked; `macID` matches this Mac.
2. Key kind matches the required power (`routine` vs. `dangerous`), and that power's switch is enabled and not locked by the kill switch.
3. Timestamp is within the action window (`60 s` for terminal input, `600 s` otherwise; `120 s` clock skew tolerance) and after any kill-switch timestamp.
4. `nonce` has not been seen before (persisted 24 hours).
5. ECDSA signature verifies against the phone's stored public key; for question answers, the signed question digest matches the Mac's own copy of the pending question.
6. Every decision (`allowed`, `refused`, `changed`) is appended to the Keychain-HMAC-chained audit log (`audit.jsonl`, `0600`).

## 4. Sealed Cloud Records (`MASTHEAD-SEAL-v1`)

* Each Mac generates a 32-byte random content key per `epoch`, wrapped via `ECDH(Mka, Pka) + HKDF-SHA256 + AES-256-GCM` in `MastheadKeyring` (`masthead-keyring-<macID>`).
* Content keys rotate on unpair, on "Lock and hide", and weekly.
* Every record payload and file attachment is sealed with a per-record derived key:
  * `context = canonical("MASTHEAD-SEAL-v1", [recordType, recordName, macID, String(epoch)])`
  * `recordKey = HKDF-SHA256(ikm: contentKey, salt: context, info: "payload", length: 32)`
  * `AES-256-GCM(plaintext, key: recordKey, authenticating: context)`.
* Plaintext CloudKit fields carry only minimal routing metadata (`recordName`, `status`, `createdAt`, `expiresAt`, `questionID`, `sealMac`, `sealEpoch`).

## 5. Multi-Mac Peer Introductions (`MastheadIntroduction`)

A paired phone may introduce its paired Macs to one another via a routine-key-signed `MastheadIntroduction` record listing each Mac's ID, name, and public keys. Macs wrap their content keys for peer Macs so coding sessions on different Macs can exchange text messages (`message_mac_session`), while peer keys are strictly segregated from phone keys and can never approve permissions, type into terminals, or launch sessions.
