"""The interest profile on the dashboard: its page (/profile), its JSON
(/api/profile, /api/profile/find) and its edits (POST /profile/<part>/<add|remove>).
web.py routes the requests here; the app uses the same endpoints."""
from __future__ import annotations

import html
from dataclasses import asdict, replace
from typing import Dict, List, Mapping, Optional, Tuple
from urllib.parse import quote

from . import openalex
from .interest_profile import (
    DEFAULT_DESCRIPTION, NEUROSCIENCE_EXAMPLE, OPENALEX_FIELDS, InterestProfile, Journal, KeyPaper, Researcher,
    clean_keywords, has_field_terms,
)
from .profile_lookup import find_journals, find_papers, find_researchers

FIND_KINDS = ("researcher", "journal", "paper")

# The field's word lists: (profile attribute, title, what it does, example).
FIELD_LISTS = [
    ("core_terms", "Core terms",
     "Words that mark a paper as squarely in your area - methods, techniques, topics. Each one in a title or abstract "
     "ranks a paper up; a paper with none of these and none of your keywords is ranked well down. Your keywords count as core terms too.",
     "e.g. magnetoencephalography"),
    ("broad_terms", "Broader field words",
     "Your field's general words: a small lift on their own, and never learned as a dislike from your ratings.",
     "e.g. brain"),
    ("off_topic_terms", "Off-topic words",
     "A paper mentioning one is ranked well down - other fields that share your vocabulary.",
     "e.g. oncology"),
    ("caution_terms", "Usually less relevant",
     "A small step down, unless the paper also has a core term - topics next to yours you rarely want.",
     "e.g. dementia"),
]
# Lists edited one chip at a time: POST /profile/<part>/add|remove with "keyword".
_LIST_PARTS = ["keywords"] + [name for name, *_ in FIELD_LISTS]


def profile_json(profile: InterestProfile) -> Dict[str, object]:
    return {
        "description": profile.description,
        "default_description": DEFAULT_DESCRIPTION,
        "keywords": profile.keywords,
        "researchers": [{**asdict(r), "key": r.key} for r in profile.researchers],
        "journals": [{**asdict(j), "key": j.key} for j in profile.journals],
        "papers": [{**asdict(p), "key": p.key} for p in profile.papers],
        "field_name": profile.field_name,
        "core_terms": profile.core_terms,
        "broad_terms": profile.broad_terms,
        "off_topic_terms": profile.off_topic_terms,
        "caution_terms": profile.caution_terms,
        "screening_notes": profile.screening_notes,
        "openalex_fields": profile.openalex_fields,
        "openalex_field_names": OPENALEX_FIELDS,
        "saved": profile.saved,
        # Whether OpenAlex (with its key) is searched too.
        "openalex": openalex.enabled(),
    }


def find_json(kind: str, query: str, affiliation: str = "") -> Dict[str, object]:
    candidates, note = find(kind, query, affiliation)
    return {"kind": kind, "candidates": candidates, "note": note}


def find(kind: str, query: str, affiliation: str = "") -> Tuple[List[Dict[str, object]], str]:
    """Candidates as plain dicts: {"researcher"|"journal"|"paper": {...}, plus details}."""
    if kind == "researcher":
        found, note = find_researchers(query, affiliation)
        return [{"researcher": asdict(c.researcher), "institutions": c.institutions, "paper_count": c.paper_count, "latest_paper": c.latest_paper, "counted_in": c.counted_in} for c in found], note
    if kind == "journal":
        found, note = find_journals(query)
        return [{"journal": asdict(c.journal), "publisher": c.publisher, "paper_count": c.paper_count} for c in found], note
    if kind == "paper":
        found, note = find_papers(query)
        return [{"paper": asdict(c.paper), "cited_by": c.cited_by} for c in found], note
    return [], f"Can't search for '{kind}'."


