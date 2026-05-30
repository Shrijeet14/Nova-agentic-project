class NovaBaseError(Exception):
    """Root exception — always carries a human-readable message."""


class OCRError(NovaBaseError):
    pass


class ExtractionError(NovaBaseError):
    pass


class ValidationError(NovaBaseError):
    pass


class RouterError(NovaBaseError):
    pass


class StorageError(NovaBaseError):
    pass


class QueryError(NovaBaseError):
    pass


class GroundingError(NovaBaseError):
    """Raised when a source_quote cannot be located in the OCR text."""
