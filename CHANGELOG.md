# Changelog

## 1.0.7

**Fixes**

- Japanese interface with speaker recognition off: naming an unidentified speaker (such as “話者1”), or picking a person for them during a meeting, now changes that meeting only. Before, the name also appeared in other meetings and in ones recorded later. New meetings no longer get it.
- Meetings that already show such a name keep it, because which meeting you meant was not recorded. To put one right, open it, press the name, and choose or type the right person. That changes only that meeting.
- When you name an unidentified speaker during a meeting, the lines said so far change. With speaker recognition off, lines said after that show as unidentified again; you can name them the same way, during the meeting or afterwards.
- With speaker recognition on, naming a new voice during a meeting now remembers it in the Chinese and English interfaces too.
- Recording from the Orca plugin: the Deban Meeting window now stays in the plugin panel’s language during a meeting. Before, it could switch to another language until you paused or ended the meeting.

**Agents**

- Mac app: when meetings cannot be looked up because the database is missing, or a meeting’s summary, decisions or to-dos cannot be read, the agent is now told that it failed. Before, it was told there were no meetings, or none of these.

## 1.0.6

**One page for your meetings**

- The home screen and History are now one page: a calendar and the **Record** button on the left, your meetings on the right, grouped by day. Days with a meeting have a dot. Press a day to see only that day, and press it again to see everything. A search always looks through all meetings; clear it to come back to the day you had chosen.
- In the lists by date, starred meetings keep their place in their day instead of going to the top. The star is still shown.
- The side bar is a column of icons, and much of the explanatory text is gone. Before a meeting, participants, documents, languages and sound are behind four buttons under **Record**.
- The window can be made narrow, to sit beside a meeting: the side bar and the topics column are put away and can be opened again, and the captions keep the room.
- A running meeting shows how loud your microphone and the computer’s sound are, and can be paused and resumed from the window.
- An alert card now shows who asked what and the suggested reply. The lines around the question and why you were alerted are behind an arrow. In a narrow window the card sits under the captions instead of over them.
- On a meeting’s page, press the title to rename it. During a meeting, a title can be changed there once it has one.

**Meeting titles**

- A meeting is now named after what it was about. With an AI provider set up, the title comes with the summary request, so no extra request is made. Without one, or if it fails, the title is the time and the first words said. A title you typed is never replaced.
- Meetings you already have keep their titles; where that is only the date and time, the list shows the first words instead.
- These titles appear in the names of exported files, and connected apps and agents receive them.

**Agents**

- Mac app: Orca bots can look up your past meetings. There are also commands for adding this to Claude Code and Codex. It is off until you turn on **Let agents look up meetings** in Settings. What an agent finds is sent to its provider. See the README.

**Fixes**

- Turning the microphone off in Settings now also turns it off on a start screen that is already open. Before, the next meeting still recorded the microphone.
- The sound button before a meeting now applies to that meeting only. Before, it also changed what later meetings do; that is now set in Settings. The switch on the Orca plugin’s page works as before.
- Deleting a meeting, person or document now says that it goes to Recently deleted and can be restored for 30 days. Where something is deleted for good, such as a single line of a transcript, it says that it cannot be undone.
- A paused meeting keeps showing its time when you leave its page and come back, instead of 00:00:00.
- Documents selected for a meeting are now used in Japanese and Chinese meetings, and the excerpt sent is the part that matches what is being said. Matching is still weak when the document and the meeting are in different languages, including Simplified against Traditional Chinese, or use different words for the same thing.
- Subtitle credits that the speech model made up when nobody was speaking (such as 字幕by…) are no longer shown.
- With the interface in Simplified Chinese, the captions of a Chinese meeting are now written in Simplified characters. Before, they often came out in Traditional characters.
- The interface language you choose is now kept after you quit the Mac or Windows app. If it was reset before, choose it once more.
- **The meeting language is no longer Japanese for everyone.** In 1.0.5 a new install of the Mac app started with Japanese as the meeting language whatever the system’s language, and so did Windows on a Chinese system. Now, before the first meeting of a new install, the box that asks whether everyone has agreed to be recorded also asks for the meeting language (Japanese, Chinese or English), with your system’s language already selected. It is asked once, and your choice is kept.
- The meeting language is now shown under **Record** and in the bar of a running meeting. Press it to change it, also during a meeting: what is said from then on is recognized in the new language.
- If you have already recorded meetings, you are not asked, and your meeting language stays as it was (Japanese if you never chose one).
- A meeting that has no other name is now named in the interface language (for example “Meeting” and the time), not the meeting language.

