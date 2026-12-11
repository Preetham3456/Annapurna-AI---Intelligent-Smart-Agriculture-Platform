"""Public AGMARKNET monthly reports for per-mandi historical prices.

AGMARKNET's monthly report gives the requested month, the preceding month,
and the same month in the previous year. Two report years therefore cover
four calendar years with 24 queries. Responses are cached in-process to avoid
re-fetching a market series during a warm server lifetime.
"""

from __future__ import annotations

import re
import time
from datetime import datetime

import pandas as pd
import requests

BASE_URL = "https://api.agmarknet.gov.in/v1"
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; AnnapurnaAI/1.0)", "Accept": "application/json"}
REQUEST_TIMEOUT = 5
REPORT_GAP_SECONDS = 1.55
CACHE_SECONDS = 6 * 60 * 60
_CACHE: dict[tuple, tuple[float, list[dict]]] = {}


class MarketHistoryError(RuntimeError):
    """Market history could not be collected or matched unambiguously."""


def _records(payload, keys=()):
    if isinstance(payload, list):
        return payload
    if not isinstance(payload, dict):
        return []
    for key in (*keys, "data", "results", "rows", "records"):
        value = payload.get(key)
        if isinstance(value, list):
            return value
        if isinstance(value, dict):
            nested = _records(value, keys)
            if nested:
                return nested
    return []


def _get_json(session: requests.Session, path: str, params=None):
    response = session.get(f"{BASE_URL}/{path.lstrip('/')}", params=params, headers=HEADERS, timeout=REQUEST_TIMEOUT)
    response.raise_for_status()
    return response.json()


def _norm(value: str) -> str:
    value = str(value or "").casefold().replace("bangalore", "bengaluru")
    value = re.sub(r"\b(apmc|mandi|market)\b", "", value)
    return re.sub(r"[^a-z0-9]", "", value)


def resolve_market_ids(commodity: str, state: str, district: str, market: str):
    session = requests.Session()
    try:
        return _resolve_ids(session, commodity, state, district, market)
    except requests.Timeout as exc:
        raise MarketHistoryError("AGMARKNET timed out while matching this mandi.") from exc
    except requests.HTTPError as exc:
        raise MarketHistoryError("AGMARKNET could not load its commodity and market list right now.") from exc
    except requests.RequestException as exc:
        raise MarketHistoryError("AGMARKNET market details are temporarily unreachable.") from exc
    finally:
        session.close()


def _resolve_ids(session, commodity: str, state: str, district: str, market: str):
    commodities = _records(_get_json(session, "commodities", {"page_size": 500}), ("commodities",))
    commodity_matches = [
        row for row in commodities
        if isinstance(row, dict) and _norm(
            row.get("name") or row.get("commodity_name") or row.get("cmdt_name")
        ) == _norm(commodity)
    ]
    if not commodity_matches:
        raise MarketHistoryError("This commodity is not available in the AGMARKNET monthly price report.")
    commodity_id = commodity_matches[0].get("id") or commodity_matches[0].get("commodity_id")
    if commodity_id is None:
        raise MarketHistoryError("AGMARKNET did not provide a commodity identifier.")

    locations = _records(_get_json(session, "market-district-state"), ("markets", "market_data"))
    matches = [row for row in locations if isinstance(row, dict)
        and _norm(row.get("state_name") or row.get("state")) == _norm(state)
        and _norm(row.get("district_name") or row.get("district")) == _norm(district)
        and _norm(row.get("name") or row.get("market_name") or row.get("market")) == _norm(market)]
    if len(matches) != 1:
        raise MarketHistoryError(
            "Could not match this exact mandi to AGMARKNET's market list. Choose a mandi name shown in the live results."
        )
    row = matches[0]
    state_id = row.get("state_id")
    district_id = row.get("district_id")
    if state_id is None or district_id is None:
        raise MarketHistoryError("AGMARKNET did not provide state and district identifiers for this mandi.")
    return int(commodity_id), int(state_id), int(district_id)


