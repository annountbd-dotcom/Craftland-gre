"""Capture-derived Craftland constants.

The search request shown by the supplied capture is used as a template.  It
contains a large opaque device/session blob that cannot be reconstructed from
the public login fields; ``build_match_start`` therefore patches only the
values that are safe to change (account id, map search code, locale and client
version).  Keep a fresh capture from the same account if the lobby rejects the
template (see README).
"""
from __future__ import annotations

import base64

from . import proto

# tcp.match_start.plain_hex from the supplied capture (1401 bytes).
MATCH_START_TEMPLATE = base64.b64decode(
    "CDMS9AoIARIkREJCQzlDMkIyMDQ2OEMyMUZBNkVEQkQ3RTRDMjlFRkUxMDUyKgkBCQoSGSAiJykw"
    "BkICZW5wAXrwCQoZSU5ESUFfTk9USU5JVD8xOTE0NzE5MDM1MhCCARq5A39YXlAQAQlNVgcDXAcE"
    "DFIGWAMFDQVfAVRQBgZcBFQCVQAEBgVQVlgSBgVNfFxCQUoYCR0GHRIIA04FVX57AlhsQGN+eGdK"
    "RntnWX11D3cKYHgCcHwKFwBFe19nUnZafE17ZX52VFR3dkBaeVVeW1tTVGBHBBJRW19NHmF9HndJ"
    "QQZIZmtmQgVARFxLW0FmEkt6TUQJYH5/X0RrHkQNDhMIAktecE1gZ0VXc0NdbVFdCXpmQRgGbHpD"
    "bkN3dmsIEAhFRQBkHlJiYBppCX1CbV5CUkN7XkobdxpYTEJ4DBEHT3R4U3NeSUFTeVkcCUtwYAd8"
    "TkBKcllXXgZieQwaCE4CWWVMV0RNZXtCeHNUaA9ARnhib0N/bX9Rc2QKFwABTXpPeXpKZgdRCQFZ"
    "AH1JVn9cQ2BoYEJUZGFcCQwUB01xGgNRYGMIdUEfA18FWmMGUUwaWAd2EncZYgMNGgVLUkh+UEV/"
    "anEIYG4BQ2hodABgRFoeRE4GfnR3CBACCU1GcwcSUFtHfVd1Q1xhZUtDRwQESHcCQl1+TnAPFgZM"
    "VkdEXXlfX1l0QVJMXBxgdlFBUX9iRxYIY25GBCIEeVtfXDAMOhoTBUJKQgAGAQMIFRN9X11YU2p/"
    "WVtyX1FSUkIIMS4xMzQuMjFIA1ABWuEFA2JiU1E2NGFBdHRuU0F0VjJLeW9WbFU4MHVVSTBHRVhr"
    "VkhIZUlMbmdKNU8yT0hDZUl3ZHJjWlpMbWYvTE90VGM5SHlmU2lUOGxSYlJ5SHlZOFJubWNLcUxO"
    "UjJPK01NeWVVWjBaYWcwaGRDV2RHSW8yVjI2Nnd0d1FScFVpV0Q1SzJ6aTNGZklWbnNRWlUvekpN"
    "ZWJCZ1BqekpvcXFiZkNpQlNYZ0cyd05QenZjczJkSGtlODhpcC9CT3NUT2I1T04xOU5YZzFNQS8z"
    "blhNR0NPZHJKS0grQzJRLzF4SFM2RHdxSGpTWUFDelVkSGVadWU0VXc0c2ZoSllVZnlSNUpzRFFn"
    "MmNEc08rNE44UiswbHc5b0VqblNkOVBqQ2dYMUpMVk9RZHU3N2pRREV0NUlzaUc4Zm5ZYytDcVNVOE"
    "VBZzVlSWh6allGa2srbmJ6eXBmR0VFWmxLV1hmUHRWU0J5MkhKR1owYWJ4UkNaeStISGV4Rm1ya0h5"
    "bE9PRWowSlgzblIrdlBZeWFielcvSTdHM2crUjhTZjI3UG04c0gzb2VuTmY3TG9pcGpFSGhSWVUz"
    "cWZQZWJpWVZEbXp1anZqN3c5U0hqazA3WnJKbExhN3JvbkgxVlBiMEJoTVVHVHlrcy9sbTBOaWRD"
    "ektpUzBkZWFvdytPK043QjExMVdxdTdneHQraEhUSjk1K2tCNzduc3ZXRFBRdG1zcWpsVFZTSVo2"
    "STI5TXlDTHg3bE0zc2JRSEx6VVJZbnJhS0VDUmdkdDlvWUZ2bkkyR3J4N0VvY3BmcEJ6QzJhY2dh"
    "UlRaV3hqaTZUQUZGdEhzaFlrVWlmbzkxZm5QWTNTWHUxenI3S0RUaGxoVDZ1VHZFQVJheFQwOEV2"
    "V0JmNW1NbEZaLzk0NFF2R1NiR0FEYW41ODZ3WFNOcmtJYW9JUkRvUVhGajI0bE1UdXBNTDVVOU0w"
    "di9KMkE5a2IvU096TjhnPT2KAUMKEENyYWZ0bGFuZF9TZWFyY2gSLyNGUkVFRklSRURCQkM5QzJC"
    "MjA0NjhDMjFGQTZFREJEN0U0QzI5RUZFMTA1Mi8x"
)

# Defaults taken from the same capture.  They are only fallbacks; a live
# f4=16 frame replaces them.
DEFAULT_MASK = "34012"
DEFAULT_MODE = 53
DEFAULT_CLIENT_VERSION = "1.134.21"
DEFAULT_DEVICE_ID = "2019121269"
DEFAULT_DEVICE_HASH = (
    "9be4e29784573f0ff54b21bf0708a2abc6700c78a65f00f55b98126460508f77"
)
DEFAULT_ROOM_CODE = "70DD57F2984302D9B51FB60660C6EF96Q476"
DEFAULT_ROOM_NAME = "ट्यूटोरियल लेवल"
DEFAULT_SEARCH_CODE = "DBBC9C2B20468C21FA6EDBD7E4C29EFE1052"


def _strip_prefix(code: str) -> str:
    code = str(code or "").strip()
    if code.upper().startswith("#FREEFIRE"):
        code = code[len("#FREEFIRE"):]
    return code


def build_match_start(account_id: int, search_code: str,
                      client_version: str = DEFAULT_CLIENT_VERSION,
                      locale: str = "en", region_tag: str = "INDIA") -> bytes:
    """Patch the captured Craftland search request."""
    code = _strip_prefix(search_code)
    if not code:
        raise ValueError("search_code is empty")
    msg = MATCH_START_TEMPLATE
    f2 = proto.nested(msg, 2)

    f2 = proto.replace_bytes(f2, 2, code.encode("utf-8"))

    f17 = proto.nested(f2, 17)
    f17 = proto.replace_bytes(f17, 2, f"#FREEFIRE{code}/1".encode("utf-8"))
    f2 = proto.replace_bytes(f2, 17, f17)

    f15 = proto.nested(f2, 15)
    f15 = proto.replace_bytes(
        f15, 1, f"{region_tag}_NOTINIT?{int(account_id)}".encode("utf-8"))
    f15 = proto.replace_bytes(f15, 8, client_version.encode("utf-8"))
    f2 = proto.replace_bytes(f2, 15, f15)

    f2 = proto.replace_bytes(f2, 8, locale.encode("utf-8"))
    return proto.replace_bytes(msg, 2, f2)
