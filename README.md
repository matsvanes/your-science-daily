# Your Science Daily

[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.24723223.svg)](https://doi.org/10.5281/zenodo.24723223)

A personal daily podcast of new research papers. Your Science Daily finds recent papers that match your research interests, reads their **full text** (open access, or text you add yourself - see [Access to papers](#access-to-papers-and-personal-use)), and turns the best ones into a narrated episode - question, methods, results and discussion, read by alternating voices - that is waiting for you every morning. It runs entirely on free services: GitHub Actions, free large language models (LLMs), and an open-weight text-to-speech model.

It was built for neuroscience (MEG/EEG), but nothing in it is tied to a field: your field is part of your interest profile, set on the dashboard - from what the searches look for to which words the ranking counts as on- or off-topic.

- **Set up your own:** [SETUP.md](SETUP.md) - about 30 minutes, no programming.
- **Every setting and the command line:** [docs/CONFIGURATION.md](docs/CONFIGURATION.md).
- **The Android app:** the APK is attached to each [release](../../releases); building it and installing it are in [android-app/README.md](android-app/README.md).
- **The Firefox extension and phone bookmarklets:** [firefox-extension/README.md](firefox-extension/README.md), [mobile/README.md](mobile/README.md).

## What you get

- **A daily episode** (or every few days, weekdays only if you like): an MP3 with chapters, a transcript, show notes with links to the papers, and an RSS feed published on GitHub Pages.
- **A web dashboard**: your reading list, your research interest profile, the episode format, and the API keys - from any browser.
- **An Android app**: listen (episodes download automatically, with skip and speed controls), curate the reading list, edit your profile and settings.
- **Capture tools**: a [Firefox extension](firefox-extension/README.md) and [phone bookmarklets](mobile/README.md) that add the paper you're reading to the reading list - and, for paywalled papers you can read through your institution, send its full text so it can be narrated.

## How it works

```
afternoon run                     reading list                  overnight run
fetch -> rank -> LLM screen  -->  "tomorrow" items  -->  LLM writes script -> Kokoro reads it
(full text only)                  ^                       -> MP3, RSS feed, show notes
                                  you review, add, remove
                                  (dashboard or app)
```

1. **Finding papers.** Each afternoon the preview run searches arXiv, Europe PMC (open-access journal papers and preprints) and, with a free key, OpenAlex (preprints from bioRxiv, medRxiv, PsyArXiv and others on the day they're posted). It also follows your profile: new papers by researchers you follow, in journals you follow, or citing your key papers.
2. **Choosing.** Candidates are ranked by your keywords, your field's word lists (core terms, off-topic words...), the researchers, journals and papers you follow, and your past star ratings, then an LLM screens the shortlist for genuine relevance to your research as you describe it. You can cap the share of preprints. The winners are staged in your reading list as "tomorrow", each with the reason it was picked, for you to review.
3. **Full text only.** A paper is only narrated from its full text, never its abstract: arXiv's HTML version, PubMed Central's XML (via Europe PMC), OpenAlex's parse of the PDF, or text you captured yourself. Papers without full text are left out; on a thin day the episode is shorter rather than padded.
4. **Writing and reading.** Overnight, the LLM writes each paper's segment from its full text (in-depth papers get a few minutes each, quick mentions a few sentences), naming the first and corresponding authors. Kokoro reads it with up to three voices.
5. **Learning.** Rate episodes' papers and reading-list items; similar papers move up or down in later selections.

If the LLM fails, no episode is published - there is no template fallback.

## Services and models

Everything is free to use at this scale; only the LLM and OpenAlex need a (free) key.

| What | Used for | Key | Notes |
|---|---|---|---|
| [GitHub Actions](https://docs.github.com/actions) and [Pages](https://pages.github.com) | Runs the pipeline; hosts the feed | - | Free for public repositories; private ones get 2,000 Actions minutes a month - an episode takes about 25. |
| [Render](https://render.com) (free web service) | Hosts the dashboard | - | Sleeps when idle and takes up to a minute to wake. Optional - see SETUP.md. |
| LLM: [OpenRouter](https://openrouter.ai) free models (default), [Groq](https://groq.com), [Google Gemini](https://ai.google.dev), [OpenAI](https://platform.openai.com) or any OpenAI-compatible API | Writes the script; screens papers | Yes | Default model `nvidia/nemotron-3.5-super-vl:free`; backups are tried automatically. |
| [Kokoro-82M](https://huggingface.co/hexgrad/Kokoro-82M) (Apache 2.0) | Voices | - | Runs in the Actions job, on CPU. [edge-tts](https://github.com/rany2/edge-tts) is the fallback; a paid OpenAI-compatible voice is optional. |
| [arXiv API](https://info.arxiv.org/help/api/) | Preprints and their full text | - | |
| [Europe PMC REST API](https://europepmc.org/RestfulWebService) | Open-access papers, preprints, full text (JATS XML), citations | - | |
| [OpenAlex](https://openalex.org) | Same-day preprints with full text; researchers and citations | Yes (free) | Optional. $1 of requests a day for free; a day uses a few cents. |
| [ORCID public API](https://info.orcid.org/documentation/features/public-api/), [Crossref](https://www.crossref.org/documentation/retrieve-metadata/rest-api/) | Finding researchers and journals for your profile | - | |

## Access to papers and personal use

**It doesn't give you access to papers.** Your Science Daily only narrates a paper from its full text, and it fetches that text only where it's openly available: arXiv, the open-access papers in PubMed Central (via Europe PMC), and preprints in OpenAlex. A paper behind a paywall is left out unless you can read it yourself - through your institution's subscription, say - and add its text by hand with the [Firefox extension](firefox-extension/README.md), the [phone bookmarklets](mobile/README.md), or by sharing its PDF to the Android app. In fields where most new papers are paywalled, expect shorter episodes, or plan to add papers yourself.

**It's meant for personal use.** An episode is a summary of other people's papers, written from their full text, for you to listen to. Before you do more than that, check the licence of each paper and the terms of each publisher and website you take text from:

- Open access doesn't always mean free to reuse. CC BY allows sharing with credit; CC BY-NC rules out commercial use; some free-to-read papers come with no reuse licence at all.
- Publishers' subscription terms often forbid redistributing their content, and some restrict text mining or passing text to third-party services. That includes the LLM provider your episodes are written with.
- In a public repository, the text you capture (in `data/reading_list.json`), the scripts and the episodes are public too. If you capture text from paywalled papers, keep your repository private and your episodes to yourself.

The software is licensed for any use (see [Licence and citation](#licence-and-citation)); the papers it reads are not covered by that licence. Making sure your use of them is allowed is up to you.

## Privacy

Your reading list, ratings, profile and settings are JSON files in `data/`, committed to your repository so the GitHub Actions runs can read them - in a public repository, they're public. API keys are never stored in the repository: they're GitHub Actions secrets, encrypted by GitHub, and the dashboard can set them but not read them.

## Limitations

- **Open access only, unless you add it.** Paywalled papers need your own access and their text added by you (Firefox extension, bookmarklets, or sharing the PDF to the app) - see [Access to papers](#access-to-papers-and-personal-use).
- **Your field needs describing.** The first, keyword-based ranking is only as good as your profile's keywords and field word lists; a new profile starts empty. The profile page can fill in the neuroscience example it was built with, to show what goes where.
- **Free LLMs change.** Free models come and go; when the configured one disappears, backups take over, and the dashboard's *Keys and models* page lets you switch.
- **Private repositories and podcast apps.** Episode audio is attached to GitHub Releases. In a private repository those need a token to download, so podcast apps can't play them - use the Android app, which has one.

## Repository layout

| Path | What |
|---|---|
| `src/neuronews/` | The pipeline and the dashboard (Python, standard library plus a few packages) |
| `.github/workflows/` | `preview.yml` (choose papers), `daily.yml` (make and publish the episode), `regenerate.yml` (remake one) |
| `data/` | Your reading list, ratings, profile and settings |
| `out/` | Each episode's transcript, digest and show notes (audio is in Releases) |
| `android-app/` | The Android app (Kotlin Multiplatform, Jetpack Compose) |
| `firefox-extension/`, `mobile/` | Capture tools: the [Firefox extension](firefox-extension/README.md), [phone bookmarklets](mobile/README.md) |
| `tests/` | `python -m unittest discover -s tests` |

## Licence and citation

Your Science Daily is open source under the [Apache License 2.0](LICENSE): you may use, change and share it, commercially too, as long as you keep the licence and copyright notices ([NOTICE](NOTICE)) and mark what you changed.

If you use it in your work, please cite it:

> van Es, M. W. J. *Your Science Daily: a personal daily podcast of new research papers* [Software]. Zenodo. https://doi.org/10.5281/zenodo.24723223

That DOI covers all versions; each release has its own on [Zenodo](https://doi.org/10.5281/zenodo.24723223) (1.0.0: [10.5281/zenodo.24723224](https://doi.org/10.5281/zenodo.24723224)). [CITATION.cff](CITATION.cff) has the details - GitHub shows them under **Cite this repository**.
