# Your Science Daily Capture (Firefox extension)

A button in Firefox's toolbar that puts the paper you're reading into your reading list. For a paywalled paper you can read through your institution, it can also send the article's text, so it can be narrated.

Why the second part matters: Your Science Daily only narrates papers from their full text. It fetches open-access text itself (arXiv, PubMed Central, OpenAlex), but it can't log in to publishers. The extension runs in your own browser tab, where you're already logged in, so it can read what you see.

## What it does

Click the extension's icon on a paper's page. The popup shows:

- **Urgency**: *Tomorrow* (in the next episode, if it has full text), *This week*, or *General pool* (a candidate for later episodes). The choice is remembered.
- **Note**: optional, why you saved it. It's shown on the dashboard.
- **Save current tab**: adds the page's title and address to the reading list.
- **Capture full text**: appears at the top when the page you're on is already in your reading list without its full text. Open the full article (logged in), click the icon, and click *Capture full text*. The extension reads the article's text from the page and attaches it to that reading-list item. It needs at least a couple of hundred characters of article text, so an abstract-only page is refused.

A typical paywalled paper takes two steps: *Save current tab* on its page, then (on the full-text view) *Capture full text*. Papers the afternoon run picks itself, or that you add elsewhere, show the capture button too once you visit them.

## Install

The extension isn't on Firefox's add-on site, so it's loaded from this folder. Two ways:

**For a quick try (until Firefox restarts):**

1. Download this repository (on GitHub: **Code → Download ZIP**, then unzip), or use your clone.
2. In Firefox, open `about:debugging#/runtime/this-firefox`.
3. Click **Load Temporary Add-on...** and choose `firefox-extension/manifest.json`.

Firefox removes temporary add-ons when it closes.

**To keep it (signed, free):**

1. Make a free account at [addons.mozilla.org](https://addons.mozilla.org/developers/).
2. Zip the *contents* of `firefox-extension/` (not the folder itself): select all files in it, then compress.
3. On the developer hub, click **Submit a New Add-on**, choose **On your own** (unlisted - only you get it), and upload the zip. Signing is automatic and usually takes minutes.
4. Download the signed `.xpi` it gives you and open it in Firefox (drag it into a window). It now survives restarts and updates.

## Set up

Click the icon, open **Dashboard settings** at the bottom of the popup, and fill in:

- **Dashboard URL**: your dashboard's address, e.g. `https://neuronews-dashboard-abcd.onrender.com` (no trailing slash needed).
- **Dashboard password**: the `NEURONEWS_DASHBOARD_PASSWORD` you set on Render.

Both are saved in Firefox's storage for the extension, on your computer only.

The extension may only talk to dashboards on `onrender.com` or on your own computer (`localhost:8765`, for `neuronews serve`). If you host the dashboard elsewhere, add its address to `permissions` in `manifest.json`.

## Privacy and permissions

- **tabs, activeTab**: to read the current tab's title and address, and - only when you click *Capture full text* - the page's text. It never reads pages on its own.
- **storage**: your dashboard address and password.
- **Dashboard addresses**: the only place it sends anything.

The captured text goes to your dashboard and is stored in your reading list (`data/reading_list.json` in your repository). In a public repository, that file is public, so think twice before capturing paywalled text there.

## On a phone

Firefox for Android can't load this extension. The dashboard's **Phone bookmarklets** page makes two bookmarks that do the same - see [mobile/README.md](../mobile/README.md). The Android app also takes papers and PDFs from Android's *Share* menu.

## If something goes wrong

- *"Dashboard rejected the password (401)"*: check the password under *Dashboard settings*.
- *Saving takes a long time, or fails the first time*: a dashboard on Render's free plan sleeps when idle and takes up to a minute to wake. Try again.
- *"Couldn't find enough article text"*: you're on the abstract page, or the publisher shows the text in a viewer the extension can't read (some PDF viewers). Open the HTML full text; failing that, download the PDF and share it to the Android app.
- *No capture button*: the page's address doesn't match a reading-list item. Save it first, or open the paper from the link on the dashboard.
