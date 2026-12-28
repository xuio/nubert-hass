# Nubert nuPro for Home Assistant

Control nuPro X speakers and X-Sub subwoofers over Bluetooth LE. Home Assistant can use its own adapter or a connectable Bluetooth proxy. Audio stays on the original output.

## Setup

Install the `custom_components/nubert` directory and restart Home Assistant. Add the discovered primary speaker under Settings → Devices & services. For a stereo pair the primary controls both channels. A secondary speaker also advertises over BLE, so check the role sensor. Add an X-Sub separately.

| Device | Home Assistant controls |
| --- | --- |
| nuPro X | Standby, volume, mute, input, bass, mid/high, balance, loudness |
| X-Sub | Standby, volume, mute, input, auto power, phase inversion |

Tone and balance use half-decibel steps. Optional switches depend on firmware responses. The X-Sub has a separate volume scale of −15 to +6 dB.

## Connections

Home Assistant chooses a connection path by signal quality and available slots. Allow one persistent connection per primary and one per subwoofer. New connection attempts are limited to two in parallel. A connected device can serve many clients through Home Assistant. Its own radio can still limit simultaneous direct connections from other remotes.

Each speaker serializes operations and shares concurrent identical requests. Different speakers can work in parallel. The integration checks replies from the current connection and gives the amplifier time to boot before retrying. It reconnects after link loss and closes connections when unloaded. Older nuPro X firmware lacks a notification descriptor. The ESPHome compatibility path uses the proxy's notification registration directly for that characteristic.

## Optional macOS app

See [Nubert Desk](macos/README.md) for per-output automatic power, standby after silence and manual controls. The local webhook is disabled unless a desk configuration is present. Home Assistant handles the standby deadline if the Mac sleeps.

## Testing

Run `python3 -B -m unittest discover -s tests -v` from the repository root. Tests use simulated BLE clients. For hardware validation, check role and input first, change power with a quiet source and refresh after startup. Confirm that repeated queries reuse each session. The integration was exercised on Home Assistant 2026.7.2.
