# FileShelf

A small shelf that lives in your Windows system tray. Drop files on it, keep them there until you need
them, and convert them to other formats.

**[Download FileShelf.exe](../../releases/latest)** for 64-bit Windows 10 and 11. It's free.

A Mac version is planned.

## Install

1. Download `FileShelf.exe` from the link above and double-click it.
2. The app isn't code-signed, so Windows may say "Windows protected your PC". Choose
   **More info**, then **Run anyway**.
3. If the shelf shows **Set up converters**, click it. FileShelf installs the free programs it uses
   to convert files. Windows may ask for permission.

## Use

- **Drop files in.** They're copied onto the shelf, and your originals are left alone.
- **Drag a file out** to use it. It leaves the shelf.
- **Leave it** and it stays, even after a restart, until you use it or delete it.
- **Right-click, then Convert to** makes a copy in another format. Select several files to convert them together.
- Click the tray icon to show or hide the shelf.

## What it converts

| Files | Examples |
|---|---|
| Images | png, jpg, webp, gif, bmp, tiff, ico, avif; also reads heic and svg |
| Video and audio | mp4, mkv, mov, ProRes, webm, avi, gif, mp3, wav, flac, ogg, m4a |
| Documents | pdf (output only), docx, odt, rtf, xlsx, ods, csv, pptx, odp |
| Text | md, html, txt, rst, epub, tex |

Each file only offers the formats that make sense for it.

When the new video format can hold the original picture as it is, FileShelf copies it without losing
quality. ProRes is there for editing. Formats such as MP4, WebM and JPG may compress the result.
Camera raw (R3D, BRAW, ARRIRAW) isn't supported.

## Privacy

Conversions run on your own PC and FileShelf doesn't upload your files. The shelf is stored in the
`.fileshelf` folder in your user folder.

## Licence

Free to use. All rights reserved; see [LICENSE.txt](LICENSE.txt). FileShelf includes Qt and other
open-source software; see [THIRD-PARTY-NOTICES.txt](THIRD-PARTY-NOTICES.txt).
