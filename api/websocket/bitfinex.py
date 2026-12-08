from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Awaitable, Callable

import websockets

from core.market_data.bitfinex_symbols import normalize_bitfinex_symbol

logger = logging.getLogger(__name__)

PriceCallback = Callable[[dict[str, object]], Awaitable[None]]
StatusCallback = Callable[[str], Awaitable[None]]


class BitfinexWebSocketClient:
    """Bitfinex WebSocket client for live prices."""

    ws_url = "wss://api-pub.bitfinex.com/ws/2"

    async def stream_prices(
        self,
        *,
        symbols: set[str],
        on_price: PriceCallback,
        on_status: StatusCallback,
        stop_event: asyncio.Event,
    ) -> None:
        if not symbols:
            return

        # Translate the internal (concatenated) symbols to the identifiers the API
        # expects. Some markets only exist colon-separated, on the REST candles
        # endpoint and on this stream alike, so subscribing with the concatenated
        # shape makes the stream silently ingest nothing (issue #473). The database
        # identity is unchanged: only the symbol on the wire is rewritten.
        #
        # A caller may pass an already-prefixed value (``tBTCUSD``); the published
        # identity drops that prefix so it stays the internal one, which is what this
        # client did before it learned about colon markets.
        api_symbols = {
            normalize_bitfinex_symbol(symbol): (
                symbol[1:] if symbol.startswith("t") else symbol
            )
            for symbol in symbols
        }

        backoff = 1.0
        while not stop_event.is_set():
            try:
                await on_status("connecting")
                async with websockets.connect(self.ws_url, ping_interval=20, ping_timeout=20) as ws:
                    await on_status("connected")
                    backoff = 1.0

                    channel_map: dict[int, str] = {}
                    for api_symbol in sorted(api_symbols):
                        await ws.send(
                            json.dumps(
                                {
                                    "event": "subscribe",
                                    "channel": "ticker",
                                    "symbol": api_symbol,
                                }
                            )
                        )

                    while not stop_event.is_set():
                        message = await ws.recv()
                        data = json.loads(message)

                        if isinstance(data, dict):
                            event = data.get("event")
                            if event == "subscribed":
                                chan_id = data.get("chanId")
                                api_symbol = data.get("symbol")
                                if isinstance(chan_id, int) and isinstance(api_symbol, str):
                                    internal = api_symbols.get(api_symbol)
                                    if internal is None:
                                        # Not a symbol we asked for. Keep the previous
                                        # behaviour rather than dropping the stream, but
                                        # log it instead of publishing a foreign identity.
                                        logger.warning(
                                            "Bitfinex acknowledged an unexpected subscription "
                                            "symbol %s; publishing its trailing form",
                                            api_symbol,
                                        )
                                        internal = (
                                            api_symbol[1:]
                                            if api_symbol.startswith("t")
                                            else api_symbol
                                        )
                                    channel_map[chan_id] = internal
                            elif event == "error":
                                # Bitfinex answers a rejected subscription with
                                # {"event": "error", "code": 10300, "msg": "symbol: invalid"},
                                # which carries neither the symbol nor a chanId. Discarding that
                                # message made a misconfigured symbol look like a healthy, quiet
                                # subscription: no log line, no status and no price (issue #473).
                                # The requested set is the only correlation available, because
                                # replies cannot be paired to sends without racing live frames.
                                logger.error(
                                    "Bitfinex WebSocket rejected a subscription: code=%s msg=%s "
                                    "(requested symbols: %s)",
                                    data.get("code"),
                                    data.get("msg"),
                                    ",".join(sorted(symbols)),
                                )
                                await on_status("error")
                            continue

                        if isinstance(data, list) and len(data) >= 2:
                            channel_id = data[0]
                            payload = data[1]
                            if payload == "hb":
                                continue
                            if not isinstance(payload, list) or len(payload) < 7:
                                continue
                            symbol = channel_map.get(channel_id)
                            if not symbol:
                                continue
                            last_price = payload[6]
                            await on_price(
                                {
                                    "type": "price",
                                    "exchange": "bitfinex",
                                    "symbol": symbol,
                                    "price": float(last_price),
                                    "timestamp": int(time.time() * 1000),
                                }
                            )

                await on_status("disconnected")
            except Exception as exc:
                logger.warning("Bitfinex WebSocket error: %s", exc)
                await on_status("disconnected")
                if stop_event.is_set():
                    break
                try:
                    await asyncio.wait_for(stop_event.wait(), timeout=backoff)
                except asyncio.TimeoutError:
                    logger.debug("Bitfinex WebSocket backoff expired; retrying")
                backoff = min(backoff * 2, 30.0)
