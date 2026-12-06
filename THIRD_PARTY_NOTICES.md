# Third-party notices

This project does not contain copied or adapted source code from other course
automation projects. The dependencies and bundled browser runtime are listed
below.

## Chrome for Testing - chrome-headless-shell

- Version: 157.0.8103.38
- Platform: Windows x64
- Source: Google Chrome for Testing
- Official download:
  `https://storage.googleapis.com/chrome-for-testing-public/157.0.8103.38/win64/chrome-headless-shell-win64.zip`
- Bundled path: `vendor/chrome-headless-shell/`
- License text: `THIRD_PARTY_LICENSES/ChromeForTesting-LICENSE.txt`

The bundled headless runtime renders and automates the user's own course pages
in a hidden Chromium instance. It is not modified.

## Python runtime dependencies

- PySide6 6.12.x - LGPL-3.0-only / GPL-2.0-only / GPL-3.0-only
- requests 2.32.x-2.x - Apache-2.0
- cryptography 46.x-50.x - Apache-2.0 OR BSD-3-Clause
- qrcode 8.x - BSD
- Pillow 11.x-12.x - MIT-CMU
- fonttools 4.x - MIT

Development-only:

- pytest 8.x-9.x - MIT
- PyInstaller 6.x - GPL-2.0-or-later with the standard PyInstaller exception

Full license texts and source links are distributed by each upstream package.
