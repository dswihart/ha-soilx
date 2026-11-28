"""Polls the meter: connect, ask for one reading, disconnect.

The meter accepts a single Bluetooth connection, so the connection is closed after every read. That leaves the gaps the
manufacturer's phone app needs if you want to use it too.

A single missed read (a Bluetooth proxy busy for a moment, a reply that never came) keeps the last reading instead of
making every entity unavailable; only MAX_MISSED_READS failures in a row do that. When the meter starts advertising again
after being unreachable, it is read straight away instead of at the next poll.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from typing import TYPE_CHECKING

from bleak.exc import BleakError
from bleak_retry_connector import BleakClientWithServiceCache, establish_connection
from homeassistant.components import bluetooth
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL, DOMAIN
from .protocol import NOTIFY_UUID, POLL_REQUESTS, WRITE_UUID, SoilXReading, try_parse_reply

if TYPE_CHECKING:
    from . import SoilXConfigEntry

_LOGGER = logging.getLogger(__name__)
REPLY_TIMEOUT = 10.0
MAX_MISSED_READS = 3  # failed polls in a row before the entities go unavailable


class SoilXCoordinator(DataUpdateCoordinator[SoilXReading]):
    config_entry: "SoilXConfigEntry"

    def __init__(self, hass: HomeAssistant, entry: "SoilXConfigEntry") -> None:
        interval = int(entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL))
        super().__init__(hass, _LOGGER, name=DOMAIN, config_entry=entry, update_interval=timedelta(seconds=interval))
        assert entry.unique_id is not None
        self.address: str = entry.unique_id
        self._lock = asyncio.Lock()
        self._seq = 0
        self._missed = 0
        self._unsub_adv: CALLBACK_TYPE | None = None

    @callback
    def async_start_advert_watch(self) -> None:
        """Read the meter as soon as it advertises again after a failed poll."""
        self._unsub_adv = bluetooth.async_register_callback(
            self.hass,
            self._async_on_advert,
            bluetooth.BluetoothCallbackMatcher(address=self.address, connectable=True),
            bluetooth.BluetoothScanningMode.ACTIVE,
        )

    @callback
    def async_stop_advert_watch(self) -> None:
        if self._unsub_adv is not None:
            self._unsub_adv()
            self._unsub_adv = None

    @callback
    def _async_on_advert(self, _info: bluetooth.BluetoothServiceInfoBleak, _change: bluetooth.BluetoothChange) -> None:
        if self._missed and not self._lock.locked():
            self.hass.async_create_task(self.async_request_refresh())

    async def _async_update_data(self) -> SoilXReading:
        try:
            reading = await self._async_read()
        except UpdateFailed as err:
            self._missed += 1
            if self.data is not None and self._missed < MAX_MISSED_READS:
                _LOGGER.debug("Missed read %s of %s, keeping the last reading: %s", self._missed, MAX_MISSED_READS, err)
                return self.data
            raise
        self._missed = 0
        return reading

    async def _async_read(self) -> SoilXReading:
        async with self._lock:
            device = bluetooth.async_ble_device_from_address(self.hass, self.address, connectable=True)
            if device is None:
                raise UpdateFailed("The meter is not in range or is asleep (it switches off after a few minutes on battery)")
            try:
                client = await establish_connection(BleakClientWithServiceCache, device, self.address, max_attempts=3)
            except (BleakError, TimeoutError, asyncio.TimeoutError) as err:
                raise UpdateFailed(f"Could not connect to the meter: {err}") from err
            future: asyncio.Future[SoilXReading] = self.hass.loop.create_future()

            def _on_notify(_char, data: bytearray) -> None:
                reading = try_parse_reply(bytes(data))
                if reading is not None and not future.done():
                    future.set_result(reading)

            try:
                await client.start_notify(NOTIFY_UUID, _on_notify)
                request = POLL_REQUESTS[self._seq % len(POLL_REQUESTS)]
                self._seq += 1
                await client.write_gatt_char(WRITE_UUID, request, response=True)
                return await asyncio.wait_for(future, REPLY_TIMEOUT)
            except (BleakError, TimeoutError, asyncio.TimeoutError) as err:
                raise UpdateFailed(f"The meter did not answer: {err}") from err
            finally:
                try:
                    await client.disconnect()
                except BleakError:  # already gone
                    pass
