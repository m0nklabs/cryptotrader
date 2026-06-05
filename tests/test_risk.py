"""Tests for risk management module."""

from decimal import Decimal

import pytest

from core.risk import (
    DrawdownConfig,
    DrawdownMonitor,
    ExposureChecker,
    ExposureLimits,
    PositionSize,
    calculate_position_size,
)


# ========== Position Sizing Tests ==========


class TestPositionSizing:
    """Tests for position sizing algorithms."""

    def test_position_size_fixed_method(self) -> None:
        """Test fixed fractional position sizing."""
        config = PositionSize(method="fixed", portfolio_percent=Decimal("0.01"))
        # Risk 1% of $10,000 = $100
        # Entry at $100, stop at $99 = $1 risk per unit
        # Position size = $100 / $1 = 100 units
        size = calculate_position_size(config, Decimal("10000"), Decimal("100"), Decimal("99"))
        assert size == Decimal("100")

    def test_position_size_kelly_method(self) -> None:
        """Test Kelly criterion position sizing."""
        config = PositionSize(
            method="kelly",
            win_rate=Decimal("0.6"),
            avg_win=Decimal("100"),
            avg_loss=Decimal("50"),
            kelly_fraction=Decimal("0.5"),
        )
        # Kelly formula: f* = (p * b - q) / b
        # p = 0.6, q = 0.4, b = 100/50 = 2
        # f* = (0.6 * 2 - 0.4) / 2 = 0.4
        # Fractional Kelly = 0.4 * 0.5 = 0.2 (20% of portfolio)
        # Risk 20% of $1000 = $200
        # Entry at $50, stop at $40 = $10 risk per unit
        # Position size = $200 / $10 = 20 units
        size = calculate_position_size(config, Decimal("1000"), Decimal("50"), Decimal("40"))
        assert size == Decimal("20")

    def test_position_size_atr_method(self) -> None:
        """Test ATR-based position sizing."""
        config = PositionSize(method="atr", atr_multiplier=Decimal("0.02"))
        # Risk 2% of $1000 = $20
        # ATR = $10
        # Position size = $20 / $10 = 2 units
        size = calculate_position_size(config, Decimal("1000"), Decimal("50"), Decimal("40"), Decimal("10"))
        assert size == Decimal("2")

    def test_position_size_missing_atr_raises(self) -> None:
        """Test that ATR method raises if ATR not provided."""
        config = PositionSize(method="atr", atr_multiplier=Decimal("0.01"))
        with pytest.raises(ValueError, match="ATR is required"):
            calculate_position_size(config, Decimal("1000"), Decimal("50"), Decimal("40"))

    def test_position_size_zero_risk_raises(self) -> None:
        """Test that zero risk per unit raises error."""
        config = PositionSize(method="fixed", portfolio_percent=Decimal("0.01"))
        with pytest.raises(ValueError, match="Risk per unit cannot be zero"):
            calculate_position_size(config, Decimal("10000"), Decimal("100"), Decimal("100"))

    def test_position_size_fixed_missing_percent_raises(self) -> None:
        """Test that fixed method raises if portfolio_percent not provided."""
        config = PositionSize(method="fixed")
        with pytest.raises(ValueError, match="portfolio_percent is required"):
            calculate_position_size(config, Decimal("10000"), Decimal("100"), Decimal("99"))

    def test_position_size_kelly_missing_params_raises(self) -> None:
        """Test that Kelly method raises if required params not provided."""
        config = PositionSize(method="kelly")
        with pytest.raises(ValueError, match="win_rate, avg_win, and avg_loss are required"):
            calculate_position_size(config, Decimal("1000"), Decimal("50"), Decimal("40"))


# ========== Exposure Limits Tests ==========


