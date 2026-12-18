import json
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode
from urllib.request import Request, urlopen

OBSERVATIONS = "https://api.weather.gc.ca/collections/swob-realtime/items"

def latest_observation(latitude, longitude):
    if latitude is None or longitude is None:
        return None
    stamp = datetime.now(timezone.utc)
    bounds = ",".join(f"{value:.4f}" for value in (longitude - .65, latitude - .45, longitude + .65, latitude + .45))
    query = urlencode({"f": "json", "limit": 150, "bbox": bounds,
                       "datetime": f'{(stamp - timedelta(hours=4)).isoformat()}/{stamp.isoformat()}'})
    request = Request(f"{OBSERVATIONS}?{query}", headers={"Accept": "application/geo+json"})
    try:
        with urlopen(request, timeout=3) as response:
            features = json.loads(response.read(2_000_000))["features"]
        viable = [(row["geometry"]["coordinates"], row["properties"]) for row in features
                  if row["geometry"] and isinstance(row["properties"].get("air_temp"), (int, float))]
        if viable:
            viable.sort(key=lambda loc: str(loc[1].get("date_tm", "")), reverse=True)
            coords, observed = min(viable, key=lambda loc: round(
                (loc[0][1] - latitude) ** 2 + ((loc[0][0] - longitude) * .72) ** 2, 5))
            station = observed.get("stn_nam") or observed.get("stn_id") or "nearby station"
            text = f'{observed["air_temp"]:.1f} °C · {station}'
            def reading(prefixes):
                for key,value in observed.items():
                    if key.startswith(prefixes) and isinstance(value,(int,float)):
                        return f"{key}: {value}"
                return ""
            return {"rain":reading(("pcpn_amt","precip_amt","rainfall","precipitation")),
                    "wind":reading(("wind_speed","wind_spd","wnd_spd","wind_gust")),"summary": text, "station": station, "observed": observed.get("date_tm"),
                    "source": "Environment and Climate Change Canada"}
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return None
