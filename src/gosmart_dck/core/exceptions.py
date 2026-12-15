"""Domain exception hierarchy for GoSmart DICOM Compliance Kit."""


class ComplianceKitError(Exception):
    """Base exception for all gosmart-dck domain errors."""


class ConfigurationError(ComplianceKitError):
    """Raised when runtime configuration is invalid or incomplete."""


class PathSandboxError(ComplianceKitError):
    """Raised when a local path escapes allowed input roots or uses a disallowed URI scheme."""


class UploadLimitExceededError(ComplianceKitError):
    """Raised when an uploaded or downloaded DICOM payload exceeds GOSMART_DCK_MAX_UPLOAD_MB."""


class UriDownloadError(ComplianceKitError):
    """Raised when a remote DICOM URI is disallowed by policy or fails HTTP retrieval."""


class DictionaryServiceError(ComplianceKitError):
    """Raised when the GoSmart Dictionary Service REST API is unreachable or returns an error."""


class DicomParseError(ComplianceKitError):
    """Raised when a DICOM Part-10 stream or dataset cannot be parsed safely."""


class PixelDecodeError(ComplianceKitError):
    """Raised when DICOM pixel data decompression or geometry decoding fails."""


class ReportNotFoundError(ComplianceKitError):
    """Raised when a requested validation run or CSV report artifact does not exist."""
