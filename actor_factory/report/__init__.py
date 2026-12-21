"""Self-contained HTML run report with the drift-escalation UI (LLD §4.2)."""

from actor_factory.report.choices import CHOICES, blocked_reason
from actor_factory.report.exporter import ReportExporter

__all__ = ["CHOICES", "ReportExporter", "blocked_reason"]
