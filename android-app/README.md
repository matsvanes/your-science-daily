# Your Science Daily Android app

One app for the three things that used to need separate tools:

- **Reading list** - everything the web dashboard does: browse by queue
  (Tomorrow / This week / General), open a paper, change its queue, rate it,
  add a note, remove it, add a paper by URL, toggle holiday mode, and check
  for an open-access full text ("Find full text"). A "Tomorrow" paper without
  full text is flagged "won't air" - papers are only narrated from their full
  text.
- **Episode format** (in Settings) - how many papers get the in-depth
  treatment, how many a quick mention, the target length (with a live
  estimate of minutes per paper), the largest share of preprints, the
  narrators and how often episodes come out. Stored on the dashboard, so
  it's the same setting as the web page's "Episode format" panel.
- **Keys and models** (in Settings) - the LLM provider, model and key, the
  OpenAlex key and the backup voice key, saved as encrypted GitHub Actions
  secrets through the dashboard. Keys are write-only: the app shows whether
  each is set, never the key.
- **Research profile** - keywords, researchers, journals and key papers.
- **Share sheet** - "Save to Your Science Daily" appears when you share from any app
  (Chrome, Firefox, email...). The phone equivalent of the Firefox extension:
  - share a **link** to save the paper to your reading list;
  - share the paper's **PDF** (from Firefox's downloads, or after *Save as
    PDF* on the article page) or its **text** (long-press → *Select all* →
    *Share*) to attach it as the paper's full text. The app finds the paper
    in your list by DOI or title and asks you to confirm - or lets you pick
    it, or add it as a new paper with its full text.
- **Episodes** - play episodes from the private GitHub repo, with chapters,
  ±10/30 s skips (also on the lock screen), 75-125 % speed,
  resume-where-you-left-off (saved by the playback service, so a lock-screen
  or headphone pause counts too), and star ratings for the papers you heard.
  The newest 3 unfinished episodes download in the background (every ~4 h
  and when the app opens); one at least 75 % heard and 2+ days old is
  deleted. The episode and reading lists are saved on the phone and shown at
  once while the dashboard wakes up.

It's purely additive: the web dashboard, Firefox extension, bookmarklets and
RSS feed all keep working exactly as before.

## Installing on your phone

Build it - no Play Store or signing setup needed. You need
[Android Studio](https://developer.android.com/studio) (for its SDK; set
`sdk.dir` in `android-app/local.properties`, which Android Studio does when
you open the `android-app` folder) and JDK 21.

Optionally, have your build pre-fill your repository and dashboard on first
run - add to `android-app/local.properties` (not in git):

```properties
neuronews.githubRepo=your-github-name/your-science-daily
neuronews.dashboardUrl=https://your-dashboard.onrender.com
```

```bash
cd android-app
./gradlew :androidApp:assembleRelease
# -> androidApp/build/outputs/apk/release/androidApp-release.apk
```

It's signed with your machine's debug key, so later builds from the same
machine install over it as updates, keeping the app's settings. Its version
shows at the bottom of the app's Settings.

Then pick one:

- **No cable**: put the APK somewhere the phone can reach (e.g. Google Drive),
  open it on the phone and allow that app to install apps when asked. If Play
  Protect warns about an unknown app, choose to install anyway.
- **USB**: with USB debugging on, `adb install -r <the apk>`.
- **Android Studio**: plug in the phone, choose it in the device dropdown, run
  `androidApp` (green ▶) - that installs a debug build, which runs noticeably
  slower than the release APK.

## First-run setup

The app opens on Settings:

1. **Dashboard URL** - your Render address (pre-filled if your build sets it).
2. **Dashboard password** - `NEURONEWS_DASHBOARD_PASSWORD` as set on Render.
   Tap **Test**: the first request after a quiet spell can take up to a minute
   while Render's free tier wakes up.
3. **GitHub token** (for audio) - create one at GitHub → Settings → Developer
   settings → Personal access tokens → **Fine-grained tokens** → Generate new
   token (the app's "Create a token on GitHub" link goes straight there):
   - Repository access: **Only select repositories** → your copy of Your Science Daily
   - Permissions → Repository permissions → **Contents: Read-only**
   - Expiration: up to a year - GitHub doesn't allow longer. When it expires,
     playback says so and you paste a new one in Settings.

   Paste it, tap **Test**, then **Save**.

The password and token are stored encrypted with a key held in the Android
Keystore, and never leave the phone except to the dashboard / GitHub.

## Good to know

- **Full text for paywalled papers**: sharing a page's *link* only hands
  over the URL, not the page you're signed in to - share its PDF or its
  selected text instead (see above). arXiv and open-access papers get
  theirs automatically.
- **An episode without audio** (its run failed after the transcript was
  written, say) is shown as such instead of failing silently.
- **Sharing a paper that's already in the list** merges into the existing
  entry. It can move the paper to a more urgent queue, never a less urgent one;
  use the paper's sheet in the app for that.

## How it fits together

```
android-app/
  shared/       Kotlin Multiplatform - API clients, models, settings interface
                (compiles for Android and iOS; an iOS app would add its own UI)
  androidApp/   Jetpack Compose UI, share target, Media3 playback service
```

- Reading list + episode metadata come from the dashboard's JSON API
  (`/api/reading-list`, `/api/episodes`, and the `?auth=` JSON branches of the
  write endpoints - see `src/neuronews/web.py`).
- Audio comes directly from GitHub, not through the dashboard: the player
  requests each episode's Release asset via `api.github.com` with the token,
  and GitHub redirects to a short-lived signed URL that supports seeking.

## Development

The Gradle JDK must be 21 (Android Studio's own bundled JBR is newer than
Gradle 8.9 supports; it uses a separately downloaded JBR 21 for Gradle,
recorded in `.gradle/config.properties`):

```
export JAVA_HOME="$HOME/Library/Java/JavaVirtualMachines/jbr-21.0.11/Contents/Home"
./gradlew :shared:testDebugUnitTest      # API/model tests (Ktor mock engine)
./gradlew :androidApp:assembleDebug
adb install -r androidApp/build/outputs/apk/debug/androidApp-debug.apk
```

To test against a local dashboard instead of Render: run `neuronews serve` on
this machine and use `http://10.0.2.2:8765` as the dashboard URL in the
emulator (debug builds allow plain http to that address and localhost only).
Writes from a local `neuronews serve` sync to GitHub like the real dashboard
does - run it from a copy of `data/`/`out/` outside the repo to keep test
edits out of your real reading list.
