"""Unit tests for immutable domain models and scaffolded service contracts."""

from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest
from models import GoSmartModel
from models.dictionary import (
    CiodSpecification,
    ConditionExpr,
    ConditionOperator,
    ContextGroupSpecification,
    ElementDictionaryEntry,
    ElementRequirementSpec,
    ModuleUsageSpec,
    resolve_module_usage,
)
from pydantic import SecretStr, ValidationError
from pydicom.dataset import Dataset

from gosmart_dck.core.config import Settings
from gosmart_dck.core.disclaimers import STARTUP_DISCLAIMER_BANNER
from gosmart_dck.model import (
    BatchJobState,
    FrameInput,
    HealthResponse,
    JobStatus,
    Part10Assessment,
    ServiceHealth,
    ValidationOptions,
)
from gosmart_dck.model import CiodSpecification as ReExportedCiodSpecification
from gosmart_dck.service import (
    BatchJobService,
    ComplianceValidator,
    ConditionEvaluatorService,
    CsvReportWriterService,
    DictionaryClient,
    ElementValidatorService,
    HttpDictionaryClient,
    ImageQualityGateService,
    InMemoryDictionaryCache,
    IodValidatorService,
    MockDictionaryClient,
    Part10ValidatorService,
    PathSandboxService,
    PixelDecoderService,
    SeriesBoundaryAggregatorService,
    TtlReportStoreService,
)


def test_disclaimers_cover_req_sec_006() -> None:
    banner_lower = STARTUP_DISCLAIMER_BANNER.lower()
    assert "not intended for clinical production" in banner_lower
    assert "not intended for public network" in banner_lower
    assert "litespeed" in banner_lower and "nginx" in banner_lower
    assert "phi" in banner_lower
    assert "apache license, version 2.0" in banner_lower


def test_dictionary_models_shared_from_gosmart_models() -> None:
    assert CiodSpecification.__module__ == "models.dictionary"
    assert ReExportedCiodSpecification is CiodSpecification
    assert issubclass(CiodSpecification, GoSmartModel)

    ciod = CiodSpecification(
        sop_class_uid="  1.2.840.10008.5.1.4.1.1.2  ",
        ciod_id="CTImageIOD",
        ciod_name="CT Image IOD",
    )
    assert ciod.sop_class_uid == "1.2.840.10008.5.1.4.1.1.2"
    with pytest.raises(ValidationError):
        ciod.ciod_name = "Mutated"  # type: ignore[misc]


def test_models_enforce_cross_thread_immutability() -> None:
    pixels = np.zeros((16, 16), dtype=np.uint16)
    assert pixels.flags.writeable is True

    frame = FrameInput(image_id="1.2.3.4", pixels=pixels, rows=16, columns=16)
    assert frame.pixels.flags.writeable is False
    with pytest.raises(ValueError):
        frame.pixels[0, 0] = 42

    with pytest.raises(ValidationError):
        frame.modality = "CT"  # type: ignore[misc]

    part10 = Part10Assessment(valid=True, has_preamble=True, has_dicm_magic=True)
    with pytest.raises(ValidationError):
        part10.valid = False  # type: ignore[misc]

    health = HealthResponse(
        status="HEALTHY",
        version="0.1.0",
        services=(ServiceHealth(name="dictionary", status="HEALTHY"),),
    )
    assert health.non_clinical_dev_tool is True
    assert len(health.services) == 1