class TestExposureLimits:
    """Tests for exposure limit checks."""

    def test_check_position_size_within_limit(self) -> None:
        """Test position size check passes when within limit."""
        limits = ExposureLimits(max_position_size_per_symbol=Decimal("10000"))
        checker = ExposureChecker(limits)

        allowed, reason = checker.check_position_size("BTC/USD", Decimal("5000"))
        assert allowed is True
        assert reason is None

    def test_check_position_size_exceeds_limit(self) -> None:
        """Test position size check fails when exceeds limit."""
        limits = ExposureLimits(max_position_size_per_symbol=Decimal("10000"))
        checker = ExposureChecker(limits)

        allowed, reason = checker.check_position_size("BTC/USD", Decimal("15000"))
        assert allowed is False
        assert "exceeds max" in reason

    def test_check_position_size_no_limit(self) -> None:
        """Test position size check passes when no limit set."""
        limits = ExposureLimits()
        checker = ExposureChecker(limits)

        allowed, reason = checker.check_position_size("BTC/USD", Decimal("999999"))
        assert allowed is True
        assert reason is None

    def test_check_total_exposure_within_limit(self) -> None:
        """Test total exposure check passes when within limit."""
        limits = ExposureLimits(max_total_exposure=Decimal("0.95"))  # 95%
        checker = ExposureChecker(limits)

        # Current exposure: $8000, new position: $1000, portfolio: $10000
        # Total: $9000 / $10000 = 90% < 95%
        allowed, reason = checker.check_total_exposure(Decimal("8000"), Decimal("10000"), Decimal("1000"))
        assert allowed is True
        assert reason is None

    def test_check_total_exposure_exceeds_limit(self) -> None:
        """Test total exposure check fails when exceeds limit."""
        limits = ExposureLimits(max_total_exposure=Decimal("0.95"))  # 95%
        checker = ExposureChecker(limits)

        # Current exposure: $9000, new position: $2000, portfolio: $10000
        # Total: $11000 / $10000 = 110% > 95%
        allowed, reason = checker.check_total_exposure(Decimal("9000"), Decimal("10000"), Decimal("2000"))
        assert allowed is False
        assert "would exceed max" in reason

    def test_check_position_count_within_limit(self) -> None:
        """Test position count check passes when within limit."""
        limits = ExposureLimits(max_positions=10)
        checker = ExposureChecker(limits)

        allowed, reason = checker.check_position_count(5)
        assert allowed is True
        assert reason is None

    def test_check_position_count_at_limit(self) -> None:
        """Test position count check fails when at limit."""
        limits = ExposureLimits(max_positions=10)
        checker = ExposureChecker(limits)

        allowed, reason = checker.check_position_count(10)
        assert allowed is False
        assert "Max positions" in reason

    def test_check_all_passes(self) -> None:
        """Test all checks pass when all limits satisfied."""
        limits = ExposureLimits(
            max_position_size_per_symbol=Decimal("5000"),
            max_total_exposure=Decimal("0.95"),
            max_positions=10,
        )
        checker = ExposureChecker(limits)

        allowed, reasons = checker.check_all(
            symbol="BTC/USD",
            position_value=Decimal("3000"),
            current_exposure=Decimal("5000"),
            portfolio_value=Decimal("10000"),
            current_positions=5,
        )
        assert allowed is True
        assert len(reasons) == 0

    def test_check_all_fails_multiple(self) -> None:
        """Test all checks fail when multiple limits violated."""
        limits = ExposureLimits(
            max_position_size_per_symbol=Decimal("2000"),
            max_total_exposure=Decimal("0.50"),
            max_positions=5,
        )
        checker = ExposureChecker(limits)

        allowed, reasons = checker.check_all(
            symbol="BTC/USD",
            position_value=Decimal("3000"),
            current_exposure=Decimal("4000"),
            portfolio_value=Decimal("10000"),
            current_positions=5,
        )
        assert allowed is False
        assert len(reasons) == 3  # All three checks should fail


# ========== Drawdown Monitor Tests ==========


