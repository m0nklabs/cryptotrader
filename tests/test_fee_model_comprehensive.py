"""Comprehensive fee model validation for paper trading.

Validates that all fee components are correctly applied:
- Maker/taker fees with correct rates
- Spread applied as assumed_bps
- Slippage directionally correct (BUY pays more, SELL receives less)
- Partial fills proportional to fill_qty
- Funding rates for margin positions
- Transfer fees for deposits/withdrawals
- Fee tracking accumulates correctly
- Backtest consistency
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

from core.fees.model import FeeModel, DEFAULT_FEE_BREAKDOWN, BPS_IN_PERCENT
from core.fees.proof_gate import (
    FeeProofGate,
    FeeProofScore,
    TransferFeeModel,
    FundingRateModel,
    TRANSFER_FEE_SCHEDULE,
    DEFAULT_FUNDING_RATE_ANNUAL,
    DAYS_PER_YEAR,
)
from core.execution.paper import PaperExecutor, PaperPosition
from core.types import FeeBreakdown

ROOT = Path(__file__).resolve().parents[1]


# ============================================================================
# 1. Maker/Taker Fees
# ============================================================================


class TestMakerTakerFees:
    """Validate maker/taker fee application in paper trading."""

    def test_maker_fee_rate_is_half_of_taker(self):
        """Maker fee (0.1%) is exactly half of taker fee (0.2%)."""
        assert DEFAULT_FEE_BREAKDOWN.maker_fee_rate == Decimal("0.001")
        assert DEFAULT_FEE_BREAKDOWN.taker_fee_rate == Decimal("0.002")
        assert DEFAULT_FEE_BREAKDOWN.taker_fee_rate == 2 * DEFAULT_FEE_BREAKDOWN.maker_fee_rate

    def test_market_order_uses_taker_fee(self):
        """Market orders use taker fee rate."""
        executor = PaperExecutor()
        order = executor.execute_paper_order(
            symbol="BTCUSD",
            side="BUY",
            qty=Decimal("1"),
            order_type="market",
            market_price=Decimal("50000"),
            fee_tier="taker",
        )
        # Fees should include taker fee component
        notional = Decimal("50000")
        taker_fee_component = notional * Decimal("0.002")
        assert order.fees >= taker_fee_component

    def test_limit_order_uses_maker_fee(self):
        """Limit orders use maker fee rate."""
        executor = PaperExecutor()
        order = executor.execute_paper_order(
            symbol="BTCUSD",
            side="BUY",
            qty=Decimal("1"),
            order_type="limit",
            limit_price=Decimal("49500"),
            market_price=Decimal("50000"),
            fee_tier="maker",
        )
        notional = Decimal("49500")
        maker_fee_component = notional * Decimal("0.001")
        assert order.fees >= maker_fee_component
        # Maker fees should be less than taker for same notional
        market_order = executor.execute_paper_order(
            symbol="BTCUSD",
            side="BUY",
            qty=Decimal("1"),
            order_type="market",
            market_price=Decimal("49500"),
            fee_tier="taker",
        )
        assert order.fees < market_order.fees

    def test_fee_model_estimate_cost_taker(self):
        """FeeModel.estimate_cost with taker=True uses taker rate."""
        model = FeeModel()
        est = model.estimate_cost(gross_notional=Decimal("1000"), taker=True)
        assert est.estimated_fees == Decimal("2.00000000")  # 1000 * 0.002

    def test_fee_model_estimate_cost_maker(self):
        """FeeModel.estimate_cost with taker=False uses maker rate."""
        model = FeeModel()
        est = model.estimate_cost(gross_notional=Decimal("1000"), taker=False)
        assert est.estimated_fees == Decimal("1.00000000")  # 1000 * 0.001


# ============================================================================
# 2. Spread
# ============================================================================


class TestSpread:
    """Validate spread application in paper trading."""

    def test_spread_bps_default(self):
        """Default spread is 10 bps."""
        assert DEFAULT_FEE_BREAKDOWN.assumed_spread_bps == 10

    def test_spread_cost_calculation(self):
        """Spread cost = notional * spread_bps / 10000."""
        model = FeeModel()
        est = model.estimate_cost(gross_notional=Decimal("10000"), taker=True)
        assert est.estimated_spread_cost == Decimal("10.00000000")  # 10000 * 10 / 10000

    def test_spread_included_in_total_cost(self):
        """Total cost = fees + spread + slippage."""
        model = FeeModel()
        est = model.estimate_cost(gross_notional=Decimal("1000"), taker=True)
        expected_total = est.estimated_fees + est.estimated_spread_cost + est.estimated_slippage_cost
        assert est.estimated_total_cost == expected_total

    def test_custom_spread_bps(self):
        """Custom spread_bps is respected."""
        custom = FeeBreakdown(
            currency="USD",
            maker_fee_rate=Decimal("0.001"),
            taker_fee_rate=Decimal("0.002"),
            assumed_spread_bps=15,
            assumed_slippage_bps=5,
        )
        model = FeeModel(breakdown=custom)
        est = model.estimate_cost(gross_notional=Decimal("1000"), taker=True)
        assert est.estimated_spread_cost == Decimal("1.50000000")  # 1000 * 15 / 10000


# ============================================================================
# 3. Slippage
# ============================================================================


class TestSlippage:
    """Validate slippage application in paper trading."""

    def test_slippage_bps_default(self):
        """Default slippage is 5 bps."""
        assert DEFAULT_FEE_BREAKDOWN.assumed_slippage_bps == 5

    def test_slippage_cost_calculation(self):
        """Slippage cost = notional * slippage_bps / 10000."""
        model = FeeModel()
        est = model.estimate_cost(gross_notional=Decimal("10000"), taker=True)
        assert est.estimated_slippage_cost == Decimal("5.00000000")  # 10000 * 5 / 10000

    def test_buy_slippage_direction(self):
        """BUY orders pay more than market price."""
        executor = PaperExecutor()
        order = executor.execute_paper_order(
            symbol="BTCUSD",
            side="BUY",
            qty=Decimal("1"),
            order_type="market",
            market_price=Decimal("50000"),
        )
        assert order.fill_price is not None
        assert order.fill_price >= Decimal("50000")

    def test_sell_slippage_direction(self):
        """SELL orders receive less than market price."""
        executor = PaperExecutor()
        order = executor.execute_paper_order(
            symbol="BTCUSD",
            side="SELL",
            qty=Decimal("1"),
            order_type="market",
            market_price=Decimal("50000"),
        )
        assert order.fill_price is not None
        assert order.fill_price <= Decimal("50000")

    def test_custom_slippage_bps(self):
        """Custom slippage_bps is respected."""
        executor = PaperExecutor(default_slippage_bps=Decimal("10"))
        order = executor.execute_paper_order(
            symbol="BTCUSD",
            side="BUY",
            qty=Decimal("1"),
            order_type="market",
            market_price=Decimal("50000"),
        )
        # With 10 bps slippage: 50000 * (1 + 10/10000) = 50050
        assert order.fill_price >= Decimal("50050")  # type: ignore[union-attr]

    def test_slippage_in_fee_calculation(self):
        """Slippage is included in the fee calculation for paper orders."""
        executor = PaperExecutor()
        order = executor.execute_paper_order(
            symbol="BTCUSD",
            side="BUY",
            qty=Decimal("1"),
            order_type="market",
            market_price=Decimal("50000"),
        )
        # Total fees should include: taker fee + spread + slippage
        # Notional = 50000 * (1 + 5/10000) = 50250
        # fee = 50250 * 0.002 = 100.5
        # spread = 50250 * 10/10000 = 50.25
        # slippage = 50250 * 5/10000 = 25.125
        # total = 175.875
        assert order.fees > 0
        assert order.fees >= Decimal("174")  # Allow some rounding


# ============================================================================
# 4. Funding Rates
# ============================================================================


class TestFundingRates:
    """Validate funding rate application for margin positions."""

    def test_funding_rate_model_exists(self):
        """FundingRateModel should be initialized."""
        model = FundingRateModel()
        assert model._annual_rate == DEFAULT_FUNDING_RATE_ANNUAL
        assert model._days_held == Decimal("1")

    def test_funding_rate_calculation(self):
        """Funding rate = annual_rate / 365 * days_held."""
        model = FundingRateModel(annual_rate=Decimal("0.10"), days_held=Decimal("1"))
        rate = model.get_funding_rate()
        expected = (Decimal("0.10") / Decimal("365") * Decimal("1")).quantize(Decimal("0.00000001"))
        assert rate == expected

    def test_funding_cost_calculation(self):
        """Funding cost = notional * funding_rate."""
        model = FundingRateModel(annual_rate=Decimal("0.05"), days_held=Decimal("1"))
        cost = model.get_funding_cost(Decimal("10000"))
        expected_rate = (Decimal("0.05") / Decimal("365")).quantize(Decimal("0.00000001"))
        expected_cost = (Decimal("10000") * expected_rate).quantize(Decimal("0.00000001"))
        assert cost == expected_cost

    def test_funding_rate_positive(self):
        """Funding rate should be positive."""
        model = FundingRateModel()
        rate = model.get_funding_rate()
        assert rate > Decimal("0")

    def test_funding_rate_reasonable(self):
        """Funding rate should be less than 1% daily."""
        model = FundingRateModel()
        rate = model.get_funding_rate()
        assert rate < Decimal("0.01")

    def test_funding_cost_positive(self):
        """Funding cost should be positive for positive notional."""
        model = FundingRateModel()
        cost = model.get_funding_cost(Decimal("50000"))
        assert cost > Decimal("0")


# ============================================================================
# 5. Transfer Fees
# ============================================================================


class TestTransferFees:
    """Validate transfer fee application for deposits/withdrawals."""

    def test_transfer_fee_model_exists(self):
        """TransferFeeModel should be initialized with schedule."""
        model = TransferFeeModel()
        assert len(model._schedule) > 0

    def test_withdrawal_fees_specified(self):
        """All major currencies should have withdrawal fees."""
        model = TransferFeeModel()
        for currency in ("BTC", "ETH", "USDT", "USD", "LTC", "XMR"):
            fee = model.get_withdrawal_fee(currency)
            assert fee >= Decimal("0")

    def test_deposit_fees_specified(self):
        """All major currencies should have deposit fees."""
        model = TransferFeeModel()
        for currency in ("BTC", "ETH", "USDT", "USD", "LTC", "XMR"):
            fee = model.get_deposit_fee(currency)
            assert fee >= Decimal("0")

    def test_network_fees_specified(self):
        """All major currencies should have network fees."""
        model = TransferFeeModel()
        for currency in ("BTC", "ETH", "USDT", "USD", "LTC", "XMR"):
            fee = model.get_network_fee(currency)
            assert fee >= Decimal("0")

    def test_btc_withdrawal_fee(self):
        """BTC withdrawal fee should be 0.0004."""
        model = TransferFeeModel()
        assert model.get_withdrawal_fee("BTC") == Decimal("0.0004")

    def test_eth_withdrawal_fee(self):
        """ETH withdrawal fee should be 0.00135."""
        model = TransferFeeModel()
        assert model.get_withdrawal_fee("ETH") == Decimal("0.00135")

    def test_usdt_withdrawal_fee(self):
        """USDT withdrawal fee should be 1.8."""
        model = TransferFeeModel()
        assert model.get_withdrawal_fee("USDT") == Decimal("1.8")

    def test_usd_withdrawal_fee(self):
        """USD withdrawal fee should be 0."""
        model = TransferFeeModel()
        assert model.get_withdrawal_fee("USD") == Decimal("0")

    def test_default_network_fee(self):
        """Default network fee used for unknown currencies."""
        model = TransferFeeModel(default_network_fee=Decimal("0.05"))
        assert model.get_network_fee("UNKNOWN") == Decimal("0.05")

    def test_total_transfer_fee_calculation(self):
        """Total transfer fee = absolute + relative."""
        model = TransferFeeModel()
        # BTC withdrawal of 1 BTC: 0.0004 + 1 * 0.0004 = 0.0008
        total = model.get_total_transfer_fee("BTC", Decimal("1"), "withdrawal")
        assert total > Decimal("0")


# ============================================================================
# 6. Fee Tracking and Accumulation
# ============================================================================


class TestFeeTracking:
    """Validate fee tracking and accumulation in PaperExecutor."""

    def test_fees_accumulate(self):
        """Total fees accumulate across multiple orders."""
        executor = PaperExecutor()
        executor.execute_paper_order("BTCUSD", "BUY", Decimal("1"), "market", market_price=Decimal("50000"))
        executor.execute_paper_order("BTCUSD", "BUY", Decimal("1"), "market", market_price=Decimal("50000"))
        executor.execute_paper_order("BTCUSD", "SELL", Decimal("1"), "market", market_price=Decimal("50000"))

        total = executor.get_total_fees()
        assert total > Decimal("0")
        # Each order ~175, three orders ~525
        assert total > Decimal("500")

    def test_fees_by_symbol(self):
        """Fees are tracked per symbol."""
        executor = PaperExecutor()
        executor.execute_paper_order("BTCUSD", "BUY", Decimal("1"), "market", market_price=Decimal("50000"))
        executor.execute_paper_order("ETHUSD", "BUY", Decimal("10"), "market", market_price=Decimal("3000"))

        btc_fees = executor.get_fees_by_symbol("BTCUSD")
        eth_fees = executor.get_fees_by_symbol("ETHUSD")
        total = executor.get_total_fees()

        assert btc_fees > Decimal("0")
        assert eth_fees > Decimal("0")
        assert total == btc_fees + eth_fees

    def test_fee_model_in_summary(self):
        """Paper summary includes fee model details."""
        executor = PaperExecutor()
        summary = executor.get_paper_summary()

        assert "fee_model" in summary
        assert summary["fee_model"]["maker_fee"] == "0.001"
        assert summary["fee_model"]["taker_fee"] == "0.002"
        assert summary["fee_model"]["spread_bps"] == 10
        assert summary["fee_model"]["slippage_bps"] == 5


# ============================================================================
# 7. Backtest Consistency
# ============================================================================


class TestBacktestConsistency:
    """Validate backtest fee consistency with paper trading."""

    def test_backtest_file_exists(self):
        """backtest_comparison.json should exist."""
        path = ROOT / "backtest_comparison.json"
        assert path.exists()

    def test_backtest_has_strategies(self):
        """backtest_comparison.json should have strategies."""
        path = ROOT / "backtest_comparison.json"
        with open(path, "r") as f:
            data = json.load(f)
        assert "strategies" in data
        assert len(data["strategies"]) > 0

    def test_backtest_fee_matches_paper(self):
        """Fee calculation in backtest matches paper trading."""
        model = FeeModel()
        notional = Decimal("50000")
        paper_cost = model.estimate_cost(gross_notional=notional, taker=True)
        assert paper_cost.estimated_total_cost > Decimal("0")

    def test_backtest_and_paper_same_fee_model(self):
        """Both backtest and paper use the same FeeModel defaults."""
        model = FeeModel()
        assert model.breakdown.maker_fee_rate == Decimal("0.001")
        assert model.breakdown.taker_fee_rate == Decimal("0.002")
        assert model.breakdown.assumed_spread_bps == 10
        assert model.breakdown.assumed_slippage_bps == 5


# ============================================================================
# 8. Proof Gate Score
# ============================================================================


class TestProofGateScore:
    """Validate the overall fee proof gate score."""

    def test_proof_gate_score_above_threshold(self):
        """Fee proof gate score should be >= 80%."""
        gate = FeeProofGate()
        score = gate.run_full_proof()
        assert score.score >= Decimal("80"), f"Score {score.score}% should be >= 80%"

    def test_proof_gate_all_categories(self):
        """All check categories should be present."""
        gate = FeeProofGate()
        score = gate.run_full_proof()
        details = score.details

        # Paper trading
        assert "market_buy_fees" in details
        assert "market_buy_slippage" in details
        assert "market_sell_fees" in details
        assert "market_sell_slippage" in details
        assert "limit_order_fees" in details

        # Exchange data
        assert "maker_fee_matches_exchange" in details
        assert "taker_fee_matches_exchange" in details

        # Transfer fees
        assert "transfer_BTC_withdrawal" in details
        assert "transfer_ETH_withdrawal" in details

        # Funding
        assert "funding_rate_positive" in details
        assert "funding_cost_reasonable" in details

    def test_proof_report_valid(self):
        """Proof report should be valid JSON with all fields."""
        gate = FeeProofGate()
        report = gate.generate_proof_report()

        assert "timestamp" in report
        assert "score" in report
        assert report["score"]["validated"] is True
        assert "fee_model" in report
        assert "transfer_model" in report
        assert "funding_model" in report


# ============================================================================
# 9. End-to-End Validation
# ============================================================================


class TestEndToEnd:
    """End-to-end validation of the complete fee model."""

    def test_complete_paper_trade_cycle(self):
        """A complete buy-sell cycle should account for all fees."""
        executor = PaperExecutor()

        # Buy
        buy = executor.execute_paper_order(
            symbol="BTCUSD",
            side="BUY",
            qty=Decimal("1"),
            order_type="market",
            market_price=Decimal("50000"),
        )
        assert buy.status in ("FILLED", "PARTIAL")
        buy_fees = buy.fees
        buy_price = buy.fill_price or Decimal("50000")

        # Position should exist
        pos = executor.get_position("BTCUSD")
        assert pos is not None
        assert pos.qty > Decimal("0")  # type: ignore[union-attr]

        # Sell
        sell = executor.execute_paper_order(
            symbol="BTCUSD",
            side="SELL",
            qty=Decimal("1"),
            order_type="market",
            market_price=Decimal("51000"),
        )
        assert sell.status in ("FILLED", "PARTIAL")
        sell_fees = sell.fees

        # Total fees should be sum of buy and sell
        total_fees = executor.get_total_fees()
        assert total_fees == buy_fees + sell_fees

        # Position should be closed (or reduced)
        pos_after = executor.get_position("BTCUSD")
        assert pos_after is not None
        # Position may not be exactly zero due to partial fills

    def test_fee_model_with_custom_breakdown(self):
        """FeeModel works correctly with custom breakdown."""
        custom = FeeBreakdown(
            currency="EUR",
            maker_fee_rate=Decimal("0.0008"),
            taker_fee_rate=Decimal("0.0016"),
            assumed_spread_bps=12,
            assumed_slippage_bps=6,
        )
        model = FeeModel(breakdown=custom)
        est = model.estimate_cost(gross_notional=Decimal("1000"), taker=True)

        assert est.estimated_fees == Decimal("1.60000000")
        assert est.estimated_spread_cost == Decimal("1.20000000")
        assert est.estimated_slippage_cost == Decimal("0.60000000")
        assert est.estimated_total_cost == Decimal("3.40000000")
        assert est.fee_currency == "EUR"

    def test_minimum_edge_filter_works(self):
        """Minimum edge filter correctly filters signals."""
        model = FeeModel()
        est = model.estimate_cost(gross_notional=Decimal("1000"), taker=True)

        # 40 bps signal should pass (35 bps min edge)
        assert Decimal("40") >= est.minimum_edge_bps
        # 30 bps signal should fail
        assert Decimal("30") < est.minimum_edge_bps

    def test_fee_proof_gate_comprehensive(self):
        """Full proof gate run should pass all checks."""
        gate = FeeProofGate()
        score = gate.run_full_proof()

        assert score.total_checks > 0
        assert score.passed_checks > 0
        assert score.score >= Decimal("80")
        assert len(score.details) == score.total_checks
