"""Unified /api/v1/validate endpoints for multipart DICOM upload and URI-based validation."""

import json
from typing import Annotated, Any, BinaryIO
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, ValidationError
from starlette.datastructures import FormData, UploadFile

from gosmart_dck.api.dependencies import (
    get_app_settings,
    get_compliance_validator,
    get_ingest_service,
    get_storage_manager,
)
from gosmart_dck.core.config import Settings
from gosmart_dck.core.exceptions import DictionaryServiceError
from gosmart_dck.core.logging import bind_log_context, get_logger, unbind_log_context
from gosmart_dck.model.storage import RunOverallStatus, UriValidateRequest, ValidateRunResponse
from gosmart_dck.model.validation import ValidationOptions
from gosmart_dck.service.compliance_service import ComplianceValidator
from gosmart_dck.service.ingest_service import DicomIngestService
from gosmart_dck.service.storage_manager import StorageManager

logger = get_logger(__name__)

router = APIRouter(tags=["validation"])


class DeleteRunResponse(BaseModel):
    """Response returned when explicitly purging a tracked validation run from StorageManager."""

    model_config = ConfigDict(frozen=True)

    run_id: str
    deleted_count: int
    status: RunOverallStatus = RunOverallStatus.PURGED


_VALIDATE_OPENAPI_EXTRA: dict[str, Any] = {
    "requestBody": {
        "required": True,
        "content": {
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "properties": {
                        "files": {
                            "type": "array",
                            "items": {"type": "string", "format": "binary"},
                            "description": "One or more DICOM file streams to ingest and validate.",
                        },
                        "uris": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": (
                                "Optional local paths, file:// URIs, or remote http(s):// URIs "
                                "(can be combined with 'files' or sent alone)."
                            ),
                        },
                        "redact_phi": {
                            "type": "boolean",
                            "default": True,
                            "description": "Mask PS3.15 PHI attributes as [REDACTED] in inline CSV outputs.",
                        },
                        "evaluate_pixels": {
                            "type": "boolean",
                            "default": True,
                            "description": "Enable Stage 4 pixel decoding and ImageQualityGate inspection.",
                        },
                        "patient_name_policy": {
                            "type": "string",
                            "enum": ["standard", "strict"],
                            "description": (
                                "Optional PatientName (0010,0010) validation policy override "
                                "('standard' or 'strict'; defaults to GOSMART_DCK_PATIENT_NAME_POLICY)."
                            ),
                        },
                        "run_id": {
                            "type": "string",
                            "description": "Optional caller-supplied correlation run_id.",
                        },
                    },
                }
            },
            "application/json": {
                "schema": UriValidateRequest.model_json_schema(),
            },
        },
    }
}


def _parse_bool_flag(raw: Any, default: bool) -> bool:
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str):
        normalized = raw.strip().lower()
        if normalized in ("1", "true", "yes", "on"):
            return True
        if normalized in ("0", "false", "no", "off"):
            return False
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid boolean flag value '{raw}'.",
        )
    return default


def _extract_form_uris(form: FormData) -> list[str]:
    uris: list[str] = []
    for key in ("uris", "uri"):
        for item in form.getlist(key):
            if not isinstance(item, str):
                continue
            stripped = item.strip()
            if not stripped:
                continue
            if stripped.startswith("["):
                try:
                    parsed = json.loads(stripped)
                except json.JSONDecodeError as exc:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Form field 'uris' contains malformed JSON.",
                    ) from exc
                if not isinstance(parsed, list) or not all(isinstance(entry, str) for entry in parsed):
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Form field 'uris' JSON value must be an array of URI strings.",
                    )
                uris.extend(entry.strip() for entry in parsed if entry.strip())
            else:
                for line in stripped.splitlines():
                    if line.strip():
                        uris.append(line.strip())
    return uris


def _extract_form_options(form: FormData, settings: Settings) -> ValidationOptions:
    base_payload: dict[str, Any] = {"redact_phi": settings.REDACT_PHI}
    raw_options = form.get("options")
    if isinstance(raw_options, str) and raw_options.strip():
        try:
            decoded = json.loads(raw_options)
        except json.JSONDecodeError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Form field 'options' contains malformed JSON.",
            ) from exc
        if not isinstance(decoded, dict):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Form field 'options' must be a JSON object.",
            )
        base_payload.update(decoded)

    if "redact_phi" in form:
        base_payload["redact_phi"] = _parse_bool_flag(form.get("redact_phi"), settings.REDACT_PHI)
    if "evaluate_pixels" in form:
        base_payload["evaluate_pixels"] = _parse_bool_flag(form.get("evaluate_pixels"), True)
    raw_pn_policy = form.get("patient_name_policy")
    if isinstance(raw_pn_policy, str) and raw_pn_policy.strip():
        base_payload["patient_name_policy"] = raw_pn_policy.strip().lower()
    raw_run_id = form.get("run_id")
    if isinstance(raw_run_id, str) and raw_run_id.strip():
        base_payload["run_id"] = raw_run_id.strip()

    try:
        return ValidationOptions.model_validate(base_payload)
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=exc.errors(),
        ) from exc


