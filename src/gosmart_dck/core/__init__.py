"""Core configuration, structured logging, PHI redaction, disclaimers, and exceptions."""

from gosmart_dck.core.config import PatientNamePolicy, Settings, get_settings
from gosmart_dck.core.disclaimers import (
    APACHE_LICENSE_NOTICE,
    NON_CLINICAL_NOTICE,
    NON_PUBLIC_ENDPOINT_NOTICE,
    PHI_CAUTION_NOTICE,
    STARTUP_DISCLAIMER_BANNER,
)
from gosmart_dck.core.exceptions import (
    ComplianceKitError,
    ConfigurationError,
    DicomParseError,
    DictionaryServiceError,
    PathSandboxError,
    PixelDecodeError,
    ReportNotFoundError,
    UploadLimitExceededError,
    UriDownloadError,
)
from gosmart_dck.core.logging import (
    bind_log_context,
    clear_log_context,
    get_logger,
    setup_logging,
    unbind_log_context,
)
from gosmart_dck.core.phi import (
    PS315_FALLBACK_TAGS,
    PS315_FALLBACK_VRS,
    REDACTED_PLACEHOLDER,
    PhiRedactor,
    normalize_dicom_tag,
)

__all__ = [
    "APACHE_LICENSE_NOTICE",
    "ComplianceKitError",
    "ConfigurationError",
    "DicomParseError",
    "DictionaryServiceError",
    "NON_CLINICAL_NOTICE",
    "NON_PUBLIC_ENDPOINT_NOTICE",
    "PHI_CAUTION_NOTICE",
    "PS315_FALLBACK_TAGS",
    "PS315_FALLBACK_VRS",
    "PathSandboxError",
    "PatientNamePolicy",
    "PhiRedactor",
    "PixelDecodeError",
    "REDACTED_PLACEHOLDER",
    "ReportNotFoundError",
    "STARTUP_DISCLAIMER_BANNER",
    "Settings",
    "UploadLimitExceededError",
    "UriDownloadError",
    "bind_log_context",
    "clear_log_context",
    "get_logger",
    "get_settings",
    "normalize_dicom_tag",
    "setup_logging",
    "unbind_log_context",
]
