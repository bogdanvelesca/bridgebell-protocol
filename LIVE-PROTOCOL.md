# BridgeBell Live Protocol & E2E Relay Specification (v1)

This specification defines the end-to-end encrypted streaming channel between a paired phone (`P`) and Mac (`M`). The same protocol runs unmodified over:

1. **Direct TCP on LAN** (discovered via Bonjour `_helm-live._tcp`, TXT record `mac=<32-hex-macID>`).
2. **Direct TCP over Tailscale** (`100.64.0.0/10` or `fd7a:115c:a1e0::/48`).
3. **Self-hosted WebSocket Relay (`wss://`)** — Cloudflare Worker + Durable Object forwarding opaque binary WebSocket messages.

## 1. Canonical Encoding (`canonical`)

Every signed or hashed structure uses unambiguous length-prefixed encoding:

```
canonical(tag, fields) =
    UInt32BE(byteLength(tag)) || UTF8(tag) ||
    UInt32BE(count(fields)) ||
    for each f in fields: UInt32BE(byteLength(f)) || f
```

Device IDs (`phoneID`, `macID`) are the first 16 bytes (32 lowercase hex characters) of `SHA-256(rawP256PublicKey)` (64-byte uncompressed X||Y coordinates).

## 2. Wire Framing

* **TCP pipes (LAN / Tailscale)**: Each handshake message and each sealed frame is prefixed by `UInt32BE(payload.count)`.
* **WebSocket relay pipe (`wss://`)**: Each handshake message and each sealed frame is sent as a single WebSocket **binary** message (`opcode = 0x2`). Text `"ping"` / `"pong"` may be used strictly for idle relay keepalive.

Limits:
* Maximum handshake message: `2048` bytes.
* Maximum sealed frame plaintext: `262144` bytes (256 KiB; `262160` bytes sealed with 16-byte GCM tag).
* Handshake timeout: `8` seconds. Keepalive ping interval: `5` seconds. Idle disconnect: `20` seconds.

## 3. SIGMA-Style Mutual Handshake

Both devices already hold each other's P-256 signing public key (`Ps` routine key, `Ms` Mac key) from QR pairing.

1. **Phone → Mac (`hello`, cleartext)**:
   `hello = canonical("HELM-LIVE-HELLO-v1", [0x01, UTF8(phoneID), UTF8(macID), Pe, Np])`
   * `Pe`: ephemeral P-256 key-agreement public key (64 bytes raw).
   * `Np`: 16 random bytes.
   * Mac rejects wrong version (`wrongVersion`), wrong `macID` (`wrongDevice`), unknown `phoneID` (`unknownPhone`), or revoked phone (`unpairedPhone`).

2. **Mac → Phone (`accept`, cleartext)**:
   `transcript = SHA-256(canonical("HELM-LIVE-CORE-v1", [hello, Me, Nm]))`
   `sigM = ECDSA_P256_Sign(Ms, canonical("HELM-LIVE-SIG-v1", [transcript, "mac"]))`
   `accept = canonical("HELM-LIVE-ACCEPT-v1", [Me, Nm, sigM])`
   * Phone verifies `sigM` against the paired Mac's `Ms`.

3. **Key Derivation (both sides)**:
   `shared = ECDH_P256(Pe, Me)`
   `key(dir) = HKDF-SHA256(ikm: shared, salt: Np || Nm, info: canonical("HELM-LIVE-KEY-v1", [phoneID, macID, transcript, dir]), length: 32)`
   * `dir = "phone-to-mac"` for phone outbound / Mac inbound.
   * `dir = "mac-to-phone"` for Mac outbound / phone inbound.

4. **Phone → Mac (`confirm`, first sealed frame, counter 0)**:
   `confirm = ECDSA_P256_Sign(Ps, canonical("HELM-LIVE-SIG-v1", [transcript, "phone"]))`
   * Sent as sealed frame kind `0x01`. Mac verifies against the phone's **routine** pairing key (`Ps`).

## 4. Sealed Frames

Every post-handshake frame is `AES-256-GCM`:
* **Key**: direction symmetric key (`phone-to-mac` or `mac-to-phone`).
* **Nonce (12 bytes)**: `0x00000000 || UInt64BE(counter)` (starts at `0`, increments by `1` per frame, max `2^62 - 1`).
* **AAD (8 bytes)**: `UInt64BE(counter)`.
* **Wire bytes**: `ciphertext || tag(16 bytes)`.
* **Plaintext**: `kind(1 byte) || body`.

| Kind | Hex | Direction | Body |
| --- | --- | --- | --- |
| `confirm` | `0x01` | P → M | 64-byte raw ECDSA signature |
| `ping` | `0x02` | Both | Empty |
| `pong` | `0x03` | Both | Empty |
| `sessions` | `0x10` | M → P | UTF-8 JSON `[MessageSession]` (max 64 sessions) |
| `screen` | `0x11` | M → P | `canonical("screen", [paneUUID, refDateBits, LZFSE(utf8Text)])` (uncompressed <= 64 KiB) |
| `receipt` | `0x12` | M → P | UTF-8 JSON `SessionMessage` with final delivery status |
| `watch` | `0x20` | P → M | `canonical("watch", [endpointUUID_0, ...])` (max 8 UUIDs) |
| `message` | `0x21` | P → M | UTF-8 JSON `SessionMessage` carrying `PhoneActionSigning` auth |
| `close` | `0x7f` | Both | UTF-8 reason string (<= 1024 bytes) |

Any decryption failure, out-of-order counter, unknown kind, or limit violation immediately closes the connection.

## 5. Signed Endpoint Discovery (`LiveEndpoints`)

The Mac publishes its reachable addresses and optional self-hosted relay in `MastheadLiveEndpoints`, AES-GCM sealed under the Mac's current content key and signed with `Ms`:

```
bytes = canonical("HELM-LIVE-ENDPOINTS-v1", [
    macID, macName, portString, serviceName, unixTimestampSeconds,
    addr0.host, addr0.path, ...,
    // Appended only when a self-hosted relay is configured:
    "relay", relay.url, relay.token
])
```

Records older than `900` seconds (15 minutes) or more than `120` seconds in the future are rejected.

## 6. Self-Hosted WebSocket Relay (`/v1/room/:roomId`)

* **Health check**: `GET /health` → `200 {"ok":true,"service":"bridgebell-relay","version":1}`
* **Room ID**: `hex(SHA-256("HELM-RELAY-ROOM-v1:" + macID))` (64 lowercase hex characters).
* **Connect**: `GET /v1/room/<roomId>?role=mac|phone` with `Upgrade: websocket` and `Authorization: Bearer <RELAY_TOKEN>`.
* **Pairing**: The Mac maintains one standby socket (`role=mac`). When a phone connects (`role=phone`), the relay pairs it with the standby Mac socket (or closes the phone immediately with WebSocket code `4404` if no Mac is waiting).
* **Forwarding**: Opaque binary messages `<= 262208` bytes are forwarded unchanged between the two paired sockets. When either socket closes, the relay closes its partner (`1000`).