def test_dictionary_client_protocol_and_mock_client() -> None:
    ciod = CiodSpecification(
        sop_class_uid="1.2.840.10008.5.1.4.1.1.2",
        ciod_id="CTImageIOD",
        ciod_name="CT Image IOD",
        modules=(
            ModuleUsageSpec(
                module_id="patient",
                module_name="Patient",
                information_entity="Patient",
                usage=resolve_module_usage("M"),
            ),
        ),
    )
    req_spec = ElementRequirementSpec(
        path="00080060",
        tag="00080060",
        requirement_type="1",
        structured_condition=ConditionExpr(operator=ConditionOperator.TAG_PRESENT, tag="00080060"),
    )
    entry = ElementDictionaryEntry(
        tag="00100010",
        keyword="PatientName",
        allowed_vrs=("PN",),
        vm_spec="1",
        ps315_confidentiality_basic=True,
    )
    cid = ContextGroupSpecification(
        cid="CID 4031",
        name="Common Anatomic Regions",
        is_extensible=True,
        concepts=frozenset({("SCT", "302551006")}),
    )

    mock_client = MockDictionaryClient(
        dictionary_version="2026a",
        ciods={ciod.sop_class_uid: ciod},
        container_elements={"patient": (req_spec,)},
        elements={"(0010,0010)": entry},
        context_groups={"CID 4031": cid},
    )
    http_client = HttpDictionaryClient(
        settings=Settings(_env_file=None, DICTIONARY_API_KEY=SecretStr("gs_dict_test_key"))  # type: ignore[call-arg]
    )
    cache_client = InMemoryDictionaryCache(delegate=mock_client)

    assert isinstance(mock_client, DictionaryClient)
    assert isinstance(http_client, DictionaryClient)
    assert isinstance(cache_client, DictionaryClient)

    assert mock_client.get_health().dictionary_version == "2026a"
    assert mock_client.get_ciod_specification(ciod.sop_class_uid) == ciod
    assert mock_client.get_container_elements("patient") == (req_spec,)
    assert mock_client.get_element_dictionary_entry("00100010") == entry
    assert mock_client.get_context_group("CID 4031") == cid
    assert http_client._build_auth_headers() == {"X-API-Key": "gs_dict_test_key"}

    bearer_client = HttpDictionaryClient(
        settings=Settings(_env_file=None, DICTIONARY_API_KEY=SecretStr("jwt_token_value"))  # type: ignore[call-arg]
    )
    assert bearer_client._build_auth_headers() == {"Authorization": "Bearer jwt_token_value"}


def test_implemented_services_satisfy_core_contracts(tmp_path: Path) -> None:
    report_dir = tmp_path / "reports"
    sample_dir = tmp_path / "samples"
    sample_dir.mkdir(parents=True, exist_ok=True)
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        REPORT_DIR=str(report_dir),
        ALLOWED_INPUT_DIRS=(str(sample_dir),),
    )
    mock_client = MockDictionaryClient()
    empty_ds = Dataset()

    part10_res, parsed_ds = Part10ValidatorService().validate(b"")
    assert part10_res.valid is False
    assert parsed_ds is None

    cond_type, cond_eval = ConditionEvaluatorService().evaluate(
        empty_ds,
        structured_condition=None,
        conditional_statement="If present",
    )
    assert cond_type.value == "PROSE"
    assert cond_eval.value == "CONDITIONAL_UNVERIFIED"

    ciod, iod_rows = IodValidatorService(mock_client).validate(empty_ds, run_id="run-1")
    assert ciod is None
    assert len(iod_rows) == 1

    elem_rows = ElementValidatorService(mock_client).validate(empty_ds, run_id="run-1", ciod=None)
    assert elem_rows == ()

    assert tuple(PixelDecoderService().iter_frames(empty_ds)) == ()

    gate = ImageQualityGateService()
    frame = FrameInput(image_id="img-1", pixels=np.zeros((8, 8), dtype=np.uint8))
    frame_res = gate.evaluate_frame(frame)
    assert frame_res.rows == 8
    summary = gate.summarize((frame_res,))
    assert summary.total_evaluated == 1

    assert SeriesBoundaryAggregatorService().aggregate(()) == ()

    paths = CsvReportWriterService(settings=settings).write_run_reports(
        run_id="run-1",
        iod_assessments=iod_rows,
        element_assessments=elem_rows,
        frame_assessments=(frame_res,),
    )
    assert paths.iod_csv_path.is_file()

    store = TtlReportStoreService(settings=settings)
    assert store.resolve_report_path("run-1", "iod") == paths.iod_csv_path
    assert store.purge_expired_reports() == 0
    assert store.delete_run_reports("run-1") is True

    sandbox = PathSandboxService(settings=settings)
    assert sandbox.validate_directory_path(sample_dir) == sample_dir.resolve()
    sandbox.enforce_upload_size(1024)

    validator = ComplianceValidator(dictionary_client=mock_client, settings=settings)
    file_res = validator.validate_file(b"", ValidationOptions(write_csv_reports=False))
    assert file_res.part10.valid is False
    assert file_res.csv_streams is not None

    batch_res = validator.validate_batch(sample_dir, ValidationOptions(write_csv_reports=False))
    assert batch_res.instances_evaluated == 0

    batch_jobs = BatchJobService(validator=validator)
    assert batch_jobs.get_job_state("missing") is None
    assert batch_jobs.list_jobs() == ()
    submitted = batch_jobs.submit_batch_job(sample_dir, ValidationOptions(write_csv_reports=False))
    completed = batch_jobs.wait_for_job(submitted.job_id)
    assert completed is not None
    assert completed.status == JobStatus.COMPLETED

    now = datetime.now(UTC)
    state = BatchJobState(job_id="job-1", run_id="run-1", status=JobStatus.PENDING, created_at=now, updated_at=now)
    assert state.status == JobStatus.PENDING
