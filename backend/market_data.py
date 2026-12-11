"""Daily AGMARKNET observations through a free India API mirror."""

import requests

MIRROR_URL = "https://api.dharun.dev/v1/mandi"
SOURCE_NAME = "AGMARKNET / data.gov.in (via India API mirror)"
REFRESH_NOTE = "The mirror checks the official source about every three hours; market arrival dates can be older."


def fetch_mandi_prices(commodity: str, state: str = "", market: str = "") -> dict:
    """Return current daily mandi observations without requiring a data.gov.in key."""
    params = {"commodity": commodity, "limit": 100}
    if state:
        params["state"] = state
    if market:
        params["market"] = market

    try:
        response = requests.get(MIRROR_URL, params=params, timeout=12)
        response.raise_for_status()
        payload = response.json()
        raw_records = payload.get("data", [])
        if not isinstance(raw_records, list):
            return {"error": "The mandi data provider returned an unreadable response."}

        records = [{
            "date": row.get("date", ""),
            "commodity": row.get("commodity", commodity),
            "market": row.get("market", ""),
            "district": row.get("district", ""),
            "state": row.get("state", ""),
            "variety": row.get("variety", ""),
            "grade": row.get("grade", ""),
            "min_price": row.get("min_price", ""),
            "max_price": row.get("max_price", ""),
            "modal_price": row.get("modal_price", ""),
        } for row in raw_records if isinstance(row, dict)]

        meta = payload.get("meta") if isinstance(payload.get("meta"), dict) else {}
        source = meta.get("source") if isinstance(meta.get("source"), dict) else {}
        latest = max((str(row["date"]) for row in records if row["date"]), default=None)
        return {
            "records": records,
            "latest_date": latest,
            "source": SOURCE_NAME,
            "source_retrieved_at": source.get("retrieved"),
            "refresh_note": REFRESH_NOTE,
            "source_attribution": source.get("attribution", ""),
            "message": "No matching daily market observations were returned." if not records else "",
        }
    except requests.Timeout:
        return {"error": "The mandi data provider timed out. Please try again shortly."}
    except requests.HTTPError as exc:
        status = exc.response.status_code if exc.response is not None else None
        return {"error": "The mandi data provider returned an error. Please try again later.",
                "provider_status": status}
    except requests.RequestException:
        return {"error": "Could not reach the mandi data provider. Check the connection and try again."}
    except (ValueError, TypeError, AttributeError):
        return {"error": "The mandi data provider returned an unreadable response."}
