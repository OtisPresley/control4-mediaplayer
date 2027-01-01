import inspect

from .manager import CONTROL4_VOLUME_MAX_BYTE_DEFAULT, encode_control4_volume


class AmpChannel:
    """Unified single-zone channel wrapper across Control4 Amp, Matrix Switch, and Episode DSP Amp."""

    def __init__(self, manager, channel):
        self._manager = manager
        self._channel = channel
        self._source = 1
        self._volume = 0
        self._volume_mute_fallback = False

    def _has_async_method(self, name: str) -> bool:
        """Return True when the underlying manager implements coroutine method `name`."""
        return inspect.iscoroutinefunction(getattr(self._manager, name, None))

    def _volume_max_byte(self) -> int:
        val = getattr(self._manager, "volume_max_byte", CONTROL4_VOLUME_MAX_BYTE_DEFAULT)
        return val if isinstance(val, int) and not isinstance(val, bool) else CONTROL4_VOLUME_MAX_BYTE_DEFAULT

    @property
    def channel(self):
        return self._channel

    @property
    def source(self):
        return self._source

    async def async_set_source(self, value):
        self._source = value
        if self._has_async_method("async_set_route"):
            return await self._manager.async_set_route(int(self._channel), int(self._source))
        cmd = f"c4.amp.out {int(self._channel):02x} {int(self._source):02x}"
        return await self._manager.async_send_command(cmd)

    @property
    def volume(self):
        return self._volume

    async def async_set_volume(self, value):
        self._volume = value
        pct = max(0, min(100, int(round(float(self._volume) * 100))))
        if self._has_async_method("async_set_zone_volume"):
            return await self._manager.async_set_zone_volume(int(self._channel), pct)
        new_volume_hex = f"{encode_control4_volume(pct, self._volume_max_byte()):02x}"
        cmd = f"c4.amp.chvol {int(self._channel):02x} {new_volume_hex}"
        return await self._manager.async_send_command(cmd)

    async def async_turn_on(self, volume: float | None = None):
        if volume is not None:
            self._volume = volume
        if self._has_async_method("async_turn_zone_on"):
            vol_pct = max(0, min(100, int(round(float(self._volume) * 100)))) if volume is not None else None
            return await self._manager.async_turn_zone_on(
                int(self._channel),
                int(self._source),
                volume_pct=vol_pct,
            )
        if volume is not None:
            await self.async_set_volume(self._volume)
        if self._has_async_method("async_set_power_save"):
            await self._manager.async_set_power_save(False)
        else:
            await self._manager.async_send_command("c4.amp.psave 00 00")
        return await self.async_set_source(self._source)

    async def async_turn_off(self):
        if self._has_async_method("async_turn_zone_off"):
            return await self._manager.async_turn_zone_off(int(self._channel))
        cmd = f"c4.amp.out {int(self._channel):02x} 00"
        return await self._manager.async_send_command(cmd)

    async def async_mute_volume(self, mute: bool):
        if self._has_async_method("async_set_zone_mute"):
            res = await self._manager.async_set_zone_mute(int(self._channel), bool(mute))
            allow_fallback = bool(getattr(self._manager, "supports_volume_mute_fallback", True))
        else:
            val = "01" if mute else "00"
            cmd = f"c4.amp.mute {int(self._channel):02x} {val}"
            res = await self._manager.async_send_command(cmd)
            allow_fallback = True

        # Control4 V1 amps without native mute return n01 or time out; fall back to chvol 0x9b (0%)
        if allow_fallback and (not res or (isinstance(res, str) and "n01" in res)):
            self._volume_mute_fallback = True
            if mute:
                if self._has_async_method("async_set_zone_volume"):
                    return await self._manager.async_set_zone_volume(int(self._channel), 0)
                return await self._manager.async_send_command(f"c4.amp.chvol {int(self._channel):02x} 9b")
            pct = max(0, min(100, int(round(float(self._volume) * 100))))
            if self._has_async_method("async_set_zone_volume"):
                return await self._manager.async_set_zone_volume(int(self._channel), pct)
            return await self._manager.async_send_command(
                f"c4.amp.chvol {int(self._channel):02x} {encode_control4_volume(pct, self._volume_max_byte()):02x}"
            )

        self._volume_mute_fallback = False
        return res


# Backwards-compatible alias for existing imports
control4AmpChannel = AmpChannel
