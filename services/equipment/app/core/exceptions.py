"""Kept so moved Part 1 code can import from its old path; the code lives in shared."""

from shared.exceptions import AppError, http_error, install_exception_handlers

__all__ = ["AppError", "http_error", "install_exception_handlers"]
