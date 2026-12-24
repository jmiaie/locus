"""
Built-in query equivalents for Locus.

The pairs are original to this repository and covered by its MIT license.
They are not imported from WordNet or another thesaurus: those lists are
larger, and many of their synonyms are unsafe for search.

Each group is bidirectional. ``ONE_WAY`` maps a query form to equivalents
without adding the reverse. A pair is omitted when it cannot be made precise.
"""

from __future__ import annotations

# Bidirectional near-equivalents. Keep members specific.
GROUPS: tuple[tuple[str, ...], ...] = (
    # Time off. Bare "leave" is omitted: sick leave and parental leave are
    # different entitlements, and "leave" is also an ordinary verb.
    ("vacation", "vacations", "pto", "paid time off", "annual leave", "holiday leave"),
    # Bare "notebook" is omitted: a paper notebook is not a laptop.
    ("laptop", "laptops", "notebook computer", "notebook computers"),
    ("rollback", "roll back", "roll-back"),
    ("outage", "outages", "downtime"),
    ("wfh", "work from home", "working from home"),
    ("wifi", "wi-fi", "wi fi"),
    ("login", "log in", "sign in", "signin", "log-in", "sign-in"),
    ("logout", "log out", "sign out", "signout", "log-out", "sign-out"),
    ("attorney", "lawyer", "solicitor"),
    ("physician", "physicians", "doctor", "doctors"),
    ("airplane", "airplanes", "aeroplane", "aeroplanes"),
    ("color", "colour", "colors", "colours"),
    ("organize", "organise"),
    ("organizing", "organising"),
    ("organization", "organisation"),
    ("cv", "curriculum vitae"),
    ("invoice", "invoices", "bill", "bills"),
    ("database", "databases", "db"),
    ("kubernetes", "k8s"),
    ("postcode", "postcodes", "zip code", "zip codes", "zipcode"),
    ("mobile phone", "cell phone", "cellphone", "mobile phones", "cell phones"),
    ("repository", "repositories", "repo", "repos"),
    ("configuration", "configurations", "config"),
    ("directory", "directories", "folder", "folders"),
    ("password", "passwords", "passphrase", "passphrases"),
    ("credential", "credentials"),
    ("username", "user name", "userid", "user id"),
    ("authentication", "auth"),
    ("authorisation", "authorization"),
    ("licence", "license", "licences", "licenses"),
    ("favour", "favor", "favourite", "favorite"),
    ("centre", "center"),
    ("labour", "labor"),
    ("defence", "defense"),
    ("cancelled", "canceled"),
    ("travelling", "traveling"),
    ("cheque", "check"),  # finance sense is common in notes; "check" is also a verb
)

# The cheque/check pair is unsafe: "check" is an ordinary verb. Drop it.
GROUPS = tuple(g for g in GROUPS if g[0] != "cheque")

# Query form -> equivalents. The reverse is not added.
# email / e-mail is omitted: the analyser stores "e-mail" as the single term
# "mail", so treating email as mail would match any note that says mail.
ONE_WAY: dict[str, tuple[str, ...]] = {}

LICENSE_NOTE = (
    "Built-in equivalents are original to Locus and covered by the repository MIT license."
)
