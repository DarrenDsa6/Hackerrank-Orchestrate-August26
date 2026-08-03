"""Custom exception types shared across the application."""


class DataLoadError(Exception):
    """Raised when a dataset file cannot be loaded after all retry attempts fail."""
