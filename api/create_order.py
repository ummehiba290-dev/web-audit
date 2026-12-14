"""Compatibility route for hosted NOWPayments invoice creation.

The shared handler supports OPTIONS preflight and POST create/IPN actions.
"""
from api.crypto_checkout import handler
