
import os
from dotenv import load_dotenv

load_dotenv()
NEBIUS_API_KEY = os.getenv("NEBIUS_API_KEY")
NEBIUS_BASE_URL = os.getenv("NEBIUS_BASE_URL", "https://api.tokenfactory.us-central1.nebius.com/v1/")
NEBIUS_MODEL = os.getenv("NEBIUS_MODEL_PRIMARY", "nvidia/nemotron-3-super-120b-a12b")
DATA_GOV_API_KEY = os.getenv("DATA_GOV_API_KEY")

if not NEBIUS_API_KEY:
    raise RuntimeError("NEBIUS_API_KEY is missing. Check your .env file.")

# Open-Meteo needs no API key
AQI_API_URL = "https://air-quality-api.open-meteo.com/v1/air-quality"

# data.gov.in resource: "Real time Air Quality Index from various locations"
AQI_RESOURCE_ID = "3b01bcb8-0b14-4abf-b6f2-c1bfd384ba69"

# Cities we'll track: name -> (latitude, longitude)
CITIES = {
    "Delhi": (28.61, 77.21),
    "Mumbai": (19.08, 72.88),
    "Bengaluru": (12.97, 77.59),
    "Kolkata": (22.57, 88.36),
    "Chennai": (13.08, 80.27),
    "Hyderabad": (17.38, 78.49),
}