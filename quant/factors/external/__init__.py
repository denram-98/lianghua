"""外部候选因子：来源治理、本地适配与独立 Candidate Zoo。"""

from .catalog import (
    CANDIDATE_CATALOG_SCHEMA_VERSION,
    CANDIDATE_LIFECYCLE_STATES,
    CandidateAttribution,
    CandidateFactor,
    CandidateSource,
    ExternalFactorCatalog,
    build_external_candidate_zoo,
    load_external_factor_catalog,
)
from .context import PIT_MEMBERSHIP_COLUMN, attach_pit_membership_context
from .activation import (
    ComputableActivationBundle,
    build_computable_activation_bundle,
    build_computable_activation_decision,
    evaluate_computable_activation_readiness,
)
from .screening import (
    CandidateScreenPolicy,
    CandidateScreenResult,
    screen_external_candidates,
)
from .validation import (
    validate_external_candidates,
    write_external_candidate_validation,
)
from .discovery import (
    CandidateImportBundle,
    build_import_bundle,
    build_import_draft,
    discover_vibe_trading,
    discover_review_manifest,
    verify_attribution_checkout,
    verify_source_checkout,
    write_discovery,
)
from .promotion import (
    PromotionEvidence,
    evaluate_promotion_evidence,
    write_promotion_decision,
)
from .lifecycle import (
    LIFECYCLE_EVIDENCE_SCHEMA_VERSION,
    LifecycleEvidence,
    build_lifecycle_catalog_payload,
    evaluate_lifecycle_evidence,
)
from .source_onboarding import (
    SOURCE_ONBOARDING_SCHEMA_VERSION,
    SOURCE_REVIEW_SCHEMA_VERSION,
    SourceOnboardingBundle,
    SourceReviewPacket,
    build_source_review_packet,
    build_source_onboarding_bundle,
    inspect_source_checkout,
)
from .factor_review import (
    FACTOR_REVIEW_INPUT_SCHEMA_VERSION,
    FACTOR_REVIEW_PACKET_SCHEMA_VERSION,
    FactorReviewFinalization,
    FactorReviewPacket,
    build_factor_review_packet,
    finalize_factor_review_manifest,
)
from .evidence import (
    canonical_sha256,
    verify_evidence_report,
    write_immutable_evidence_json,
)
from .formula_verification import (
    EXPECTED_COLUMN,
    FORMULA_VERIFICATION_SCHEMA_VERSION,
    FormulaVerification,
    verify_candidate_formula_fixture,
)

__all__ = [
    "CANDIDATE_CATALOG_SCHEMA_VERSION",
    "CANDIDATE_LIFECYCLE_STATES",
    "CandidateAttribution",
    "CandidateFactor",
    "CandidateSource",
    "ExternalFactorCatalog",
    "build_external_candidate_zoo",
    "load_external_factor_catalog",
    "PIT_MEMBERSHIP_COLUMN",
    "attach_pit_membership_context",
    "ComputableActivationBundle",
    "build_computable_activation_bundle",
    "build_computable_activation_decision",
    "evaluate_computable_activation_readiness",
    "CandidateScreenPolicy",
    "CandidateScreenResult",
    "screen_external_candidates",
    "validate_external_candidates",
    "write_external_candidate_validation",
    "build_import_draft",
    "CandidateImportBundle",
    "build_import_bundle",
    "discover_vibe_trading",
    "discover_review_manifest",
    "verify_attribution_checkout",
    "verify_source_checkout",
    "write_discovery",
    "PromotionEvidence",
    "evaluate_promotion_evidence",
    "write_promotion_decision",
    "LIFECYCLE_EVIDENCE_SCHEMA_VERSION",
    "LifecycleEvidence",
    "build_lifecycle_catalog_payload",
    "evaluate_lifecycle_evidence",
    "SOURCE_ONBOARDING_SCHEMA_VERSION",
    "SOURCE_REVIEW_SCHEMA_VERSION",
    "SourceOnboardingBundle",
    "SourceReviewPacket",
    "build_source_review_packet",
    "build_source_onboarding_bundle",
    "inspect_source_checkout",
    "FACTOR_REVIEW_INPUT_SCHEMA_VERSION",
    "FACTOR_REVIEW_PACKET_SCHEMA_VERSION",
    "FactorReviewFinalization",
    "FactorReviewPacket",
    "build_factor_review_packet",
    "finalize_factor_review_manifest",
    "canonical_sha256",
    "verify_evidence_report",
    "write_immutable_evidence_json",
    "EXPECTED_COLUMN",
    "FORMULA_VERIFICATION_SCHEMA_VERSION",
    "FormulaVerification",
    "verify_candidate_formula_fixture",
]