def apply_change(profile: InterestProfile, path: str, form: Mapping[str, str]) -> Tuple[Optional[InterestProfile], str]:
    """The profile after POST <path> with <form>, and what changed - or
    (None, why not)."""
    parts = path.strip("/").split("/")
    if len(parts) == 2 and parts[1] == "description":
        description = " ".join(str(form.get("description", "")).split())
        return replace(profile, description=description or DEFAULT_DESCRIPTION), "Description saved."
    if len(parts) == 2 and parts[1] == "field":
        # Name, screener notes and OpenAlex fields - saved together. The
        # fields come comma-separated: the page's ticked "openalex_field"
        # boxes (joined by web._read_form), or "openalex_fields".
        chosen = [f.strip() for f in f"{form.get('openalex_field', '')},{form.get('openalex_fields', '')}".split(",")]
        return replace(
            profile,
            field_name=" ".join(str(form.get("field_name", "")).split()),
            screening_notes=str(form.get("screening_notes", "")).strip().replace("\r\n", "\n"),
            openalex_fields=[f for f in OPENALEX_FIELDS if f in chosen],
        ), "Field saved."
    if len(parts) == 2 and parts[1] == "example":
        # Fills in what's empty from the neuroscience example; keeps the rest.
        filled = {name: value for name, value in NEUROSCIENCE_EXAMPLE.items() if not getattr(profile, name)}
        if not filled:
            return None, "Nothing to fill in - every field setting already has something."
        return replace(profile, **filled), "Filled in the neuroscience example - edit it to fit your research."
    if len(parts) != 3 or parts[2] not in ("add", "remove"):
        return None, "Unknown profile change."
    part, action = parts[1], parts[2]
    field_ = lambda name: str(form.get(name, "")).strip()
    if part in _LIST_PARTS:
        words = clean_keywords([field_("keyword")])
        current = getattr(profile, part)
        if not words:
            return None, "Type a word or phrase."
        if action == "add":
            return replace(profile, **{part: clean_keywords(current + words)}), f"Added {', '.join(words)}."
        return replace(profile, **{part: [k for k in current if k not in words]}), f"Removed {', '.join(words)}."
    entries = {"researchers": profile.researchers, "journals": profile.journals, "papers": profile.papers}.get(part)
    if entries is None:
        return None, "Unknown profile change."
    if action == "remove":
        key = field_("key").lower()
        kept = [entry for entry in entries if entry.key != key]
        if len(kept) == len(entries):
            return None, "That's not in your profile (any more)."
        removed = next(entry for entry in entries if entry.key == key)
        return replace(profile, **{part: kept}), f"Removed {getattr(removed, 'name', None) or removed.title}."
    if part == "researchers":
        entry = Researcher(
            name=field_("name"), affiliation=field_("affiliation"), orcid=field_("orcid"), url=field_("url"),
            given_names=field_("given_names"), family_name=field_("family_name"), openalex_id=field_("openalex_id"),
        )
        label = entry.name
    elif part == "journals":
        entry = Journal(title=field_("title"), issns=[issn.strip() for issn in field_("issns").split(",") if issn.strip()])
        label = entry.title
    else:
        entry = KeyPaper(
            title=field_("title"), doi=field_("doi"), url=field_("url"), europe_pmc_id=field_("europe_pmc_id"),
            authors=field_("authors"), year=field_("year"), venue=field_("venue"), openalex_id=field_("openalex_id"),
        )
        label = entry.title
    if not label:
        return None, "Nothing to add - search and pick one first."
    if any(existing.key == entry.key for existing in entries):
        return None, f"{label} is already in your profile."
    return replace(profile, **{part: entries + [entry]}), f"Added {label}."


def render_profile_page(
    profile: InterestProfile,
    styles: str,
    banner: str,
    search: Optional[Tuple[str, str, str]] = None,
    script: str = "",
) -> str:
    """search: (kind, query, affiliation) to show candidates for; script:
    the dashboard's (saving without reloading the page)."""
    found_html = {kind: "" for kind in FIND_KINDS}
    if search and search[0] in FIND_KINDS and search[1].strip():
        kind, query, affiliation = search
        candidates, note = find(kind, query, affiliation)
        found_html[kind] = _render_candidates(kind, candidates, note)
    sections = [
        _section(
            "In your own words",
            "What the paper screener is told about your research.",
            f"""<form method='post' action='/profile/description'>
              <textarea name='description' rows='4' style='width:100%' placeholder='e.g. I study how large-scale brain networks reorganise during learning, using MEG and hidden Markov models.'>{html.escape(profile.description)}</textarea>
              <p><button type='submit'>Save</button></p>
            </form>""",
        ),
        _section(
            "Keywords",
            f"What the arXiv{', OpenAlex' if openalex.enabled() else ''} and Europe PMC searches look for. Commas add several at once.",
            "<div class='chips'>" + "".join(_remove_chip("keywords", k, k) for k in profile.keywords) + "</div>"
            + _add_form("/profile/keywords/add", "<input name='keyword' placeholder='e.g. hidden markov model' required>", "Add"),
        ),
        _section(
            "Researchers",
            "Their new papers are fetched and ranked up - by ORCID iD or OpenAlex author where known, else by name and affiliation.",
            _list(
                [(r.key, r.name, ", ".join(x for x in (r.affiliation, _researcher_id(r)) if x), r.url) for r in profile.researchers],
                "researchers", "Nobody yet.",
            )
            + _find_form("researcher", "Name, ORCID iD, or a Google Scholar / university page link", search, with_affiliation=True)
            + found_html["researcher"],
        ),
        _section(
            "Journals",
            "Their new papers that match your keywords are fetched and ranked up.",
            _list([(j.key, j.title, "ISSN " + ", ".join(j.issns) if j.issns else "", "") for j in profile.journals], "journals", "None yet.")
            + _find_form("journal", "Journal name", search)
            + found_html["journal"],
        ),
        _section(
            "Key papers",
            "Papers that define your interests: newer papers citing them are fetched and ranked up, and the screener sees their titles.",
            _list(
                [(p.key, p.title, " · ".join(x for x in (p.authors, p.venue, p.year) if x) + ("" if p.europe_pmc_id or p.openalex_id else " · citations not tracked"), p.url) for p in profile.papers],
                "papers", "None yet.",
            )
            + _find_form("paper", "DOI, link, or title", search)
            + found_html["paper"],
        ),
        *_field_sections(profile),
    ]
    saved_note = "" if profile.saved else "<p class='hint'>Not saved yet: these are the defaults. Your first change saves it.</p>"
    return "\n".join([
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>",
        "<meta name='viewport' content='width=device-width, initial-scale=1'>",
        "<title>Research profile</title>", styles, _PROFILE_STYLES, "</head><body><div class='page'>",
        "<header class='hero'><div><p class='eyebrow'><a href='/'>← Dashboard</a></p><h1>Your research profile</h1>",
        "<p class='hint'>What Your Science Daily looks for when it picks papers. Changes apply from the next paper selection.</p>",
        saved_note, "</div></header>", banner, "<main class='grid'>", *sections, "</main></div>", script, "</body></html>",
    ])


