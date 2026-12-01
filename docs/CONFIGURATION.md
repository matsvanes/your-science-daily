# Configuration and running locally

Most people only need [SETUP.md](../SETUP.md): the dashboard sets everything below. This page is the reference.

## Where settings live

| What | Where | Set from |
|---|---|---|
| API keys | GitHub Actions secrets | Dashboard → *Keys and models*, or GitHub → Settings → Secrets and variables → Actions |
| LLM provider, model, voice model, contact email | GitHub Actions variables | the same |
| Research profile (description, keywords, researchers, journals, key papers) and your field (field name, core terms, broader field words, off-topic and less-relevant words, screener notes, OpenAlex fields) | `data/interest_profile.json` | Dashboard → *Your research profile* (the field part only there), or the app |
| Episode format, narrators, schedule, preprint share | `data/episode_settings.json` | Dashboard → *Episode format*, or the app |
| Reading list, ratings | `data/reading_list.json`, `data/feedback.json` | Dashboard, app, Firefox extension, bookmarklets |
| Podcast name, author, description | `config.json` (copy `config.example.json`) | By hand |
| Dashboard login, its GitHub access | Render environment | Render dashboard |

Files in `data/` are committed by the dashboard (it commits and pushes every change) and by the workflows; the runs read them from the repository.

## GitHub Actions secrets and variables

| Name | Kind | Default | What |
|---|---|---|---|
| `OPENAI_API_KEY` | secret | - | LLM key, any OpenAI-compatible provider. Required. |
| `OPENAI_BASE_URL` | variable | `https://api.openai.com/v1` | The provider's API address, e.g. `https://openrouter.ai/api/v1`. |
| `OPENAI_MODEL` | variable | `gpt-4o-mini` | Model id at that provider. |
| `NEURONEWS_FALLBACK_MODELS` | variable | on OpenRouter: two free Nemotron models | Comma-separated models tried in order when the main one fails. |
| `OPENALEX_API_KEY` | secret | - | Optional; adds OpenAlex (same-day preprints with full text, researchers by OpenAlex ID, citations of any key paper). |
| `NEURONEWS_TTS_API_KEY` | secret | the LLM key | Optional OpenAI-compatible text-to-speech, used only if Kokoro fails. |
| `NEURONEWS_TTS_BASE_URL` | variable | `https://api.openai.com/v1` | Its API address. |
| `OPENAI_TTS_MODEL` | variable | `gpt-4o-mini-tts` | Its model. |
| `NEURONEWS_PODCAST_EMAIL` | variable | - | Contact email in the feed (Spotify asks for one). |
| `NEURONEWS_PUBLIC_URL` | variable | `https://<owner>.github.io/<repo>` | Only for a custom Pages domain. |

## Render environment (the dashboard)

| Name | What |
|---|---|
| `GITHUB_REPO` | `owner/name` of your repository. |
| `GITHUB_TOKEN` | Fine-grained token for that repository: *Contents*, *Secrets* and *Variables*: Read and write. Contents is for saving `data/`; the other two for the *Keys and models* page. |
| `NEURONEWS_DASHBOARD_PASSWORD` | The dashboard's password (user name `neuronews`, or `NEURONEWS_DASHBOARD_USERNAME`). Keys can only be changed on a dashboard with a password. |
| `OPENALEX_API_KEY` | Optional, for the profile page's searches. |

## Schedules

`preview.yml` runs at 14:00 UTC and stages the next episode's papers; `daily.yml` runs at 02:17 UTC and makes the episode. Both run every day, check the schedule in `data/episode_settings.json` (every *n* days, weekends or not), and stop early on days without an episode. To change the times, edit the `cron:` lines.

`regenerate.yml` (manual) remakes one day's episode from its already-chosen papers - after changing voices, say.

## Voices

Kokoro voices are chosen per role on the dashboard (host; narrators 1 and 2 alternate the in-depth papers); a role left on *Rotate daily* picks from a pool, seeded by the date. The pools can be overridden with `NEURONEWS_KOKORO_FEMALE_VOICES` and `NEURONEWS_KOKORO_MALE_VOICES` (comma-separated codes from [Kokoro's VOICES.md](https://huggingface.co/hexgrad/Kokoro-82M/blob/main/VOICES.md)). The order of attempts: Kokoro, then the OpenAI-compatible voice if a key is set, then edge-tts.

## Running locally

Python 3.10-3.12.

```bash
python -m pip install -e .            # the dashboard and paper selection
python -m pip install -e ".[audio]"   # plus voices (Kokoro); needs ffmpeg and espeak-ng
export OPENAI_API_KEY=... OPENAI_BASE_URL=https://openrouter.ai/api/v1 OPENAI_MODEL=nvidia/nemotron-3.5-super-vl:free

neuronews preview      # choose papers and stage them as "tomorrow"
neuronews run          # make today's episode into out/<date>/
neuronews regenerate --date 2026-11-30
neuronews serve        # the dashboard on http://127.0.0.1:8765
```

`neuronews serve` started in a clone of your repository commits and pushes every change you make (and pulls before showing the page), just like the dashboard on Render. To try things without touching your repository, point it at copies: `NEURONEWS_DATA_DIR=/tmp/data NEURONEWS_OUTPUT_DIR=/tmp/out neuronews serve`.

Tests: `python -m unittest discover -s tests` (no network needed).

## How your field is used

The afternoon run ranks a few hundred candidates by keyword before the LLM screens the best ~80. That ranking (`relevance.py`) adds up, for each paper's title and abstract:

- your keywords (each match, and more in the title);
- **core terms** and your keywords: each one ranks a paper up; a paper with none of them is ranked well down (3 points);
- **broader field words**: a small lift (capped at 1 point without a core term);
- **off-topic words**: 2.2 points down each; **usually-less-relevant words**: about half a point each, unless a core term is there too;
- the researchers, journals and key papers you follow, your star ratings, and how new it is.

The screener gets your description, keywords, field name and **notes for the screener**. Core terms and broader field words are never learned as likes or dislikes from your ratings. **OpenAlex fields** limit OpenAlex's preprint search to those subject areas; without any, it searches every field. With no keywords, the field name is the search.

`NEUROSCIENCE_EXAMPLE` in `src/neuronews/interest_profile.py` is a complete example; the profile page can fill it in.

## Firefox extension and bookmarklets

See [firefox-extension/README.md](../firefox-extension/README.md) and [mobile/README.md](../mobile/README.md).

## Output

Each episode's folder `out/<date>/` holds `digest.json` (the papers and chapters), `transcript.txt`, `digest.md`, `shownotes.html` and `chapters.json`. The audio (`podcast.mp3`) is attached to a GitHub Release `episode-<date>`, not committed. `site/` (built by `neuronews publish-site`) is what GitHub Pages serves: `feed.xml`, show notes and the cover.
