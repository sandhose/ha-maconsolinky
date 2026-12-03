"""Constants for the MaConsoLinky integration."""

from datetime import timedelta

DOMAIN = "maconsolinky"
MANUFACTURER = "Strasbourg Électricité Réseaux"
PORTAL_URL = "https://maconsolinky.strasbourg-electricite-reseaux.fr"

CONF_PRICE = "price"

# The portal publishes the load curve of a day on the next day.
UPDATE_INTERVAL = timedelta(hours=6)
# Days fetched again at every update, to pick up late or corrected data.
REFRESH_DAYS = 7
# Days fetched the first time, and at most after a long time without updates.
# Older holes are left to the history import.
MAX_UPDATE_DAYS = 30

# History import: days per request, pause between requests, and the number
# of empty answers in a row after which the import stops.
HISTORY_CHUNK_DAYS = 30
HISTORY_PAUSE = 0.5
HISTORY_MAX_EMPTY_CHUNKS = 2
HISTORY_MAX_DAYS = 1095
