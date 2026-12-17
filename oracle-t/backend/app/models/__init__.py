from app.models.ai_feedback import AiScoreFeedback, FeedbackKind, FeedbackStatus
from app.models.ai_usage import AiUsageRecord
from app.models.user_action import UserAction
from app.models.tender_view import TenderView
from app.models.compliance_review import ComplianceVerdictReview, ReviewKind, ReviewReason
from app.models.compliance_verdict_cache import ComplianceVerdictCache
from app.models.requirement_triage import RequirementTriage, TriageDecision
from app.models.ai_profile import (
    AiProfileScore,
    EvidenceType,
    Verdict,
    WeakPointSeverity,
)
from app.models.analysis import (
    ComplianceMatrixEntry,
    ComplianceSource,
    ComplianceStatus,
    Criticality,
    OutcomeSource,
    Requirement,
    TenderOutcome,
    WinPercentage,
)
from app.models.company_participation import (
    OUTCOME_LABELS,
    SOURCE_LABELS,
    WINS_ONLY_SOURCES,
    CompanyParticipation,
    ParticipationOutcome,
    ParticipationSource,
)
from app.models.catalog_document import (
    CatalogDocument,
    CatalogDocumentKind,
    CatalogDocumentSource,
    DocumentCheckStatus,
    DocumentDateSource,
)
from app.models.catalog_queue import (
    CatalogLookupTask,
    CatalogQueueReason,
    CatalogQueueStatus,
)
from app.models.company_profile import CompanyProfile
from app.models.market import NicheSource, NicheStatistics, SimilarTender, TenderEmbedding
from app.models.api_client import ApiClient
from app.models.bitrix_deal import BitrixAiRequest, BitrixDealLink
from app.models.integration_setting import (
    AiProviderSettings,
    Bitrix24Settings,
    RusprofileSettings,
    YandexAiStudioSettings,
)
from app.models.job import BackgroundJob, JobKind, JobStatus
from app.models.log import Log
from app.models.meter_market import (
    MeterMarketCodeEntry,
    MeterMarketEdit,
    MeterMarketMarkupRun,
    MeterMarketProposal,
    MeterMarketGroup,
    MeterMarketGroupMember,
    MeterMarketLoad,
    MeterMarketManufacturer,
    MeterMarketModification,
    MeterMarketOrg,
    MeterMarketScoreThreshold,
    MeterMarketType,
    MeterMarketVariant,
    MeterVerification,
    MeterVerificationMonthly,
)
from app.models.manufacturer import (
    CharacteristicSource,
    Manufacturer,
    Product,
    ProductCharacteristic,
    ProductDataSource,
    ProductStatus,
    ReviewStatus,
    SiType,
)
from app.models.notification import (
    Notification,
    NotificationSettings,
    NotificationStatus,
    NotificationTrigger,
)
from app.models.relevance_profile import CollectionTerm, RelevanceProfile, RelevanceProfileMatch
from app.models.region import FederalDistrict, Region, RegionResponsible
from app.models.registry_record import (
    AdmissionRegistry,
    AdmissionRegistryPoll,
    ProductRegistryRecord,
    RegistryPresence,
)
from app.models.search_profile import (
    KeywordMatchMode,
    SearchKeywordGroup,
    SearchProfile,
)
from app.models.source import Source
from app.models.source_credential import SourceCredential
from app.models.tender import RelevanceStatus, Tender, TenderStage
from app.models.tender_bookmark import TenderBookmark
from app.models.tender_tag import TenderTag, TenderTagLink
from app.models.tender_card import TenderCard
from app.models.tender_document import DocumentClass, TenderDocument, TenderDocumentCheck
from app.models.tender_contract_conditions import TenderContractConditions
from app.models.tender_delivery import TenderDeliveryTerms
from app.models.tender_protocol_results import TenderProtocolResults
from app.models.tender_eis_registry import TenderEisRegistry, TenderGuarantee, TenderMailMessage
from app.models.tender_winner import TenderWinner
from app.models.tender_event import EventDelivery, TenderEvent, TenderEventView, TenderMonitor
from app.models.tender_history import HistoryKind, TenderHistoryEntry
from app.models.customer_inn_lookup import CustomerInnLookup
from app.models.tender_position import TenderPosition
from app.models.software_integration import (
    SoftwareIntegration,
    SoftwareIntegrationDocument,
    SoftwareIntegrationPublication,
)
from app.models.upper_software import UpperSoftwareDevice, UpperSoftwareProductLink
from app.models.user import User

