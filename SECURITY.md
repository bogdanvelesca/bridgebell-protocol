# Security Policy — BridgeBell

BridgeBell was designed so that **you never have to take security on trust**:

* **No operator servers**: Messages and session data travel only through your own private Apple iCloud database (sealed on-device with AES-GCM before writing), directly over your local network or Tailscale, or through a self-hosted Cloudflare Durable Object relay (`bridgebell-relay`) that sees only ciphertext.
* **Mutual cryptographic pairing**: Mac and iPhone pair via QR code with P-256 keys stored in the Secure Enclave / device-only Keychain. Every phone-to-Mac action carries an ECDSA signature over its target, payload hash, timestamp, and single-use nonce.
* **Hardware-enforced dangerous powers**: Approving permissions, typing into terminals, messaging coding agents, and launching sessions require a separate Secure Enclave key protected by `.biometryCurrentSet` (Face ID), plus per-power switches off by default on the Mac and a one-click kill switch.
* **Tamper-evident audit log**: Every accepted or refused phone action is appended to a Keychain-HMAC-chained audit log (`audit.jsonl`, mode `0600`) in BridgeBell's Application Support folder.
* **Open protocol & relay**: Read every line of the adapters, protocol spec, and zero-knowledge relay.

## Reporting a vulnerability

If you discover a security vulnerability in BridgeBell, the Mac companion, the protocol, or `bridgebell-relay`, please report it privately via a GitHub Security Advisory or email `security@bridgebell.app`. Do not file a public issue for unpatched security vulnerabilities.
