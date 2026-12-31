"""The energy of each device as long-term statistics, for the Energy dashboard.

A device is recognized only after it has finished, so a normal sensor would show
its energy too late. Statistics can be written for the hour in which it ran, also
for the past, and corrected if the user changes an answer."""

from __future__ import annotations

from collections.abc import Collection, Iterable
from datetime import datetime

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.models import (
    StatisticData,
    StatisticMeanType,
    StatisticMetaData,
)
from homeassistant.components.recorder.statistics import (
    async_add_external_statistics,
    statistics_during_period,
)
from homeassistant.const import UnitOfEnergy
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from homeassistant.util import slugify

from .const import DOMAIN
from .core.energy import HOUR, by_hour
from .core.runs import Run


def statistic_id(name: str) -> str:
    return f"{DOMAIN}:{slugify(name)}"


class DeviceEnergy:
    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass
        # What is in the database already: the sum after each hour
        self._written: dict[str, dict[int, float]] = {}

    async def async_write(
        self, name: str, runs: Iterable[Run], since: datetime, until: datetime
    ) -> None:
        """Writes what is new or different, for all hours that were looked at."""
        statistic = statistic_id(name)
        first = int(since.timestamp() // HOUR) * HOUR
        written = self._written.get(statistic)
        if written is None:
            written = self._written[statistic] = {}
        used = by_hour(runs)
        total = written.get(first - HOUR)
        if total is None:
            # Older runs are not kept, but their energy is still in the sum.
            total = await self._sum_before(statistic, first)
        rows: list[StatisticData] = []
        for hour in range(first, int(until.timestamp()) + 1, HOUR):
            total += used.get(hour, 0.0)
            if abs(written.get(hour, -1.0) - total) > 1e-6:
                written[hour] = total
                start = dt_util.utc_from_timestamp(hour)
                rows.append(StatisticData(start=start, state=total, sum=total))
        if rows:
            async_add_external_statistics(
                self._hass,
                StatisticMetaData(
                    mean_type=StatisticMeanType.NONE,
                    has_sum=True,
                    name=name,
                    source=DOMAIN,
                    statistic_id=statistic,
                    unit_class="energy",
                    unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
                ),
                rows,
            )

    async def _sum_before(self, statistic: str, first: int) -> float:
        def read() -> float:
            rows = statistics_during_period(
                self._hass,
                dt_util.utc_from_timestamp(first - HOUR),
                dt_util.utc_from_timestamp(first),
                {statistic},
                "hour",
                None,
                {"sum"},
            ).get(statistic, [])
            return (rows[-1].get("sum") or 0.0) if rows else 0.0

        return await get_instance(self._hass).async_add_executor_job(read)

    def forget(self, names: Collection[str]) -> None:
        statistics = [statistic_id(name) for name in names]
        for statistic in statistics:
            self._written.pop(statistic, None)
        if statistics:
            get_instance(self._hass).async_clear_statistics(statistics)
