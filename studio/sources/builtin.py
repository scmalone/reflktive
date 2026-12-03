"""Sources that Studio itself polls. U11 registers the usage source;
U15 the weather source; U19 the system source; U25 the news source; U27 the service status
source; U28 the sports scores source; U1
registered nothing."""
from __future__ import annotations

from studio.sources.news import NewsSource
from studio.sources.service_status import ServiceStatusSource
from studio.sources.sports_scores import SportsScoresSource
from studio.sources.sessions import SessionsSource
from studio.sources.system import SystemSource
from studio.sources.usage import QuotaUsageSource
from studio.sources.weather import OpenMeteoSource

BUILTIN_SOURCES: list = [
    QuotaUsageSource(),
    SessionsSource(),
    OpenMeteoSource(),
    SystemSource(),
    NewsSource(),
    ServiceStatusSource(),
    SportsScoresSource(),
]
