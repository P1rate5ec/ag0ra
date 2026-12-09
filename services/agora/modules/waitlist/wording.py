"""Words the waitlist shows or sends: the fields of research, the consent wording (versioned) and the e-mail.

CONSENT is append-only: a stored `consent_version` must always resolve to the exact words the person agreed to.
To change the wording, add a new version and point CURRENT_CONSENT at it; never edit or delete an old one.
Copy rules (docs/RELEASE.md, owner): no age, no engine names, no claims that matching is proven or AI-powered,
no launch date, no numbers or endorsements.
"""
from __future__ import annotations

LANGS = ("en", "fr")

# Broad fields of research (key -> label per language). "other" takes a short free text.
FIELDS: dict[str, dict[str, str]] = {
    "agriculture_biology": {"en": "Agricultural and biological sciences", "fr": "Sciences agricoles et biologiques"},
    "arts_humanities": {"en": "Arts and humanities", "fr": "Arts et sciences humaines"},
    "biochemistry_genetics": {"en": "Biochemistry, genetics and molecular biology",
                              "fr": "Biochimie, génétique et biologie moléculaire"},
    "business": {"en": "Business, management and accounting", "fr": "Gestion, administration et comptabilité"},
    "chemistry": {"en": "Chemistry and chemical engineering", "fr": "Chimie et génie chimique"},
    "computer_science": {"en": "Computer science", "fr": "Informatique"},
    "earth_environment": {"en": "Earth, planetary and environmental sciences",
                          "fr": "Sciences de la Terre, des planètes et de l’environnement"},
    "economics": {"en": "Economics and finance", "fr": "Économie et finance"},
    "engineering": {"en": "Engineering", "fr": "Génie et ingénierie"},
    "health_medicine": {"en": "Medicine and health sciences", "fr": "Médecine et sciences de la santé"},
    "materials_science": {"en": "Materials science", "fr": "Science des matériaux"},
    "mathematics": {"en": "Mathematics and statistics", "fr": "Mathématiques et statistique"},
    "neuroscience": {"en": "Neuroscience", "fr": "Neurosciences"},
    "physics_astronomy": {"en": "Physics and astronomy", "fr": "Physique et astronomie"},
    "psychology": {"en": "Psychology", "fr": "Psychologie"},
    "social_sciences": {"en": "Social sciences", "fr": "Sciences sociales"},
    "other": {"en": "Another field", "fr": "Un autre domaine"},
}
FIELD_OTHER_MAX = 60

# {sender} is replaced by the sender identity (legal name, postal address) at the time of consent.
CONSENT: dict[str, dict[str, str]] = {
    "waitlist-2026-12-09": {
        "en": ("Yes, {sender} may e-mail me at this address about Agora: one message to confirm it, then news about "
               "Agora opening and an invitation to join. I can unsubscribe at any time with the link in every e-mail."),
        "fr": ("Oui, {sender} peut m’écrire à cette adresse au sujet d’Agora : un message pour la confirmer, puis des "
               "nouvelles de l’ouverture d’Agora et une invitation à le rejoindre. Je peux me désabonner en tout "
               "temps avec le lien présent dans chaque courriel."),
    },
}
CURRENT_CONSENT = "waitlist-2026-12-09"
UNSET_SENDER = {"en": "Agora (sender details not set: development only)",
                "fr": "Agora (expéditeur non configuré : développement seulement)"}


def consent_text(version: str, lang: str, sender: str) -> str:
    return CONSENT[version][lang if lang in LANGS else "en"].replace("{sender}", sender)


SUBJECT = {"en": "Confirm your place on the Agora waitlist", "fr": "Confirmez votre place sur la liste d’attente d’Agora"}

BODY = {
    "en": """Hello,

Someone, hopefully you, asked to join the Agora waitlist with this address.

To confirm, open this link within {days} days:
{confirm_url}

If you do nothing, we delete this address after {days} days and will not write again.
If this was not you, or you changed your mind, remove this address now:
{unsubscribe_url}

What you agreed to: {consent}

--
Agora: アイデアの自由市場 (the free market of ideas)
Sent by {sender_name}, {sender_address}
Questions: {contact}
""",
    "fr": """Bonjour,

Quelqu’un, vous sans doute, a demandé à rejoindre la liste d’attente d’Agora avec cette adresse.

Pour confirmer, ouvrez ce lien d’ici {days} jours :
{confirm_url}

Sans réponse de votre part, nous supprimons cette adresse après {days} jours et ne vous écrirons plus.
Si ce n’était pas vous, ou si vous avez changé d’avis, retirez cette adresse maintenant :
{unsubscribe_url}

Ce que vous avez accepté : {consent}

--
Agora : アイデアの自由市場 (le libre marché des idées)
Envoyé par {sender_name}, {sender_address}
Questions : {contact}
""",
}
