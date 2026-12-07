"""Abstract DictionaryClient protocol for GoSmart Dictionary Service REST integration."""

from typing import Protocol, runtime_checkable

from gosmart_dck.model.dictionary import (
    CiodSpecification,
    ContextGroupSpecification,
    DictionaryServiceStatus,
    ElementDictionaryEntry,
    ElementRequirementSpec,
)


@runtime_checkable
class DictionaryClient(Protocol):
    """Protocol abstracting GoSmart Dictionary Service REST API lookups (REQ-INT-003).

    Core validation services depend exclusively on this protocol, guaranteeing zero direct
    Neo4j driver coupling and 100% offline unit testability via MockDictionaryClient.
    """

    def get_health(self) -> DictionaryServiceStatus:
        """Return GoSmart Dictionary Service availability and active DICOM standard edition."""
        ...

    def get_ciod_specification(self, sop_class_uid: str) -> CiodSpecification | None:
        """Resolve a SOP Class UID to its Composite IOD, Modules, and Functional Group Macros."""
        ...

    def get_container_elements(self, container_id: str) -> tuple[ElementRequirementSpec, ...]:
        """Return attribute requirement rules for a DICOM Module or Macro container."""
        ...

    def get_element_dictionary_entry(self, tag: str) -> ElementDictionaryEntry | None:
        """Return normative PS3.6 element metadata and PS3.15 confidentiality flags for a tag."""
        ...

    def get_context_group(self, cid: str) -> ContextGroupSpecification | None:
        """Return normative PS3.16 coded concepts and extensibility for a Context Group (CID)."""
        ...
