"""Picks the cheapest way to deliver a request."""
from ..models import PlayRequest, TvCastError
from ..ports import Delivery, DeliveryStrategy, Report


class DeliveryPlanner:
    def __init__(self, strategies: list[DeliveryStrategy]):
        self._strategies = strategies  # cheapest first

    async def prepare(self, request: PlayRequest, report: Report) -> Delivery:
        for strategy in self._strategies:
            if strategy.accepts(request):
                return await strategy.prepare(request, report)
        raise TvCastError("This combination of tracks isn't supported")
