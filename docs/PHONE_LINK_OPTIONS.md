# Phone-to-ESP32 GPS link options (planning only)

No phone has been tested and no transport is implemented. All options below are **UNVERIFIED** on the Poco X8 Pro and Tecno Pova.

Current project notes specify SX1278 (Ra-02), 433 MHz, SF10, 17 dBm, and hiker reports every 9 to 10 seconds. These radio settings and real hardware behavior are **NOT VERIFIED here**. Design A is Bluetooth Classic SPP; Design B is USB OTG.

| Option | Possible arrangement | Status on both target phones |
|---|---|---|
| Design A · Bluetooth | A small Android app reads phone location and sends logical coordinates to an ESP32 over Bluetooth Classic SPP. | UNVERIFIED; requires app, permission, Bluetooth Classic SPP service design and firmware contract. |
| Design A · terminal | A ready-made Bluetooth serial terminal app sends manually entered or app-forwarded text to an ESP32 Bluetooth Classic SPP serial service. | UNVERIFIED; service compatibility and data contract are unknown. |
| Design B · USB OTG serial | An Android serial terminal app connects by USB-OTG to a supported USB-to-UART adapter / ESP32 USB interface. | UNVERIFIED; OTG, cable, chipset and app compatibility are untested. |
| Browser · Web Bluetooth | A local browser page uses geolocation and Web Bluetooth to send coordinates to a BLE service. | UNVERIFIED; browser/API support and permissions are unknown. |
| Browser · Web Serial | A local browser page uses geolocation and Web Serial with a USB serial device. | UNVERIFIED; browser support, secure-context behavior, OTG and serial contract are unknown. |

Current field-test phases are Phase 1 bench (Base Camp and Hiker Node side by side), Phase 2 PUP oval, Phase 3 PUP campus walk with the SIM removed, and Phase 4 La Mesa Eco Park, Quezon City (planned, SIM removed). The dashboard marks `LINK_LOST` after 25 seconds without a packet. Start a new dashboard session after every hiker reboot because the sequence restarts; deduplication within a session remains in place.

The firmware team must specify the actual logical handoff and transport before implementation. This project defines no binary packet length or USB serial framing. The SX1278 Ra-02 / 433 MHz / SF10 / 17 dBm and 9–10 second report interval are project-reported only and remain NOT VERIFIED on hardware.
