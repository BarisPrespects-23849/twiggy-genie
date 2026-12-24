"""Whose address a log-in or sign-up came from, when it came through our own web server.

People reach the API through the web app's server, so for the limits on log-in and sign-up they would all have
that server's address. The server therefore says for whom it is asking, in one header it signs:

    X-Twiggy-Visitor: v1;<unix seconds>;<address>;<hex HMAC-SHA256>
    signed text:      v1\\n<unix seconds>\\n<METHOD>\\n<path>\\n<address>

Anyone may call this API directly and send anything. A header that is missing, unsigned, wrong, old, for
another path or sent twice is ignored, and the caller's own address counts, as if there were no header. The
signature only chooses which limit counts; it signs nobody in. The secret itself is never sent.

The other side is frontend/src/server/visitor.ts; both test the same example.
"""

import hashlib
import hmac
import ipaddress
import logging
import re
import time

from fastapi import Request

log = logging.getLogger(__name__)

HEADER = "X-Twiggy-Visitor"
MIN_SECRET = 32
MAX_AGE_S = 60  # either way: the two servers' clocks may differ a little
_FORM = re.compile(r"v1;([0-9]{1,12});([0-9A-Fa-f.:]{2,45});([0-9a-f]{64})")


def signature(secret: str, seconds: str, method: str, path: str, address: str) -> str:
    text = "\n".join(("v1", seconds, method, path, address))
    return hmac.new(secret.encode(), text.encode(), hashlib.sha256).hexdigest()


def signed_visitor(request: Request) -> str | None:
    setting = request.app.state.settings.web_proxy_secret
    secret = setting.get_secret_value() if setting else ""
    sent = request.headers.getlist(HEADER)
    if not sent or len(secret) < MIN_SECRET:
        return None
    found = _FORM.fullmatch(sent[0]) if len(sent) == 1 else None
    if found is None:
        return _ignored("form")
    seconds, address, given = found.groups()
    if not hmac.compare_digest(given, signature(secret, seconds, request.method, request.url.path, address)):
        return _ignored("signature")
    if abs(time.time() - int(seconds)) > MAX_AGE_S:
        return _ignored("time")
    try:
        return str(ipaddress.ip_address(address))
    except ValueError:
        return _ignored("address")


def _ignored(why: str) -> None:
    # With a wrong secret or clock all web visitors share one limit again, so it has to be seen in the logs.
    log.warning("%s ignored (%s): the caller's own address counts", HEADER, why)


def address_group(address: str) -> str:
    """One home or phone has a whole IPv6 /64 and can change its address at will, so a /64 counts as one."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return address
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped:
            return str(ip.ipv4_mapped)
        return str(ipaddress.ip_network((ip, 64), strict=False))
    return str(ip)
