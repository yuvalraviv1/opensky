from __future__ import annotations

import os
import time
from typing import Any, Dict, Iterable, Optional, Tuple

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from opensky_api import OpenSkyApi

app = FastAPI(title="OpenSky Iran Tracker")
templates = Jinja2Templates(directory="templates")

IRAN_POLYGON = [
    (25.0, 44.0),
    (25.0, 61.5),
    (25.5, 62.7),
    (26.7, 63.5),
    (27.8, 63.3),
    (29.5, 63.2),
    (31.5, 61.9),
    (33.5, 61.5),
    (35.5, 60.4),
    (37.0, 59.5),
    (38.2, 57.8),
    (39.0, 56.3),
    (39.7, 55.3),
    (40.3, 53.9),
    (39.5, 51.0),
    (38.8, 48.1),
    (38.3, 45.5),
    (37.2, 44.0),
    (35.8, 44.2),
    (34.0, 45.1),
    (32.5, 47.1),
    (31.0, 48.5),
    (29.5, 49.5),
    (27.8, 50.7),
    (26.0, 52.3),
    (25.0, 54.0),
    (25.0, 44.0),
]
IRAN_AIRSPACE_BBOX = (25.0, 40.5, 44.0, 63.5)
IRAN_COUNTRY_NAMES = {"Iran", "Iran, Islamic Republic of", "Islamic Republic of Iran"}
US_COUNTRY_NAMES = {"United States", "United States of America"}

OPERATOR_PREFIXES = {
    "IRA": "Iran Air",
    "IRM": "Mahan Air",
    "IRC": "Aseman Airlines",
    "IRB": "Iran Airtour",
    "QES": "Qeshm Air",
    "KIS": "Kish Air",
    "IZG": "Zagros Airlines",
    "CPN": "Caspian Airlines",
    "AAL": "American Airlines",
    "DAL": "Delta Air Lines",
    "UAL": "United Airlines",
    "SWA": "Southwest Airlines",
    "JBU": "JetBlue",
    "ASA": "Alaska Airlines",
    "FFT": "Frontier Airlines",
    "NKS": "Spirit Airlines",
    "SKW": "SkyWest",
    "RPA": "Republic Airways",
    "EDV": "Endeavor Air",
    "JIA": "PSA Airlines",
}

ROUTE_CACHE: Dict[str, Dict[str, Any]] = {}
ROUTE_CACHE_TTL = 300
ROUTE_LOOKBACK_SECONDS = 2 * 60 * 60


def get_opensky_client() -> OpenSkyApi:
    username = os.getenv("OPENSKY_USERNAME")
    password = os.getenv("OPENSKY_PASSWORD")
    if username and password:
        return OpenSkyApi(username=username, password=password)
    return OpenSkyApi()


def get_operator(callsign: Optional[str], origin_country: Optional[str]) -> str:
    if callsign:
        prefix = callsign.strip().upper()[:3]
        if prefix in OPERATOR_PREFIXES:
            return OPERATOR_PREFIXES[prefix]
    if origin_country:
        return origin_country
    return "Unknown"


def is_target_aircraft(callsign: Optional[str], origin_country: Optional[str]) -> bool:
    if origin_country and origin_country in IRAN_COUNTRY_NAMES.union(US_COUNTRY_NAMES):
        return True
    if callsign:
        prefix = callsign.strip().upper()[:3]
        return prefix in OPERATOR_PREFIXES
    return False


def format_altitude(altitude_m: Optional[float]) -> Tuple[Optional[float], Optional[float]]:
    if altitude_m is None:
        return None, None
    altitude_ft = altitude_m * 3.28084
    return altitude_m, altitude_ft


def format_speed(velocity_mps: Optional[float]) -> Tuple[Optional[float], Optional[float]]:
    if velocity_mps is None:
        return None, None
    speed_kmh = velocity_mps * 3.6
    return velocity_mps, speed_kmh


def get_recent_route(api: OpenSkyApi, icao24: str) -> Tuple[Optional[str], Optional[str]]:
    now = int(time.time())
    cached = ROUTE_CACHE.get(icao24)
    if cached and now - cached["time"] < ROUTE_CACHE_TTL:
        return cached.get("origin"), cached.get("destination")

    flights = api.get_flights_by_aircraft(
        icao24,
        begin=now - ROUTE_LOOKBACK_SECONDS,
        end=now,
    )
    origin = None
    destination = None
    if flights:
        flights_sorted = sorted(flights, key=lambda flight: flight.lastSeen or 0, reverse=True)
        latest = flights_sorted[0]
        origin = latest.estDepartureAirport
        destination = latest.estArrivalAirport

    ROUTE_CACHE[icao24] = {
        "time": now,
        "origin": origin,
        "destination": destination,
    }
    return origin, destination


def point_in_polygon(latitude: float, longitude: float) -> bool:
    inside = False
    count = len(IRAN_POLYGON)
    for index in range(count - 1):
        lat1, lon1 = IRAN_POLYGON[index]
        lat2, lon2 = IRAN_POLYGON[index + 1]
        if ((lon1 > longitude) != (lon2 > longitude)):
            slope = (lat2 - lat1) * (longitude - lon1) / (lon2 - lon1) + lat1
            if latitude < slope:
                inside = not inside
    return inside


def iter_filtered_states(states: Iterable[Any]) -> Iterable[Any]:
    for state in states:
        if state.on_ground:
            continue
        if state.latitude is None or state.longitude is None:
            continue
        if not point_in_polygon(state.latitude, state.longitude):
            continue
        if is_target_aircraft(state.callsign, state.origin_country):
            yield state


def build_flight_record(api: OpenSkyApi, state: Any, include_route: bool) -> Dict[str, Any]:
    altitude_m, altitude_ft = format_altitude(state.geo_altitude or state.baro_altitude)
    speed_mps, speed_kmh = format_speed(state.velocity)
    origin = None
    destination = None
    if include_route:
        origin, destination = get_recent_route(api, state.icao24)

    return {
        "icao24": state.icao24,
        "callsign": (state.callsign or "").strip() or "Unknown",
        "operator": get_operator(state.callsign, state.origin_country),
        "origin_country": state.origin_country or "Unknown",
        "origin": origin or "Unknown",
        "destination": destination or "Unknown",
        "altitude_m": altitude_m,
        "altitude_ft": altitude_ft,
        "speed_mps": speed_mps,
        "speed_kmh": speed_kmh,
        "latitude": state.latitude,
        "longitude": state.longitude,
    }


@app.get("/", response_class=HTMLResponse)
async def index(request: Request) -> HTMLResponse:
    return templates.TemplateResponse("index.html", {"request": request})


@app.get("/api/flights", response_class=JSONResponse)
async def flights(include_routes: bool = True, limit: int = 100) -> JSONResponse:
    api = get_opensky_client()
    states = api.get_states(bbox=IRAN_AIRSPACE_BBOX)
    if not states or not states.states:
        return JSONResponse({"flights": [], "count": 0})

    filtered_states = list(iter_filtered_states(states.states))
    filtered_states = filtered_states[:max(limit, 1)]

    flights_data = [
        build_flight_record(api, state, include_routes)
        for state in filtered_states
    ]

    return JSONResponse({"flights": flights_data, "count": len(flights_data)})
