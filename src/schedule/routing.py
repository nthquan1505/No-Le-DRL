"""Optional HTTP routing. The schedule engine can run without credentials or network."""

from dataclasses import dataclass
from hashlib import sha256
from math import ceil
from math import isfinite
import json
import os
from pathlib import Path
import re
from typing import Callable, Optional
from urllib.error import URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen


CAMPUSES = {
    "cs1_nvc": ("227 Nguyễn Văn Cừ, TP.HCM, Việt Nam", (106.6825, 10.7628)),
    "cs2_lt": ("Trường Đại học Khoa học Tự nhiên, cơ sở Linh Trung, TP.HCM, Việt Nam", (106.7959, 10.8761)),
}

PUBLIC_OSRM_URL = "https://router.project-osrm.org"


@dataclass(frozen=True)
class RouteEstimate:
    minutes: int
    source: str


def _key(value):
    return " ".join(value.casefold().split())


def _parse_lat_lng(value: Optional[str]) -> Optional[tuple[float, float]]:
    if not value or not isinstance(value, str) or "," not in value:
        return None
    parts = value.split(",")
    if len(parts) != 2:
        return None
    try:
        lat, lng = float(parts[0].strip()), float(parts[1].strip())
    except ValueError:
        return None
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lng <= 180.0):
        return None
    return lat, lng


def _normalize_vn_address_tokens(value: str) -> set[str]:
    text = _key(value)
    text = re.sub(r"\btp\.?\s*hcm\b|\bhcm\b", "thanh pho ho chi minh", text)
    text = re.sub(r"\bq\.?\s*(\d+)\b", r"quan \1", text)
    text = re.sub(r"\bp\.?\s*(\d+)\b", r"phuong \1", text)
    text = re.sub(r"\bđh\b|\bdh\b", "dai hoc", text)
    return {tok for tok in re.findall(r"[^\W_]+", text, flags=re.UNICODE) if tok}


def _pick_best_vietmap_match(address: str, matches: list) -> Optional[dict]:
    valid = [item for item in matches if isinstance(item, dict) and item.get("ref_id")]
    if not valid:
        return None
    if len(valid) == 1:
        return valid[0]

    target_key = _key(address)
    exact = [
        item for item in valid
        if _key(item.get("display") or item.get("address") or "") == target_key
    ]
    if len(exact) == 1:
        return exact[0]

    query_tokens = _normalize_vn_address_tokens(address)
    if not query_tokens:
        return valid[0]

    best_item = valid[0]
    best_score = -1.0
    for idx, item in enumerate(valid):
        cand_text = " ".join(
            str(item.get(k) or "") for k in ("display", "name", "address") if item.get(k)
        )
        cand_tokens = _normalize_vn_address_tokens(cand_text)
        overlap = len(query_tokens & cand_tokens) / max(1, len(query_tokens))
        # Tiny rank bonus keeps VietMap's own Top-1 relevance ordering on ties
        score = overlap + max(0.0, 0.01 * (len(valid) - idx) / len(valid))
        if score > best_score:
            best_score = score
            best_item = item
    return best_item


