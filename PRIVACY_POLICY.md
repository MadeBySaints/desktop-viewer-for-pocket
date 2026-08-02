# Privacy Policy — Desktop Viewer for Pocket

_Last updated: 2026-08-02_

**Hosted copy (use this URL for Store submission):**
https://dpsusa.org/pages/desktop-viewer-for-pocket-privacy

Desktop Viewer for Pocket ("the App") is an unofficial, third-party desktop application for
browsing your own [Pocket AI](https://heypocketai.com) recordings. It is not affiliated with,
endorsed by, or officially connected to Pocket AI. This policy explains what data the App
handles and how.

## What the App stores

- **API keys** (your Pocket API key, and optionally a Google Gemini API key) are stored
  locally on your computer at `%APPDATA%\DesktopViewerForPocket\config.json`. They are never
  sent anywhere except directly to Pocket's API (`public.heypocketai.com`) and, if you use the
  AI breakdown feature, directly to Google's Gemini API (`generativelanguage.googleapis.com`).
- **Notes, tags, and hidden-recording preferences** you create in the App are stored locally
  at `%APPDATA%\DesktopViewerForPocket\data.json`.
- **Exported files** (summaries, transcripts, mind maps, notes, raw data) are written only to
  a location you choose or the default `Documents\Desktop Viewer for Pocket Exports\` folder.

None of the above is transmitted to the App's developer or any third party other than the
services listed above, which you have explicitly configured with your own credentials.

## Third-party services

The App is an independent client and is not affiliated with, endorsed by, or officially
connected to Pocket AI or Google. Your use of those services through this App is subject to
their own terms and privacy policies:

- Pocket AI: see [heypocketai.com](https://heypocketai.com)
- Google Gemini API: see [Google's privacy policy](https://policies.google.com/privacy) and
  [Gemini API terms](https://ai.google.dev/gemini-api/terms)

## Data the App does NOT collect

The App does not include analytics, telemetry, crash reporting, or any network calls other
than the direct API calls described above. The developer has no access to your recordings,
API keys, notes, or exported files.

## Uninstalling

Uninstalling the App does not automatically delete `%APPDATA%\DesktopViewerForPocket\` or your
exported files — remove these manually if you want your locally stored data fully deleted.

## Contact

Questions about this policy: hunsinger89@gmail.com