def _enforce_item_count(total_items: int, settings: Settings) -> None:
    if total_items == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="At least one DICOM file stream ('files') or URI ('uris') must be provided.",
        )
    if total_items > settings.MAX_FILES_PER_REQUEST:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Submitted item count ({total_items}) exceeds maximum limit of "
                f"{settings.MAX_FILES_PER_REQUEST} items per request."
            ),
        )


def _ingest_and_analyze_sync(
    *,
    ingest_service: DicomIngestService,
    compliance_validator: ComplianceValidator,
    upload_streams: list[tuple[str, BinaryIO]],
    uris: list[str] | tuple[str, ...],
    options: ValidationOptions,
) -> ValidateRunResponse:
    ingested = ingest_service.ingest(
        upload_streams=upload_streams,
        uris=uris,
        options=options,
    )
    return compliance_validator.analyze_run(
        run_id=ingested.run_id,
        storage_manager=ingest_service.storage_manager,
        options=options,
    )


@router.post(
    "/validate",
    response_model=ValidateRunResponse,
    status_code=status.HTTP_200_OK,
    openapi_extra=_VALIDATE_OPENAPI_EXTRA,
    summary="Upload DICOM file streams and/or submit local or remote URIs for 4-stage compliance validation",
)
async def validate_dicom(
    request: Request,
    settings: Annotated[Settings, Depends(get_app_settings)],
    ingest_service: Annotated[DicomIngestService, Depends(get_ingest_service)],
    compliance_validator: Annotated[ComplianceValidator, Depends(get_compliance_validator)],
) -> ValidateRunResponse:
    """Ingest multipart DICOM file streams and/or URI references and execute Stages 1-4 compliance validation."""
    request_id = uuid4().hex
    bind_log_context(request_id=request_id)
    content_type = (request.headers.get("content-type") or "").lower()

    try:
        if "application/json" in content_type:
            try:
                raw_json = await request.json()
            except (json.JSONDecodeError, ValueError) as exc:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Malformed JSON request body.",
                ) from exc

            try:
                payload = UriValidateRequest.model_validate(raw_json)
            except ValidationError as exc:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=exc.errors(),
                ) from exc

            _enforce_item_count(len(payload.uris), settings)
            return await run_in_threadpool(
                _ingest_and_analyze_sync,
                ingest_service=ingest_service,
                compliance_validator=compliance_validator,
                upload_streams=[],
                uris=payload.uris,
                options=payload.options,
            )

        if "multipart/form-data" in content_type or "application/x-www-form-urlencoded" in content_type:
            form = await request.form()
            try:
                uploads: list[UploadFile] = []
                for field_name in ("files", "file"):
                    for entry in form.getlist(field_name):
                        if isinstance(entry, UploadFile):
                            uploads.append(entry)

                uris = _extract_form_uris(form)
                options = _extract_form_options(form, settings)
                _enforce_item_count(len(uploads) + len(uris), settings)

                upload_streams: list[tuple[str, BinaryIO]] = [
                    (upload.filename or "upload.dcm", upload.file) for upload in uploads
                ]
                return await run_in_threadpool(
                    _ingest_and_analyze_sync,
                    ingest_service=ingest_service,
                    compliance_validator=compliance_validator,
                    upload_streams=upload_streams,
                    uris=uris,
                    options=options,
                )
            finally:
                await form.close()

        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="Unsupported Content-Type. Use 'multipart/form-data' or 'application/json'.",
        )
    except DictionaryServiceError as exc:
        logger.warning("api_dictionary_service_unavailable", error_type=type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "GoSmart Dictionary Service is required and currently unavailable. "
                f"Verify GOSMART_DCK_DICTIONARY_BASE_URL ({settings.DICTIONARY_BASE_URL})."
            ),
        ) from exc
    finally:
        unbind_log_context("request_id")


@router.get(
    "/validate/{run_id}",
    response_model=ValidateRunResponse,
    status_code=status.HTTP_200_OK,
    summary="Retrieve tracked status, diagnostics, and inline CSV report streams for a run_id",
)
async def get_validation_run(
    run_id: str,
    storage_manager: Annotated[StorageManager, Depends(get_storage_manager)],
) -> ValidateRunResponse:
    """Return the latest tracked results and inline CSV strings for run_id."""
    storage_manager.purge_expired()
    response = storage_manager.build_run_response(run_id)
    if response is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Validation run '{run_id}' was not found or has expired.",
        )
    return response


@router.delete(
    "/validate/{run_id}",
    response_model=DeleteRunResponse,
    status_code=status.HTTP_200_OK,
    summary="Explicitly purge tracked in-memory Datasets and inline CSV results for a run_id",
)
async def delete_validation_run(
    run_id: str,
    storage_manager: Annotated[StorageManager, Depends(get_storage_manager)],
) -> DeleteRunResponse:
    """Purge all tracked resources belonging to run_id immediately from StorageManager."""
    deleted_count = storage_manager.delete_run(run_id)
    if deleted_count == 0:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Validation run '{run_id}' was not found or has already been purged.",
        )
    return DeleteRunResponse(run_id=run_id, deleted_count=deleted_count)
