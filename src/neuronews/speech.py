"""Text as it should be spoken, applied just before synthesis (the written
transcript keeps the original). Based on what Kokoro's phonemizer actually
does with scientific text (checked Oct 2026): "MEG" came out as the name
"Meg", "SNR" as "senior" (British voices), "ms" as "em-es", "Hz" as
"aitch-zee", "mm" as a bare "m", "~" as "tilde", "e.g." as "ee-gee", and "<"
not at all. Acronyms it already spelled out (EEG, fMRI, ADHD) are unchanged
by spelling them out here too.
"""
from __future__ import annotations

import re

# Units, only right after a number: "50 ms", "250Hz", "2.5 dB".
_UNITS = {
    "ms": ("millisecond", "milliseconds"),
    "msec": ("millisecond", "milliseconds"),
    "s": ("second", "seconds"),
    "sec": ("second", "seconds"),
    "min": ("minute", "minutes"),
    "Hz": ("hertz", "hertz"),
    "kHz": ("kilohertz", "kilohertz"),
    "MHz": ("megahertz", "megahertz"),
    "dB": ("decibel", "decibels"),
    "nm": ("nanometer", "nanometers"),
    "µm": ("micrometer", "micrometers"),
    "μm": ("micrometer", "micrometers"),
    "mm": ("millimeter", "millimeters"),
    "cm": ("centimeter", "centimeters"),
    "µV": ("microvolt", "microvolts"),
    "μV": ("microvolt", "microvolts"),
    "mV": ("millivolt", "millivolts"),
    "fT": ("femtotesla", "femtotesla"),
    "T": ("tesla", "tesla"),
    "mg": ("milligram", "milligrams"),
    "kg": ("kilogram", "kilograms"),
    "ml": ("milliliter", "milliliters"),
    "mL": ("milliliter", "milliliters"),
}
_UNIT_RE = re.compile(r"(?<![\w.])(\d+(?:[.,]\d+)?)\s?(" + "|".join(sorted(map(re.escape, _UNITS), key=len, reverse=True)) + r")(?![\w])")

_PHRASES = [
    (re.compile(r"\be\.\s?g\.,?", re.IGNORECASE), "for example,"),
    (re.compile(r"\bi\.\s?e\.,?", re.IGNORECASE), "that is,"),
    (re.compile(r"\bet al\.?(?=[\s,;:)]|$)"), "and colleagues"),
    (re.compile(r"\bcf\.", re.IGNORECASE), "compare"),
    (re.compile(r"\bapprox\.", re.IGNORECASE), "approximately"),
    (re.compile(r"\bFigs?\.\s?(?=\d)"), "Figure "),
    (re.compile(r"(\d)\s?%\s?CIs?\b"), r"\1 percent confidence interval"),
]
_SYMBOLS = [
    ("≤", " at most "), ("≥", " at least "), ("<", " less than "), (">", " greater than "),
    ("±", " plus or minus "), ("≈", " about "), ("~", " about "), ("→", " to "), ("×", " by "),
]

# All-caps words said as words, not letters.
_SAID_AS_WORDS = {
    "BOLD", "PET", "SPECT", "NASA", "COVID", "LASSO", "BIDS", "MATLAB", "SARS", "AIDS", "NATO", "UNESCO",
    "FAIR", "LIDAR", "RADAR", "LED", "CAT", "OK", "A", "I",
}
# "MEG", "hpMEG", "SNR", "fMRI": optional lowercase prefix, then 2+ capitals.
_ACRONYM_RE = re.compile(r"\b([a-z]{0,3})([A-Z]{2,6})([a-z]?)\b")
_ROMAN_RE = re.compile(r"^[IVXLC]+$")


def spoken(text: str) -> str:
    for pattern, replacement in _PHRASES:
        text = pattern.sub(replacement, text)
    text = _UNIT_RE.sub(_unit, text)
    for symbol, words in _SYMBOLS:
        text = text.replace(symbol, words)
    text = _ACRONYM_RE.sub(_spell, text)
    return re.sub(r"[ \t]{2,}", " ", text).strip()


def _unit(match: re.Match) -> str:
    number, unit = match.group(1), match.group(2)
    singular, plural = _UNITS[unit]
    return f"{number} {singular if number == '1' else plural}"


def _spell(match: re.Match) -> str:
    prefix, capitals, suffix = match.groups()
    if capitals in _SAID_AS_WORDS or _ROMAN_RE.match(capitals) or (prefix and len(prefix) > 2):
        return match.group(0)
    # "MEGs" (a plural) keeps its s; any other lowercase tail means a word.
    if suffix and suffix != "s":
        return match.group(0)
    letters = " ".join(prefix.upper() + capitals) if prefix else " ".join(capitals)
    return letters + ("s" if suffix else "")
