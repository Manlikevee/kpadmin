"""Copy each website shuttle booking to the shuttle team's Google Sheet.

The Sheet has a small script that adds each booking as a row on its campus tab
(HQ, Luton or Abuja). Its link, with its key, lives in the
SHUTTLE_SHEET_SECRET_URL setting and never in the code, because the repo is
public. ("SECRET" in the name also keeps it hidden on Django's debug pages.)
With no setting, nothing is sent. A failure never stops a booking: it is already
saved and shows on the dashboard's Shuttle & Cell Requests page.
"""

import json
import logging
import urllib.request

from django.conf import settings

logger = logging.getLogger(__name__)

# Seconds per network step. Google answers with one redirect, so a slow reply
# can take about twice this before we give up and carry on.
TIMEOUT_SECONDS = 4


def booking_payload(obj, pickup, passengers):
    branch = obj.branch
    campus = " ".join(part for part in (branch.name, branch.city or "") if part) if branch else ""
    return {
        "campus": campus,
        "name": obj.name,
        "phone": obj.phone,
        "email": obj.email,
        "pickup": pickup,
        "passengers": passengers,
    }


def send_booking(obj, pickup, passengers):
    """Post one booking to the Sheet. Returns True if the Sheet saved it. Never raises."""
    url = getattr(settings, "SHUTTLE_SHEET_SECRET_URL", "")
    if not url:
        return False
    try:
        body = json.dumps(booking_payload(obj, pickup, passengers)).encode("utf-8")
        request = urllib.request.Request(
            url, data=body, method="POST", headers={"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            reply = json.loads(response.read().decode("utf-8") or "{}")
    except Exception as error:  # bad setting, network, timeout or a non-JSON reply
        # Only the error type is logged: its text can contain the secret link.
        logger.error("Shuttle booking %s was not copied to the Google Sheet (%s)", obj.pk, type(error).__name__)
        return False
    if not isinstance(reply, dict) or not reply.get("ok"):
        error = reply.get("error") if isinstance(reply, dict) else "unexpected reply"
        logger.error("Google Sheet refused shuttle booking %s: %s", obj.pk, error)
        return False
    return True
