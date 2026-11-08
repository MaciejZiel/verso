"""Spell check language of a document: a small language detector, the Markdown front matter `lang:` key
and matching a language to an installed dictionary. Pure functions, except installed_dictionaries()."""

import functools
import re

from . import md

SAMPLE_CHARS = 20_000  # enough text to tell the language; longer documents are not read further
MIN_WORDS = 8  # shorter texts are too easy to misjudge
MIN_SCORE = 3.0  # weighted stop words (and letters) the winner needs
MIN_LEAD = 2.0  # the winner must score this many times the runner-up

# Frequent short words. A word found in several languages counts for each of them less (see _WEIGHTS).
STOPWORDS = {
    "en": "the of and to in is that it was for on are with as be at by this from have or not but what all were "
          "when we there can an your which their if do will each about how up out them then she many some so these "
          "would has more her two like him see been who its now than my could people into did over just you he they i",
    "pl": "i w nie na się z że do to jest jak o co ale po tak za od go już jego jej przez tylko może są dla czy "
          "był była było być mnie ten ta tym tego które który która gdy jako bardzo także oraz jednak można jeszcze "
          "przy pod nad bez kiedy więc lub też nas was ich wszystko",
    "de": "der die und in den von zu das mit sich des auf für ist im dem nicht ein eine als auch es an werden aus "
          "er hat dass sie nach wird bei einer um am sind noch wie einem über einen so zum war haben nur oder aber "
          "vor zur bis mehr durch man sein wurde sei ich wir",
    "fr": "le la les de des du et en un une est que qui dans pour pas sur au plus par ne se ce il elle sont avec "
          "son sa ses mais ou nous vous ils leur cette aux été être fait comme tout bien je on très y lui même",
    "es": "el la los las de del y en un una es que se no por con para su al lo como más pero sus le ya o fue "
          "este ha sí porque esta son entre cuando muy sin sobre también me hasta hay donde quien desde todo nos "
          "durante uno ni contra ese eso",
    "it": "il lo la i gli le di e che è un una per in non con del della dei delle si da al alla sono come ma "
          "più anche nel nella se questo questa ha ci ne sul sulla tra fra o mi ti era essere molto tutto quando",
    "pt": "o a os as de do da dos das e que em um uma é para com não no na por mais se como mas ao ele ela "
          "seu sua ou quando muito nos já eu também só pelo pela até isso está são foi ser tem há",
    "nl": "de het een en van in is dat op te zijn voor met die niet aan er om ook als bij maar of uit door "
          "naar dan wat nog wel ze worden hij werd kan zo al deze dit was hebben heeft wordt geen ik je we",
    "cs": "a v se na je že to s z do o i k jako pro ale by jsou byl bylo byla jeho její ve si už jen tak "
          "které který která když nebo také aby jsem jsme podle při ze od po až být tento této mezi",
    "ru": "и в не на что я с он как а то это по к но она так его из за же от все у бы был было была мы "
          "вы они только её ее если или уже для когда даже нет есть быть этого этот при чтобы",
    "uk": "і в не на що я з він як а то це по до але вона так його із за же від все у б був було була ми "
          "ви вони тільки її якщо або вже для коли навіть немає є бути цього цей при щоб та й",
}
# Letters that point to one language (a weak hint next to the words).
LETTERS = {
    "pl": "ąęłńśźż", "cs": "ěřů", "de": "ßä", "pt": "ãõ", "es": "ñ¿¡", "fr": "œ", "uk": "іїєґ", "ru": "ыэъё",
}
LETTER_WEIGHT = 0.25

_WORDS = {lang: set(words.split()) for lang, words in STOPWORDS.items()}
_SHARED = {}
for _words in _WORDS.values():
    for _word in _words:
        _SHARED[_word] = _SHARED.get(_word, 0) + 1
