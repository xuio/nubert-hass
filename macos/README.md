# Nubert Desk

A menu bar app for two USB SPDIF adapters with an optional desk subwoofer. It requires macOS 15 or later and the Nubert integration in the parent directory. The current hardware profile is for Realtek 0BDA:4E27 adapters named USB SPDIF Adapter. The app maps duplicate device serials by USB port. Keep the adapters on their ports or use **Output assignment → Swap Desk and Wohnz**.

## Home Assistant

Create a random 32-byte key encoded as 64 hex characters. Put the key in a private file named `nubert-desk-key.yaml` in the Home Assistant configuration directory as a quoted YAML string. Keep it out of source control. Add the following to `configuration.yaml`, substituting your actual BLE addresses. A single known primary address per room is sufficient. When given two candidates, the integration checks their roles and imports the primary.

```yaml
nubert:
  desk:
    token: !include nubert-desk-key.yaml
    zones:
      desk:
        name: Desk speakers
        addresses: ["AA:BB:CC:00:00:01", "AA:BB:CC:00:00:02"]
      wohnz:
        name: Living room speakers
        addresses: ["AA:BB:CC:00:00:03", "AA:BB:CC:00:00:04"]
      sub:
        name: Desk Sub
        addresses: ["AA:BB:CC:00:00:05"]
```

Check configuration and restart Home Assistant. The optional zone setting `enable_once: true` re-enables a previously disabled entry once. Subsequent user changes take precedence. Existing manual entries are preserved.

## Mac setup

Store the same key as plain text without quotes in `~/Library/Application Support/Nubert Desk/key` with file mode 0600. Set the server to your local HTTPS Home Assistant origin. Use a valid server certificate. The app sends its scoped key in a request header and rejects redirects.

```sh
defaults write com.xuio.NubertDesk serverURL -string 'https://homeassistant.example.org'
SIGN_IDENTITY='Apple Development' ./build.sh
ditto '.build/Nubert Desk.app' '/Applications/Nubert Desk.app'
open '/Applications/Nubert Desk.app' --args --login
```

Approve system audio access. Core Audio reduces samples to a peak in memory. The app does not save audio, transmit samples or change audio routing. The first launch matches the lower USB port location to Desk and the other to Wohnz. Use the speaker menu to check the assignment. The sub follows Desk unless disabled. Each device also has its own automation toggle. A manual standby command suppresses wake until the current audio stops.

The detector needs two consecutive 100 ms windows above −72 dBFS to wake. Once active it uses −84 dBFS and tolerates 1.5 seconds of silence. The standby delay defaults to two minutes. Home Assistant receives an activity heartbeat and a final quiet signal. A persistent deadline also covers Mac sleep or network loss.

SoundSource 6 mute and zero-volume settings are read from its local Models.v2.plist. Matching Core Audio processes are excluded from the per-device taps. This file format is internal to SoundSource. Helpers with unrelated names and bundle IDs may need separate mixer entries. The app reports unreadable mixer data and pauses detection while the file is unavailable.

## Verification

Run the following from the macOS source directory.

```sh
mkdir -p .build
swiftc Sources/Detection.swift Tests/main.swift -o .build/tests
.build/tests
```

The optional `--diagnostics` launch argument prints a single menu and login status snapshot. It does not print the key. The local POST webhook at `/api/webhook/nubert_desk_v1` accepts the `X-Nubert-Key` header and a JSON object with `zone`, `action` and optional `value`. Actions include cached `status`, live `refresh`, `diagnostics`, `playing` and `quiet` with a timeout in seconds, `release`, and the settings shown in the menu. A key can control only the configured zones. It grants no other Home Assistant services.
