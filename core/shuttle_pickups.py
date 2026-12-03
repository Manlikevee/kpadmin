"""Shuttle pickup points for each campus, as supplied by the church office (3 Dec 2026).

Each entry is matched to a Branch by a keyword in its name or city, so nothing here
depends on database ids. A campus with no entry has no shuttle yet: the form then
only offers "Other" and asks the visitor where they would need picking up.
To change a pickup point, edit the lists below.
"""

OTHER = "other"

PICKUPS = (
    {
        "match": ("hq", "peterborough"),
        "groups": (
            ("", (
                "Asda (PE1 1ET)",
                "New Theatre (PE1 1RS)",
                "Queensgate Bus Station (PE1)",
                "Aldi Stanground (PE2 8SQ)",
                "The Cresset (PE3 8DX)",
                "Morrisons (PE4)",
                "Serpentine, Hampton (PE7 8BE)",
            )),
        ),
    },
    {
        "match": ("luton", "hatfield"),
        "groups": (
            ("LU1", ("Luton station", "Royal Mail", "Metro Bank", "Fitzroy", "Matalan", "Dallow Primary School")),
            ("LU2", ("Round Green Post Office", "St Matthew's School, High Town Road", "Asda Stopsley", "Bushmead Community Centre")),
            ("LU3", ("Nisa Local, Marsh Farm shopping centre", "Wauluds Bank Drive", "Sainsbury's, Quantock Rise", "Britannia Estate", "Co-op Biscot Road", "Lidl, Marsh Road")),
            ("LU4", ("Travelodge", "St Dominic's Square", "L&D Hospital", "Hatters Way Retail Park", "Shell Maidenhall", "Tesco Maidenhall", "Leagrave station")),
            ("LU5", ("Tesco, Skimpot Road", "Asda, Court Drive")),
            ("Hatfield", ("De Havilland Campus",)),
        ),
    },
    {
        "match": ("abuja",),
        "groups": (
            ("", ("Iddo and Lugbe",)),
        ),
    },
)


def pickup_groups(branch):
    """Return [(group label, [(stored value, shown label), ...]), ...] for a campus; [] if no shuttle."""
    if branch is None:
        return []
    haystack = f"{branch.name} {getattr(branch, 'city', '') or ''}".lower()
    words = set(haystack.replace(",", " ").split())
    for entry in PICKUPS:
        if any(key in words for key in entry["match"]):
            return [
                (group, [(f"{group} · {point}" if group else point, point) for point in points])
                for group, points in entry["groups"]
            ]
    return []


def pickup_values(branch):
    return {value for _group, points in pickup_groups(branch) for value, _label in points}
