# Setting up Your Science Daily

About 30 minutes, all in a web browser, all free. You'll need a GitHub account and, for the dashboard, a Render account (you can sign in to Render with GitHub).

When you're done:
- GitHub Actions picks papers every afternoon and publishes an episode every morning;
- a dashboard on Render lets you set your interests, keys and episode format, and curate the reading list;
- you listen in the Android app, or in any podcast app if your repository is public.

## 1. Copy the repository

1. On the Your Science Daily repository page, click **Use this template** → **Create a new repository**. (If there's no such button, click **Fork** instead.)
2. Give it a name, for example `your-science-daily`.
3. Choose **Public** or **Private**:
   - **Public**: the podcast feed works in any podcast app and GitHub Actions is unlimited. Your reading list, ratings and interest profile (the `data/` folder) are visible to anyone - including any text you capture from paywalled papers, so don't capture those in a public repository (see the README's [Access to papers and personal use](README.md#access-to-papers-and-personal-use)).
   - **Private**: your data stays private, but episodes can only be played in the Your Science Daily Android app, GitHub Pages needs a paid GitHub plan for private repositories, and Actions has 2,000 free minutes a month (a daily episode uses about 750).
4. Click **Create repository**.

Your copy starts with an empty reading list and default settings.

## 2. Allow GitHub Actions and Pages

In your new repository:

1. **Settings → Actions → General**: under *Actions permissions*, choose **Allow all actions and reusable workflows**, then **Save**.
2. **Settings → Pages**: under *Build and deployment → Source*, choose **GitHub Actions**.
3. **Actions** tab: if GitHub shows *"Workflows aren't being run on this forked repository"*, click **I understand my workflows, go ahead and enable them**.

## 3. Get an LLM key

The LLM writes the episode and screens papers. The free default is OpenRouter:

1. Sign up at [openrouter.ai](https://openrouter.ai).
2. Go to [openrouter.ai/settings/keys](https://openrouter.ai/settings/keys), click **Create API key**, and copy the key (it starts with `sk-or-`). Keep it somewhere for step 5.

Free OpenRouter models need no credit card. Groq and Google Gemini also have free tiers, and paid OpenAI works too; you choose in step 5.

Optional, recommended: a free [OpenAlex](https://openalex.org) key adds preprints on the day they're posted, with full text. Make an account and copy the key from [openalex.org/settings/api](https://openalex.org/settings/api).

## 4. Start the dashboard on Render

The dashboard needs a GitHub token to save your reading list to the repository and your keys to its settings.

**Make the token:**

1. Go to [github.com/settings/personal-access-tokens/new](https://github.com/settings/personal-access-tokens/new).
2. *Token name*: `Your Science Daily dashboard`. *Expiration*: up to a year (put a reminder in your calendar to renew it).
3. *Repository access*: **Only select repositories** → your copy.
4. *Permissions → Repository permissions*:
   - **Contents**: Read and write
   - **Secrets**: Read and write
   - **Variables**: Read and write
5. Click **Generate token** and copy it.

**Start the dashboard:**

1. Sign in at [render.com](https://render.com) (with GitHub is easiest).
2. Click **New → Blueprint**, connect your GitHub account if asked, and pick your copy of the repository. Render reads `render.yaml` from it.
3. Fill in:
   - `GITHUB_REPO`: `your-github-name/your-science-daily` (your copy).
   - `GITHUB_TOKEN`: the token you just made.
   - `NEURONEWS_DASHBOARD_PASSWORD`: a password you choose. The dashboard is on the public internet, so don't skip this.
   - `OPENALEX_API_KEY`: your OpenAlex key, or leave empty. (This one is only for the dashboard's search boxes; step 5 gives it to the daily runs.)
4. Click **Apply**. The first deploy takes a few minutes.
5. Open the address Render shows (like `https://neuronews-dashboard-abcd.onrender.com`). Log in with user name `neuronews` and your password.

On Render's free plan the dashboard sleeps after 15 idle minutes and takes up to a minute to wake. The episodes don't depend on it.

## 5. Add your keys

On the dashboard, open **Keys and models**:

1. *Provider*: **OpenRouter (free models)**. The model is filled in for you.
2. *API key*: paste your OpenRouter key.
3. *OpenAlex API key*: paste it if you have one.
4. *Contact email*: optional; Spotify asks for one if you submit the feed there.
5. Click **Save**. The LLM key is tried on the model first, and only saved if it works.

The keys go to your repository's **Settings → Secrets and variables → Actions**, where the daily runs read them. You can also set them there by hand:

| Name | Where | What |
|---|---|---|
| `OPENAI_API_KEY` | Secrets | Your LLM key (any provider - the name is historical) |
| `OPENAI_BASE_URL` | Variables | `https://openrouter.ai/api/v1` |
| `OPENAI_MODEL` | Variables | e.g. `nvidia/nemotron-3.5-super-vl:free` |
| `OPENALEX_API_KEY` | Secrets | Optional |
| `NEURONEWS_PODCAST_EMAIL` | Variables | Optional |

## 6. Describe your research

On the dashboard, open **Your research profile**:

- **In your own words**: a few sentences about your research. The LLM uses this to judge relevance, so be specific.
- **Keywords**: what the searches look for, e.g. `magnetoencephalography`, `hidden markov model`.
- **Researchers**: by name and university, an ORCID iD, or a Google Scholar or university page link. Their new papers are fetched and ranked up.
- **Journals**: their new papers matching your keywords are fetched.
- **Key papers**: newer papers citing them are fetched.
- **Your field**, further down: tells the first, keyword-based ranking about your field.
  - *Field*: a word or two, e.g. `ecology`.
  - *Core terms*: words that mark a paper as squarely in your area; papers with none of these, or of your keywords, are ranked down.
  - *Broader field words*: your field's general words, a small lift.
  - *Off-topic words*: other fields that share your vocabulary, ranked well down.
  - *Usually less relevant*: neighbouring topics you rarely want.
  - *Notes for the screener*: words the search finds in the wrong sense, told to the LLM.
  - *OpenAlex fields*: which subject areas the preprint search covers.

  Not sure what goes where? **Fill in the neuroscience example** shows a complete one (what Your Science Daily was built with); then replace it with your own.

Then, on the main dashboard page, **Episode format**: how many papers in depth, how many quick mentions, target length, the largest share of preprints you want, the voices, and how often episodes come out.

## 7. Make your first episode

1. In your repository, open **Actions → neuronews-tomorrow-preview → Run workflow → Run workflow**. It takes a few minutes and stages papers in your reading list as *tomorrow*. Have a look on the dashboard; remove or add papers if you like.
2. Then **Actions → daily-neuronews → Run workflow**. It takes about 25 minutes.
3. Your feed is at `https://your-github-name.github.io/your-science-daily/feed.xml`.

From now on this happens on its own: papers are picked at about 14:00 UTC and the episode is made at about 02:30 UTC. GitHub's scheduler sometimes runs an hour or so late.

If a run fails, open it in the Actions tab: the log says why (most often an LLM key or model that doesn't work - fix it under **Keys and models**).

## 8. Listen

- **Android app**: install it as described in [android-app/README.md](android-app/README.md). In its Settings, enter your dashboard address and password, and a second, read-only GitHub token so it can download the episodes: [new token](https://github.com/settings/personal-access-tokens/new), *Only select repositories* → your copy, *Contents: Read-only*.
- **Any podcast app** (public repositories only): add the feed address from step 7 as a podcast by URL. To be on Spotify, submit the feed at [podcasters.spotify.com](https://podcasters.spotify.com).

## 9. Optional extras

- **Firefox extension**: a toolbar button that adds the paper you're reading to your reading list and, for a paywalled paper you're logged in to, sends its full text so it can be narrated. Install it from this repository (a temporary add-on, or signed for free so it stays); see [firefox-extension/README.md](firefox-extension/README.md).
- **Phone bookmarklets**: the same from Firefox on Android, as two bookmarks; the dashboard's *Phone bookmarklets* page makes them for you. See [mobile/README.md](mobile/README.md).
- **Podcast name and description**: copy `config.example.json` to `config.json` and edit `podcast_title`, `podcast_author` and `podcast_description`.
- **Your own cover art**: replace `assets/cover.png` (square, at least 1400×1400 pixels).

## Without Render

The dashboard can also run on your own computer, as `neuronews serve` in a clone of your repository: it commits and pushes every change. See [docs/CONFIGURATION.md](docs/CONFIGURATION.md). Set the keys by hand in GitHub (table in step 5).
