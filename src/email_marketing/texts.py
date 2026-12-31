"""Texts that subscribers see, outside of the mails that the shop writes itself."""

from __future__ import annotations

TEXTS: dict[str, dict[str, str]] = {
    "en": {
        "reason": "You receive this mail because you signed up for our news.",
        "unsubscribe": "Unsubscribe",
        "preferences": "Preferences",
        "confirm_subject": "Please confirm your signup",
        "confirm_heading": "One more click",
        "confirm_text": "You would like to receive news from {shop}. Please confirm that this is your address.",
        "confirm_button": "Confirm signup",
        "confirm_ignore": "You did not sign up? Then simply ignore this mail. You will not hear from us again.",
        "confirm_page": "Do you want to receive news from {shop}?",
        "confirmed": "Thank you, your signup is confirmed.",
        "link_invalid": "This link is not valid any more.",
        "link_invalid_help": "It may be incomplete or too old. Please use the link from the newest mail.",
        "unsubscribe_page": "Do you no longer want to receive news from {shop}?",
        "unsubscribe_button": "Unsubscribe",
        "unsubscribed": "You are unsubscribed.",
        "unsubscribed_help": "You will not receive any more advertising from us. Mails about your orders still arrive.",
        "preferences_page": "Your preferences",
        "first_name": "First name",
        "language": "Language",
        "save": "Save",
        "saved": "Saved.",
        "email": "Mail address",
        "signup": "Sign up",
        "signup_page": "News from {shop}",
        "signup_consent": "Yes, I would like to receive news and offers from {shop} by mail. "
        "To improve them, {shop} analyses which links I click. I can withdraw my consent at any time.",
        "signup_done": "Almost done! Please confirm your signup in the mail that we just sent you.",
        "signup_invalid": "Please check your mail address.",
        "signup_consent_missing": "Please agree first.",
        "signup_later": "That did not work. Please try again later.",
        "privacy": "Privacy policy",
        "close": "Close",
    },
    "de": {
        "reason": "Du bekommst diese E-Mail, weil du dich für unsere Neuigkeiten angemeldet hast.",
        "unsubscribe": "Abmelden",
        "preferences": "Einstellungen",
        "confirm_subject": "Bitte bestätige deine Anmeldung",
        "confirm_heading": "Nur noch ein Klick",
        "confirm_text": "Du möchtest Neuigkeiten von {shop} erhalten. Bitte bestätige, dass das deine Adresse ist.",
        "confirm_button": "Anmeldung bestätigen",
        "confirm_ignore": "Du hast dich nicht angemeldet? Dann ignoriere diese E-Mail einfach. "
        "Du hörst nicht mehr von uns.",
        "confirm_page": "Möchtest du Neuigkeiten von {shop} erhalten?",
        "confirmed": "Danke, deine Anmeldung ist bestätigt.",
        "link_invalid": "Dieser Link ist nicht mehr gültig.",
        "link_invalid_help": "Er ist unvollständig oder zu alt. Bitte nimm den Link aus der neuesten E-Mail.",
        "unsubscribe_page": "Möchtest du keine Neuigkeiten von {shop} mehr erhalten?",
        "unsubscribe_button": "Abmelden",
        "unsubscribed": "Du bist abgemeldet.",
        "unsubscribed_help": "Du bekommst keine Werbung mehr von uns. E-Mails zu deinen Bestellungen kommen weiterhin.",
        "preferences_page": "Deine Einstellungen",
        "first_name": "Vorname",
        "language": "Sprache",
        "save": "Speichern",
        "saved": "Gespeichert.",
        "email": "E-Mail-Adresse",
        "signup": "Anmelden",
        "signup_page": "Neuigkeiten von {shop}",
        "signup_consent": "Ja, ich möchte Neuigkeiten und Angebote von {shop} per E-Mail erhalten. "
        "Um sie zu verbessern, wertet {shop} aus, welche Links ich anklicke. "
        "Meine Einwilligung kann ich jederzeit widerrufen.",
        "signup_done": "Fast geschafft! Bitte bestätige deine Anmeldung in der E-Mail, "
        "die wir dir gerade geschickt haben.",
        "signup_invalid": "Bitte prüfe deine E-Mail-Adresse.",
        "signup_consent_missing": "Bitte stimme zuerst zu.",
        "signup_later": "Das hat nicht geklappt. Bitte versuche es später noch einmal.",
        "privacy": "Datenschutz",
        "close": "Schließen",
    },
}


def texts(language: str | None, shop: str) -> dict[str, str]:
    """All texts in a language. English is used for languages without a translation."""
    chosen = TEXTS.get((language or "")[:2].lower(), TEXTS["en"])
    return {name: text.replace("{shop}", shop) for name, text in chosen.items()}
