"""Anwendungsaufbau: Katalog, Suche, Engine und Dienste (mit austauschbaren Backends für Tests)."""

from __future__ import annotations

from dataclasses import dataclass, field

from backend.core.catalog import Catalog, load_catalog
from backend.core.search import Searcher

from .config import Settings, load_settings
from .expert_test.dev_service import DevRecordingService, build_dev_service
from .expert_test.service import ExpertTestService, build_expert_service, build_store
from .services.compatibility_engine import CompatibilityEngine
from .services.data_reports import DataReportResolver
from .services.dataset_search import DatasetSearch
from .services.embeddings import Embedder, EmbeddingIndex, OpenAIEmbedder
from .services.recommendation import RecommendationService
from .services.research_analyzer import AnalyzerBackend, OpenAIAnalyzer, ResearchAnalyzer


@dataclass
class Services:
    settings: Settings
    catalog: Catalog
    analyzer: ResearchAnalyzer
    embeddings: EmbeddingIndex
    search: DatasetSearch
    engine: CompatibilityEngine
    recommender: RecommendationService
    reports: DataReportResolver = field(default_factory=DataReportResolver)
    expert: ExpertTestService | None = None  # nur bei EXPERT_TEST_MODE_FINAL (Wiedergabe)
    dev: DevRecordingService | None = None  # nur bei EXPERT_TEST_MODE_DEV (Aufzeichnung)


def build_services(settings: Settings | None = None, analyzer_backend: AnalyzerBackend | None = None,
                   embedder: Embedder | None = None, use_openai: bool = True) -> Services:
    """Baut alle Dienste. `use_openai=False` verhindert die Erzeugung von OpenAI-Clients (Tests)."""
    settings = settings or load_settings()
    catalog = load_catalog(settings.datasets_path, settings.mapping_path)
    if use_openai and settings.llm_configured:
        key = settings.openai_api_key or ""
        analyzer_backend = analyzer_backend or OpenAIAnalyzer(key, settings.openai_model, settings.openai_timeout_s)
        embedder = embedder or OpenAIEmbedder(key, settings.embedding_model, settings.openai_timeout_s)
    analyzer = ResearchAnalyzer(analyzer_backend)
    embeddings = EmbeddingIndex(catalog, embedder, settings.embedding_model if embedder else "none",
                                settings.cache_dir)
    search = DatasetSearch(catalog, Searcher(catalog), embeddings)
    engine = CompatibilityEngine(catalog)
    services = Services(settings, catalog, analyzer, embeddings, search, engine, RecommendationService(search, engine))
    if settings.expert_test_mode_final:
        services.expert = build_expert_service(settings, llm_configured=analyzer.llm_configured,
                                               semantic_search_configured=embeddings.configured)
    elif settings.expert_test_mode_dev:
        services.dev = build_dev_service(settings, build_store(settings), llm_configured=analyzer.llm_configured,
                                         semantic_search_configured=embeddings.configured)
    return services
