"""Optional local service readings, separate from the normal climate payload."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from time import monotonic

import aiohttp
from pyairstage.airstageApi import ApiError, ApiLocal
from pyairstage.constants import CAPABILITY_NOT_AVAILABLE

_LOGGER = logging.getLogger(__name__)

VERSIONS = {
    "iu_main_ver": "Indoor main firmware",
    "iu_eep_ver": "Indoor EEPROM version",
}
LIMITS = [
    f"iu_tmp_{bound}_{mode}"
    for mode in ("heat", "cool", "auto")
    for bound in ("lo", "hi")
]
SERVICE_FIELDS = {
    "iu_fan_rot1": "Indoor fan rotation",
    "iu_heat_ex_tmp": "Indoor heat exchanger temperature",
    "iu_suct_tmp": "Indoor intake temperature",
    "iu_indoor_tmp_crct": "Corrected indoor temperature",
    "ou_cmp_freq": "Compressor frequency",
    "ou_current": "Outdoor current",
    "ou_fan_rot1": "Outdoor fan rotation",
    "ou_disc_tmp": "Discharge temperature",
    "ou_heat_ex_tmp": "Outdoor heat exchanger temperature",
    "ou_heat_ex_tmp_out": "Outdoor heat exchanger outlet temperature",
    "ou_outdoor_tmp": "Outdoor ambient temperature",
}


def text_value(raw: object) -> str | None:
    """Preserve code formatting and distinguish zero from unsupported values."""
    if not isinstance(raw, (str, int)) or isinstance(raw, bool):
        return None
    value = str(raw).strip()
    return value if value and value != CAPABILITY_NOT_AVAILABLE else None


def number(raw: object) -> int | None:
    """Service values include signed temperatures."""
    value = text_value(raw)
    if value and len(value) <= 20 and value.removeprefix("-").isdecimal():
        return int(value)
    return None


class LocalDiagnostics:
    """Serialise extra reads behind the normal local coordinator refresh."""

    def __init__(self) -> None:
        self.metadata: dict = {}
        self._next_discovery = 0.0
        self._previous: dict[str, int | None] = {}
        self._observed: dict[str, tuple[float, datetime]] = {}
        self._next_read = 0.0

    @property
    def supported(self) -> bool:
        return (
            number(self.metadata.get("iu_has_srv_mntr")) == 1
            or number(self.metadata.get("iu_fan_rot1")) is not None
        )

    async def _read(self, api: ApiLocal, keys: list[str]) -> dict:
        try:
            # pyairstage spaces local requests to avoid adapter disconnects.
            await asyncio.sleep(1)
            async with asyncio.timeout(4):
                result = await api.get_parameters(keys)
            if isinstance(result, dict):
                return result
        except (
            ApiError,
            aiohttp.ClientError,
            TimeoutError,
            OSError,
            ValueError,
            KeyError,
            TypeError,
        ) as err:
            _LOGGER.debug("Optional service read failed: %s", type(err).__name__)
        return {}

    async def discover(self, api: ApiLocal) -> None:
        """Retry empty or failed discovery on later coordinator polls, even at idle."""
        if self.metadata or monotonic() < self._next_discovery:
            return
        keys = [*VERSIONS, *LIMITS, "iu_has_srv_mntr", "iu_fan_rot1"]
        result = await self._read(api, keys)
        if result.keys() & set(keys):
            self.metadata = result
        else:
            self._next_discovery = monotonic() + 120

    def clear(self) -> None:
        self._previous.clear()
        self._observed.clear()
        self._next_read = 0.0

    async def update(
        self, api: ApiLocal, enabled: set[str], parameters: list[dict]
    ) -> None:
        """Only request enabled fields while the reporting head is on."""
        power = next(
            (p.get("value") for p in parameters if p.get("name") == "iu_onoff"), None
        )
        if not enabled or number(power) != 1:
            self.clear()
            return
        for key in self._previous.keys() - enabled:
            self._previous.pop(key)
            self._observed.pop(key, None)
        if monotonic() < self._next_read:
            return
        result = await self._read(api, ["iu_onoff", *sorted(enabled)])
        reported_power = number(result.get("iu_onoff"))
        if reported_power != 1:
            self.clear()
            if reported_power != 0:
                self._next_read = monotonic() + 120
            return
        self._next_read = monotonic() + 30
        self.observe(result, enabled)

    def observe(self, result: dict, enabled: set[str]) -> None:
        """A repeated response can be cached for minutes after shutdown."""
        now = monotonic()
        for key in enabled:
            raw = result.get(key)
            value = number(raw)
            if value is None:
                self._observed.pop(key, None)
                if raw == "":
                    # A blank followed by a number marks a possible refresh.
                    self._previous[key] = None
                else:
                    self._previous.pop(key, None)
                continue
            # The first numeric response is a baseline of unknown age.
            if key in self._previous and value != self._previous[key]:
                self._observed[key] = (now, datetime.now(UTC))
            self._previous[key] = value

    def sample(self, key: str) -> tuple[int, datetime] | None:
        """Allow one observed five-minute refresh cycle plus a minute of grace."""
        observed = self._observed.get(key)
        value = self._previous.get(key)
        if observed and value is not None and monotonic() - observed[0] < 360:
            return value, observed[1]
        return None
