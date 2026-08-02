# Desktop Viewer for Pocket

An unofficial, third-party desktop viewer for [Pocket AI](https://heypocketai.com)
recordings — browse summaries, transcripts, mind maps, tag/note your own recordings,
generate AI breakdowns via Google Gemini, and export or archive anything to disk.

Not affiliated with or endorsed by Pocket AI.

## Running from source

Requires Python 3.12+ with Tkinter (included in standard Windows Python installs) and Pillow
(`pip install pillow`, only needed for `generate_icon.py`).

```
python pocket_viewer.py
```

or double-click `run.bat`.

On first launch, use **File > Settings** to enter your Pocket API key (Pocket app → Settings →
Developer → API Keys) and, optionally, a Google Gemini API key
([aistudio.google.com/apikey](https://aistudio.google.com/apikey)) to enable the AI breakdown
feature. Keys are stored per-user in `%APPDATA%\DesktopViewerForPocket\config.json`, never
bundled into the app or committed to this repo.

## Building the exe

```
build_exe.bat
```

Installs PyInstaller if missing, builds `dist\DesktopViewerForPocket.exe`. GitHub Actions
builds this automatically on every push to `main` (see below for tagged releases).

## Versioning and releases

The `VERSION` file is the single source of truth — it's baked into the exe (shown in
**Help > About**) and must match the git tag for a release build to succeed.

To cut a release:
1. Bump `VERSION` (e.g. `1.1.0`), commit.
2. `git tag v1.1.0 && git push origin main --tags`
3. GitHub Actions builds the exe and attaches it to a new GitHub Release automatically.

## MSIX / Microsoft Store packaging

See `msix/` — packaging assets and manifest for Microsoft Store distribution (in progress).
