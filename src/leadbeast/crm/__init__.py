"""M10 CRM adapter + operator console."""

from leadbeast.crm.csv_adapter import CsvCrmAdapter
from leadbeast.crm.espo import EspoCrmAdapter

__all__ = ["CsvCrmAdapter", "EspoCrmAdapter"]