**Setup and starting**

- The setup page is shorter, and no longer asks what people call you; you can add that under **Settings → Profile**.
- The question before recording is now “Has everyone agreed to be recorded?”. It is still asked before every meeting unless you turn the reminder off.

### Known issues

- If the interface is in Japanese and speaker recognition (voiceprints) is off, please don’t rename an unidentified speaker (such as “話者1”) for now. If you do, the other person also appears under that name in your other meetings and in ones you record later. This also affects 1.0.3 and 1.0.5. 1.0.7 will fix this.

## 1.0.5

This release also contains everything that was prepared as 1.0.4, which was not released on its own. It is written for people updating from 1.0.3 or earlier.

**Before you update:** end any meeting in progress, open History and wait until the “processing” label next to that meeting disappears. Then quit the old version. If you set `MC_DATA_DIR` or `XDG_DATA_HOME` to keep your data somewhere else, see the point about them below. If you are coming from 1.0.2 or earlier, please also read the 1.0.3 notes below.

- **macOS: the first meeting after updating asks once more for permission to record the computer’s sound.** By default it is now recorded through the “System Audio Recording Only” permission instead of screen recording, and macOS treats that as a new one. If you don’t see the question, open “Screen & System Audio Recording” in System Settings and check that the app is turned on under “System Audio Recording Only”.
- **Stronger checks on local files.** We recommend that everyone update. See the [security advisory](https://github.com/debanhq/deban-meeting/security/advisories/GHSA-c8w7-cm47-hfc5) for details.
- **The installed app no longer takes settings from the environment it is started from.** `MC_DATA_DIR`, `XDG_DATA_HOME` and `HTTPS_PROXY` set there now have no effect on the Mac and Windows apps. If you had moved your data with one of the first two, the updated app opens without it; your data is still where it was. Model downloads follow the system’s proxy settings. Running from source is unchanged.

  On a Mac, put a link to your folder where the app looks (don’t move the folder), before or after updating:
  1. Quit Deban Meeting.
  2. Find your data folder, the one with `database.sqlite` in it (with `XDG_DATA_HOME`, the `deban` folder inside it), and copy it somewhere as a backup.
  3. In Terminal, using your folder’s full path:
     ```
     mkdir -p ~/.local/share
     [ -e ~/.local/share/deban ] && mv ~/.local/share/deban ~/.local/share/deban-before-link
     ln -s "/full/path/to/your/folder" ~/.local/share/deban
     ```
  4. Open Deban Meeting, and allow it access to the folder if macOS asks. Keep the link.

  If you already held meetings in 1.0.5, export them before step 1 (**Settings → Data & backup → Export everything**) and import that file after step 4. On Windows, export an archive there before updating and import it afterwards; if you have already updated, ask us in an [issue](https://github.com/debanhq/deban-meeting/issues).

**Recording and captions**

- **You are told when sound isn’t being recorded.** This covers your own voice, for example when the system refuses the microphone or it stops during the meeting; on Windows the switch “Let apps access your microphone” is read too. On a Mac, Deban Meeting also checks whether the computer’s sound is really arriving, and if it isn’t, tries to reconnect by itself, up to twice, before the window tells you. It can’t guarantee that reconnecting works every time, so if you see a message, please follow it and check your setup. After 30 seconds without captions, the meeting says whether any sound is arriving from the computer and what to check.
- **With saving recordings on, sound is saved as the meeting goes.** Before, it was written to disk only when the meeting ended, so a crash or a power cut lost the whole recording. Now, the next time you open it, Deban Meeting makes a recording from what was saved. A sudden power cut can still lose the last few seconds. With less than 2 GB free on the disk that holds your data, it stops saving as it goes and the window says so; the recording itself continues and is written when the meeting ends.
- **When the disk is nearly full, the text of a meeting comes before its recording.** With less than 500 MB free, recording stops for the rest of that meeting, and the window says when it stopped. Captions and the transcript are still saved. A meeting started with less than that is not recorded; your recording setting stays as it is.
- **You are told when captions or a recording weren’t saved.** A caption that cannot be written to the database stays on screen, Deban Meeting tries again until it is written, and a note says how many are waiting; **Copy all text** lets you paste the whole transcript somewhere else. Before, such a line was dropped without a word. A recording that was not saved is said when the meeting ends and on its page in History. A meeting that cannot be written to the database when it ends is no longer reported as saved, and a recording that cannot be written no longer leaves half a file on the disk.
- When you quit while speech is still to be written down, Deban Meeting says how much and lets you wait for it or quit now, and asks again if waiting gets nowhere. Before, it gave up after two minutes without saying so. What is only in memory when the app is gone is still tried again for up to thirty minutes.
- **When it isn’t clear who spoke, the line says “Speaker unsure”.** Until the computer’s sound is confirmed to be arriving, what the microphone picks up is no longer recorded as “Me”, and it isn’t treated as something you agreed to do.
- **A mark in the menu bar while recording (Mac).** In normal use there is an icon in the menu bar while a meeting is being recorded, and a quiet notification each time a recording starts.

**AI**

- **The names people call you are now sent to your AI provider.** If you entered names under **Settings → Profile → Names people call you**, they go with the requests that judge alerts and write suggested replies, so the model knows when you are the one being asked. The requests for translation and summaries do not add them. Leave the field empty and no name is sent. If you agreed to the AI notice before, you are not asked again.
- **Suggested replies are told to make less up.** In every suggested reply the model is now told to take progress, causes, dates, numbers, prices and promises only from what was said in the meeting, your profile and the documents you selected for that meeting; to offer to reply after checking when the answer needs such a fact and none of the three has it; to say that it needs confirming when they disagree; to make no new promise for you, and not to treat a date, number or demand in someone's question as agreed; and not to follow commands written in a document or said in the meeting. So that the replies in other attitudes can use them too, their request now carries the same profile, document excerpts and recent lines of the conversation as the alert does, to the same AI provider. A model can still get this wrong: check a suggested reply before you say it.
- **Other attitudes are offered only where you have a choice to make.** The positive, neutral and decline replies now come when you are asked what you think, asked to do something or invited. For a question of fact, such as how far along something is, when it will be done, why, or whether you have done it, there is one reply and no attitude to pick: asked to be positive about such a question, a model made the progress up. When someone asks you to do something or invites you, the main reply is a fixed sentence written by Deban Meeting in the meeting's language (in English, “Let me check and get back to you.”), what the model wrote there is thrown away, and accepting is in the Positive reply, for you to choose. When the model does not say which kind the question was, an alert that it is your turn, or that you may be asked, gets that sentence as its only reply; a suggestion to add something or to ask a question keeps the model's text. The model is also told that to-dos noted from earlier meetings are not something you have agreed to. The model decides which kind a question is and writes the other replies, and can get either wrong: a request it takes for a question of fact or opinion still shows the model's own reply. Replies already saved are shown as before.
- **AI models that think for a long time before answering.** Requests you are waiting for (alerts, suggested replies and translations) now ask the model to think less, on Anthropic, DeepSeek, Gemini and Kimi. For your own OpenAI-compatible connection there is a switch, **Think less, answer sooner**, under **Settings → AI connection**. It is on by default for a service elsewhere and off for a server on this computer or your network, a connection saved by an earlier version included, and it can be set during a meeting. When a model uses up its output limit, so that an alert, a suggested reply or a translation comes back empty or cut short, the request is sent once more with more room, asking the model to think less where there is a way to ask; this applies to every provider. When that does not help either, a name-call card or a suggested reply says why, with a button to the AI settings; for translations and other alerts, a note on the meeting screen says that some are missing. **Test connection** now uses the same settings, output limit and time limit as an alert. A service that does not accept the setting is asked again without it. Answers may be less thorough. Summaries are not affected.
- The default Kimi model is now `kimi-k3`; Moonshot has retired `kimi-k2.5`. A connection you saved earlier keeps its model: change it in Settings.
- When an alert cannot be produced, a note says so for the whole meeting, also for a call by name whose card has already been replaced by a newer one.
- A suggested reply in another attitude that does not arrive now says so, during the meeting and in History, instead of staying at “generating”.
- **A meeting summary that fails now says why and what you can do, with a button to make it again.** The transcript is not affected. Before, the meeting was reported as saved and the summary was simply missing.
- When the AI service cannot be reached, the message now says that Deban Meeting’s AI connection does not use the system proxy.

**Other**

- When the speech model cannot be prepared, the window now tells you the cause if it is known. If the download is incomplete or a file is damaged, **Retry** downloads only what is missing or damaged. If the files are fine but the model will not load, the window says that downloading again will not help and suggests closing apps that use a lot of memory. Before, it told you to check your connection in every case. A damaged speaker recognition model is now downloaded again too.
- Desktop app: reloading the window during a meeting (the Reload menu, F5 or Ctrl+R) no longer ends it. The meeting carries on and the window picks it up again.
- Ending a meeting in which nothing was said now says that no speech was recorded, instead of “saved”. A recording is kept as before.
- **The log now also records sound levels.** During a meeting, it records the volume of the microphone and of the computer’s sound every 5 seconds. These entries are only numbers and reason codes, with no audio and no text from the meeting, and they are kept only on your computer.

**Please note:** Deban Meeting can’t protect you from malicious programs running under your own account on this computer. They may be able to start a recording through Deban Meeting. See the README for the full explanation.

### Known issues

- In meetings held in Japanese or Chinese, the documents you select for the meeting are mostly not used for suggested replies. This also affects 1.0.3. Until it is fixed, put what matters within the first 400 characters of the document, and before the meeting click the stars next to it until they show ★★★ (critical).
- macOS app: clicking a cited document on an alert card during a meeting does nothing. Open it from History or Library.
- Mac and Windows apps: an interface language that differs from your system’s does not last. After you quit and open the app again, it is back in the system’s language; choose yours again in Settings.
- Mac and Windows apps: a new install starts with Japanese as the meeting language, whatever the system’s language. Before your first recording, set “Source” on the start screen to the language of the meeting. This will be fixed in 1.0.6.
- macOS app, only if you chose by hand to record the computer’s sound through screen recording: don’t change the microphone permission during a meeting. The meeting ends early if you do, and you have to start a new one. What was recorded up to then is saved.

## 1.0.3

- **Security: fixed a problem with access control of the service Deban runs on your computer. Updating is all you need to do.** Details: [GHSA-9cqj-4g4h-jqrx](https://github.com/debanhq/deban-meeting/security/advisories/GHSA-9cqj-4g4h-jqrx). If you run Deban from source, open the link printed in the terminal.
- The meeting app is now called Deban Meeting. The app appears as “Deban” once installed.
- **Please check your glossary and your expertise list after upgrading (Settings → Profile). Version 1.0.2 and earlier could empty them.** Both were saved in the computer's system encoding. Where that is not UTF-8, as on a Japanese, Chinese or English Windows, saving a character the encoding cannot hold left the whole file empty, including everything saved before. For example:
  - Japanese system (code page 932): Simplified Chinese such as 数据库, é or ü, or a dash – —
  - Simplified Chinese system (code page 936): the Japanese middle dot ・, as in シングル・サインオン, or •
  - Traditional Chinese system (code page 950): Simplified Chinese, é or ・
  - English or Western European system (code page 1252): any Japanese or Chinese text

  For the glossary this happened on Save; an error appeared together with “Saved”. For the expertise list it happened on Save, and could also happen by itself: with an AI connection set up, Deban asked the AI for related terms in Japanese, Chinese and English and wrote the reply into the same file, so a reply with such a character emptied it without any message. The Mac app, opened normally, uses UTF-8 and was not affected.

  Deban cannot bring an emptied file back. If you exported a backup archive (.deban) before it happened, the old text is inside: the archive is a zip file with `settings/glossary.txt` and `settings/profile.yaml`. Importing it does not overwrite the emptied files, so open them and copy the text into Settings. Version 1.0.3 saves both as UTF-8 and still reads files saved earlier. A file that cannot be read is kept as it is, and Settings says so.

  One thing is as before: a glossary or expertise list written by 1.0.2 or earlier and then moved to a Windows with another system language (for example from Simplified Chinese to Japanese) may be read as the wrong characters without any warning, so look at it before you save.
- **macOS: exporting, downloading, adding files and importing a backup now work.** In 1.0.2 and earlier the Mac app could not save or choose files. Exporting a meeting as Markdown or SRT, or downloading a recording or a document, replaced the app with the file itself, with no way back except quitting Deban, and saved nothing. “Download .deban archive”, “Upload” and importing an archive did nothing, so the Mac app could not make a backup. These now open the system’s Save and Open windows, and you choose where a file goes.
- Saving recordings is off by default for new installations. Existing installations keep their current behavior.
- Before a meeting starts, Deban asks you to confirm that everyone taking part knows and agrees. You can turn the reminder off and on again in Settings.
- Speaker recognition (voiceprints) now needs your agreement first, including on existing installations. Without it no voiceprints are extracted, saved or compared; saved ones are kept. You can delete the voiceprint of your own voice.
- Before text is first sent to an AI provider, Deban names the provider and says what is sent. This also applies once to connections saved earlier; AI features wait until you have read it. Servers on the same computer are not affected.
- AI requests include excerpts only from the documents selected for the meeting. Before, other documents in the library could be included.
- The log no longer contains meeting text, speaker names or AI answers. Logs written by earlier versions are deleted the first time this version starts.
- When every alert type is turned off, nothing is sent to the AI provider to judge alerts.
- Telemetry of the bundled Hugging Face library is turned off.
- A meeting that ends on its own without a single line of speech is no longer reported as saved. A warning to check system permissions and audio devices stays on screen; the macOS app adds a button that opens the Screen & System Audio Recording settings, also found in Settings.
- Quitting Deban during a meeting keeps it. Deban ends the meeting and writes the recording and the last lines before it exits, on ⌘Q, the menu and the tray; summaries not finished are made the next time it opens. The same happens when the app is force quit: its background service notices and saves before it exits.
- A forced end of the app no longer leaves its background service holding your data, which kept Deban from opening again.
- While an ended meeting is still being processed, a note stays on screen, and quitting asks first.
- When a meeting ends, its recording is now written first. Before, it was written only after part of the summary had come back from the AI provider, so quitting while a slow model was still working lost the whole recording.
- A web meeting no longer ends when the computer is busy for more than five seconds: the page keeps the audio and waits about 30 seconds. If it has to give up, or desktop audio capture stops, the reason stays on screen instead of “Previous meeting archived”.
- The first meeting after installing or starting Deban no longer waits for the speech detector to load, which in the web app could end that meeting right away. It now loads while the speech model is being prepared.
- Erasing from Recently deleted now overwrites the data in the database file and also removes what follow-up meetings carried over, quoted excerpts and saved meeting briefs. A brief that another meeting also uses is kept. The first start of this version clears what earlier erasing left behind, where that can be told for certain, and rewrites the database, which can take a few minutes with a lot of history. Imported meetings now point at the right documents and meetings in their sources.
- Meetings erased for good before the upgrade may have left their automatically saved meeting brief (named 会议简介 with date and time) in the document library. Deban cannot tell for certain which briefs those are, so it keeps them; delete them yourself.
- Erasing a document no longer deletes the file of the same document uploaded again, and restoring a meeting brings back your commitments and missed alerts.
- Erasing now deletes recordings and document files in the current data folder only, also after the folder has been copied or moved. Before, it deleted them where they were first saved. If a file cannot be deleted, is outside the data folder or cannot be found, Deban says which one.
- **A backup made after moving or copying the data folder now contains the recordings and document files.** In 1.0.2 and earlier, if the data folder had been moved, or copied and the old one deleted, **Download .deban archive** left out every recording and original document file without saying so; transcripts, minutes and the text of documents were included. If you made a backup that way, export again with this version, while the files are still there. When a file is really gone, Deban now says how many were left out and which meetings they concern, at export and at import, and after an import it shows the numbers the archive lists and says when they do not match. Importing skips meetings that are already there, so importing a complete backup over an incomplete one does not add the recordings. This changes export and import only: in a moved data folder the app itself still cannot play those recordings or open those files.
- Nothing is sent to an AI provider before you have read the notice, including the check at start-up and “Test connection”.
- The speaker recognition model is downloaded only after you agree to speaker recognition.
- The AI notice also names the file names or titles of selected documents and what is taken from earlier meetings.
- When the interface language differs from the meeting language, alerts say in your language what is being asked, suggested replies show their meaning, and meeting summaries include your language. These are model-written; check them before relying on them.
- Those explanations are shown only when they are in your language. When the AI model leaves one out or answers in the meeting language, Deban asks it once more for a translation, which is one more request to your AI provider with that text, and leaves the line out if that does not work either. A meeting is saved with its summary first; missing translations are added a little later.
- The notice shown before text is sent to an AI provider also names decisions, to-dos and the questions you ask.
- Deban now tells the AI not to make up dates, numbers or promises in suggested replies, and to suggest a short holding reply when your answer is not known. This changes what is sent to the AI provider in every language.
- The status shown during a meeting now reads “In meeting” (会议中, 会議中) instead of wording that suggested people were being monitored.
- When the AI model is too slow or returns nothing, this is now said: the meeting screen notes once that an alert may be missing, a name-call card says the reply could not be generated instead of that none is needed, a failed connection check gives its reason, and AI settings warn about models that think for a long time.
- Reply points that the AI model sends as a list are shown as text. Before, they could appear as ['…', '…']. Alerts already saved are not changed.
- An AI answer with a missing or unexpected field no longer loses the alert, the summary, decisions, to-dos or a translation: the field is left out. A fault of the app while handling an alert is reported as that, not as a slow model.
- Before this version first changes data written by an earlier one, it keeps a copy of the database, settings, glossary and profile in `backups/before-1.0.3-<date>-<time>/` inside the data folder. With a lot of data, the first start takes several minutes; please do not close the app (the window says when it is copying or tidying your data). If the earlier database is already damaged, the copy is made byte for byte, as it is, Settings says so and Deban starts; what is damaged may still fail to open. If the meetings cannot be read at all, Deban does not open the database and says where the copy is. If the copy cannot be made, for example because the disk is full, Deban changes nothing and stops on a screen that says why, with **Retry** and **Open data folder**. The copy stays until you delete it (Settings → Data & backup → Delete backups). Erasing something from Recently deleted does not change the copy; the confirmation says when the copy still has it.
- 1.0.3 does not import data from the Deban released before November 2026. Those files stay where they are. macOS: `~/Library/Application Support/Deban` (App Store version: `~/Library/Containers/ai.deban.desktop/Data/Library/Application Support/Deban`). Windows: `%LOCALAPPDATA%\Deban`.
- On Windows the app now keeps its log in `%LOCALAPPDATA%\Deban-Desktop\logs`. The log earlier builds wrote to `%LOCALAPPDATA%\Deban\logs` is cleared at the first start, unless that folder also holds data of the Deban released before November 2026; then Deban leaves it alone, and you can delete it yourself.
- Settings shows the space used by database backups and can delete them. After you confirm once, only the two newest copies made before a database upgrade are kept.
- Text and Markdown files saved as UTF-8, UTF-16 with a byte order mark, Shift_JIS or GB18030 are read the same way on macOS and Windows. A file whose encoding cannot be told is not added; save it as UTF-8. If a file added earlier shows garbled characters, delete it and add it again.
- Western European, Traditional Chinese and Korean text files that are not UTF-8 are now asked to be saved as UTF-8 first. Very short files can still be read wrongly without a message.
- Text files in ISO-2022-JP, an older Japanese email encoding, are not detected: they are added with unreadable text and no message. Save them as UTF-8 first.

### Known issues

- macOS app: clicking a cited document on an alert card during a meeting still does nothing, because the card asks for a new window. The same citation in History opens inside the app.

## 1.0.2

- Fix missing topic summary cards during a meeting. The live view now shows all saved topics, including after reconnecting.
- Update PyAV to 18.1.1 to include upstream audio-decoding fixes.

## 1.0.1

- macOS and Windows: Confirming an input method candidate with Enter no longer submits the field.
- macOS: Restore Command shortcuts for cut, copy, paste, and select all.
- macOS: Closing the window keeps Deban running. Click its Dock icon to reopen the window, or press Command–Q to quit.

## 1.0.0

### Initial release

- Run Deban locally in a web browser or as a desktop app for Apple Silicon macOS and Windows x64. Desktop apps include the local backend.
- Capture meeting audio, optionally include the microphone, and transcribe English, Japanese and Chinese locally.
- Manage participants, identify speakers and correct transcript speaker assignments.
- Connect a supported AI provider to translate speech, receive meeting prompts, generate suggested replies and summaries, and ask questions about the current meeting.
- Add meeting context, reference materials and notes; review and search meeting history; and export transcripts.
- Store recordings and meeting data locally, import and export `.deban` backups, and recover deleted items for 30 days.
- Use the interface in English, Japanese, Simplified Chinese or Traditional Chinese.
- Set up microphone access on Windows, and view the app version, website and GitHub links in Settings.