def _field_sections(profile: InterestProfile) -> List[str]:
    """Your field: what the keyword ranking and the screener know about it."""
    example = (
        "" if has_field_terms(profile) else
        "<form method='post' action='/profile/example' class='example'><p class='hint'>Nothing here yet. To see what goes in, "
        "fill in the example Your Science Daily was built with (MEG/EEG neuroscience) - it only fills what's empty, and you can edit "
        "or remove all of it. <button class='ghost' type='submit'>Fill in the neuroscience example</button></p></form>"
    )
    boxes = "".join(
        f"<label class='check'><input type='checkbox' name='openalex_field' value='{fid}'"
        f"{' checked' if fid in profile.openalex_fields else ''}> {html.escape(name)}</label>"
        for fid, name in OPENALEX_FIELDS.items()
    )
    sections = [
        f"""<section class='panel wide' id='field'><div class='panel-head'><h2>Your field</h2>
          <p>What Your Science Daily knows about your field besides your keywords: how the first, keyword-based ranking weighs
          a paper before the LLM screens the shortlist. Set these once; they rarely need changing.</p></div>{example}
          <form method='post' action='/profile/field' class='field-form'>
            <label>Field, in a word or two
              <input name='field_name' value='{html.escape(profile.field_name)}' placeholder='e.g. neuroscience'>
              <span class='hint'>The podcast's description, and the search when you have no keywords.</span></label>
            <label>Notes for the screener
              <textarea name='screening_notes' rows='5' placeholder='e.g. - "decoding" meaning text decoding in machine learning'>{html.escape(profile.screening_notes)}</textarea>
              <span class='hint'>Told to the LLM that screens the shortlist: words the keyword search finds in the wrong
              sense, or kinds of papers to score low. One per line.</span></label>
            <fieldset><legend>OpenAlex fields</legend>
              <span class='hint'>OpenAlex's preprint search keeps to these. None ticked: every field (more off-topic
              preprints, which the ranking then has to drop).</span><div class='checks'>{boxes}</div></fieldset>
            <p><button type='submit'>Save</button></p>
          </form></section>"""
    ]
    for name, title, what, placeholder in FIELD_LISTS:
        sections.append(_section(
            title, what,
            "<div class='chips'>" + "".join(_remove_chip(name, k, k) for k in getattr(profile, name)) + "</div>"
            + _add_form(f"/profile/{name}/add", f"<input name='keyword' placeholder='{placeholder}' required>", "Add"),
        ))
    return sections


def _researcher_id(researcher: Researcher) -> str:
    if researcher.orcid:
        return f"ORCID {researcher.orcid}"
    return "OpenAlex author" if researcher.openalex_id else "no ORCID iD - matched by name"


def _section(title: str, subtitle: str, body: str) -> str:
    return f"""<section class='panel wide'><div class='panel-head'><h2>{title}</h2><p>{subtitle}</p></div>{body}</section>"""


def _add_form(action: str, fields: str, button: str) -> str:
    return f"<form class='quick-add' method='post' action='{action}'>{fields}<button type='submit'>{button}</button></form>"


def _remove_chip(part: str, key: str, label: str) -> str:
    return (
        f"<form class='chip' method='post' action='/profile/{part}/remove'>"
        f"<input type='hidden' name='{'keyword' if part in _LIST_PARTS else 'key'}' value='{html.escape(key)}'>"
        f"<span>{html.escape(label)}</span><button class='ghost' type='submit' title='Remove'>×</button></form>"
    )


