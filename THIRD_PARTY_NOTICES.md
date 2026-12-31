# Third-party notices

GPT-Full-Exporter is not affiliated with, endorsed by, or sponsored by OpenAI. "ChatGPT" and "OpenAI" are trademarks of their respective owner. This project uses only names needed to describe interoperability with public Share links.

The following third-party components are used at runtime/build (direct or transitive) and are not bundled as vendored source in this repository. Their licenses apply to them; the product's own license is **Free to use**.

| Component | Version verified | Use | License | Attribution / upstream |
|---|---|---|---|---|
| requests | 2.34.2 | HTTP client | Apache-2.0 | Python Requests project |
| urllib3 | 2.8.0 | HTTP transport for requests | MIT | urllib3 project |
| certifi | 2026.10.18 | Mozilla CA bundle for TLS verification | MPL-2.0 | certifi project |
| charset-normalizer | 3.5.1 | Encoding detection | MIT | charset-normalizer project |
| idna | 3.19 | IDNA handling | BSD-3-Clause | idna project |
| PySocks (optional `socks`) | 1.7.1 | SOCKS5 proxy transport | BSD-3-Clause (metadata: BSD) | PySocks project |
| playwright (optional `browser`/`pdf`) | 1.65.2 | Browser fallback and PDF via local browser | Apache-2.0 | Microsoft Playwright |
| greenlet (playwright dep) | 3.5.6 | Playwright sync API | MIT AND PSF-2.0 | greenlet project |
| pypdf (optional `pdf-text`) | 7.2.0 | PDF text extraction | BSD-3-Clause | pypdf project |
| pymupdf (optional `pdf-ocr`) | 2.2 | Render PDF pages for local OCR | AGPL-3.0 or commercial (per PyMuPDF license) | Artifex / PyMuPDF |
| py7zr (optional `7z`) | 1.1.4 | 7z extraction | LGPL-2.1-or-later | py7zr project |
| faster-whisper (optional `media`) | 1.2.1 | Local audio/video transcription | MIT | SYSTRAN / faster-whisper project |
| ctranslate2 (transitive) | 4.9.5 | Whisper inference backend | MIT | OpenNMT / CTranslate2 |
| tokenizers (transitive) | 0.23.3 | Whisper tokenizer | Apache-2.0 | Hugging Face tokenizers |
| onnxruntime (transitive) | 1.32.0 | VAD/ONNX runtime dependency | MIT | Microsoft ONNX Runtime |
| av (transitive) | 19.1.0 | Media decoding dependency | BSD-3-Clause | PyAV project |
| numpy (transitive) | 2.5.5 | Audio array math | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 | NumPy project |
| huggingface-hub (transitive) | 2.8.0 | Model cache/download client (only used for explicit model download) | Apache-2.0 | Hugging Face |
| customtkinter (optional `gui`) | 6.0.0 | Modern Tkinter widget theme | MIT (metadata also lists CC0-1.0) | CustomTkinter project |
| darkdetect (customtkinter dep) | 0.8.0 | Dark-mode detection | BSD-3-Clause | darkdetect project |
| imageio-ffmpeg (transitive) | 0.8.2 | Local ffmpeg binary for audio/video decode | BSD-2-Clause (bundled ffmpeg binary has its own LGPL/GPL terms) | imageio-ffmpeg / FFmpeg |
| setuptools (build time) | >=68 | PEP 517 build backend | MIT | Python Packaging Authority |

## External local tools (not bundled)

- **Tesseract OCR** executable and language `traineddata` are installed separately by the user; they are invoked locally for `--ocr`. Tesseract is distributed under Apache-2.0 (with traineddata under their respective licenses).
- **UnRAR** (`UnRAR.exe` from WinRAR or system `unrar`) is installed separately by the user; it is invoked locally for RAR extraction. UnRAR is freeware with restrictions on redistribution; this project does not redistribute it.
- **Microsoft Edge / Google Chrome / Chromium** is a separate browser installed by the user; Playwright launches it for PDF and browser fallback.
- **FFmpeg** binaries distributed through `imageio-ffmpeg` or provided by the user have their own LGPL/GPL licensing; consult the wheel/system package for details.

Copyright notices and full license texts for installed Python distributions are available in package metadata (`site-packages/<dist>-*.dist-info/`). No license text is altered or removed by this project. This file is an attribution inventory, not legal advice; the owner should confirm obligations (including LGPL-2.1 py7zr, MPL-2.0 certifi, and bundled ffmpeg terms) before shipping an installer.
