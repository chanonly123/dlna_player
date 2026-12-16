"""Decides when enough video is converted to start playing."""
from dataclasses import dataclass


@dataclass(frozen=True)
class BufferPolicy:
    minimum: float = 10.0         # seconds of video always buffered
    safety: float = 0.9           # assume conversion may slow down by 10%
    comfortable_speed: float = 1.2
    measure_for: float = 6.0      # seconds before the speed is trusted

    def target(self, speed: float, duration: float) -> float:
        """Seconds to convert before starting, so playback never catches up.

        With B seconds ready and conversion at speed s, playback at time t needs
        B + s*t >= t for the whole duration D, so B >= D * (1 - s).
        """
        shortfall = max(0.0, 1.0 - speed * self.safety)
        return min(duration, max(self.minimum, duration * shortfall))

    def is_ready(self, encoded: float, elapsed: float, speed: float, duration: float) -> bool:
        if encoded >= duration:
            return True
        if encoded < self.minimum:
            return False
        # A fast start is safe at once; a slow one needs a real measurement
        if elapsed < self.measure_for and speed < 2 * self.comfortable_speed:
            return False
        return encoded >= self.target(speed, duration)

    def is_too_slow(self, elapsed: float, speed: float) -> bool:
        return elapsed >= self.measure_for and speed < self.comfortable_speed