def _extract_prices(payload, market: str):
    rows = _records(payload, ("rows",))
    matches = [row for row in rows if isinstance(row, dict)
               and _norm(row.get("market") or row.get("market_name")) == _norm(market)]
    points = {}
    for row in matches:
        for field, raw in row.items():
            match = re.fullmatch(r"prices_([a-z]+)_(\d{4})", str(field), re.IGNORECASE)
            if not match:
                continue
            try:
                month = datetime.strptime(f"{match.group(1)} {match.group(2)}", "%B %Y").strftime("%Y-%m-01")
                price = float(str(raw).replace(",", "").strip())
            except (ValueError, TypeError):
                continue
            if price > 0:
                points[month] = price
    return points


def fetch_monthly_segment(commodity_id: int, state_id: int, district_id: int,
                          market: str, report_year: int, *, last_request: float = 0.0):
    """Fetch one 12-report year, yielding about two calendar years of prices."""
    session = requests.Session()
    points = {}
    try:
        for month in range(1, 13):
            elapsed = time.monotonic() - last_request if last_request else REPORT_GAP_SECONDS
            if last_request and elapsed < REPORT_GAP_SECONDS:
                time.sleep(REPORT_GAP_SECONDS - elapsed)
            payload = _get_json(session, "price-trend/wholesale-prices-monthly", {
                "report_mode": "Marketwise", "commodity": commodity_id,
                "year": report_year, "month": month,
                "state": state_id, "district": district_id,
            })
            last_request = time.monotonic()
            points.update(_extract_prices(payload, market))
    except requests.Timeout as exc:
        raise MarketHistoryError("AGMARKNET timed out while loading this mandi's monthly prices. Please retry.") from exc
    except requests.HTTPError as exc:
        status = exc.response.status_code if exc.response is not None else "unknown"
        if status == 429:
            raise MarketHistoryError("AGMARKNET is rate-limiting history requests. Please wait a few minutes and retry.") from exc
        raise MarketHistoryError("AGMARKNET could not provide monthly prices for this mandi right now.") from exc
    except requests.RequestException as exc:
        raise MarketHistoryError("AGMARKNET monthly prices are temporarily unreachable. Please try again.") from exc
    except (ValueError, TypeError, KeyError) as exc:
        raise MarketHistoryError("AGMARKNET returned an unreadable monthly-price response.") from exc
    finally:
        session.close()
    if not points:
        raise MarketHistoryError("No monthly prices were returned for the selected mandi in this period.")
    records = [{"month": month, "modal_price": price} for month, price in sorted(points.items())]
    return pd.DataFrame(records, columns=["month", "modal_price"]), last_request


def fetch_monthly_history(commodity: str, state: str, district: str, market: str) -> pd.DataFrame:
    """Fetch four years of monthly modal prices for one selected mandi.

    Upstream network work is isolated here so forecast logic can be tested
    against saved provider responses without network access.
    """
    key = (_norm(commodity), _norm(state), _norm(district), _norm(market))
    cached = _CACHE.get(key)
    if cached and time.time() - cached[0] < CACHE_SECONDS:
        return pd.DataFrame(cached[1], columns=["month", "modal_price"])
    commodity_id, state_id, district_id = resolve_market_ids(commodity, state, district, market)
    current_year = datetime.now().year
    first, last_request = fetch_monthly_segment(commodity_id, state_id, district_id, market, current_year)
    second, _ = fetch_monthly_segment(commodity_id, state_id, district_id, market, current_year - 2,
                                      last_request=last_request)
    combined = pd.concat([first, second], ignore_index=True).drop_duplicates("month", keep="last")
    records = combined.to_dict("records")
    _CACHE[key] = (time.time(), records)
    while len(_CACHE) > 32:
        _CACHE.pop(next(iter(_CACHE)))
    return combined.sort_values("month").reset_index(drop=True)