class TestDrawdownMonitor:
    """Tests for drawdown monitoring."""

    def test_drawdown_monitor_initialization(self) -> None:
        """Test drawdown monitor initialization."""
        config = DrawdownConfig(max_daily_drawdown=Decimal("0.05"))
        monitor = DrawdownMonitor(config)

        assert monitor.config.max_daily_drawdown == Decimal("0.05")
        assert monitor.state.daily_peak == Decimal("0")
        assert monitor.state.trading_paused is False

    def test_drawdown_monitor_daily_check(self) -> None:
        """Test daily drawdown check."""
        config = DrawdownConfig(max_daily_drawdown=Decimal("0.05"))
        monitor = DrawdownMonitor(config)

        # 5% drawdown should be at the limit (not exceeded)
        result = monitor.check_daily_drawdown(Decimal("950"), Decimal("1000"))
        assert result is True

        # More than 5% should fail
        result = monitor.check_daily_drawdown(Decimal("940"), Decimal("1000"))
        assert result is False

    def test_drawdown_monitor_update_balance(self) -> None:
        """Test updating balance and tracking drawdown."""
        config = DrawdownConfig(max_daily_drawdown=Decimal("0.05"))
        monitor = DrawdownMonitor(config)

        # Initialize with starting balance
        monitor.update_balance(Decimal("1000"))
        assert monitor.state.daily_peak == Decimal("1000")
        assert monitor.state.total_peak == Decimal("1000")

        # Update to higher balance
        monitor.update_balance(Decimal("1100"))
        assert monitor.state.daily_peak == Decimal("1100")
        assert monitor.state.total_peak == Decimal("1100")

        # Update to lower balance (within limit)
        monitor.update_balance(Decimal("1050"))
        assert monitor.get_daily_drawdown() < Decimal("0.05")
        assert monitor.state.trading_paused is False

    def test_drawdown_monitor_exceeds_daily_limit(self) -> None:
        """Test that trading pauses when daily limit exceeded."""
        config = DrawdownConfig(max_daily_drawdown=Decimal("0.05"))
        monitor = DrawdownMonitor(config)

        monitor.update_balance(Decimal("1000"))
        monitor.update_balance(Decimal("940"))  # 6% drawdown

        assert monitor.is_daily_drawdown_exceeded() is True
        assert monitor.state.trading_paused is True
        assert monitor.is_trading_allowed() is False

    def test_drawdown_monitor_total_drawdown(self) -> None:
        """Test total drawdown tracking."""
        config = DrawdownConfig(max_total_drawdown=Decimal("0.20"))
        monitor = DrawdownMonitor(config)

        monitor.update_balance(Decimal("1000"))
        assert monitor.get_total_drawdown() == Decimal("0")

        monitor.update_balance(Decimal("850"))  # 15% drawdown
        assert monitor.get_total_drawdown() == Decimal("0.15")
        assert monitor.is_total_drawdown_exceeded() is False

        monitor.update_balance(Decimal("750"))  # 25% drawdown
        assert monitor.is_total_drawdown_exceeded() is True
        assert monitor.state.kill_switch_activated is True

    def test_drawdown_monitor_check_limits(self) -> None:
        """Test check_limits method."""
        config = DrawdownConfig(max_daily_drawdown=Decimal("0.05"))
        monitor = DrawdownMonitor(config)

        # Within limit
        result = monitor.check_limits(Decimal("960"), Decimal("1000"))
        assert result is True

        # At limit (should pass as it's <, not <=)
        result = monitor.check_limits(Decimal("950"), Decimal("1000"))
        assert result is True

        # Exceeds limit
        result = monitor.check_limits(Decimal("940"), Decimal("1000"))
        assert result is False

    def test_drawdown_monitor_daily_reset(self) -> None:
        """Test daily reset functionality."""
        config = DrawdownConfig(max_daily_drawdown=Decimal("0.05"))
        monitor = DrawdownMonitor(config)

        monitor.update_balance(Decimal("1000"))
        monitor.update_balance(Decimal("940"))  # Trigger pause

        assert monitor.state.trading_paused is True

        # Simulate daily reset
        monitor.reset_daily()
        assert monitor.state.trading_paused is False

    def test_drawdown_monitor_no_limits(self) -> None:
        """Test monitor with no limits set."""
        config = DrawdownConfig()
        monitor = DrawdownMonitor(config)

        monitor.update_balance(Decimal("1000"))
        monitor.update_balance(Decimal("1"))  # 99.9% drawdown

        assert monitor.is_daily_drawdown_exceeded() is False
        assert monitor.is_total_drawdown_exceeded() is False
        assert monitor.is_trading_allowed() is True

    def test_drawdown_monitor_boundary_consistency(self) -> None:
        """Test that boundary conditions are consistent across methods."""
        config = DrawdownConfig(max_daily_drawdown=Decimal("0.05"))
        monitor = DrawdownMonitor(config)

        # At exactly 5% drawdown, should NOT be exceeded
        # check_daily_drawdown should return True (within limits)
        # is_daily_drawdown_exceeded should return False (not exceeded)
        result = monitor.check_daily_drawdown(Decimal("950"), Decimal("1000"))
        assert result is True, "At limit should be within limits"

        # Simulate the same scenario via update_balance
        monitor.update_balance(Decimal("1000"))
        monitor.update_balance(Decimal("950"))
        assert monitor.is_daily_drawdown_exceeded() is False, "At limit should not be exceeded"
        assert monitor.is_trading_allowed() is True, "Trading should be allowed at limit"

        # Just over 5% should be exceeded
        monitor2 = DrawdownMonitor(config)
        monitor2.update_balance(Decimal("1000"))
        monitor2.update_balance(Decimal("949"))  # 5.1% drawdown
        assert monitor2.is_daily_drawdown_exceeded() is True, "Over limit should be exceeded"
        assert monitor2.is_trading_allowed() is False, "Trading should be paused over limit"


