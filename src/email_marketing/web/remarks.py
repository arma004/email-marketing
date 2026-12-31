"""The remarks of an import in German. They are stored in English, one per line."""

from __future__ import annotations

import re

from email_marketing.web.german import GERMAN

LINES = {
    "A change of the profile was switched off in the old tool and left out.": "Eine Änderung am Profil war im alten Tool ausgeschaltet und wurde weggelassen.",  # noqa: E501
    "A link leads to the old tool.": "Ein Link führt zum alten Tool.",
    "A picture could not be copied: {a}": "Ein Bild ließ sich nicht kopieren: {a}",
    "A picture is on another server: {a}": "Ein Bild liegt auf einem fremden Server: {a}",
    "A split has to be described again. Until then, everybody takes the path No.": "Eine Verzweigung muss neu beschrieben werden. Bis dahin nehmen alle den Weg Nein.",  # noqa: E501
    "A split without branches was left out.": "Eine Verzweigung ohne Wege wurde weggelassen.",
    "A test had {a} versions, here it has the first two.": "Ein Test hatte {a} Fassungen, hier hat er die ersten beiden.",  # noqa: E501
    "A test with text messages was left out.": "Ein Test mit SMS wurde weggelassen.",
    "Another program has to report the event {a}, see docs/api.md.": "Das Ereignis {a} muss ein anderes Programm melden, siehe docs/api.md.",  # noqa: E501
    "Blocked addresses count as unsubscribed only if the contact said so.": "Gesperrte Adressen zählen nur als abgemeldet, wenn der Kontakt das selbst wollte.",  # noqa: E501
    "Cannot be switched on yet: {a}": "Lässt sich noch nicht einschalten: {a}",
    "Here, a flow with a date starts every year.": "Hier startet ein Ablauf mit Datum jedes Jahr.",
    "The old tool delivered no content for this mail.": "Das alte Tool hat für diese E-Mail keinen Inhalt geliefert.",
    "The old tool sent this mail without consent, here only subscribers get it: {a}": "Das alte Tool hat diese E-Mail auch ohne Einwilligung verschickt, hier bekommen sie nur Abonnenten: {a}",  # noqa: E501
    "The old tool skipped contacts who were in this flow before. See: how often.": "Das alte Tool hat Kontakte übersprungen, die schon in diesem Ablauf waren. Das regelt hier: Wie oft.",  # noqa: E501
    "The old tool stores no subject here.": "Das alte Tool speichert hier keinen Betreff.",
    "The old tool waited for a release by hand. Here, this mail is sent at once: {a}": "Das alte Tool hat auf eine Freigabe von Hand gewartet. Hier geht diese E-Mail sofort raus: {a}",  # noqa: E501
    "No counterpart, left out: {a}": "Gibt es hier nicht, weggelassen: {a}",
    "Nobody fulfils this condition until you replace it: {a}": "Diese Bedingung erfüllt niemand, bis du sie ersetzt: {a}",  # noqa: E501
    "Nothing fulfils this condition until you replace it: {a}": "Diese Bedingung ist nie erfüllt, bis du sie ersetzt: {a}",  # noqa: E501
    "Since the start of the flow became: within the last {a} days.": "Aus „seit dem Start des Ablaufs“ wurde: in den letzten {a} Tagen.",  # noqa: E501
    "The end of a branch was not clear.": "Das Ende eines Wegs war nicht eindeutig.",
    "The event has to deliver the value {a}.": "Das Ereignis muss den Wert {a} mitliefern.",
    "The event {a} only has history, until another program reports new ones.": "Vom Ereignis {a} gibt es nur den alten Verlauf, bis ein anderes Programm neue meldet.",  # noqa: E501
    "The pool {a} needs coupon codes.": "Der Vorrat {a} braucht Gutscheincodes.",
    "The property {a} cannot be set to the current date, so it was left out.": "Die Eigenschaft {a} lässt sich nicht auf das heutige Datum setzen und wurde weggelassen.",  # noqa: E501
    "The random part contains other people than in the old tool.": "Der zufällige Teil enthält andere Personen als im alten Tool.",  # noqa: E501
    "The shop delivers no value {a}. Please choose another one.": "Der Shop liefert keinen Wert {a}. Bitte wähle einen anderen.",  # noqa: E501
    "The steps have to be built again: {a}": "Die Schritte müssen neu gebaut werden: {a}",
    "The subject was empty.": "Der Betreff war leer.",
    "The trigger has to be chosen again: {a}": "Der Auslöser muss neu gewählt werden: {a}",
    "This change of the profile was left out: {a}": "Diese Änderung am Profil wurde weggelassen: {a}",
    "This mail cannot be sent yet: {a}": "Diese E-Mail lässt sich noch nicht versenden: {a}",
    "This mail was switched off in the old tool, so the step was left out: {a}": "Diese E-Mail war im alten Tool ausgeschaltet, deshalb fehlt der Schritt: {a}",  # noqa: E501
    "This segment is empty until you describe it again: {a}": "Dieses Segment ist leer, bis du es neu beschreibst: {a}",
    "This step does not exist here and was left out: {a}": "Diesen Schritt gibt es hier nicht, er wurde weggelassen: {a}",  # noqa: E501
    "The flow in the old tool (it was {a}):": "Der Ablauf im alten Tool (Zustand: {a}):",
    "{a} hours became {b} days.": "Aus {a} Stunden wurden {b} Tage.",
    "{a} only finds mails that the old tool sent.": "{a} findet nur E-Mails, die das alte Tool verschickt hat.",
}  # fmt: skip
# Stand in brackets at the end of a line
REASONS = {
    "blocked without a subscription": "gesperrt ohne Abo",
    "not available in this tool": "gibt es hier nicht",
    "orders can only be filtered by one product": "Bestellungen lassen sich nur nach einem Produkt filtern",
    "several filters for one event": "mehrere Filter für ein Ereignis",
    "several lists at once": "mehrere Listen auf einmal",
    "several lists at once inside of alternatives": "mehrere Listen auf einmal innerhalb von Alternativen",
    "sums exist only for orders": "Summen gibt es nur für Bestellungen",
    "the name of the country is unknown": "der Name des Landes ist unbekannt",
    "this comparison is not available": "diesen Vergleich gibt es hier nicht",
    "this detail has another name in the data of the shop": "diese Angabe heißt in den Daten des Shops anders",
    "this detail of the consent is not available": "diese Angabe zur Einwilligung gibt es hier nicht",
    "this is a segment and not a list, or the list was not imported": "das ist ein Segment und keine Liste, oder die Liste wurde nicht übernommen",  # noqa: E501
    "this period is not available": "diesen Zeitraum gibt es hier nicht",
    "this tool only sends mails": "dieses Programm verschickt nur E-Mails",
    "this value is not imported": "dieser Wert wird nicht übernommen",
    "unknown comparison": "unbekannter Vergleich",
    "unknown metric": "unbekanntes Ereignis",
    "unknown percentage": "unbekannter Anteil",
    "unknown region": "unbekannte Region",
}  # fmt: skip
_PATTERNS = [
    (re.compile(re.escape(english).replace(r"\{a\}", "(?P<a>.*)").replace(r"\{b\}", "(?P<b>.*)")), german)
    for english, german in LINES.items()
]


def _line(text: str) -> str:
    for pattern, german in _PATTERNS:
        match = pattern.fullmatch(text)
        if match:
            parts = {name: GERMAN.get(value, value) for name, value in match.groupdict().items()}
            result = german.format(**parts)
            start, bracket, reason = result.rpartition(" (")
            return f"{start} ({REASONS[reason[:-1]]})" if bracket and reason[:-1] in REASONS else result
    return text


def in_german(text: str) -> str:
    return "\n".join(_line(line) for line in text.split("\n"))
