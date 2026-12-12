# Licenses, assets and external data

Original project source is MIT, copyright 2026 Scott Malone. Keep [LICENSE](LICENSE) and [the MIT copy](LICENSES/MIT.txt) with redistributed copies. The distribution also contains the separately identified GPL and CC0 materials below; its complete contents must not be described as unconditionally MIT.

## Native transport: GPL-3.0-or-later

These files carry GPL-3.0-or-later SPDX notices:

- studio/panel_driver.py
- studio/native_panel_sender.py
- studio/tests/test_panel_driver.py
- studio/tests/test_native_panel_sender.py

The driver adapts [TRCC Linux v9.9.10](https://github.com/Lexonight1/thermalright-trcc-linux/tree/v9.9.10), tag commit `2a0d20e4e4783a0c730fb7ce340dd2169b18c34d`. Copyright remains with the TRCC Linux Contributors and Scott Malone as marked. The source header identifies the adapted Type 2 handshake/transport paths and the September 2026 modifications. [GPL text](LICENSES/GPL-3.0-or-later.txt) is included. Source releases include these files and the material needed to build/run them; preserve the notices and corresponding source when redistributing covered work. A Python helper process alone is not a blanket licensing exemption. TRCC application binaries and vendor checkouts are not distributed here.

## Sample photographs: CC0

The nine built-in nature/pet photos are reduced copies from Wikimedia Commons, with their individual source links recorded in [sample-photo provenance](studio/sample-photos/LICENSES.md). Those file pages identify CC0 1.0; the [CC0 text](LICENSES/CC0-1.0.txt) is included. Keep the source record when processing image metadata. These are public sample assets, not maintainer photographs. The [Open Canvas still](docs/images/open-canvas-preview.png) shows the bundled mountain-lake sample covered by the same provenance record.

## Reflktive identity

The [Twin Tiles icon](studio/static/reflktive-icon.png) is original geometric artwork drawn in HTML Canvas by Codex for this project and selected by Scott Malone. It uses no third-party assets. Reuse and redistribution are permitted under the [MIT license](LICENSE) for project-held rights.

## Weather artwork and icons

The five generic backdrops and twelve Austin scenery images under studio/static/weather-templates were generated for this project with the built-in image-generation tool in October 2026. The recorded prompts used no source photographs for the Austin work; its weather variants used the project's earlier generated boards as references. These are concept images, not verified photographs of exact locations. Project-held rights are distributed under MIT to the extent applicable. The imagery is not claimed to be exclusive. Weather icons and procedural sky graphics are implemented in project source; no font files or external icon package is bundled. System fonts are requested by name.

The two [Chicago skyline backdrops](studio/static/weather-templates/chicago/index.md) were generated for this project in December 2026. They use the project's existing concept for art direction and the generated day artwork for the night relight. Project-held rights are distributed under MIT to the extent applicable.

## Weather data

Live Open-Meteo payloads are marked by the source and display credit and a license link beside the readings. Data are supplied under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), with [Open-Meteo attribution conditions](https://open-meteo.com/en/licence). The free endpoint has [non-commercial use conditions](https://open-meteo.com/en/terms); a software license does not waive those service conditions. Location search is provided by [Open-Meteo Geocoding](https://open-meteo.com/en/docs/geocoding-api) using [GeoNames](https://www.geonames.org/) location data under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Reflktive selects, converts and formats values for display. No captured live weather dataset is bundled; demo/test values are synthetic. Users must review provider conditions for their own use.

## Optional feeds and tools

ESPN scores/logos are an unofficial opt-in integration; runtime caches and live feed captures are not shipped. RSS headlines identify their source; news/status responses are fetched at runtime and are not licensed as project source or bundled datasets. Provider names and marks remain their owners'. The quota tool is separately installed and explicitly enabled, with its own terms and provider setup. This project is independent of Thermalright, ESPN, Open-Meteo and the named service providers.

Runtime dependencies are installed separately by pip with their own notices. The pinned releases' metadata identifies FastAPI as MIT; Uvicorn, psutil and websockets as BSD-3-Clause; Playwright and python-multipart as Apache-2.0. The hidapi 0.15.0 distribution includes GPLv3, BSD-style and original cython-hidapi alternatives and their texts; retain the dependency's license files. Browser, HID and ffmpeg distributions carry their own licenses. No dependency binaries are copied into this source snapshot or project wheel.
