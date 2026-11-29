GROUP = "83"
EMAIL_DOMAIN = "wilp.bits-pilani.ac.in"

# BITS ID -> name, as on the course page
MEMBERS = {
    "2025aa05012": "P Vamsi Krishna",
    "2025aa05798": "Sahini Murali Krishna",
    "2025aa05622": "Kameswara Rao K.",
    "2025aa05568": "Ansarul Islam Laskar",
}


def bits_id(value):
    """Accepts a BITS ID or a full BITS email and returns the ID part."""
    return str(value or "").strip().split("@")[0].lower()


def member_rows(owner_id=""):
    rows = []
    for sid, name in MEMBERS.items():
        rows.append({
            "member": name,
            "BITS ID": sid,
            "email": f"{sid}@{EMAIL_DOMAIN}",
            "": "this app" if sid == owner_id else "",
        })
    # owner first, rest as listed
    return sorted(rows, key=lambda r: r[""] == "")
