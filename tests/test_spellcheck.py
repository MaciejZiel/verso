import pytest

from verso.spellcheck import detect_language, front_matter_language, main_dictionaries, match_dictionary

SAMPLES = {
    "en": "The weather was cold, so we stayed at home and read books. It is the best way to spend a long winter evening "
          "when there is nothing else to do and the roads are covered with snow.",
    "pl": "Pogoda była zimna, więc zostaliśmy w domu i czytaliśmy książki. To jest najlepszy sposób na długi zimowy "
          "wieczór, kiedy nie ma nic innego do roboty, a drogi są zasypane śniegiem.",
    "de": "Das Wetter war kalt, also sind wir zu Hause geblieben und haben Bücher gelesen. Es ist die beste Art, einen "
          "langen Winterabend zu verbringen, wenn man nichts anderes zu tun hat und die Straßen verschneit sind.",
    "fr": "Il faisait froid, alors nous sommes restés à la maison pour lire des livres. C'est la meilleure façon de passer "
          "une longue soirée d'hiver quand il n'y a rien d'autre à faire et que les routes sont couvertes de neige.",
    "es": "Hacía frío, así que nos quedamos en casa y leímos libros. Es la mejor manera de pasar una larga noche de "
          "invierno cuando no hay nada más que hacer y las carreteras están cubiertas de nieve.",
    "it": "Faceva freddo, quindi siamo rimasti a casa e abbiamo letto dei libri. È il modo migliore per passare una lunga "
          "sera d'inverno quando non c'è nient'altro da fare e le strade sono coperte di neve.",
    "pt": "O tempo estava frio, então ficamos em casa e lemos livros. É a melhor maneira de passar uma longa noite de "
          "inverno quando não há mais nada para fazer e as estradas estão cobertas de neve.",
    "nl": "Het weer was koud, dus we zijn thuis gebleven en hebben boeken gelezen. Het is de beste manier om een lange "
          "winteravond door te brengen als er niets anders te doen is en de wegen met sneeuw bedekt zijn.",
    "cs": "Počasí bylo chladné, a tak jsme zůstali doma a četli knihy. Je to nejlepší způsob, jak strávit dlouhý zimní "
          "večer, když není nic jiného na práci a silnice jsou pokryté sněhem.",
    "ru": "Погода была холодной, поэтому мы остались дома и читали книги. Это лучший способ провести долгий зимний вечер, "
          "когда больше нечего делать и дороги покрыты снегом.",
    "uk": "Погода була холодною, тому ми залишилися вдома і читали книжки. Це найкращий спосіб провести довгий зимовий "
          "вечір, коли більше нічого робити, а дороги вкриті снігом.",
}


@pytest.mark.parametrize("lang", sorted(SAMPLES))
def test_detects_language(lang):
    assert detect_language(SAMPLES[lang]) == lang


@pytest.mark.parametrize("text", [
    "",
    "Hello world",  # too short to tell
    "def main():\n    return 42\n" * 5,  # code: no stop words
    "1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12",
    "https://example.com/a/b/c the of and https://example.org/x/y/z",
])
def test_unsure_gives_none(text):
    assert detect_language(text) is None


def test_mixed_text_is_not_confident():
    assert detect_language(SAMPLES["en"] + " " + SAMPLES["de"]) is None


def test_mostly_one_language_wins():
    assert detect_language(SAMPLES["pl"] * 3 + " Hello, see the README file.") == "pl"


@pytest.mark.parametrize("text, expected", [
    ("---\ntitle: X\nlang: de\n---\nText", "de"),
    ("---\nlanguage: \"en-GB\"\n---\n", "en-GB"),
    ("---\r\nlang: 'pt_BR'  # Brazil\r\n---\r\n", "pt_BR"),
    ("---\ntitle: lang: pl\n---\n", None),
    ("lang: pl\n", None),  # not in front matter
    ("---\nlang: pl\n", None),  # never closed
    ("# Title\n\n---\nlang: pl\n---\n", None),
    ("---\nlang: 12\n---\n", None),
])
def test_front_matter_language(text, expected):
    assert front_matter_language(text) == expected


INSTALLED = ["en", "en-variant_0", "en_AU", "en_GB", "en_GB-ise", "en_US", "en_US-w_accents", "pl_PL", "de_AT", "de_DE",
             "pt_BR", "pt_PT"]


@pytest.mark.parametrize("language, expected", [
    ("pl", "pl_PL"),
    ("pl-PL", "pl_PL"),
    ("en", "en"),
    ("en-GB", "en_GB"),
    ("en_gb", "en_GB"),
    ("en-NZ", "en"),
    ("de", "de_DE"),
    ("de-CH", "de_DE"),
    ("pt", "pt_PT"),
    ("pt-BR", "pt_BR"),
    ("en_GB-ise", "en_GB-ise"),
    ("fr", None),
    ("", None),
    (None, None),
])
def test_match_dictionary(language, expected):
    assert match_dictionary(language, INSTALLED) == expected


def test_match_dictionary_without_generic_english():
    assert match_dictionary("en", ["en_AU", "en_GB", "en_US"]) == "en_US"
    assert match_dictionary("en", ["en_GB"]) == "en_GB"


def test_main_dictionaries_hide_variants():
    assert main_dictionaries(INSTALLED) == ["en", "en_AU", "en_GB", "en_US", "pl_PL", "de_AT", "de_DE", "pt_BR", "pt_PT"]
    assert main_dictionaries(["de_DE-frami"]) == ["de_DE-frami"]


def test_match_dictionary_takes_a_variant_when_it_is_all_there_is():
    assert match_dictionary("en-GB", ["en_GB-ise", "en_US"]) == "en_GB-ise"
    assert match_dictionary("de", ["de_DE-frami"]) == "de_DE-frami"
