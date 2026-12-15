"""Operational disclaimers for non-clinical intended use, network posture, and licensing."""

from typing import Final

NON_CLINICAL_NOTICE: Final[str] = (
    "DEVELOPMENT TOOL ONLY — NOT INTENDED FOR CLINICAL PRODUCTION USE. "
    "gosmart-dck is strictly a software development, interoperability testing, and QA verification tool."
)

NON_PUBLIC_ENDPOINT_NOTICE: Final[str] = (
    "NOT INTENDED FOR PUBLIC NETWORK EXPOSURE. Default bind is 127.0.0.1. "
    "Inbound HTTP authentication, authorization, TLS termination, and rate limiting are out of scope "
    "and must be provided externally via a reverse web proxy (such as LiteSpeed or Nginx) if exposed internally. "
    "The developer cannot technically enforce downstream operator network configurations."
)

PHI_CAUTION_NOTICE: Final[str] = (
    "PHI CAUTION: Never process unredacted Protected Health Information (PHI) on untrusted or publicly reachable hosts."
)

APACHE_LICENSE_NOTICE: Final[str] = (
    'Distributed under the Apache License, Version 2.0 ("Apache-2.0") on an "AS IS" BASIS, '
    "WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied."
)

STARTUP_DISCLAIMER_BANNER: Final[str] = (
    f"{NON_CLINICAL_NOTICE}\n{NON_PUBLIC_ENDPOINT_NOTICE}\n{PHI_CAUTION_NOTICE}\n{APACHE_LICENSE_NOTICE}"
)
