"""Moves everything out of the tool that a shop used before.

Every source is a package with the same three parts: a Client that only reads, the names of its PARTS, and run().
"""

from email_marketing.importers import klaviyo
from email_marketing.importers.base import ImportFailed

SOURCES = {"klaviyo": klaviyo}

__all__ = ["SOURCES", "ImportFailed"]