class CarRouting:
    def __init__(
        self, *,
        osrm_url: Optional[str] = None, geocode: Optional[Callable] = None,
        request_json: Optional[Callable] = None,
        catalog: Optional[dict] = None,
    ):
        self.osrm_url = osrm_url
        self.geocode = geocode
        self._json = request_json or self._request_json
        self._places = dict(CAMPUSES)
        self._aliases = {}
        self._times = {}
        for place in (catalog or {}).get("places", ()):
            location_id, address = place["id"], place["address"]
            self._places[location_id] = (address, (float(place["longitude"]), float(place["latitude"])))
            for alias in (location_id, address, *place.get("aliases", ())):
                self._aliases[_key(alias)] = location_id
        for item in (catalog or {}).get("travel_minutes", ()):
            self._times[(item["origin"], item["destination"])] = int(item["minutes"])
        self.cache_signature = sha256(json.dumps({
            "catalog": catalog, "osrm": osrm_url, "geocode_enabled": geocode is not None,
        }, sort_keys=True).encode()).hexdigest()

    @classmethod
    def from_environment(cls):
        # Nominatim is opt-in. Use a private endpoint for personal calendar addresses.
        nominatim = os.getenv("MODULE4_NOMINATIM_URL")
        catalog_path = os.getenv("MODULE4_LOCATION_CATALOG")
        vietmap_key = os.getenv("VIETMAP_API_KEY", "").strip()
        geocoders = [
            resolver for resolver in (
                cls.vietmap_geocoder(vietmap_key) if vietmap_key else None,
                cls.nominatim_geocoder(nominatim) if nominatim else None,
            ) if resolver is not None
        ]

        def geocode(address):
            for resolve in geocoders:
                try:
                    if (point := resolve(address)) is not None:
                        return point
                except (OSError, ValueError, KeyError, TypeError, AttributeError):
                    continue
            return None

        return cls(
            # Empty explicitly disables OSRM; an unset variable uses the demo service.
            osrm_url=os.getenv("MODULE4_OSRM_URL", PUBLIC_OSRM_URL),
            geocode=geocode if geocoders else None,
            catalog=json.loads(Path(catalog_path).read_text(encoding="utf-8")) if catalog_path else None,
        )

    @staticmethod
    def _request_json(request):
        with urlopen(request, timeout=10) as response:
            return json.load(response)

    @staticmethod
    def vietmap_geocoder(api_key: str):
        def lookup(endpoint, **params):
            query = urlencode(dict(apikey=api_key, **params))
            return CarRouting._request_json(f"https://maps.vietmap.vn/api/{endpoint}/v4?{query}")

        def resolve(address):
            matches = lookup("search", text=address, display_type=3)
            if not isinstance(matches, list) or not matches:
                return None
            chosen = _pick_best_vietmap_match(address, matches)
            if chosen is None:
                return None
            place = lookup("place", refid=chosen["ref_id"])
            lat, lng = float(place["lat"]), float(place["lng"])
            return (lng, lat) if -90 <= lat <= 90 and -180 <= lng <= 180 else None

        return resolve

    @staticmethod
    def nominatim_geocoder(base_url: str):
        from urllib.parse import urlsplit

        if (urlsplit(base_url).hostname or "").casefold() == "nominatim.openstreetmap.org":
            raise ValueError("Use a private Nominatim endpoint for calendar address lookup")

        def resolve(address):
            query = urlencode({"q": address, "format": "jsonv2", "limit": 2, "countrycodes": "vn"})
            request = Request(
                f"{base_url.rstrip('/')}/search?{query}", headers={"User-Agent": "No-Le-DRL-Module4/1.0"}
            )
            matches = CarRouting._request_json(request)
            if len(matches) == 1:
                return float(matches[0]["lon"]), float(matches[0]["lat"])
            return None

        return resolve

    def _coordinates(self, location):
        if location in self._places:
            return self._places[location][1]
        parsed = _parse_lat_lng(location)
        if parsed is not None:
            return parsed[1], parsed[0]
        return self.geocode(location) if self.geocode else None

    def __call__(self, origin: str, destination: str) -> Optional[int]:
        result = self.estimate(origin, destination)
        return result.minutes if result is not None else None

    def estimate(self, origin: str, destination: str) -> Optional[RouteEstimate]:
        origin, destination = (self._aliases.get(_key(item), item) for item in (origin, destination))
        minutes = self._times.get((origin, destination))
        if minutes is not None:
            return RouteEstimate(max(0, minutes), "catalog")

        if self.osrm_url:
            try:
                first, second = self._coordinates(origin), self._coordinates(destination)
                if first and second:
                    points = quote(f"{first[0]},{first[1]};{second[0]},{second[1]}", safe=",;.")
                    request = Request(
                        f"{self.osrm_url.rstrip('/')}/route/v1/driving/{points}?overview=false",
                        headers={"User-Agent": "No-Le-DRL-Module4/1.0"},
                    )
                    payload = self._json(request)
                    if payload.get("code") != "Ok":
                        raise ValueError("OSRM did not return a route")
                    seconds = float(payload["routes"][0]["duration"])
                    if not isfinite(seconds) or seconds < 0:
                        raise ValueError("Invalid OSRM duration")
                    return RouteEstimate(ceil(seconds / 60), "osrm")
            except (URLError, OSError, ValueError, TypeError, KeyError, IndexError, OverflowError):
                pass

        return None
