import json
import os
import sys
import urllib.request


def get_current_location():
    """
    Returns {'latitude', 'longitude'} or None.

    Privacy: no third-party lookup happens by default. Order of preference:
    1. BLINKIT_LATITUDE / BLINKIT_LONGITUDE environment variables.
    2. IP-based lookup over HTTPS (ipapi.co), only if BLINKIT_IP_LOCATION=true.
       This sends your IP address to a third party.
    3. None (caller uses its fallback; Blinkit's own location flow still works).
    """
    lat = os.environ.get("BLINKIT_LATITUDE")
    lon = os.environ.get("BLINKIT_LONGITUDE")
    if lat and lon:
        try:
            return {"latitude": float(lat), "longitude": float(lon)}
        except ValueError:
            print("Invalid BLINKIT_LATITUDE/BLINKIT_LONGITUDE; ignoring.", file=sys.stderr)

    if os.environ.get("BLINKIT_IP_LOCATION", "").lower() != "true":
        return None

    try:
        req = urllib.request.Request(
            "https://ipapi.co/json/", headers={"User-Agent": "blinkit-mcp"}
        )
        with urllib.request.urlopen(req, timeout=3) as response:
            data = json.loads(response.read().decode())
            if "latitude" in data and "longitude" in data:
                return {"latitude": data["latitude"], "longitude": data["longitude"]}
    except Exception as e:
        print(f"Error fetching location from IP API: {e}", file=sys.stderr)
    return None
