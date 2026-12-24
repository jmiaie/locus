"""Build development collections for the meaning-candidate mode.

These notes and questions are original development data. They are not the
sealed test set, and they are not heldout_v2.json.
"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent / "dev"


def write(collection: str, files: dict[str, str]) -> None:
    base = ROOT / "collections" / collection
    for rel, text in files.items():
        path = base / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text.strip() + "\n", encoding="utf-8")


def questions(rows: list[dict]) -> None:
    ROOT.mkdir(parents=True, exist_ok=True)
    with (ROOT / "questions.jsonl").open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row) + "\n")


HR = {
    "paid_time_off.md": "Full-time staff accrue paid time off. The yearly grant is 24 days. Requests go through the People portal.",
    "bereavement.md": "When an immediate relative dies, staff may take five paid days. Tell People Operations on the first day away.",
    "remote_days.md": "Employees may work away from the office two days each week. Agree the days with the team lead.",
    "dress.md": "Client meetings require a collared shirt and closed shoes. Jeans are fine on other days.",
    "onboarding.md": "On the first morning, collect a badge, a laptop and the benefits forms from reception.",
    "payroll.md": "Salaries are paid on the last working day of the month. Update bank details in the payroll form.",
    "expenses.md": "Meal claims need a receipt and must be filed within 30 days.",
    "office_hours.md": "The office is open from 08:00 to 18:30. The alarm is set by the last person to leave.",
}

OPS = {
    "restore.md": "If booking rows disappear, stop writes and reload last night's database copy onto a new instance.",
    "rollback.md": "When the error rate stays high after a release, redeploy the previous image tag.",
    "wifi.md": "The staff wireless network is Lumen-Staff. The passphrase is printed on the reception card.",
    "pager.md": "The on-call engineer must answer a page within 15 minutes during the day.",
    "certs.md": "The payment certificate expires every 90 days. Renew it a week before the expiry date.",
    "status.md": "Customer-facing downtime is posted on the status page within ten minutes.",
    "backups.md": "Database snapshots run at 02:00 UTC and are kept for 14 days.",
    "access.md": "If you cannot sign in, reset the password from the self-service page.",
}

HEALTH = {
    "flu.md": "Walk-in influenza vaccines are available on weekday mornings. Bring photo identification.",
    "appointments.md": "Same-day clinic slots open at 07:00. Cancel at least four hours ahead.",
    "records.md": "Ask reception for a copy of your visit summary. Photo identification is required.",
    "pharmacy.md": "Repeat prescriptions are ready two working days after the request.",
}


def passage_files(n: int = 1200) -> dict[str, str]:
    files = {}
    topics = [
        ("alpha", "The alpha queue stores retry tokens for billing jobs."),
        ("beta", "The beta cache holds rendered invoices for one hour."),
        ("gamma", "The gamma worker sends appointment reminders."),
        ("delta", "The delta index stores product catalogue text."),
    ]
    for i in range(n):
        key, sentence = topics[i % len(topics)]
        files[f"passages/p{i:04d}.md"] = (
            f"Passage {i} belongs to the {key} service. {sentence} "
            f"The owner rota for {key} is posted each Monday. Item code {i:04d}."
        )
    # A few answer notes with wording that ordinary queries can hit, plus
    # reworded questions that avoid those distinctive words.
    files["answers/time_away.md"] = (
        "The yearly paid time off grant is 24 days. Book through the People portal."
    )
    files["answers/wireless.md"] = (
        "Connect to the staff wireless network named Lumen-Staff."
    )
    files["answers/restore.md"] = (
        "Reload last night's database copy when booking rows have disappeared."
    )
    return files


def main() -> None:
    write("hr", HR)
    write("ops", OPS)
    write("health", HEALTH)
    write("passages", passage_files())
    rows = []

    def add(qid, collection, category, query, relevant):
        rows.append({
            "id": qid, "collection": collection, "category": category,
            "query": query, "relevant": relevant,
        })

    # HR
    add("hr-ord-1", "hr", "ordinary", "paid time off yearly grant", ["paid_time_off.md"])
    add("hr-ord-2", "hr", "ordinary", "payroll bank details", ["payroll.md"])
    add("hr-rew-1", "hr", "reworded", "how many vacation days do employees get", ["paid_time_off.md"])
    add("hr-rew-2", "hr", "reworded", "time off after a family death", ["bereavement.md"])
    add("hr-rew-3", "hr", "reworded", "can I work from home", ["remote_days.md"])
    add("hr-rew-4", "hr", "reworded", "what should I wear to meet a customer", ["dress.md"])
    add("hr-un-1", "hr", "unanswerable", "sabbatical stipend for doctoral study", [])
    add("hr-un-2", "hr", "unanswerable", "company car fuel card limit", [])
    add("hr-un-3", "hr", "unanswerable", "xyzzy plugh office", [])
    add("hr-un-4", "hr", "unanswerable", "parental leave duration in weeks", [])
    add("hr-un-5", "hr", "unanswerable", "stock option vesting schedule", [])

    # OPS
    add("ops-ord-1", "ops", "ordinary", "database snapshots 02:00", ["backups.md"])
    add("ops-ord-2", "ops", "ordinary", "payment certificate expires", ["certs.md"])
    add("ops-rew-1", "ops", "reworded", "how do I recover lost booking data", ["restore.md"])
    add("ops-rew-2", "ops", "reworded", "undo the latest deployment", ["rollback.md"])
    add("ops-rew-3", "ops", "reworded", "what is the wifi password location", ["wifi.md"])
    add("ops-rew-4", "ops", "reworded", "who answers an urgent alert", ["pager.md"])
    add("ops-un-1", "ops", "unanswerable", "kubernetes ingress timeout value", [])
    add("ops-un-2", "ops", "unanswerable", "office plant watering rota", [])
    add("ops-un-3", "ops", "unanswerable", "qwerty asdf zxcv", [])
    add("ops-un-4", "ops", "unanswerable", "printer toner supplier contract", [])
    add("ops-un-5", "ops", "unanswerable", "holiday party venue", [])

    # HEALTH
    add("he-ord-1", "health", "ordinary", "influenza vaccines weekday", ["flu.md"])
    add("he-rew-1", "health", "reworded", "where can I get a flu jab", ["flu.md"])
    add("he-rew-2", "health", "reworded", "how late can I cancel a clinic visit", ["appointments.md"])
    add("he-un-1", "health", "unanswerable", "dental implant price list", [])
    add("he-un-2", "health", "unanswerable", "purple bicycle tax", [])
    add("he-un-3", "health", "unanswerable", "mri scanner maintenance contract", [])

    # PASSAGES: ordinary hits use planted words; reworded avoid them; many unanswerable.
    add("pa-ord-1", "passages", "ordinary", "yearly paid time off grant", ["answers/time_away.md"])
    add("pa-ord-2", "passages", "ordinary", "staff wireless network Lumen-Staff", ["answers/wireless.md"])
    add("pa-rew-1", "passages", "reworded", "how many vacation days are staff given", ["answers/time_away.md"])
    add("pa-rew-2", "passages", "reworded", "name of the office wifi", ["answers/wireless.md"])
    add("pa-rew-3", "passages", "reworded", "recover missing booking rows", ["answers/restore.md"])
    add("pa-un-1", "passages", "unanswerable", "ceo home address", [])
    add("pa-un-2", "passages", "unanswerable", "recipe for sourdough starter", [])
    add("pa-un-3", "passages", "unanswerable", "nonsense token flurb", [])
    add("pa-un-4", "passages", "unanswerable", "pension contribution percent", [])
    add("pa-un-5", "passages", "unanswerable", "who won the 1998 world cup", [])
    add("pa-un-6", "passages", "unanswerable", "visa rules for antarctica", [])
    questions(rows)
    print(f"wrote {ROOT} with {len(rows)} questions")


if __name__ == "__main__":
    main()
