"""Inject only the synthetic scanner and business clock into the ordinary app."""

from fastapi import FastAPI

from twerz.api import create_app
from twerz.ledger import Clock


def fixture_app(clock: Clock) -> FastAPI:
    return create_app(clock, test_scanner=lambda _: True)
