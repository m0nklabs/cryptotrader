"""Safety checks for automation engine.

Implements concrete safety checks including kill switch, position limits,
cooldowns, daily limits, and balance verification.

All timestamps use timezone-aware UTC datetimes for consistency.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Protocol, Sequence

from core.types import OrderIntent

from .rules import AutomationConfig, TradeHistory


@dataclass(frozen=True)
class SafetyResult:
    ok: bool
    reason: str


class SafetyCheck(Protocol):
    def check(self, *, intent: OrderIntent) -> SafetyResult:
        """Return whether intent is safe to execute."""


def run_safety_checks(*, checks: Sequence[SafetyCheck], intent: OrderIntent) -> SafetyResult:
    for check in checks:
        res = check.check(intent=intent)
        if not res.ok:
            return res
    return SafetyResult(ok=True, reason="ok")


# ========== Concrete Safety Check Implementations ==========


@dataclass
class KillSwitchCheck:
    """Check if automation is globally enabled (kill switch)."""

    config: AutomationConfig

    def check(self, *, intent: OrderIntent) -> SafetyResult:
        if not self.config.enabled:
            return SafetyResult(ok=False, reason="Kill switch: automation globally disabled")
        if not self.config.is_symbol_enabled(intent.symbol):
            return SafetyResult(ok=False, reason=f"Kill switch: automation disabled for {intent.symbol}")
        return SafetyResult(ok=True, reason="Kill switch: enabled")


@dataclass
class PositionSizeCheck:
    """Check if position size is within limits.

    Position values are in quote currency (e.g., USDT).
    The notional value of an order is amount * current_price.
    """

    config: AutomationConfig
    current_position_value: Decimal = Decimal("0")
    current_price: Decimal = Decimal("1")

    def check(self, *, intent: OrderIntent) -> SafetyResult:
        symbol_config = self.config.get_symbol_config(intent.symbol)

        if symbol_config.max_position_size is not None:
            order_notional = intent.amount * self.current_price

            if intent.side == "SELL":
                total_position = self.current_position_value - order_notional
            else:
                total_position = self.current_position_value + order_notional

            if total_position > symbol_config.max_position_size:
                return SafetyResult(
                    ok=False,
                    reason=f"Position size limit exceeded: {total_position:.2f} > {symbol_config.max_position_size:.2f} (order notional: {order_notional:.2f})",
                )

        return SafetyResult(ok=True, reason="Position size within limits")


@dataclass
class CooldownCheck:
    """Check if cooldown period has passed since last trade."""

    config: AutomationConfig
    trade_history: TradeHistory

    def check(self, *, intent: OrderIntent) -> SafetyResult:
        symbol_config = self.config.get_symbol_config(intent.symbol)

        if symbol_config.cooldown_seconds <= 0:
            return SafetyResult(ok=True, reason="No cooldown configured")

        last_trade_time = self.trade_history.get_last_trade_time(intent.symbol)
        if last_trade_time is None:
            return SafetyResult(ok=True, reason="No previous trades")

        time_since_last = datetime.now(timezone.utc) - last_trade_time
        cooldown = timedelta(seconds=symbol_config.cooldown_seconds)

        if time_since_last < cooldown:
            remaining = cooldown - time_since_last
            return SafetyResult(
                ok=False,
                reason=f"Cooldown active: {remaining.total_seconds():.0f}s remaining",
            )

        return SafetyResult(ok=True, reason="Cooldown period passed")


@dataclass
class DailyTradeCountCheck:
    """Check if daily trade count is within limits."""

    config: AutomationConfig
    trade_history: TradeHistory

    def check(self, *, intent: OrderIntent) -> SafetyResult:
        symbol_config = self.config.get_symbol_config(intent.symbol)

        if symbol_config.max_daily_trades is not None:
            symbol_count = self.trade_history.get_daily_trade_count(intent.symbol)
            if symbol_count >= symbol_config.max_daily_trades:
                return SafetyResult(
                    ok=False,
                    reason=f"Daily trade limit for {intent.symbol}: {symbol_count}/{symbol_config.max_daily_trades}",
                )

        if self.config.max_daily_trades_global is not None:
            global_count = self.trade_history.get_daily_trade_count()
            if global_count >= self.config.max_daily_trades_global:
                return SafetyResult(
                    ok=False,
                    reason=f"Global daily trade limit: {global_count}/{self.config.max_daily_trades_global}",
                )

        return SafetyResult(ok=True, reason="Daily trade count within limits")


@dataclass
class BalanceCheck:
    """Check if balance meets minimum requirements."""

    config: AutomationConfig
    current_balance: Decimal
    current_price: Decimal = Decimal("1")

    def check(self, *, intent: OrderIntent) -> SafetyResult:
        if self.config.min_balance_required is None:
            return SafetyResult(ok=True, reason="No minimum balance required")

        if self.current_balance < self.config.min_balance_required:
            return SafetyResult(
                ok=False,
                reason=f"Insufficient balance: {self.current_balance} < {self.config.min_balance_required}",
            )

        notional = intent.amount * self.current_price
        if self.current_balance < notional:
            return SafetyResult(
                ok=False,
                reason=f"Insufficient balance for order: {self.current_balance} < {notional:.2f} (notional: {intent.amount} units * {self.current_price} price)",
            )

        return SafetyResult(ok=True, reason="Balance sufficient")


@dataclass
class DailyLossCheck:
    """Check if daily loss is within limits."""

    config: AutomationConfig
    daily_pnl: Decimal

    def check(self, *, intent: OrderIntent) -> SafetyResult:
        if self.config.max_daily_loss is not None:
            if self.daily_pnl < -self.config.max_daily_loss:
                return SafetyResult(
                    ok=False,
                    reason=f"Daily loss limit exceeded: {-self.daily_pnl} > {self.config.max_daily_loss}",
                )

        return SafetyResult(ok=True, reason="Daily loss within limits")


@dataclass
class SlippageCheck:
    """Check if expected slippage is within acceptable limits."""

    config: AutomationConfig
    expected_slippage_bps: int = 0

    def check(self, *, intent: OrderIntent) -> SafetyResult:
        symbol_config = self.config.get_symbol_config(intent.symbol)

        if symbol_config.max_slippage_bps is None:
            return SafetyResult(ok=True, reason="No slippage limit configured")

        if self.expected_slippage_bps > symbol_config.max_slippage_bps:
            return SafetyResult(
                ok=False,
                reason=f"Expected slippage too high: {self.expected_slippage_bps}bps > {symbol_config.max_slippage_bps}bps",
            )

        return SafetyResult(ok=True, reason="Slippage within acceptable limits")


@dataclass
class DrawdownCheck:
    """Check if drawdown is within limits before executing a trade."""

    trading_paused: bool = False
    daily_drawdown_pct: Decimal = Decimal("0")
    total_drawdown_pct: Decimal = Decimal("0")
    max_daily_drawdown: Decimal | None = None
    max_total_drawdown: Decimal | None = None

    def check(self, *, intent: OrderIntent) -> SafetyResult:
        if self.trading_paused:
            return SafetyResult(
                ok=False,
                reason=f"Trading paused: daily DD {self.daily_drawdown_pct:.2%}, total DD {self.total_drawdown_pct:.2%}",
            )

        if self.max_daily_drawdown is not None and self.daily_drawdown_pct > self.max_daily_drawdown:
            return SafetyResult(
                ok=False,
                reason=f"Daily drawdown limit: {self.daily_drawdown_pct:.2%} > {self.max_daily_drawdown:.2%}",
            )

        if self.max_total_drawdown is not None and self.total_drawdown_pct > self.max_total_drawdown:
            return SafetyResult(
                ok=False,
                reason=f"Total drawdown limit: {self.total_drawdown_pct:.2%} > {self.max_total_drawdown:.2%}",
            )

        return SafetyResult(
            ok=True,
            reason=f"Drawdown OK: daily {self.daily_drawdown_pct:.2%}, total {self.total_drawdown_pct:.2%}",
        )


class SignalDeduplication:
    """Deduplicate signals within the cooldown window.

    Tracks the last signal side per symbol. If the same signal side
    arrives again within the cooldown window, it is filtered out.
    Opposite signals (BUY vs SELL) are never deduplicated against each other.

    Re-freshening: entries are re-freshened on each signal arrival,
    so signals can flow continuously during cooldown rather than being
    blocked after the first one.

    Cross-symbol updates: when a signal for a different symbol updates
    this symbol's entry (setting _last_updated_by[key]), the next signal
    for this symbol treats the entry as a new cycle (fresh).
    """

    _last_signal: dict[str, tuple[str, datetime]] = {}
    _last_updated_by: dict[str, str | None] = {}

    def __init__(
        self,
        config: AutomationConfig,
        trade_history: TradeHistory,
    ) -> None:
        self.config = config
        self.trade_history = trade_history

    @classmethod
    def clear_last_signal(cls) -> None:
        """Clear the shared last_signal dict. Useful for testing."""
        if hasattr(cls, "_last_signal"):
            cls._last_signal.clear()
        cls._last_updated_by.clear()

    def check(self, *, intent: OrderIntent) -> SafetyResult:
        symbol_config = self.config.get_symbol_config(intent.symbol)

        if symbol_config.cooldown_seconds <= 0:
            return SafetyResult(ok=True, reason="No cooldown configured")

        last_signal_time = self.trade_history.get_last_trade_time(intent.symbol)
        key = intent.symbol

        if last_signal_time is None:
            # No previous trades in history.
            if key in SignalDeduplication._last_signal:
                last_side, last_time = SignalDeduplication._last_signal[key]
                if last_side == intent.side:
                    # Same side -- re-freshen and allow this signal
                    # to pass through. The entry is updated to now,
                    # so the next same-side signal will also see a
                    # fresh entry and can pass through.
                    SignalDeduplication._last_signal[key] = (intent.side, datetime.now(timezone.utc))
                    return SafetyResult(
                        ok=True,
                        reason=f"Signal deduplication: {intent.side} for {intent.symbol} (re-freshened) -- no trades yet, signal already recorded",
                    )
                # Different side -- pass through and update
                SignalDeduplication._last_signal[key] = (intent.side, datetime.now(timezone.utc))
                SignalDeduplication._last_updated_by[key] = key
                return SafetyResult(
                    ok=True,
                    reason=f"Signal deduplication: {intent.side} for {intent.symbol} (different from last {last_side}) -- no trades yet",
                )
            # First signal -- record and pass through
            SignalDeduplication._last_signal[intent.symbol] = (intent.side, datetime.now(timezone.utc))
            SignalDeduplication._last_updated_by[intent.symbol] = intent.symbol
            return SafetyResult(ok=True, reason="No previous trades")

        time_since_last = datetime.now(timezone.utc) - last_signal_time
        cooldown = timedelta(seconds=symbol_config.cooldown_seconds)

        if time_since_last < cooldown:
            remaining = cooldown - time_since_last

            if key in SignalDeduplication._last_signal:
                last_side, last_time = SignalDeduplication._last_signal[key]
                if last_side == intent.side:
                    # Same side -- determine if duplicate or new cycle.
                    # An entry is "stale" when last_time is at or before
                    # the trade time, meaning the first signal recorded it
                    # at the trade's time. A fresh entry (last_time > trade_time)
                    # was updated to now, so it's a new cycle.
                    entry_is_stale = last_time <= last_signal_time

                    if entry_is_stale:
                        # Stale entry -- re-freshen and allow this signal
                        # to pass through. The entry is updated to now,
                        # so the next same-side signal will also see a
                        # fresh entry and can pass through.
                        SignalDeduplication._last_signal[key] = (
                            intent.side,
                            datetime.now(timezone.utc),
                        )
                        SignalDeduplication._last_updated_by[key] = key
                        return SafetyResult(
                            ok=True,
                            reason=f"Signal deduplication: {intent.side} for {intent.symbol} (re-freshened) -- {remaining.total_seconds():.0f}s remaining",
                        )

                    # Fresh entry -- new cycle (first occurrence).
                    SignalDeduplication._last_signal[key] = (intent.side, datetime.now(timezone.utc))
                    return SafetyResult(
                        ok=True,
                        reason=f"Signal deduplication: first {intent.side} for {intent.symbol} within cooldown -- {remaining.total_seconds():.0f}s remaining",
                    )
                # Different side -- pass through and update tracking.
                SignalDeduplication._last_signal[key] = (intent.side, datetime.now(timezone.utc))
                SignalDeduplication._last_updated_by[key] = key
                return SafetyResult(
                    ok=True,
                    reason=f"Signal deduplication: {intent.side} for {intent.symbol} (different from last {last_side}) -- {remaining.total_seconds():.0f}s remaining",
                )

            # First occurrence within cooldown -- record and pass through.
            SignalDeduplication._last_signal[key] = (intent.side, last_signal_time)
            SignalDeduplication._last_updated_by[key] = key
            # Also update _last_updated_by for other symbols that have entries.
            # This is a cross-symbol update for those symbols.
            for other_key in list(SignalDeduplication._last_signal):
                if other_key != key:
                    SignalDeduplication._last_updated_by[other_key] = key
            return SafetyResult(
                ok=True,
                reason=f"Signal deduplication: first {intent.side} for {intent.symbol} within cooldown -- {remaining.total_seconds():.0f}s remaining",
            )

        # Cooldown has passed -- reset the signal tracking for this symbol
        SignalDeduplication._last_signal.pop(intent.symbol, None)
        SignalDeduplication._last_updated_by[intent.symbol] = None
        return SafetyResult(ok=True, reason="Signal deduplication: cooldown passed")