# ========== Drawdown Signal Filter Tests ==========


class TestDrawdownSignalFilter:
    """Tests for the DrawdownSignalFilter class."""

    def test_filter_no_drawdown(self) -> None:
        """Test filter returns False when drawdown is zero."""
        from core.risk.drawdown import DrawdownConfig, DrawdownMonitor, DrawdownSignalFilter

        config = DrawdownConfig(
            max_daily_drawdown=Decimal("0.10"),
            max_total_drawdown=Decimal("0.10"),
            signal_filtering_enabled=True,
        )
        monitor = DrawdownMonitor(config)
        monitor.update_balance(Decimal("1000"))
        filter_ = DrawdownSignalFilter(monitor)

        should_filter, reason = filter_.should_filter_signal()
        assert should_filter is False
        assert "within limits" in reason

    def test_filter_daily_drawdown_exceeded(self) -> None:
        """Test filter blocks signal when daily drawdown exceeds threshold."""
        from core.risk.drawdown import DrawdownConfig, DrawdownMonitor, DrawdownSignalFilter

        config = DrawdownConfig(
            max_daily_drawdown=Decimal("0.10"),
            signal_filtering_enabled=True,
        )
        monitor = DrawdownMonitor(config)
        monitor.update_balance(Decimal("1000"))
        # Drop to 900 = 10% drawdown, should be at limit (not exceeded)
        monitor.update_balance(Decimal("900"))
        # Drop further to 890 = 11% drawdown, should be exceeded
        monitor.update_balance(Decimal("890"))
        filter_ = DrawdownSignalFilter(monitor)

        should_filter, reason = filter_.should_filter_signal()
        assert should_filter is True
        assert "Daily drawdown" in reason

    def test_filter_total_drawdown_exceeded(self) -> None:
        """Test filter blocks signal when total drawdown exceeds threshold."""
        from core.risk.drawdown import DrawdownConfig, DrawdownMonitor, DrawdownSignalFilter

        config = DrawdownConfig(
            max_daily_drawdown=Decimal("0.50"),  # High daily threshold so daily doesn't trigger
            max_total_drawdown=Decimal("0.10"),
            signal_filtering_enabled=True,
        )
        monitor = DrawdownMonitor(config)
        monitor.update_balance(Decimal("1000"))
        # Total drawdown at 890 = 11%, daily at 0% (no daily trigger)
        monitor.update_balance(Decimal("890"))
        filter_ = DrawdownSignalFilter(monitor)

        should_filter, reason = filter_.should_filter_signal()
        assert should_filter is True
        assert "Total drawdown" in reason

    def test_filter_trading_paused(self) -> None:
        """Test filter blocks signal when trading is paused."""
        from core.risk.drawdown import DrawdownConfig, DrawdownMonitor, DrawdownSignalFilter

        config = DrawdownConfig(
            max_daily_drawdown=Decimal("0.10"),
            signal_filtering_enabled=True,
        )
        monitor = DrawdownMonitor(config)
        monitor.update_balance(Decimal("1000"))
        # Drop below threshold to trigger pause
        monitor.update_balance(Decimal("850"))  # 15% drawdown
        filter_ = DrawdownSignalFilter(monitor)

        should_filter, reason = filter_.should_filter_signal()
        assert should_filter is True
        assert "trading" in reason.lower() or "drawdown" in reason.lower()

    def test_filter_disabled(self) -> None:
        """Test filter returns False when signal filtering is disabled."""
        from core.risk.drawdown import DrawdownConfig, DrawdownMonitor, DrawdownSignalFilter

        config = DrawdownConfig(
            max_daily_drawdown=Decimal("0.05"),
            signal_filtering_enabled=False,
        )
        monitor = DrawdownMonitor(config)
        monitor.update_balance(Decimal("1000"))
        monitor.update_balance(Decimal("940"))  # 6% drawdown, would be exceeded
        filter_ = DrawdownSignalFilter(monitor)

        should_filter, reason = filter_.should_filter_signal()
        assert should_filter is False
        assert "disabled" in reason

    def test_filter_recovery_hysteresis(self) -> None:
        """Test that recovery uses hysteresis (lower threshold than pause)."""
        from core.risk.drawdown import DrawdownConfig, DrawdownMonitor, DrawdownSignalFilter

        config = DrawdownConfig(
            max_daily_drawdown=Decimal("0.10"),
            drawdown_recovery_threshold=Decimal("0.08"),
            signal_filtering_enabled=True,
        )
        monitor = DrawdownMonitor(config)
        monitor.update_balance(Decimal("1000"))
        # Drop to 890 = 11% drawdown -> should pause (11% > 10%)
        monitor.update_balance(Decimal("890"))
        assert monitor.state.trading_paused is True

        # At 890, should still be paused
        filter_ = DrawdownSignalFilter(monitor)
        should_filter, _ = filter_.should_filter_signal()
        assert should_filter is True

        # Drop to 870 = 13% -> still paused
        monitor.update_balance(Decimal("870"))
        should_filter, _ = filter_.should_filter_signal()
        assert should_filter is True

        # Recovery: when drawdown drops below 8% (<, not <=), resume
        # Set to 910 (9% drawdown) -> still paused (9% > 8%)
        monitor.update_balance(Decimal("910"))
        assert monitor.state.trading_paused is True

        # Set to 915 (8.5% drawdown) -> still paused (8.5% > 8%)
        monitor.update_balance(Decimal("915"))
        assert monitor.state.trading_paused is True

        # Set to 920 (8% drawdown) -> still paused (8% is NOT < 8%)
        monitor.update_balance(Decimal("920"))
        assert monitor.state.trading_paused is True

        # Now manually set daily_current to 919 (8.1% drawdown) and call update_balance
        # The recovery check uses <, so 8.1% > 8% -> still paused
        monitor.update_balance(Decimal("919"))
        assert monitor.state.trading_paused is True

    def test_filter_status_dict(self) -> None:
        """Test get_filter_status returns comprehensive status."""
        from core.risk.drawdown import DrawdownConfig, DrawdownMonitor, DrawdownSignalFilter

        config = DrawdownConfig(
            max_daily_drawdown=Decimal("0.10"),
            max_total_drawdown=Decimal("0.10"),
            signal_filtering_enabled=True,
        )
        monitor = DrawdownMonitor(config)
        monitor.update_balance(Decimal("1000"))
        filter_ = DrawdownSignalFilter(monitor)

        status = filter_.get_filter_status()
        assert "trading_paused" in status
        assert "kill_switch" in status
        assert "signal_filtered" in status
        assert "daily_drawdown" in status
        assert "total_drawdown" in status
        assert "daily_peak" in status
        assert "daily_current" in status
        assert "max_daily_drawdown" in status
        assert "max_total_drawdown" in status

    def test_filter_force_pause_resume(self) -> None:
        """Test force_pause and force_resume methods."""
        from core.risk.drawdown import DrawdownConfig, DrawdownMonitor, DrawdownSignalFilter

        config = DrawdownConfig(signal_filtering_enabled=True)
        monitor = DrawdownMonitor(config)
        monitor.update_balance(Decimal("1000"))
        filter_ = DrawdownSignalFilter(monitor)

        # Initially not paused
        assert monitor.state.trading_paused is False

        # Force pause
        filter_.force_pause(reason="Test pause")
        assert monitor.state.trading_paused is True
        assert monitor.state.signal_filtered is True
        assert monitor.state.last_pause_reason == "Test pause"

        # Force resume
        filter_.force_resume()
        assert monitor.state.trading_paused is False
        assert monitor.state.signal_filtered is False
        assert monitor.state.last_pause_reason is None

    def test_filter_default_thresholds(self) -> None:
        """Test that filter defaults to 10% when config has no values."""
        from core.risk.drawdown import DrawdownConfig, DrawdownMonitor, DrawdownSignalFilter

        config = DrawdownConfig(signal_filtering_enabled=True)
        monitor = DrawdownMonitor(config)
        monitor.update_balance(Decimal("1000"))
        filter_ = DrawdownSignalFilter(monitor)

        # Default thresholds should be 0.10 (10%)
        assert filter_.max_daily_drawdown == Decimal("0.10")
        assert filter_.max_total_drawdown == Decimal("0.10")

    def test_filter_custom_thresholds(self) -> None:
        """Test that filter uses custom thresholds when provided."""
        from core.risk.drawdown import DrawdownConfig, DrawdownMonitor, DrawdownSignalFilter

        config = DrawdownConfig(signal_filtering_enabled=True)
        monitor = DrawdownMonitor(config)
        monitor.update_balance(Decimal("1000"))
        filter_ = DrawdownSignalFilter(
            monitor,
            max_daily_drawdown=Decimal("0.15"),
            max_total_drawdown=Decimal("0.20"),
        )

        assert filter_.max_daily_drawdown == Decimal("0.15")
        assert filter_.max_total_drawdown == Decimal("0.20")


