# Phone bookmarklets

Firefox for Android can't load the [Firefox extension](../firefox-extension/README.md), so these two bookmarks do its job on a phone. A bookmarklet is a bookmark whose address is a small script: tapping it runs the script on the page you're looking at.

| Bookmark | What it does |
|---|---|
| **NN add** | Adds the page you're on to the reading list (*General pool*), with its full text if the page shows the article. |
| **NN capture** | On the full-text page of a paper that's already in the reading list (logged in, if it's paywalled): sends the article's text to that item, so it can be narrated. On a PubMed abstract page it follows the link to the publisher instead. |

## Install

The dashboard makes them for you, with your dashboard's address and password already filled in:

1. On your phone, open your dashboard and tap **Phone bookmarklets** (at the bottom of the main page), or go to `<your dashboard>/bookmarklets`.
2. Tap **Copy** under the bookmarklet you want.
3. Bookmark any page (menu ⋮ → the star). Open **Bookmarks**, tap ⋮ next to the new bookmark → **Edit**.
4. Name it as shown (*NN add* or *NN capture*), replace its address with what you copied, and save.

To use one: on a paper's page, tap the address bar, type `NN`, and tap the bookmark in the suggestions. A message says what happened.

They carry your dashboard password: don't share them, and make them again if the password changes.

## Building them by hand

`*.example.js` are the readable sources. To build without the dashboard: copy one to the same name without `.example` (those copies are gitignored, so your password is never committed), fill in `DASHBOARD_URL` and `PASSWORD`, and run `node mobile/build-bookmarklet.js`. It prints the `javascript:` addresses to paste into bookmarks.

## Alternatives

The [Android app](../android-app/README.md) takes papers from Android's **Share** menu: share a link, a paper's PDF, or its text (long-press → *Select all* → *Share*).
