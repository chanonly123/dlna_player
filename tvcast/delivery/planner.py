"""Picks the cheapest way to deliver a request."""
from ..models import PlayRequest, TvCastError
from ..ports import Delivery, DeliveryStrategy, Report


class DeliveryPlanner:
    def __init__(self, strategies: list[DeliveryStrategy]):
        self._strategies = strategies  # cheapest first

    def _choose(self, request: PlayRequest) -> DeliveryStrategy:
        for strategy in self._strategies:
            if strategy.accepts(request):
                return strategy
        raise TvCastError("This combination of tracks isn't supported")

    def kind(self, request: PlayRequest) -> tuple[str, str, bool]:
        """Suffix, MIME type, and whether it must be converted, without preparing it."""
        strategy = self._choose(request)
        return *strategy.kind(request), strategy is not self._strategies[0]

    async def prepare(self, request: PlayRequest, report: Report) -> Delivery:
        return await self._choose(request).prepare(request, report)
