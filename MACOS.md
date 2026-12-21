# Fibery Transcript on macOS

Needs a Mac with Apple Silicon (Apple menu > About This Mac shows an "Apple M" chip) and macOS 15 or later.

## Install

1. Open `FiberyTranscript-<version>-macOS.dmg` and drag **FiberyTranscript** onto **Applications**.
2. The app is not signed by Apple, so macOS blocks the first launch. Open **Terminal** and run:

   ```bash
   xattr -dr com.apple.quarantine /Applications/FiberyTranscript.app
   ```

   Without Terminal: open the app once, click **Done**, then go to **System Settings > Privacy & Security** and click **Open Anyway**.
3. Start FiberyTranscript from Applications or Spotlight.

To update: quit the app, drag the new version onto Applications (choose **Replace**) and repeat step 2.

## First run

- Enter the AssemblyAI, Gemini and Fibery API keys. They are stored in your Keychain. If macOS later asks for Keychain access (usually after an update), click **Always Allow**.
- Allow microphone access when asked. If you declined: **System Settings > Privacy & Security > Microphone**, turn on FiberyTranscript.
- A Fibery window opens next to the app. Log in there once. To link a meeting, open it in that window and click **Select Current Meeting**.
- Closing the app window quits the app. It asks first if a recording is in progress.

## Recording the other participants

macOS only gives the app your microphone. To also record what you hear in Teams, Zoom or Meet, set up BlackHole once:

1. Install **BlackHole 2ch** from <https://existential.audio/blackhole/> (or `brew install blackhole-2ch`).
2. Open **Audio MIDI Setup**, click **+** (bottom left) > **Create Multi-Output Device**. Tick your speakers or headset and **BlackHole 2ch**, and tick **Drift Correction** for BlackHole 2ch.
3. For calls you record, choose **Multi-Output Device** in **System Settings > Sound > Output**. The volume keys do not work on this device, so set the volume on your speakers or headset first. Leave the speaker setting in Teams or Zoom on the system default.
4. In FiberyTranscript, check that **BlackHole 2ch (System Audio)** is the system audio source.

## Check that it works

1. Play a video with speech and talk at the same time.
2. Both level meters should move. If the system audio meter stays flat, recheck step 3 above.
3. Record for about 30 seconds and stop. A transcript with both voices should appear.

If something goes wrong, send the log file: in Finder choose **Go > Go to Folder**, paste `~/Library/Application Support/Fibery Transcript` and send `fibery transcript.log`.

## Uninstall

Delete FiberyTranscript from Applications, and the folder `~/Library/Application Support/Fibery Transcript`.