__all__ = [
    "ComplianceVerdictCache",
    "MeterMarketGroup",
    "MeterMarketGroupMember",
    "MeterMarketLoad",
    "MeterMarketManufacturer",
    "MeterMarketEdit",
    "MeterMarketMarkupRun",
    "MeterMarketProposal",
    "MeterMarketModification",
    "MeterMarketOrg",
    "MeterMarketScoreThreshold",
    "MeterMarketType",
    "MeterMarketVariant",
    "MeterVerification",
    "MeterVerificationMonthly",
    "AiUsageRecord",
    "Bitrix24Settings",
    "BitrixDealLink",
    "AiScoreFeedback",
    "FeedbackKind",
    "FeedbackStatus",
    "ComplianceVerdictReview",
    "ReviewKind",
    "ReviewReason",
    "User",
    "UserAction",
    "TenderView",
    "Region",
    "AdmissionRegistry",
    "ProductRegistryRecord",
    "AdmissionRegistryPoll",
    "RegistryPresence",
    "FederalDistrict",
    "RegionResponsible",
    "Log",
    "SearchProfile",
    "SearchKeywordGroup",
    "KeywordMatchMode",
    "Source",
    "SourceCredential",
    "Tender",
    "TenderStage",
    "RelevanceStatus",
    "TenderCard",
    "TenderPosition",
    "TenderDocument",
    "TenderDocumentCheck",
    "DocumentClass",
    "TenderHistoryEntry",
    "EventDelivery",
    "TenderContractConditions",
    "TenderDeliveryTerms",
    "TenderEvent",
    "TenderProtocolResults",
    "TenderEisRegistry",
    "TenderWinner",
    "TenderGuarantee",
    "TenderMailMessage",
    "TenderMonitor",
    "TenderEventView",
    "HistoryKind",
    "Manufacturer",
    "SiType",
    "Product",
    "CharacteristicSource",
    "ProductDataSource",
    "ProductStatus",
    "ReviewStatus",
    "CatalogDocument",
    "CatalogDocumentKind",
    "CatalogDocumentSource",
    "DocumentCheckStatus",
    "DocumentDateSource",
    "CatalogLookupTask",
    "CatalogQueueReason",
    "CatalogQueueStatus",
    "ProductCharacteristic",
    "AiProviderSettings",
    "RusprofileSettings",
    "YandexAiStudioSettings",
    "Requirement",
    "ComplianceMatrixEntry",
    "WinPercentage",
    "TenderOutcome",
    "OutcomeSource",
    "CompanyProfile",
    "CompanyParticipation",
    "ParticipationOutcome",
    "ParticipationSource",
    "OUTCOME_LABELS",
    "SOURCE_LABELS",
    "WINS_ONLY_SOURCES",
    "AiProfileScore",
    "Verdict",
    "WeakPointSeverity",
    "EvidenceType",
    "TenderEmbedding",
    "SimilarTender",
    "NicheStatistics",
    "NicheSource",
    "Criticality",
    "ComplianceStatus",
    "ComplianceSource",
    "ApiClient",
    "BackgroundJob",
    "JobKind",
    "JobStatus",
    "Notification",
    "NotificationSettings",
    "NotificationStatus",
    "NotificationTrigger",
    "TenderBookmark",
    "TenderTag",
    "TenderTagLink",
    "UpperSoftwareDevice",
    "UpperSoftwareProductLink",
    "RelevanceProfile",
    "RelevanceProfileMatch",
    "CollectionTerm",
    "CustomerInnLookup",
]
