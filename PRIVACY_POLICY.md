# Privacy Policy — Desktop Viewer for Pocket

_Last updated: 2026-08-02_

**Hosted copy (use this URL for Store submission):**
https://dpsusa.org/pages/desktop-viewer-for-pocket-privacy

Desktop Viewer for Pocket ("the App") is an unofficial, third-party desktop application for
browsing your own [Pocket AI](https://heypocketai.com) recordings. It is not affiliated with,
endorsed by, or officially connected to Pocket AI. This policy explains what data the App
handles and how.

## What the App stores

- **API keys** (your Pocket API key, plus a key for whichever AI provider you choose) are stored
  locally on your computer at `%APPDATA%\DesktopViewerForPocket\config.json`. On Windows they
  are encrypted with DPAPI, which ties them to your user account, so a copied file does not
  reveal them. They are never sent anywhere except directly to Pocket's API
  (`public.heypocketai.com`) and to the AI provider you selected in Settings.
- **Notes, tags, hidden state and AI breakdowns** are stored in `library.sqlite3` in the same
  folder. A `data.json` written by an older version is imported once and kept as
  `data.json.migrated` so nothing is lost on upgrade. This data is sent only to a sync server
  you host yourself, and only if you configure one.
- **Ask Your Library** sends the question and only the handful of passages retrieved for it to
  the AI provider you configured - not your whole library. Generated answers are cached in
  `breakdowns.sqlite3` so the same source is not sent again for the same provider and model;
  deleting that file only costs a re-generation, never notes.
- **Exported files** (summaries, transcripts, mind maps, notes, raw data) are written only to
  a location you choose or the default `Documents\Desktop Viewer for Pocket Exports\` folder.

None of the above is transmitted to the App's developer or any third party other than the
services listed above, which you have explicitly configured with your own credentials. The
optional sync server stores synced notes as plain text on the machine you run it on: anyone with
access to that server or its database can read them, so host it somewhere you trust and keep
its token private.

## Third-party services

The App is an independent client and is not affiliated with, endorsed by, or officially
connected to Pocket AI or any AI provider. Your use of those services through this App is
subject to their own terms and privacy policies:

- Pocket AI: see [heypocketai.com](https://heypocketai.com)
- Google Gemini API: [Google's privacy policy](https://policies.google.com/privacy) and
  [Gemini API terms](https://ai.google.dev/gemini-api/terms)
- OpenAI: [openai.com/policies](https://openai.com/policies)
- Anthropic: [anthropic.com/legal/privacy](https://www.anthropic.com/legal/privacy)
- DeepSeek: [deepseek.com/privacy](https://www.deepseek.com/privacy)
- A model running on your own machine (Ollama, LM Studio, llama.cpp, vLLM) talks only to the
  address you enter; nothing goes to a third party.
- Any other OpenAI-compatible provider you add under **Other provider (bring your own)** talks
  only to the base URL you enter, under that provider's own terms and privacy policy.

## Data the App does NOT collect

The App does not include analytics, telemetry, crash reporting, or any network calls other
than the direct API calls described above and the optional sync server you configure yourself.
The developer has no access to your recordings, API keys, notes, or exported files.

## Uninstalling

Uninstalling the App does not automatically delete `%APPDATA%\DesktopViewerForPocket\` or your
exported files — remove these manually if you want your locally stored data fully deleted.
Notes you chose to sync live on a server you operate; uninstalling the App does not touch it.

## Contact

Questions about this policy: support@hydrasoftware.dev