def _list(rows: List[Tuple[str, str, str, str]], part: str, empty: str) -> str:
    if not rows:
        return f"<p class='empty'>{empty}</p>"
    items = []
    for key, title, detail, url in rows:
        link = f" <a href='{html.escape(url)}' target='_blank' rel='noopener'>↗</a>" if url else ""
        items.append(
            f"<div class='row profile-row'><div><strong>{html.escape(title)}</strong>{link}"
            f"<div class='subtle'>{html.escape(detail)}</div></div>"
            f"<form method='post' action='/profile/{part}/remove'><input type='hidden' name='key' value='{html.escape(key)}'>"
            f"<button class='ghost' type='submit'>Remove</button></form></div>"
        )
    return "<div class='rows'>" + "".join(items) + "</div>"


def _find_form(kind: str, placeholder: str, search, with_affiliation: bool = False) -> str:
    query = html.escape(search[1]) if search and search[0] == kind else ""
    affiliation = html.escape(search[2]) if search and search[0] == kind else ""
    extra = f"<input name='affiliation' placeholder='University (optional)' value='{affiliation}'>" if with_affiliation else ""
    return (
        f"<form class='quick-add find' method='get' action='/profile#{kind}'><input type='hidden' name='find' value='{kind}'>"
        f"<input name='q' placeholder='{placeholder}' value='{query}' required>{extra}<button class='ghost' type='submit'>Find</button></form>"
    )


def _render_candidates(kind: str, candidates: List[Dict[str, object]], note: str) -> str:
    note_html = f"<p class='hint'>{html.escape(note)}</p>" if note else ""
    if not candidates:
        return f"<div id='{kind}'>{note_html}</div>"
    part = {"researcher": "researchers", "journal": "journals", "paper": "papers"}[kind]
    rows = []
    for candidate in candidates:
        entry = candidate[kind]
        if kind == "researcher":
            title = entry["name"] + (
                f" · ORCID {entry['orcid']}" if entry["orcid"] else " · OpenAlex author" if entry["openalex_id"] else " · by name and affiliation"
            )
            details = [", ".join(candidate["institutions"][-3:]) or entry["affiliation"]]
            if candidate["paper_count"] is not None:
                details.append(f"{candidate['paper_count']} papers in {candidate['counted_in']}" + (f", latest: {candidate['latest_paper']}" if candidate["latest_paper"] else ""))
        elif kind == "journal":
            title = entry["title"]
            details = [candidate["publisher"], "ISSN " + ", ".join(entry["issns"])]
        else:
            title = entry["title"]
            details = [entry["authors"], entry["venue"], entry["year"], f"cited {candidate['cited_by']} times" if candidate["cited_by"] else ""]
        hidden = "".join(
            f"<input type='hidden' name='{name}' value='{html.escape(', '.join(value) if isinstance(value, list) else str(value))}'>"
            for name, value in entry.items()
        )
        rows.append(
            f"<div class='row profile-row'><div><strong>{html.escape(title)}</strong>"
            f"<div class='subtle'>{html.escape(' · '.join(d for d in details if d))}</div></div>"
            f"<form method='post' action='/profile/{part}/add'>{hidden}<button type='submit'>Add</button></form></div>"
        )
    return f"<div id='{kind}' class='rows candidates'>{note_html}{''.join(rows)}</div>"


def profile_redirect(status: str, message: str) -> str:
    return f"/profile?sync={status}&msg={quote(message)}"


_PROFILE_STYLES = """<style>
  .chips { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 12px; }
  .chip { display: inline-flex; align-items: center; gap: 4px; background: #efe7da; border-radius: 999px; padding: 2px 4px 2px 12px; }
  .chip button { padding: 2px 9px; background: transparent; }
  .profile-row { display: flex; justify-content: space-between; align-items: center; gap: 12px; padding: 10px 14px; }
  .find { margin-top: 12px; }
  .quick-add input:not([type=hidden]) { flex: 1; min-width: 0; }
  .panel-head h2 { white-space: nowrap; }
  .candidates { margin-top: 10px; }
  textarea { font: inherit; border: 1px solid var(--line); border-radius: 10px; padding: 9px 11px; }
  .field-form { display: grid; gap: 14px; }
  .field-form label { display: grid; gap: 4px; }
  .field-form fieldset { border: 1px solid var(--line); border-radius: 10px; padding: 10px 14px; }
  .checks { display: grid; grid-template-columns: repeat(auto-fill, minmax(230px, 1fr)); gap: 4px 14px; margin-top: 8px; }
  .field-form .check { display: flex; gap: 8px; align-items: center; }
  .example button { margin-left: 6px; }
</style>"""
