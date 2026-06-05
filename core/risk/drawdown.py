"""Drawdown monitoring and controls.

Monitors portfolio drawdown and enforces trading pauses when limits are exceeded.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal


@dataclass
class DrawdownConfig:
    """Drawdown control configuration.

    Attributes:
        max_daily_drawdown: Maximum daily drawdown before pausing (as percentage, e.g., 0.05 for 5%)
        max_total_drawdown: Maximum total drawdown before kill switch (as percentage)
        trailing_stop_percent: Trailing stop percentage for drawdown protection
        drawdown_recovery_threshold: Recovery threshold for resuming trading (hysteresis).
            Defaults to max_daily_drawdown if None. Trading resumes when drawdown drops
            below this value, which is typically lower than the pause threshold to prevent
            flapping.
        signal_filtering_enabled: When True, drawdown actively filters signals before
            execution. When False, drawdown is tracked but doesn't block trades.
    """

    max_daily_drawdown: Decimal | None = None
    max_total_drawdown: Decimal | None = None
    trailing_stop_percent: Decimal | None = None
    drawdown_recovery_threshold: Decimal | None = None
    signal_filtering_enabled: bool = True


@dataclass
class DrawdownState:
    """Tracks current drawdown state."""

    daily_peak: Decimal = Decimal("0")
    daily_current: Decimal = Decimal("0")
    total_peak: Decimal = Decimal("0")
    total_current: Decimal = Decimal("0")
    current_date: date | None = None
    trading_paused: bool = False
    kill_switch_activated: bool = False
    last_pause_reason: str | None = None
    signal_filtered: bool = False


class DrawdownMonitor:
    """Monitors portfolio drawdown and enforces limits.

    Tracks:
    - Daily drawdown (resets each day)
    - Total drawdown (since inception or last reset)
    - Trading pause states
    """

    def __init__(self, config: DrawdownConfig) -> None:
        """Initialize drawdown monitor.

        Args:
            config: Drawdown control configuration
        """
        self.config = config
        self.state = DrawdownState()

    def update_balance(self, current_balance: Decimal, timestamp: datetime | None = None) -> None:
        """Update current balance and recalculate drawdown.

        Args:
            current_balance: Current portfolio balance
            timestamp: Optional timestamp for the update (defaults to now)
        """
        if timestamp is None:
            timestamp = datetime.now(timezone.utc)

        current_date = timestamp.date()

        # Check if we're on a new day - reset daily tracking
        if self.state.current_date is None or current_date != self.state.current_date:
            self.state.current_date = current_date
            self.state.daily_peak = current_balance
            self.state.daily_current = current_balance
            # Reset daily pause if it was set
            if self.state.trading_paused and not self.state.kill_switch_activated:
                self.state.trading_paused = False
        else:
            # Update daily peak if new high
            if current_balance > self.state.daily_peak:
                self.state.daily_peak = current_balance
            self.state.daily_current = current_balance

        # Update total tracking
        if self.state.total_peak == 0 or current_balance > self.state.total_peak:
            self.state.total_peak = current_balance
        self.state.total_current = current_balance

        # Check limits
        self._check_limits()

    def get_daily_drawdown(self) -> Decimal:
        """Get current daily drawdown as a percentage.

        Returns:
            Daily drawdown percentage (e.g., 0.05 for 5% drawdown)
        """
        if self.state.daily_peak == 0:
            return Decimal("0")

        drawdown = (self.state.daily_peak - self.state.daily_current) / self.state.daily_peak
        return drawdown

    def get_total_drawdown(self) -> Decimal:
        """Get current total drawdown as a percentage.

        Returns:
            Total drawdown percentage (e.g., 0.10 for 10% drawdown)
        """
        if self.state.total_peak == 0:
            return Decimal("0")

        drawdown = (self.state.total_peak - self.state.total_current) / self.state.total_peak
        return drawdown

    def is_daily_drawdown_exceeded(self) -> bool:
        """Check if daily drawdown limit is exceeded.

        Returns:
            True if daily drawdown exceeds configured limit
        """
        if self.config.max_daily_drawdown is None:
            return False

        return self.get_daily_drawdown() > self.config.max_daily_drawdown

    def is_total_drawdown_exceeded(self) -> bool:
        """Check if total drawdown limit is exceeded.

        Returns:
            True if total drawdown exceeds configured limit
        """
        if self.config.max_total_drawdown is None:
            return False

        return self.get_total_drawdown() > self.config.max_total_drawdown

    def is_trading_allowed(self) -> bool:
        """Check if trading is currently allowed.

        Returns:
            False if trading is paused or kill switch is activated
        """
        return not self.state.trading_paused and not self.state.kill_switch_activated

    def check_daily_drawdown(self, current_equity: Decimal, peak_equity: Decimal) -> bool:
        """Check if daily drawdown is within limits.

        Args:
            current_equity: Current equity value
            peak_equity: Peak equity value for the day

        Returns:
            True if within limits, False if exceeded
        """
        if self.config.max_daily_drawdown is None:
            return True

        if peak_equity == 0:
            return True

        drawdown = (peak_equity - current_equity) / peak_equity

        return drawdown <= self.config.max_daily_drawdown

    def check_limits(self, current_equity: Decimal, peak_equity: Decimal) -> bool:
        """Check if equity is within drawdown limits.

        Args:
            current_equity: Current equity value
            peak_equity: Peak equity value

        Returns:
            True if within limits, False if exceeded
        """
        if self.config.max_daily_drawdown is None:
            return True

        if peak_equity == 0:
            return True

        drawdown = (peak_equity - current_equity) / peak_equity

        return drawdown <= self.config.max_daily_drawdown

    def _check_limits(self) -> None:
        """Internal method to check limits and update pause states.
        
        Implements hysteresis: pause at max_daily_drawdown, recover at
        drawdown_recovery_threshold (or max_daily_drawdown if not set).
        """
        # Get recovery threshold (hysteresis)
        recovery_threshold = self.config.drawdown_recovery_threshold
        if recovery_threshold is None:
            recovery_threshold = self.config.max_daily_drawdown if self.config.max_daily_drawdown else Decimal("0")
        
        # Check daily drawdown for PAUSE
        if self.is_daily_drawdown_exceeded():
            self.state.trading_paused = True
            self.state.last_pause_reason = f"daily drawdown {self.get_daily_drawdown():.2%} > {self.config.max_daily_drawdown:.2%}"
        # Check for RECOVERY (hysteresis: recover at lower threshold)
        elif not self.state.kill_switch_activated and self.state.trading_paused:
            current_drawdown = self.get_daily_drawdown()
            if current_drawdown < recovery_threshold:
                self.state.trading_paused = False
                self.state.last_pause_reason = None
        
        # Check total drawdown for KILL SWITCH
        if self.is_total_drawdown_exceeded():
            self.state.trading_paused = True
            self.state.kill_switch_activated = True
            self.state.last_pause_reason = f"total drawdown {self.get_total_drawdown():.2%} > {self.config.max_total_drawdown:.2%}"
        elif not self.state.kill_switch_activated and self.state.trading_paused:
            # Also check total drawdown recovery
            if self.get_total_drawdown() < recovery_threshold:
                self.state.trading_paused = False
                self.state.last_pause_reason = None
        
        # Update signal filtering state
        if self.config.signal_filtering_enabled:
            self.state.signal_filtered = self.state.trading_paused
        else:
            self.state.signal_filtered = False

    def reset_daily(self) -> None:
        """Reset daily drawdown tracking (called at start of new day)."""
        self.state.daily_peak = self.state.daily_current
        if not self.state.kill_switch_activated:
            self.state.trading_paused = False

    def reset_total(self) -> None:
        """Reset total drawdown tracking (use with caution)."""
        self.state.total_peak = self.state.total_current
        self.state.kill_switch_activated = False
        if not self.is_daily_drawdown_exceeded():
            self.state.trading_paused = False


class DrawdownSignalFilter:
    """Active drawdown-based signal filtering.
    
    Filters trading signals based on current drawdown levels.
    When drawdown exceeds the threshold, signals are filtered out
    and trading is paused. When drawdown recovers below the
    recovery threshold, trading resumes.
    
    This is the highest-leverage risk control: without active
    drawdown filtering, the system can keep too many trades open
    during drawdown periods, and Kelly full (1.0) amplifies this effect.
    
    Usage:
        monitor = DrawdownMonitor(config)
        filter = DrawdownSignalFilter(monitor)
        
        # Before executing a trade:
        if filter.should_filter_signal():
            # Skip this signal - drawdown too high
            pass
        else:
            # Execute the trade
            ...
    """
    
    def __init__(
        self,
        monitor: DrawdownMonitor,
        max_daily_drawdown: Decimal | None = None,
        max_total_drawdown: Decimal | None = None,
    ) -> None:
        """Initialize the signal filter.
        
        Args:
            monitor: DrawdownMonitor instance to use for state tracking
            max_daily_drawdown: Override daily drawdown threshold (uses monitor config if None)
            max_total_drawdown: Override total drawdown threshold (uses monitor config if None)
        """
        self.monitor = monitor
        self.max_daily_drawdown = max_daily_drawdown or (
            monitor.config.max_daily_drawdown if monitor.config.max_daily_drawdown else Decimal("0.10")
        )
        self.max_total_drawdown = max_total_drawdown or (
            monitor.config.max_total_drawdown if monitor.config.max_total_drawdown else Decimal("0.10")
        )
    
    def should_filter_signal(self) -> tuple[bool, str]:
        """Check if a signal should be filtered based on drawdown.
        
        Returns:
            Tuple of (should_filter, reason)
            - If should_filter is True, the signal should be blocked
            - reason explains why
        """
        if not self.monitor.config.signal_filtering_enabled:
            return False, "Signal filtering is disabled"
        
        # Check daily drawdown
        if self.max_daily_drawdown is not None:
            daily_dd = self.monitor.get_daily_drawdown()
            if daily_dd > self.max_daily_drawdown:
                return True, (
                    f"Daily drawdown {daily_dd:.2%} exceeds {self.max_daily_drawdown:.2%} threshold"
                )
        
        # Check total drawdown
        if self.max_total_drawdown is not None:
            total_dd = self.monitor.get_total_drawdown()
            if total_dd > self.max_total_drawdown:
                return True, (
                    f"Total drawdown {total_dd:.2%} exceeds {self.max_total_drawdown:.2%} threshold"
                )
        
        # Check if trading is paused
        if self.monitor.state.trading_paused:
            reason = self.monitor.state.last_pause_reason or "Trading paused"
            return True, reason
        
        return False, "Drawdown within limits"
    
    def get_filter_status(self) -> dict:
        """Get current filter status as a dictionary.
        
        Returns:
            Dict with current drawdown state and filter decision
        """
        return {
            "trading_paused": self.monitor.state.trading_paused,
            "kill_switch": self.monitor.state.kill_switch_activated,
            "signal_filtered": self.monitor.state.signal_filtered,
            "daily_drawdown": float(self.monitor.get_daily_drawdown()),
            "total_drawdown": float(self.monitor.get_total_drawdown()),
            "daily_peak": float(self.monitor.state.daily_peak),
            "daily_current": float(self.monitor.state.daily_current),
            "total_peak": float(self.monitor.state.total_peak),
            "total_current": float(self.monitor.state.total_current),
            "last_pause_reason": self.monitor.state.last_pause_reason,
            "signal_filtering_enabled": self.monitor.config.signal_filtering_enabled,
            "max_daily_drawdown": float(self.max_daily_drawdown) if self.max_daily_drawdown else None,
            "max_total_drawdown": float(self.max_total_drawdown) if self.max_total_drawdown else None,
        }
    
    def force_resume(self) -> None:
        """Force resume trading (clears pause state)."""
        self.monitor.state.trading_paused = False
        self.monitor.state.signal_filtered = False
        self.monitor.state.last_pause_reason = None
    
    def force_pause(self, reason: str = "Manual pause") -> None:
        """Force pause trading (sets pause state)."""
        self.monitor.state.trading_paused = True
        self.monitor.state.signal_filtered = True
        self.monitor.state.last_pause_reason = reason
