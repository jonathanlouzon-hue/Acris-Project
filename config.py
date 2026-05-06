ACRIS_BBL_URL = "https://a836-acris.nyc.gov/DS/DocumentSearch/BBL"

BOROUGH_MAP = {
    "MANHATTAN":    "1",
    "BRONX":        "2",
    "BROOKLYN":     "3",
    "QUEENS":       "4",
    "STATEN ISLAND": "5",
}

# Title-case display names as they appear in the ACRIS <select> options
BOROUGH_DISPLAY = {
    "MANHATTAN":    "Manhattan",
    "BRONX":        "Bronx",
    "BROOKLYN":     "Brooklyn",
    "QUEENS":       "Queens",
    "STATEN ISLAND": "Staten Island",
}

TARGET_DOC_TYPE = "INITIAL COOP UCC1"

MAX_ROWS = 99
MAX_PEOPLE = 15
MAX_DOC_RETRIES = 3

PAGE_LOAD_TIMEOUT = 30_000   # ms
ELEMENT_TIMEOUT   = 15_000   # ms
