# Desktop Viewer for Pocket

An unofficial, third-party desktop viewer for [Pocket AI](https://heypocketai.com)
recordings — browse summaries, transcripts, mind maps, tag/note your own recordings,
search and ask questions across everything Pocket captured, generate AI breakdowns with the
provider of your choice, and export or archive anything to disk.

Not affiliated with or endorsed by Pocket AI.

Don't want to run it from source? Download the current build from
[Releases](https://github.com/MadeBySaints/desktop-viewer-for-pocket/releases) — one `.exe`,
no installer, no Python needed.

![The library with a summary open](docs/screenshots/app-main.png)

<details>
<summary>More screenshots</summary>

Settings holds your Pocket key, the optional sync server and the AI provider:

| Connection | AI Breakdown |
| --- | --- |
| ![Connection settings](docs/screenshots/app-settings.png) | ![AI provider settings](docs/screenshots/app-settings-ai.png) |

</details>

## Running from source

Requires Python 3.12+ with Tkinter, which comes with the standard Windows Python installer.

```
python pocket_viewer.py
```

or double-click `run.bat`.

Handy: click a column heading to sort by it (newest, title, length, tags), and use
`Ctrl+F` to jump to search, `Esc` to clear it, `F5` to refresh, `Ctrl+E` to export,
`Ctrl+D` to dump all, and right-click a recording to hide/unhide it. `Ctrl+S` saves the note
immediately, `Ctrl+Z` undoes your last local edit, `Ctrl+G` / `Shift+Ctrl+G` step through search
hits inside the text, and `Ctrl+=` / `Ctrl+-` / `Ctrl+0` change the text size. In the list,
`Ctrl+A` selects everything, `h` toggles hidden and `t` tags the selection.

Only one copy runs at a time: a second launch tells you so and exits, because two windows could
overwrite each other's notes.

On first launch, use **File > Settings** to enter your Pocket API key (Pocket app → Settings →
Developer → API Keys). The **AI Breakdown** tab is where breakdowns come from: choose Google
Gemini, OpenAI, Anthropic Claude, DeepSeek, a model running on your own machine (Ollama, LM
Studio, llama.cpp, vLLM), or **Other provider (bring your own)** for any OpenAI-compatible API
(OpenRouter, Groq, Together, Mistral, xAI, a gateway you run) where you supply the base URL, model
and key. Paste that provider's key and pick a model. The
model field is editable and **Test AI connection** replaces it with the list your key can
actually use, which is the quickest way out of a dead or overloaded model. Your keys stay on
your machine: each one is saved for your Windows account only and encrypted, so the file on its
own does not give anyone a working key. Keys are never packed into the app or uploaded anywhere
except the provider you chose.

## Features worth knowing

**Search covers more than titles.** The app keeps a copy of each recording's summary, transcript
and mind map on your machine, and indexes that text - plus your notes and tags - so search is
ranked and finds anything you have opened. The status bar says how many hits came from that
content. That saved copy is also what makes reading, notes and exporting work without a network
connection. **View > Clear Detail Cache** empties it; the search index rebuilds from whatever is
saved on the next launch.

**Ask your library.** **View > Ask Your Library** (`Ctrl+Shift+A`) answers a question from your
recordings: it retrieves the most relevant passages, sends only those to the provider you
configured, and answers with numbered citations. Double-click a source to open that recording
with the matching phrase highlighted. If the excerpts do not contain the answer, it says so
instead of guessing.

**Long recordings are read in parts.** A transcript over about 9,000 characters is condensed part
by part and the parts are synthesized, instead of being truncated or refused. Finished answers
are cached by provider + model + effort + source, so comparing models or coming back later does
not pay for the same answer twice - the status bar says when a saved answer was loaded. Answers
stream into the Summary tab as they are written, and **Cancel** stops a run mid-stream.

**AI breakdowns are saved.** A generated breakdown belongs to the recording now: it survives
reselecting, refreshing and restarting, exports with the summary, and syncs if sync is set up.
Notes, tags, hidden state and breakdowns are stored per recording, so saving one note never
rewrites everything else.

**Any provider, any model.** "Break Down Further" is no longer tied to one vendor. Gemini,
OpenAI, Claude, DeepSeek, local servers and any OpenAI-compatible provider you bring yourself all
work, and **Effort** (Quick / Balanced / Thorough) controls how long the answer gets. For a
bring-your-own provider you enter its base URL (for example `https://openrouter.ai/api/v1`), the
model name it expects and its key. A Gemini `503` means that model is overloaded: the app retries
twice and then tells you so, and picking another model in Settings is the fix. Every request asks
for the same shape (three bold sections, bullets only, no preamble, no invented content), so
breakdowns read the same whichever model wrote them. **Test AI connection** avoids typing model
names blind - it lists what your key can really use.

**Summaries are rendered as markdown.** Headings, bold/italic, bullets and numbered lists, task
lists, quotes, fenced code, tables and clickable links are drawn properly in the Summary and
Mind Map tabs instead of showing raw `##` and `**`. The same renderer feeds the HTML archive, so
what you read is what you export.

**Notes save themselves.** Typing is written after a short pause, when you switch recordings, and
when the window closes - selecting another recording used to discard an unsaved note. `Ctrl+S`
saves now, `Ctrl+Z` undoes your last note/hide/tag change without needing the sync server, and
the Notes tab has a **Markdown preview** toggle for formatted notes.

**Search tells you where the hit is.** Matches are highlighted in Summary, Transcript and Mind
Map, the app jumps to the first one, and `Ctrl+G` walks the rest (switching tab as needed).

**Filter and act in bulk.** Tag and date filters sit above the list, and the list is multi-select:
`Ctrl+A`, then right-click for bulk hide/unhide or *Add Tag to N*, or press `h` / `t`.

**Text size is yours.** `Ctrl+=` / `Ctrl+-` / `Ctrl+0` (or View menu) scales every pane and is
remembered between runs, and the window stays sharp when Windows display scaling is on.

**Tags have a manager.** **Tags...** in the Notes tab lists every tag with its count and can
rename or merge (or delete) one across all recordings, which keeps `legal` from drifting into
`Legal` on another machine. The dropdown next to it inserts an existing tag into the current note.

**Export Library** (File menu) writes every recording into its own dated folder - summary,
transcript, mind map, notes and raw JSON - plus `index.md` and a self-contained **`index.html`**
that renders every summary in a browser, so the backup is readable without the app. Hidden
recordings are skipped unless you have them visible.

**Note history** is on the right-click menu when sync is configured: the server keeps the last 10
versions of each record, so an accidental overwrite (or a device with a wrong clock) is recoverable.
When a merge replaces something you wrote, the recording is marked *changed elsewhere* in the
reading pane and its right-click menu offers **Restore My Version** (local edits also have their
own undo stack, which works without any server).

**Logs.** The app keeps a small log file at
`%APPDATA%\DesktopViewerForPocket\logs\app.log`, and **Help > Open Log Folder** opens it. When
you report a problem, that file is the useful thing to attach.

## Optional: self-hosted cloud sync

Notes, tags and hidden/archived recordings can sync between machines through a small server
you run yourself. Nothing leaves your machine unless you configure it in Settings, and your
API keys are never synced.

`sync_server/` is a stdlib-only container (no pip install, one SQLite file):

```
cd sync_server
cp .env.example .env        # put SYNC_TOKEN=$(openssl rand -hex 32) in it
docker compose up -d --build
```

It publishes `127.0.0.1:8080` only, so a tunnel or reverse proxy you control (Cloudflare Tunnel
works well) can reach it without exposing a port. Add a public hostname to the tunnel pointing
at `http://localhost:8080` (or attach the tunnel container to the compose network and use
`http://pocket-sync:8080`).

Then in the app: **File > Settings** → Sync Server URL (`https://pocket-sync.example.com`) and
Sync Token (the same `SYNC_TOKEN` value). The app pulls once on launch and pushes after each
save, in the background — saving a note never waits on the network, and a failed sync just
shows "Sync failed" in the toolbar instead of interrupting you.

Data lives in the `pocket-sync-data` volume. Two easy backups - a file-level one, and a JSON dump
that contains everything the app can restore:

```
docker run --rm -v pocket-sync-data:/data -v "$PWD":/backup alpine \
  tar czf /backup/pocket-sync-backup.tgz -C /data .

curl -fsS -H "Authorization: Bearer $SYNC_TOKEN" \
  https://pocket-sync.example.com/v1/sync?since=0 > pocket-sync-backup.json
```

That `curl` is also a good cron job, since `since=0` returns the entire state. Restoring is
posting that file back:

```
curl -fsS -X POST -H "Authorization: Bearer $SYNC_TOKEN" \
  -H "Content-Type: application/json" -d @pocket-sync-backup.json \
  https://pocket-sync.example.com/v1/sync
```

The server merges what you send, so restoring into a running server keeps anything newer that is
already there.

**One token per device.** Instead of a single shared `SYNC_TOKEN`, set
`SYNC_TOKENS="laptop:<token>,desktop:<token>"` and paste a different token into each machine's
Settings. Revoking a lost laptop is then a matter of removing its entry and reloading the server,
without re-keying everything else. `GET /v1/devices` lists the labels the server has seen and when:

```
curl -fsS -H "Authorization: Bearer $SYNC_TOKEN" \
  https://pocket-sync.example.com/v1/devices
```

**Undo.** Every accepted change keeps the version it replaced (last 10 per recording), which is
what the app's *Restore Note from Server History* uses.

One caveat: if you put **Cloudflare Access** in front of this address, the app cannot complete
the interactive login. Leave Access off for this address and let the sync token be the
authentication, or the app will see a login page instead of your notes.

If two machines change different things about the same recording - a note on one, the hidden
flag on the other - both changes are kept. If both edit the *same* note at the same time, the
later save wins. Deleting a note or tag reaches your other machines too, so old text does not
come back. The server is a single-user endpoint: anyone who holds the sync token can read and
write those notes.

## License

MIT - see [LICENSE](LICENSE).