_WEIGHTS = {lang: {word: 1 / _SHARED[word] for word in words} for lang, words in _WORDS.items()}
_TOKEN = re.compile(r"[^\W\d_]+")
_URL = re.compile(r"\w+://\S+|\S+@\S+\.\w+")
_FRONT_LANG = re.compile(r"^(?:lang|language)[ \t]*:[ \t]*[\"']?([A-Za-z]{2,3}(?:[-_][A-Za-z0-9]{2,8})*)[\"']?[ \t]*(?:#.*)?$", re.M)
# Region used when a language has several dictionaries and none matches its own name (pl → pl_PL).
_MAIN_REGION = {"en": "US", "pt": "PT", "cs": "CZ", "uk": "UA", "sv": "SE", "da": "DK", "el": "GR", "nb": "NO", "ca": "ES"}


def language_scores(text):
    """{language: score} for the languages that score at all; text is read up to SAMPLE_CHARS."""
    sample = _URL.sub(" ", text[:SAMPLE_CHARS]).lower()
    scores = {}
    for word in _TOKEN.findall(sample):
        for lang, weights in _WEIGHTS.items():
            weight = weights.get(word)
            if weight:
                scores[lang] = scores.get(lang, 0) + weight
    for lang, letters in LETTERS.items():
        hits = sum(sample.count(letter) for letter in letters)
        if hits:
            scores[lang] = scores.get(lang, 0) + LETTER_WEIGHT * hits
    return scores


def detect_language(text):
    """ISO 639-1 code of the text's language ('pl', 'en', …), or None unless the text clearly is in one of STOPWORDS."""
    if len(_TOKEN.findall(_URL.sub(" ", text[:SAMPLE_CHARS]))) < MIN_WORDS:
        return None
    ranked = sorted(language_scores(text).items(), key=lambda item: item[1], reverse=True)
    if not ranked or ranked[0][1] < MIN_SCORE:
        return None
    if len(ranked) > 1 and ranked[0][1] < MIN_LEAD * ranked[1][1]:
        return None
    return ranked[0][0]


def front_matter_language(text):
    """The `lang:` or `language:` value of Markdown front matter ('de', 'en-GB'), or None."""
    front = md._split_front_matter(text[:SAMPLE_CHARS])[0]
    match = _FRONT_LANG.search(front) if front else None
    return match.group(1) if match else None


def _split_code(code):
    """'en-GB' or 'en_GB-ise' → ('en', 'GB'); the dictionary variant after '-' is left out."""
    parts = re.split(r"[-_]", code)
    region = parts[1] if len(parts) > 1 and (len(parts[1]) == 2 or parts[1].isdigit()) else ""
    return parts[0].lower(), region.upper()


def main_dictionaries(codes):
    """Installed dictionary codes without variants of a listed dictionary ('en_GB-ise' when en_GB is there)."""
    available = set(codes)
    return [code for code in codes if "-" not in code or code.split("-")[0] not in available]


def match_dictionary(language, codes):
    """The installed dictionary code (from codes) for a language tag such as 'pl', 'en-GB' or 'pt_BR'; None if none fits."""
    if not language:
        return None
    language = language.strip()
    codes = list(codes)
    normalized = language.replace("-", "_")
    for code in codes:
        if code.replace("-", "_").lower() == normalized.lower():
            return code
    base, region = _split_code(language)
    same = [code for code in main_dictionaries(codes) if _split_code(code)[0] == base]
    if not same:
        return None
    for wanted in (region, "", base.upper(), _MAIN_REGION.get(base, "")):
        fits = [code for code in same if (code == base if not wanted else _split_code(code)[1] == wanted)]
        if fits:
            return next((code for code in fits if "-" not in code), fits[0])  # a variant only when it is all there is
    plain = [code for code in same if "-" not in code]
    return sorted(plain or same, key=lambda code: (len(code), code))[0]


@functools.cache
def installed_dictionaries():
    """[(code, name)] of the system's dictionaries, as libspelling lists them (asked once: Enchant is slow to start)."""
    from gi.repository import Spelling

    return [(language.get_code(), language.get_name()) for language in Spelling.Provider.get_default().list_languages()]


@functools.cache
def default_dictionary():
    """The dictionary libspelling picks for the user's locale."""
    from gi.repository import Spelling

    return Spelling.Provider.get_default().get_default_code()
