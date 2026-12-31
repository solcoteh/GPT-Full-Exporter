# Dependency inventory

The product's own license is **Free to use** (no fee or paid tier required). Third-party components keep their own licenses; nothing here changes them. No third-party source code is vendored into this repository.

## Mandatory runtime

| Package | Verified version | Purpose | License (package metadata) |
|---|---|---|---|
| `requests` | 2.34.2 | HTTP client for provider and external media | Apache-2.0 |
| `urllib3` | 2.8.0 | Transitive HTTP transport for requests | MIT |
| `certifi` | 2026.10.18 | CA bundle used by requests | MPL-2.0 |
| `charset-normalizer` | 3.5.1 | Transitive encoding detection | MIT |
| `idna` | 3.19 | Transitive IDNA handling | BSD-3-Clause |

## Optional extras (direct packages; transitive packages resolved by pip)

| Extra | Package | Verified version | Purpose | License |
|---|---|---|---|---|
| `socks` | `PySocks` | 1.7.1 | SOCKS5 proxy transport (the only proxy type supported) | BSD-3-Clause (metadata: BSD) |
| `browser`, `pdf` | `playwright` | 1.65.2 | Browser fallback acquisition and optional PDF via local browser | Apache-2.0 |
| (playwright dep) | `greenlet` | 3.5.6 | Playwright sync API support | MIT AND PSF-2.0 |
| `pdf-text` | `pypdf` | 7.2.0 | PDF text extraction for `--extract-contents` | BSD-3-Clause |
| `pdf-ocr` | `pymupdf` | 2.2 | Render PDF pages locally for Tesseract OCR | AGPL-3.0 / commercial (PyMuPDF licensing; optional) |
| `7z` | `py7zr` | 1.1.4 | Safe 7z archive listing/extraction | LGPL-2.1-or-later |
| `media` | `faster-whisper` | 1.2.1 | Local audio/video transcription (cached models; CPU) | MIT |
| `gui` | `customtkinter` | 6.0.0 | Modern dark desktop GUI widgets | MIT (metadata also lists CC0-1.0) |
| (customtkinter dep) | `darkdetect` | 0.8.0 | Dark-mode detection | BSD-3-Clause |

Notable transitive packages pulled by optional extras in the verification environment: `ctranslate2` (MIT), `tokenizers` (Apache-2.0), `onnxruntime` (MIT), `av` (BSD-3-Clause), `numpy` (BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0), `huggingface-hub` (Apache-2.0), `pillow` (MIT-CMU; test-only extra), `imageio-ffmpeg` (BSD-2-Clause; provides a local ffmpeg binary), `tqdm` (MPL-2.0 AND MIT), `filelock` (MIT), `fsspec` (BSD-3-Clause), `PyYAML` (MIT), `packaging` (Apache-2.0 OR BSD-2-Clause), `protobuf` (BSD-3-Clause), `flatbuffers` (Apache-2.0), plus `py7zr` dependencies (`brotli`, `inflate64`, `multivolumefile`, `psutil`, `pybcj`, `pycryptodome`, `pyppmd`, `texttable`). Re-check their licenses when packaging an installer.

## External local executables (not pip packages, not bundled/redistributed)

| Tool | Purpose | License/status |
|---|---|---|
| Tesseract OCR (`tesseract.exe` / `tesseract`) | Local OCR for `--ocr` | Apache-2.0 (Ubuntu/Kali builds may be Apache-2.0; traineddata have their own licenses) |
| `UnRAR.exe` (WinRAR) / `unrar` | Local RAR extraction | UnRAR is freeware with redistribution restrictions; not bundled here. User installs it locally. |
| Microsoft Edge / Chrome / Chromium | Playwright PDF and browser fallback | Separate product licenses; not bundled |
| `ffmpeg` (bundled via `imageio-ffmpeg` wheel or system ffmpeg) | Decode audio/video to 16 kHz mono for transcription | LGPL/GPL depending on build; `imageio-ffmpeg` wheel has its own license terms |
| Windows SAPI speech voices / PowerShell | Verification test fixture generation only (not runtime) | Windows component |

## Build/test tooling

| Package | Role | License |
|---|---|---|
| `setuptools` (>=68) | PEP 517 build backend | MIT |
| Python standard library (`unittest`, `http.server`, `zipfile`, `wave`, `tkinter`, etc.) | Tests and core | PSF-2.0 (Python) |
| `Pillow` | OCR test fixture generation only (optional in dev env) | MIT-CMU |

`requirements.lock` pins the exact versions of the primary core/optional packages used for Phase 1/2 verification on Python 3.14.7; transitive optional packages are resolved by pip within package metadata. `pyproject.toml` declares compatible ranges: `requests>=2.31,<3`, `PySocks>=1.7.1,<2`, `playwright>=1.40,<2`, `pypdf>=4,<8`, `pymupdf>=1.24,<3`, `py7zr>=0.20,<2`, `faster-whisper>=1,<2`, `customtkinter>=5.2,<7`.

## Reproducible environment

```powershell
python -m pip install -r requirements.lock
python -m pip install --no-deps -e .
```

Dependency audit: `pip-audit -r requirements.lock` initially reported 5 advisories in urllib3 2.7.0 and certifi 2026.7.22; they were upgraded to urllib3 2.8.0 / certifi 2026.10.18 and the audit now reports **No known vulnerabilities found**. Optional extras significantly enlarge the dependency tree (`faster-whisper`, Playwright); install only what you need. **PyMuPDF is AGPL-3.0 or commercial** ? review licensing before redistributing binaries that bundle it (the default PyInstaller script excludes PyMuPDF/Playwright/faster-whisper). Re-run in 0.4.0: clean (`No known vulnerabilities found`).
