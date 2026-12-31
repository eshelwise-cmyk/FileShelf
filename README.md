# FileShelf

A small shelf that lives in the Windows system tray or the Mac menu bar. Drop files on it, keep them there
until you need them, and convert them to other formats. By Eshel Wise.

**[Windows download](../../releases/latest)** for 64-bit Windows 10 and 11. It's free.

**Mac:** [download a build from GitHub Actions](../../actions/workflows/check.yml). Open a successful run and select `FileShelf Mac Intel` for an Intel Mac or `FileShelf Mac Apple silicon` for an M-series Mac. GitHub requires sign-in to download artifacts; extract both ZIP layers if needed. The Windows release does not run on macOS.

> Version 1.1.0 introduces adjustable macOS glass-style transparency. The previous 1.0.0 download is older than this source. It doesn't have linked files, DNxHR, EXR/DPX, frame
> folders or R3D/ARRIRAW yet. [Build from source](#develop) to get them.
>
> On macOS, FileShelf uses a native AppKit menu bar item, with the Qt tray as a fallback. The source also runs on Macs, both Intel and Apple silicon (M chips). It's tested automatically on both with macOS 15,
> but nobody has used it by hand on a Mac yet. Please report anything odd.

## Install

**Windows:** double-click `FileShelf.exe`. The app isn't code-signed, so Windows may say "Windows protected
your PC". Choose **More info**, then **Run anyway**.

**Mac** (tested on macOS 15): unzip, and move FileShelf to Applications. The app isn't notarized by Apple, so the
first time, open it, then go to **System Settings > Privacy & Security** and choose **Open Anyway**.

Use **Settings → Converters** (or **Set up converters** on the shelf) to install missing tools. Windows uses winget. On macOS, FFmpeg and ImageMagick use native prebuilt conda-forge packages in FileShelf's private tools folder, so they do not need Homebrew. Intel Pandoc uses its publisher's verified download; other tools may use Homebrew where needed. Converter downloads may take several minutes.

## Use

Click the gear icon or choose Settings from the menu bar menu. On macOS, use the Glass slider to adjust shelf transparency. Settings also offers opening FileShelf at login (macOS 13+), showing the shelf on launch, storage location, and converter status. Zero is opaque; the setting persists across launches. This is a lightweight Qt glass-style effect, not Apple's native Liquid Glass or a live blur.

- **Drop files in.** Small files are copied onto the shelf. Files and folders of 100 MB or more are *linked* (marked ↗):
  the shelf uses them from where they are, so they take no extra space. Your originals are never moved, changed or deleted.
- **Drag a file out** to use it. It leaves the shelf. If an app only copied it, it is hidden at once and deleted
  10 minutes later, so the app can finish reading it. Video, sound and camera files stay when dropped into an app, because
  editing programs go on using them from the shelf; delete those yourself when the project is done.
- **Leave it** and it stays, even after a restart, until you use it or delete it.
- **Right-click, then Convert to** makes a copy in another format. Select several files to convert them together.
- Press Delete to remove a file. Esc hides the shelf. Click the icon to show or hide it.
- Right-click the icon for **Move shelf to another drive**, so converted footage doesn't fill your main disk.

## What it converts

| Files | Tool | Converts to |
|---|---|---|
| Images (png, jpg, webp, heic, svg, exr, dpx...) | ImageMagick | png, jpg, webp, gif, bmp, tiff, ico, avif, pdf, exr, dpx |
| Video (mp4, mov, mkv, mxf, webm, avi...) | FFmpeg | ProRes, DNxHR, mp4, mkv, mov, webm, avi, gif, DPX or EXR frames, and sound formats |
| Folders of numbered frames (dpx, exr, tiff, png, jpg) | FFmpeg | ProRes, DNxHR, mp4, mkv, DPX or EXR frames |
| Audio (mp3, wav, flac, ogg, m4a...) | FFmpeg | mp3, wav, flac, ogg, m4a, aac, opus |
| Documents (docx, odt, rtf, xlsx, csv, pptx...) | LibreOffice | pdf, docx, odt, rtf, txt, html, xlsx, csv, pptx... |
| Text (md, html, txt, rst, epub...) | Pandoc | md, html, docx, odt, epub, rst, txt, tex, pdf |
| RED (R3D) | RED's REDline | ProRes, DNxHR, mp4, mkv, DPX or EXR frames |
| ARRIRAW (mxf, ari, arx) | ARRI's art-cmd | ProRes, DNxHR, mp4, mkv, DPX or EXR frames |

## Quality

- If the new video format can hold the original picture as it is, it is copied across without re-encoding.
- **ProRes** and **DNxHR** are for editing and grading: 10-bit 4:2:2, or 4:4:4 when the source has full color detail.
  DNxHR can't hold interlaced footage or transparency.
- **More than 10 bits:** use **MKV** (lossless) or **DPX frames**, which keep all of a 12-bit source.
  ProRes and DNxHR are made in 10-bit here, so they lose a little.
- **EXR** holds linear light with Rec.709 primaries, including HDR highlights. Going from EXR back to video gives
  normal Rec.709 video, so highlights above white are clipped.
- HDR and color tags, timecode and all audio tracks are kept where the format allows. MKV keeps timecode as a tag, and
  converting it back to MOV restores the timecode track. Sound is saved beside frames as WAV.
- MP4, WebM and JPG do compress, at very high quality. GIF is limited to 256 colors, and AVI to 8-bit.
- On a Mac, OGG files usually hold Opus sound instead of Vorbis, because Homebrew's FFmpeg can't make Vorbis.

## Camera raw

These formats can only be decoded with the camera makers' own software, which can't be included here.

- **R3D:** install RED's free REDCINE-X PRO. FileShelf finds its REDline tool by itself.
- **ARRIRAW:** download ARRI's free Reference Tool CMD and put it in `C:\Program Files\ARRI` or Applications.
- **BRAW:** not supported, because Blackmagic has no converter that other programs can call. Export from DaVinci Resolve instead.

R3D and ARRIRAW follow the makers' manuals but **haven't been tried with real camera files yet**. Check the first result before
relying on it. Reports are welcome.

## Privacy

Conversions run on your own computer and FileShelf doesn't upload your files. The shelf and settings are stored in the
`.fileshelf` folder in your user folder, unless you move the shelf.

## Develop

```
python -m pip install -r requirements.txt
python fileshelf.pyw
```

| | |
|---|---|
| Build for Windows | `powershell -ExecutionPolicy Bypass -File build.ps1` |
| Build for the Mac you're on | `bash build_mac.sh` |
| Run all tests | `python tests/run_all.py` |
| Check a finished app with real conversions | `FileShelf.exe --self-test report.json` |

- `fileshelf.pyw`: starts the app and the icon
- `shelf_window.py`, `animation.py`: what you see
- `storage.py`: what's on the shelf; `system.py`: differences between Windows and macOS
- `converters.py`, `media.py`, `sequences.py`, `raw.py`: the conversions

Startup diagnostics and crashes are written to `.fileshelf/fileshelf.log` in your user folder.

## Licence

Free to use. All rights reserved; see [LICENSE.txt](LICENSE.txt). FileShelf includes Qt and other
open-source software; see [THIRD-PARTY-NOTICES.txt](THIRD-PARTY-NOTICES.txt).
