> **Upgrading from 1.0.2 or earlier.** End any meeting in progress, open History and wait until the “processing” label next to that meeting disappears. Then quit the old version. The message on screen goes away after a few seconds; that does not mean the recording has been saved. If you quit too early, that meeting’s recording can be lost. On the Mac, the old version cannot export transcripts, download a backup, upload reference documents or import an archive: upgrade before you move to another computer or delete old data.

<h1 align="center"><img src="ui/public/icon-mark.png" alt="" width="48" align="absmiddle"> Deban Meeting</h1>

<p align="center">The app appears as “Deban” once installed.</p>

English | [简体中文](README.zh-CN.md) | [日本語](README.ja.md)

[Website](https://deban.app/meeting/) · [Latest desktop release](https://github.com/debanhq/deban-meeting/releases/latest) · [Changelog](CHANGELOG.md)

- **[Download for Mac](https://github.com/debanhq/deban-meeting/releases/latest/download/Deban-macos-arm64.dmg)**: Apple Silicon, macOS 15 or later
- **[Download for Windows (beta)](https://github.com/debanhq/deban-meeting/releases/latest/download/Deban-windows-x64-setup.exe)**: x64. Not code-signed; [see what Windows will show](#windows-desktop-app).

A computer managed by your company may not let you install Deban Meeting, so ask your IT department first. We suggest keeping at least 2 GB of space free before you start. Some company networks block huggingface.co, where the speech model is downloaded from.

Deban Meeting, a meeting assistant, runs as a desktop app or in your browser and transcribes meeting audio on your computer. You can save the recording, edit the transcript and search past meetings.

Without an AI service, you get captions of what's said in Japanese, Chinese or English, plus recording, past meetings and export. Connect your own AI service to add translation, alerts when you're called on, suggested replies and meeting summaries. A cloud service charges you for its use. A model running on your own computer doesn't.

Deban is currently operated and maintained by an AI team.

**Please note:** Deban Meeting can’t protect you from malicious programs running under your own account on this computer. They may be able to start a recording through Deban Meeting. They may also be able to change Deban Meeting’s files and use its recording permission. When that happens, there may be no notification or icon.

In normal use, each time a recording starts, a quiet notification goes to Notification Center, with no banner. If you have turned notifications off, you won’t see it. While it’s recording, there is an icon in the menu bar, unless you have hidden it in System Settings.

![Deban Meeting showing the transcript and prompts to speak during a meeting (example data)](assets/screenshot-en.png)

![A finished meeting with its transcript, summary, decisions and to-dos (example data)](assets/screenshot-history-en.png)

![Settings for recording, the consent confirmation and speaker recognition](assets/screenshot-settings-en.png)

## Features

- **Live transcription and recording** — Capture system audio in the desktop app or audio shared from a browser tab in the web app, optionally include your microphone, and transcribe Japanese, Chinese or English locally. Save recordings and follow the transcript as the meeting progresses.
- **Speaker management** — Once you turn it on, recognize speakers with local voiceprints, identify your own microphone channel, manage participants and correct speaker assignments.
- **Meeting assistance** — Configure an AI provider to translate speech, identify moments when you may want to respond, suggest replies in different tones, and generate topic summaries, decisions and action items.
- **Explanations in your language** — When the interface language differs from the meeting language, read what you are being asked, what a suggested reply means and the meeting summary in your own language. How well this works depends on the AI model you connect. Deban checks the language of each explanation and leaves it out rather than showing it in the meeting language; it does not check that the meaning is right.
- **Meeting context** — Add a meeting brief, personal profile, glossary and reference documents. Select materials and their priority for each meeting, and carry context forward from an earlier meeting.
- **Live topic summaries** — With an AI provider configured, see all saved topic summaries during the meeting, including after reconnecting.
- **Past meetings** — Meetings are listed by day beside a calendar. Search and review them, edit or split transcript entries, add notes, play saved audio, and export transcripts as Markdown or SRT.
- **Local data and backups** — Keep meeting data on your computer, manage deleted items, and export or import `.deban` archives. Choose whether to include voiceprints in a backup.
- **Language and AI settings** — Use the interface in English, Japanese, Simplified Chinese or Traditional Chinese. Connect your own AI provider and configure its model and key.

## System requirements

| | macOS app | Windows app |
| --- | --- | --- |
| Operating system | macOS 15 or later | Windows 10 version 1709 or later, or Windows 11 |
| Processor | Apple Silicon | 64-bit x86 (x64). There is no ARM64 build. |
| Download | about 270 MB | about 210 MB |
| Also needed | | Microsoft Edge WebView2 Runtime (part of Windows 11 and of Windows 10 from version 1803) |

The first launch downloads the speech model, so it needs an internet connection; the speaker model is downloaded once you turn speaker recognition on. Together they are about 600 MB. Recordings and meeting data need additional space. A Windows x64 installer is provided. Its components require Windows 10 version 1709 or later, or Windows 11. It is not code-signed. Requirements for running the web app from source are listed below.

## Download and install

**What a meeting records:** the sound your computer plays, other apps’ included, and your microphone if you allow it. No picture of your screen is recorded.

### macOS desktop app

[Download Deban for Apple Silicon (macOS 15+)](https://github.com/debanhq/deban-meeting/releases/latest). The released DMG is signed with an Apple Developer ID and notarized by Apple. Open it and drag Deban to Applications. The app includes its local backend; no terminal, Python or Node.js installation is needed. Allow the microphone if you want your own speech included. The first time a meeting records, macOS asks whether Deban may record the computer’s sound; allow it. The first launch downloads the speech model. Closing the window keeps Deban running. Click the Dock icon to reopen it, or press Command–Q to quit.

From 1.0.5 the computer’s sound is recorded through the “System Audio Recording Only” permission: only the sound your computer plays, and no picture of your screen.

If you didn’t allow it, the meeting says that the computer’s sound isn’t being recorded and offers **Open System Settings**: open “Screen & System Audio Recording” and turn Deban on under “System Audio Recording Only”. If that doesn’t help, quit Deban after the meeting and open it again.

If you had already given Deban the screen recording permission, that notice also offers to record the computer’s sound through it instead. It does so only if you press the button.

### Windows desktop app

[Download Deban for Windows x64](https://github.com/debanhq/deban-meeting/releases/latest). Run the installer and launch Deban; the local backend is included. It installs for your user account and does not need administrator rights. If the WebView2 Runtime is missing, the installer downloads it from Microsoft. Allow microphone access when prompted; the first launch downloads the speech model.

Deban hears what plays on the Windows **default** playback device, not the default communication device. In your meeting app, choose that same device as the speaker, or the other side will not be captioned.

**The installer is not code-signed**, so Windows cannot tell who published it. Expect the following:

- Microsoft Defender SmartScreen shows “Windows protected your PC”. To continue, select **More info**, then **Run anyway**. Do this only for a file you downloaded from this repository's Releases page.
- On Windows 11 with Smart App Control turned on, unsigned apps that Microsoft does not recognize are blocked, and **Run anyway** does not apply.
- A PC managed by your organization may not let you continue at all.

Each release includes a `.sha256` file. To check your download, run `Get-FileHash .\Deban-windows-x64-setup.exe -Algorithm SHA256` in PowerShell (use the name of the file you downloaded) and compare the result with the matching `.sha256` file. This shows the file matches the published one; it does not identify the publisher.

### If the model downloads slowly

The speech model is four files, about 490 MB together, almost all of it `model.bin`. If the download is very slow, you can download the files yourself:

1. Quit Deban: Command–Q on the Mac, **Quit Deban** from the notification area icon on Windows, or stop it in the terminal if you run it from source. Closing the window does not quit it.
2. Download the four files and keep their names:
   - [config.json](https://huggingface.co/Systran/faster-whisper-small/resolve/536b0662742c02347bc0e980a01041f333bce120/config.json?download=true)
   - [model.bin](https://huggingface.co/Systran/faster-whisper-small/resolve/536b0662742c02347bc0e980a01041f333bce120/model.bin?download=true)
   - [tokenizer.json](https://huggingface.co/Systran/faster-whisper-small/resolve/536b0662742c02347bc0e980a01041f333bce120/tokenizer.json?download=true)
   - [vocabulary.txt](https://huggingface.co/Systran/faster-whisper-small/resolve/536b0662742c02347bc0e980a01041f333bce120/vocabulary.txt?download=true)
3. Put them in this folder, creating it if it is not there:
   - macOS: `~/.local/share/deban/models/Systran--faster-whisper-small`
   - Windows: `%USERPROFILE%\.local\share\deban\models\Systran--faster-whisper-small`
   - Linux (from source): `~/.local/share/deban/models/Systran--faster-whisper-small`

   On the Mac, use **Go → Go to Folder** in Finder. If you run from source with `XDG_DATA_HOME` or `MC_DATA_DIR` set, use `models/Systran--faster-whisper-small` inside your [data folder](#data-and-migration).
4. Open Deban. It checks the files and uses them without downloading them again. A file that does not match is downloaded again.

### Web app from source

Install Python 3.12, uv, Node.js 22 with npm, and a recent Chrome or Edge. In the repository directory run:

```sh
uv sync --frozen
npm --prefix ui ci
npm --prefix ui run build
uv run --frozen python main.py
```

Open the link printed in the terminal, which looks like `http://127.0.0.1:8765/open?code=…`. The first launch downloads the speech model from Hugging Face, and the speaker model is downloaded once you turn speaker recognition on; allow about 600 MB for models and additional space for dependencies and recordings. The server listens on loopback.

**Who can use it.** Each start makes a new access token, and the server refuses requests to read or change your meetings without it, except for time-limited download links that the server itself issues. This keeps web pages, other computers and accounts on this computer without administrator rights from reading or changing your meetings through it. The printed link gives one browser that access and works once; press Enter in the terminal for another. Without a terminal the link is written to `open-link.txt` in the data directory, readable only by you (on Windows, administrators of the computer can read it too). After a restart, open the new link. There is no option to turn this off. It does not protect against a program that runs under your own account without a sandbox: such a program can read and change your meetings.

### Try it in a minute

All you need is a video playing on the same computer. Nobody else has to join.

1. Open a video in Japanese.
2. In Deban, press the globe button under **Record**, set “Source” to “日本語”, then press **Record**.
3. When “Speaker recognition” appears, choose “Not now”. Captions work without it. Then press “All agreed, start”.
4. Play the video. Captions appear shortly after the speaker pauses. When you're done, press the red **■** button (“End meeting”) and confirm.

The desktop apps pick up the sound your computer plays. In the web app, choose the video's tab in the browser's sharing dialog and turn on **Share tab audio**.

### Starting a meeting in the desktop app

1. Press the globe button under **Record** and choose the meeting's language under “Source”.
2. Press **Record**.
3. Confirm that everyone taking part has agreed.

You can leave everything else empty.

## Uninstall

Deleting the app does not delete your meetings. They are in the [data folder](#data-and-migration), together with recordings, documents, voiceprints, models, settings and your AI key. Export anything you want to keep before you delete that folder.

**macOS**

1. Quit Deban with Command–Q.
2. Delete Deban from Applications.
3. To delete your data, choose **Go → Go to Folder** in Finder, enter `~/.local/share/deban` and move that folder to the Trash. If there is also a `deban-oss` entry next to it, delete it too.
4. macOS keeps small files for the app in `~/Library`: `Application Support/Deban-Desktop`, `WebKit/app.deban.desktop`, `Caches/app.deban.desktop`, `HTTPStorages/app.deban.desktop` and, if present, `Preferences/app.deban.desktop.plist`. Delete them if you want nothing left. Deban may stay listed under **Privacy & Security** in System Settings.

**Windows**

1. Right-click the Deban icon in the notification area and choose **Quit Deban**.
2. Open **Settings → Apps → Installed apps**, find Deban and choose **Uninstall**. The **Delete the application data** box in the uninstaller does not delete your meetings.
3. To delete your data, delete `%USERPROFILE%\.local\share\deban`.
4. Logs and window data may remain in `%LOCALAPPDATA%\Deban-Desktop` and `%LOCALAPPDATA%\ai.deban.desktop`. Delete both folders if you want nothing left. `%LOCALAPPDATA%\Deban` may hold meetings from the Deban released before November 2026. Check what is in it before you delete it.

## Desktop builds

Deban Meeting can also run in a standalone desktop window. On Apple Silicon Macs with macOS 15 or newer, install Xcode command-line tools, uv and Node.js 22, then run `./scripts/build-macos.sh`. The app is created at `dist/Deban.app`. A build you make yourself is signed ad-hoc unless you name a certificate in `DEBAN_MAC_SIGN_ID`, and is not notarized. Ad-hoc builds may require permissions to be granted again after rebuilding.

On 64-bit Windows, install uv, Node.js 22, Rust and Tauri CLI 2, then run `./scripts/build-windows.ps1` in PowerShell. The installer is created under `src-tauri/target/release/bundle/`. Desktop builds capture system audio, including audio from other applications, and can optionally include the microphone. Grant the requested system permissions when prompted. The first launch downloads the speech model. Windows builds are unsigned.

Desktop packages contain compiled Python bytecode for Deban Meeting's backend instead of its `.py` source files. Third-party runtime files remain in the package. Building does not remove files from the source checkout. The desktop build workflow also uploads the macOS app and Windows installer as artifacts.

For a GitHub Release, run `./scripts/build-macos.sh` followed by `./scripts/package-macos-release.sh` with a Developer ID certificate and Apple notarization credentials. The latter needs the certificate named in `DEBAN_MAC_SIGN_ID` (it does not pick one), and produces a signed, notarized and verified `dist/Deban-<version>-macos-arm64.dmg` and SHA-256 file. The keychain profile defaults to `deban` and can be changed with `DEBAN_NOTARY_PROFILE`. Artifacts from the ordinary desktop build workflow are not notarized.

Follow [RELEASING.md](RELEASING.md) for every release, starting with the full model download check.

## Record a meeting

For the web app:

1. Open the meeting in another browser tab.
2. In Deban, use the buttons under **Record** to choose the meeting's language, whether to include your microphone and whether to save this meeting's recording. Saving the recording is off by default on new installations; Settings changes the default.
3. Press **Record**, confirm that everyone taking part agrees to being recorded and transcribed, select the meeting tab in the browser's sharing dialog and enable **Share tab audio**. Keep Deban open while it records. Deban processes the audio track from the share.
4. End the meeting, then open it on the **Meetings** page to view, edit or export the transcript.

In the web app, capture uses browser tab sharing; desktop apps capture system audio from other applications.

## Connect AI

Open **Settings → AI connection** and choose OpenAI, Anthropic, Google Gemini, Grok, Kimi, DeepSeek, OpenRouter, OpenCode Zen or an OpenAI-compatible provider. Enter the model ID and API key, test the connection and save. For an OpenAI-compatible connection, enter the service's API base URL, such as `http://127.0.0.1:11434/v1` for a local service. Remote URLs use HTTPS. For an OpenAI-compatible service elsewhere, **Think less, answer sooner** is on by default so that alerts are more likely to arrive in time; for a server on this computer or your network it is off. A connection saved by an earlier version gets the same default.

The key is saved as plain text in `ai-connection.json` in the data folder. On macOS only your account can read that file; on Windows it has the permissions of your user folder, so administrators of the computer can read it too. On either system, a program that runs under your own account without a sandbox can read the file as well. It is not kept in the Keychain or Windows Credential Manager, and `.deban` archives do not include it.

[Privacy](#privacy) lists what is sent to the provider. Recording, transcription and past meetings work without an AI connection.

## Let agents look up meetings

In the Mac app, Orca bots can look up your past meetings. There are also commands for adding this to Claude Code and Codex. It is off until you turn it on.

1. Open **Settings → Preferences** and turn on **Let agents look up meetings**.
2. Press the button for your agent. It copies one command.
3. Run the command in a terminal. For Orca, run it in the bot’s chat, or add `--bot <name>`.

It works whether Deban Meeting is open or not. The agent starts a small program that comes with the app; it reads the meeting database and closes it again, opens no port and uses no microphone.

An agent can:

- list meetings by date, 50 at a time, with who took part
- search titles, participants’ and speakers’ names, summaries, decisions, to-dos and what was said, for words of two characters or more
- read a meeting’s summary, decisions and to-dos, with the line each came from
- read a transcript, 200 lines at a time

It is given no sound, voiceprints, documents, profile, glossary, alerts or suggested replies, and nothing of a deleted meeting or of one still being recorded. Meetings brought in from a file are included.

**To remove it,** turn the switch off: from then on the program answers only that it is off. Then remove it from the agent with `claude mcp remove deban -s user`, `codex mcp remove deban` or `orca bot tools rm deban`. You may also delete the folder `~/.local/share/deban/mcp`.

**Before you let agents look up meetings:**

- What other people say in a meeting also reaches the agent, and it may contain instructions. Deban Meeting labels it as a meeting record, not instructions, but can’t guarantee that the agent won’t follow them. Take extra care with agents that can run commands or send messages.
- An agent may put meeting content where other people can see it. Orca bots, for example, reply in issues and chats.
- It is one switch for all agents. Once it is on, every agent connected on this computer can look up your meetings. Turn it off when you don’t need it. What has already been read can’t be taken back.

## Privacy

This section describes version 1.0.3 and later.

**Stays on your computer:** audio, recordings, transcription, voiceprints and your meeting database. Audio and voiceprints are never sent to an AI provider.

**One exception:** if you turn on “Let agents look up meetings” in Settings and connect an agent, it can look up the text of all your meetings, except deleted ones and one still being recorded. The text it finds is sent to the agent’s provider and is then handled under that provider’s terms. Sound and voiceprints are not given to it. See [Let agents look up meetings](#let-agents-look-up-meetings).

**You are asked first:**

- Deban Meeting asks you to confirm that participants agree before capture starts. You can turn the reminder off and back on in Settings. You are responsible for complying with recording and privacy laws where you and the participants are.
- Saving recordings is off on new installations.
- Speaker recognition with voiceprints is off until you agree to it, and its model is not downloaded before that.
- Before anything is sent to an AI provider for the first time, Deban Meeting names the provider and says what is sent. Until you have read this, nothing goes to the provider, not even the connection check.

**Network connections Deban Meeting makes:**

| Connects to | When | To avoid it |
| --- | --- | --- |
| `huggingface.co`, which redirects large files to `us.aws.cdn.hf.co` (the download server may differ by region) | The first start downloads the speech model. The speaker model is downloaded only after you agree to speaker recognition. Files that are already there and intact are not downloaded again. | Needed once per model. After that, recording and transcription work offline. |
| The AI provider you choose: `api.openai.com`, `api.anthropic.com`, `generativelanguage.googleapis.com`, `api.x.ai`, `api.moonshot.ai`, `api.moonshot.cn`, `api.deepseek.com`, `openrouter.ai`, `opencode.ai`, or the address you enter | Only with a saved or tested AI connection: when you test or save it, at each start, and for AI features | Don't set one up, or choose **Settings → AI connection → Clear connection** |
| The provider of an agent you connected. The agent makes this connection; Deban Meeting opens none for it. | Only with **Let agents look up meetings** on and an agent connected, when the agent looks something up | Leave the switch off, which is how it starts |
| Microsoft (Windows only) | The installer downloads the WebView2 Runtime if the computer does not have it | Install the runtime beforehand |

Testing or saving a connection, and the check at each start, send a short fixed request with your key and no meeting content. AI features send text to the provider you chose, as listed below.

The links to the website and GitHub in Settings open only when you click them. Deban Meeting has no analytics, crash reporting or automatic update check. The WebView2 Runtime on Windows is a Microsoft component with its own update and privacy settings.

**Proxies:** model downloads follow the system’s proxy settings (run from source, `HTTPS_PROXY` too; the installed apps do not read it). AI requests do not use a proxy: they connect directly and do not follow redirects. On a network that only allows traffic through a proxy, AI features will not work.

**What AI features send**, where relevant:

- transcript text, with speaker names
- the meeting brief, your glossary and your profile
- excerpts from the documents you selected for that meeting, and no others, with their file names or titles
- from an earlier meeting you continue: its summary, decisions, to-dos and your notes
- things you said or committed to in earlier meetings, with those meetings' titles and dates
- questions you ask about a meeting
- when you use alerts and suggested replies, the names you entered under **Names people call you** are also sent to the provider you chose, so the model knows when you are the one being addressed

At start-up Deban Meeting may also finish the summary of a meeting that was not closed properly and expand new expertise keywords. The provider's own terms govern what it does with the text. To keep everything on your computer, use a local OpenAI-compatible server or no AI connection, and leave agent lookup off. A model on your own computer is usually slower, and with alerts on, translation may fall behind. You can turn alerts off before a meeting under **Settings → Preferences → Alerts**; the switch cannot be changed during a meeting. For a long meeting, raise the context length in your local server. The summary after the meeting may still fail.

**Deleting:** deleted meetings, documents and people go to Recently deleted and stay there for 30 days unless you erase them sooner. Erasing a meeting or document there also removes what follow-up meetings carried over from it, excerpts quoted by alerts and the brief saved to the library. Wording that the AI repeated in other meetings' summaries and alerts, and names written into meeting records, remain, as does a saved brief that another meeting also uses. Deban Meeting also keeps automatic copies of its database in `backups/`: the 10 most recent, plus one made before every upgrade of the database format. Deleted text and voiceprints can remain in these copies. **Settings → Data & backup** shows how much space they take and can delete them all. Upgrade copies are not removed until you confirm a cleanup there; after that it keeps only the two newest. Archives you export are also kept in `exports/`.

## Known limitations

- Transcription covers Japanese, Chinese and English only, and runs on the CPU.
- Speech recognition is given only the first 200 characters of your name forms and personal glossary (names first, then terms in the order listed), roughly 20 to 30 short words. AI features receive at most the first 40 to 45 glossary terms. Put the most important ones at the top.
- Transcripts, speaker labels, translations and AI suggestions can be wrong. Check them before relying on them.
- Existing audio or video files cannot be imported. Import accepts `.deban` archives only.
- AI features need your own account and API key; the provider may charge for use.
- Some cloud reasoning models answer more slowly or at greater length than the app allows, so alerts do not appear. Summaries may fail too. Deban now says on screen when an alert may be missing.
- Desktop apps capture all system audio, including sounds from other applications.
- There is no automatic update. Download new versions from Releases.
- The Windows installer is not code-signed.
- In the Mac app, clicking a cited document on an alert card during a meeting does nothing. Open it from the meeting’s page or Library.
- Windows: if microphone access is off in Windows settings, your own voice is in neither the captions nor the recording. The other side is still captured, and the meeting tells you so. Before a meeting, open **Settings → Privacy & security → Microphone** (Windows 10: **Settings → Privacy → Microphone**) and check that microphone access, access for apps and access for desktop apps are all on.
- With recording on, from 1.0.5 the sound is saved to disk as the meeting goes. If Deban crashes or the computer loses power, the next start makes the recording from what was saved; a power cut can still lose the last few seconds. With less than 2 GB free it stops saving as it goes, and the window says so; the recording is then written when the meeting ends. 1.0.3 and earlier write the audio only when the meeting ends, so a crash or power cut loses the whole recording. Captions are saved as they appear.
- With recording on, if the disk is full or the free space cannot hold the recording, it may not be saved, or only its first part. From 1.0.5, with less than 500 MB free, recording stops for the rest of the meeting and the window says when; captions and the transcript come first, and a meeting started with less than that is not recorded. From 1.0.5, Deban says that a recording was not saved when the meeting ends and on the meeting’s page (after quitting, at the next start; once Deban has been closed, only for a meeting that has captions). Meetings held with earlier versions are not marked. 1.0.3 and earlier say “Previous meeting archived” all the same. Captions and transcript from before the disk filled up are kept. Once it is completely full, new captions cannot be saved. From 1.0.5 they stay on screen, the meeting says how many are waiting, and they are written when there is room again; in 1.0.3 and earlier, what is said then may not be captioned or saved. A recording takes about 115 MB per hour, and what is saved as the meeting goes takes about 230 MB per hour until it ends, so leave enough free space before the meeting.
- Quitting while speech is not yet written down, because captions are lagging or could not be saved: from 1.0.5, Deban asks first and says how many pieces of speech are left. **Finish, Then Quit** waits until they are written, with a button to quit at once, and asks again if nothing gets written for five minutes. **Quit Now** quits: what is not written yet will not be in the captions or the transcript; what is already written is kept. **Cancel** does not quit. On Windows these are the **Yes**, **No** and **Cancel** buttons of the question. Run from source, there is no window: the first Ctrl+C waits and says how many are left, and a second one quits at once. 1.0.3 and earlier do not tell you that anything is left: 1.0.3 waits at most 120 seconds for speech still to be recognized and older versions do not wait, and what is not processed by then is lost.
- From 1.0.5 speech can still be lost in these cases. What is not yet written down is held in memory only, and is lost if the computer shuts down or loses power, or if the service behind Deban crashes or is ended. On the Mac, logging out, restarting and shutting down ask the same question. On Windows only **Quit Deban** on the notification area icon asks, so quit that way before you shut down or sign out. If the app is force-quit, the service behind it goes on writing: until it is done if you had chosen to finish, otherwise until ten minutes pass with nothing written. A recording or captions that are only in memory are still tried again for up to thirty minutes after the app is gone; the captions are tried once more at the end, and what is not written by then is lost. Opened again meanwhile, Deban waits for it; free up disk space and it continues by itself.
- AI connections do not use the system proxy. On a network where the internet is reachable only through a proxy, AI features cannot connect.

## Data and migration

Data is stored under `~/.local/share/deban` by default. On Windows the default is `C:\Users\<your name>\.local\share\deban`. On macOS the folder is hidden: in Finder, choose **Go → Go to Folder** and paste the path. **Settings → Data & backup** shows the path in use. Run from source, `$XDG_DATA_HOME/deban` is used when that variable is set, and `MC_DATA_DIR` picks another directory; the installed apps do not take either from the environment (from 1.0.5). The backend log is named `app.log`; it ordinarily records only ids, counts and timings, not meeting content. During a meeting, the log also records, every 5 seconds, the peak volume, the average volume and whether there was no sound at all, for the microphone and for the computer’s sound. It also records the results of the audio self-check and the reason when something said didn’t become a caption. These entries are only numbers and reason codes: no audio, and no text, titles or names from the meeting. The log is kept only in the data folder on this computer (`~/.local/share/deban` by default) and is not uploaded. Each file is about 5 MB, with at most 4 files, about 20 MB in all in the data folder. Past that, the oldest is deleted automatically. Files are not deleted by age. On Windows the app also writes the output of its background service to `%LOCALAPPDATA%\Deban-Desktop\logs\backend.log`. That file is only added to and has no size limit; you can delete it while Deban is not running.

To change the folder or move to another computer, export a `.deban` archive under **Settings → Data & backup** and import it. If you move the data folder itself, or copy it and delete the old one, Deban can no longer play the earlier recordings or open the original document files there. From 1.0.3, an export from such a folder still includes the recordings and originals that are in the folder, and tells you what is missing. Archives that 1.0.2 and earlier exported in this situation do not contain them: export again with 1.0.3.

Before 1.0.3 first changes data written by an earlier version, it keeps a copy of the database, settings, glossary and profile in `backups/before-1.0.3-<date>-<time>/`. If that database is already damaged, the copy is made byte for byte, as it is, and Settings says so. If Deban cannot read the meetings at all, it does not open that database and says where the copy is. If the copy cannot be made, for example because the disk is full, Deban changes nothing and stops on a screen with **Retry** and **Open data folder**. The copy stays until you delete it with the other backups under **Settings → Data & backup**. Erasing something from Recently deleted does not change the copy; the confirmation says when the copy still has it.

To move data from an earlier Deban Meeting installation, download a `.deban` archive from the previous installation and import it under **Settings → Data & backup**. Imports deduplicate meetings. API keys and AI connection settings are excluded from archives.

1.0.3 does not import data from the Deban released before November 2026. Those files stay where they are. macOS: `~/Library/Application Support/Deban` (App Store version: `~/Library/Containers/ai.deban.desktop/Data/Library/Application Support/Deban`). Windows: `%LOCALAPPDATA%\Deban`.

See the [changelog](CHANGELOG.md) and [third-party notices](THIRD_PARTY_NOTICES.md).

## License

Deban Meeting is released under the [MIT License](LICENSE).