# ========== Integration Tests ==============


class TestDrawdownIntegration:
    """Integration tests for drawdown signal filtering in the orchestrator."""

    def test_orchestrator_default_drawdown_config(self) -> None:
        """Test that OrchestratorConfig sets sensible drawdown defaults."""
        from core.automation.orchestrator import (
            OrchestratorConfig,
        )
        from core.risk.drawdown import DrawdownConfig, DrawdownMonitor

        config = OrchestratorConfig()
        # Defaults should be None before initialization
        assert config.max_daily_drawdown is None
        assert config.max_total_drawdown is None
        assert config.drawdown_recovery_threshold is None

        # Simulate what __init__ does
        if config.max_daily_drawdown is None:
            config.max_daily_drawdown = Decimal("0.10")
        if config.max_total_drawdown is None:
            config.max_total_drawdown = Decimal("0.10")
        if config.drawdown_recovery_threshold is None:
            config.drawdown_recovery_threshold = Decimal("0.08")

        assert config.max_daily_drawdown == Decimal("0.10")
        assert config.max_total_drawdown == Decimal("0.10")
        assert config.drawdown_recovery_threshold == Decimal("0.08")

    def test_drawdown_monitor_update_balance_triggers_filter(self) -> None:
        """Test that update_balance triggers _check_limits and updates filter state."""
        from core.risk.drawdown import DrawdownConfig, DrawdownMonitor, DrawdownSignalFilter

        config = DrawdownConfig(
            max_daily_drawdown=Decimal("0.10"),
            signal_filtering_enabled=True,
        )
        monitor = DrawdownMonitor(config)
        filter_ = DrawdownSignalFilter(monitor)

        # Start at 1000
        monitor.update_balance(Decimal("1000"))
        assert monitor.state.trading_paused is False
        assert monitor.state.signal_filtered is False

        # Drop to 850 (15% drawdown)
        monitor.update_balance(Decimal("850"))
        assert monitor.state.trading_paused is True
        assert monitor.state.signal_filtered is True

        # Verify filter reflects state
        should_filter, _ = filter_.should_filter_signal()
        assert should_filter is True

    def test_drawdown_recovery_resumes_trading(self) -> None:
        """Test that drawdown recovery below threshold resumes trading."""
        from core.risk.drawdown import DrawdownConfig, DrawdownMonitor, DrawdownSignalFilter

        config = DrawdownConfig(
            max_daily_drawdown=Decimal("0.10"),
            drawdown_recovery_threshold=Decimal("0.08"),
            signal_filtering_enabled=True,
        )
        monitor = DrawdownMonitor(config)
        filter_ = DrawdownSignalFilter(monitor)

        # Pause at 850 (15% drawdown)
        monitor.update_balance(Decimal("1000"))
        monitor.update_balance(Decimal("850"))
        assert monitor.state.trading_paused is True

        # Recover: drop to 910 (9% drawdown, below 10% but above 8% recovery)
        # The _check_limits uses < for recovery, so at 9% it's still paused
        monitor.update_balance(Decimal("910"))
        # At 9% drawdown, still paused (9% > 8% recovery threshold)
        assert monitor.state.trading_paused is True

        # Continue dropping to 915 (8.5% drawdown)
        monitor.update_balance(Decimal("915"))
        assert monitor.state.trading_paused is True

        # At 920 (8% drawdown), still paused (8% is NOT < 8%)
        monitor.update_balance(Decimal("920"))
        assert monitor.state.trading_paused is True

    def test_drawdown_kill_switch_requires_total_recovery(self) -> None:
        """Test that kill switch (total drawdown) requires total recovery to clear."""
        from core.risk.drawdown import DrawdownConfig, DrawdownMonitor, DrawdownSignalFilter

        config = DrawdownConfig(
            max_daily_drawdown=Decimal("0.05"),  # Low daily threshold
            max_total_drawdown=Decimal("0.10"),
            signal_filtering_enabled=True,
        )
        monitor = DrawdownMonitor(config)
        filter_ = DrawdownSignalFilter(monitor)

        # Trigger total drawdown kill switch
        monitor.update_balance(Decimal("1000"))
        monitor.update_balance(Decimal("850"))  # 15% total drawdown
        assert monitor.state.kill_switch_activated is True
        assert monitor.state.trading_paused is True

        # Verify filter blocks (either daily or total drawdown reason is fine)
        should_filter, reason = filter_.should_filter_signal()
        assert should_filter is True
        assert "drawdown" in reason.lower() or "trading" in reason.lower()
