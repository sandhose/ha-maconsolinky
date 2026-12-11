"""Client for the MaConsoLinky portal of Strasbourg Électricité Réseaux.

This module does not import Home Assistant, so it can move to its own
library later. The portal has no published API: `docs/api.md` in the
repository describes what is known about it, and what is still a guess.
"""

import asyncio
import base64
import csv
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import hashlib
import io
import json
import math
import secrets
from typing import Any
from zoneinfo import ZoneInfo

import aiohttp
from yarl import URL

BASE_URL = "https://maconsolinky.strasbourg-electricite-reseaux.fr"
API_URL = f"{BASE_URL}/efluidES_PORTAIL"
CLIENT_ID = "aelGRD"
REDIRECT_URI = f"{BASE_URL}/autorisation-callback.html"

# The portal gives dates and times in French local time.
PORTAL_TIME_ZONE = ZoneInfo("Europe/Paris")
SLOT = timedelta(minutes=30)
# The time of a row is the end of its 30-minute slot, not the start: a day
# runs from the row of 00:30 to the row of 00:00 of the next day. Checked
# against a real export: see docs/api.md.
SLOT_TIME_IS_END = True

_TIMEOUT = aiohttp.ClientTimeout(total=60)
_MAX_REDIRECTS = 3
_LOAD_CURVE_GROUP = "0"


class MaConsoLinkyError(Exception):
    """Base error of the MaConsoLinky client."""


class MaConsoLinkyAuthError(MaConsoLinkyError):
    """The portal refused the credentials."""


class MaConsoLinkyConnectionError(MaConsoLinkyError):
    """The portal could not be reached."""


class MaConsoLinkyApiError(MaConsoLinkyError):
    """The portal gave an answer this client does not understand."""


@dataclass(frozen=True, slots=True)
class DeliveryPoint:
    """A delivery point (the portal's "point d'accès aux services client")."""

    id: str
    """The reference of the point, which stays the same.

    Not the `id` of the portal: that one is different in every answer.
    """
    raw: dict[str, Any]


@dataclass(frozen=True, slots=True)
class LoadCurvePoint:
    """The average power drawn during one 30-minute slot."""

    start: datetime
    """Start of the slot, in UTC."""
    watts: float

    @property
    def kwh(self) -> float:
        """Return the energy used during the slot."""
        return self.watts * (SLOT / timedelta(hours=1)) / 1000


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _iso(value: datetime) -> str:
    """Format a datetime the way the portal's own pages do."""
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _parse_local(date: str, time: str) -> datetime:
    """Parse the date and time of a row, without a time zone."""
    text = f"{date.strip()} {time.strip()}"
    for fmt in ("%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    raise ValueError(text)


def _reference(item: dict[str, Any]) -> str | None:
    """Return the reference of a delivery point, as printed on the bill.

    Falls back to the reference of the access to the point, a plain number.
    """
    service_point = item.get("pointDeService")
    for holder in (service_point, item):
        if isinstance(holder, dict) and (reference := holder.get("reference")):
            return str(reference).strip() or None
    return None


def decode_export(body: bytes) -> str:
    """Decode an export of the portal.

    The one export seen so far was Latin-1. UTF-8 is tried first, because
    text in UTF-8 read as Latin-1 would not give an error, only wrong text.
    """
    try:
        return body.decode("utf-8-sig")
    except UnicodeDecodeError:
        return body.decode("latin-1")


def _to_utc(local: datetime, fold: int) -> datetime | None:
    """Turn a local time of the portal into UTC.

    Returns None for a time that does not exist, in the hour that is skipped
    when the clocks go forward.
    """
    utc = local.replace(tzinfo=PORTAL_TIME_ZONE, fold=fold).astimezone(UTC)
    if utc.astimezone(PORTAL_TIME_ZONE).replace(tzinfo=None) != local:
        return None
    return utc


def parse_load_curve(text: str) -> list[LoadCurvePoint]:
    """Parse the load curve export of the portal.

    The export is a CSV file with `;` as separator and the columns
    Date;Heure;Calendrier;Poste;Puissance (W), one row per 30 minutes. It
    starts with an empty line. Rows that cannot be read are skipped. The
    result is sorted by time.
    """
    rows = csv.reader(io.StringIO(text), delimiter=";")
    header = next(([cell.strip() for cell in row] for row in rows if any(row)), None)
    if header is None:
        return []
    power_col = next(
        (i for i, cell in enumerate(header) if cell.startswith("Puissance")), None
    )
    if "Date" not in header or "Heure" not in header or power_col is None:
        raise MaConsoLinkyApiError(
            "The load curve export does not have the expected columns"
        )
    date_col = header.index("Date")
    time_col = header.index("Heure")

    points: dict[datetime, float] = {}
    seen: set[datetime] = set()
    for row in rows:
        if len(row) <= max(date_col, time_col, power_col):
            continue
        try:
            local = _parse_local(row[date_col], row[time_col])
            watts = float(
                row[power_col]
                .replace("\N{NO-BREAK SPACE}", "")
                .replace(" ", "")
                .replace(",", ".")
            )
        except ValueError:
            continue
        if not math.isfinite(watts):
            continue
        # When the clocks go back, the hour from 02:00 to 03:00 comes twice.
        # The second time a local time shows up, it is the later one.
        start = _to_utc(local, fold=1 if local in seen else 0)
        seen.add(local)
        if start is None:
            continue
        if SLOT_TIME_IS_END:
            start -= SLOT
        points[start] = watts

    return [LoadCurvePoint(start, points[start]) for start in sorted(points)]


class MaConsoLinkyClient:
    """Talk to the MaConsoLinky portal with the login of a user.

    Pass a session with its own cookie jar: the login of the portal relies
    on a session cookie.
    """

    def __init__(
        self, session: aiohttp.ClientSession, username: str, password: str
    ) -> None:
        """Initialize the client."""
        self._session = session
        self._username = username
        self._password = password
        self._token: str | None = None
        self._login_lock = asyncio.Lock()

    async def _request(
        self, method: str, url: str, **kwargs: Any
    ) -> tuple[int, str | None, bytes]:
        """Send a request, and return the status, Location header and body."""
        try:
            async with self._session.request(
                method, url, timeout=_TIMEOUT, allow_redirects=False, **kwargs
            ) as response:
                return (
                    response.status,
                    response.headers.get("Location"),
                    await response.read(),
                )
        except (aiohttp.ClientError, TimeoutError) as err:
            raise MaConsoLinkyConnectionError(
                f"Could not reach the portal: {str(err) or type(err).__name__}"
            ) from err

    @staticmethod
    def _json(body: bytes, what: str) -> Any:
        try:
            return json.loads(body.decode("utf-8"))
        except ValueError as err:
            raise MaConsoLinkyApiError(f"{what}: the answer is not JSON") from err

    async def async_login(self) -> None:
        """Log in, and keep the access token for the next requests."""
        async with self._login_lock:
            await self._async_login()

    async def _async_login(self) -> None:
        self._token = None
        # Start without the cookies of an earlier login.
        self._session.cookie_jar.clear()

        # 1. Username and password. The answer sets the session cookie.
        status, _, body = await self._request(
            "POST",
            f"{API_URL}/auth/externe/authentification",
            data={
                "username": self._username,
                "password": self._password,
                "client_id": CLIENT_ID,
            },
        )
        if status == 401:
            raise MaConsoLinkyAuthError("The portal refused the login")
        if status != 200:
            raise MaConsoLinkyApiError(f"Login: unexpected status {status}")
        answer = self._json(body, "Login")
        if not isinstance(answer, dict) or answer.get("code") != "0":
            # Not known what other codes mean. Not treated as a wrong
            # password, so the user is not asked for one that still works.
            refused = answer.get("code") if isinstance(answer, dict) else None
            raise MaConsoLinkyApiError(f"Login: unexpected answer (code {refused})")

        # 2. Authorization code, with PKCE. The code comes in a redirect.
        verifier = _b64url(secrets.token_bytes(64))
        challenge = _b64url(hashlib.sha256(verifier.encode()).digest())
        url = URL(f"{API_URL}/auth/authorize-internet").with_query(
            redirect_uri=REDIRECT_URI,
            response_type="code",
            code_challenge=challenge,
            code_challenge_method="S256",
            client_id=CLIENT_ID,
        )
        code: str | None = None
        for _ in range(_MAX_REDIRECTS):
            status, location, _ = await self._request("GET", str(url))
            if status not in (301, 302, 303, 307, 308) or not location:
                break
            url = url.join(URL(location))
            if code := url.query.get("code"):
                break
        if code is None:
            raise MaConsoLinkyApiError(
                f"Login: no authorization code (status {status})"
            )

        # 3. Access token.
        status, _, body = await self._request(
            "POST",
            f"{API_URL}/auth/tokenUtilisateurInternet",
            data={
                "client_id": CLIENT_ID,
                "code": code,
                "redirect_uri": REDIRECT_URI,
                "grant_type": "authorization_code",
                "code_verifier": verifier,
            },
        )
        if status != 200:
            raise MaConsoLinkyApiError(f"Login: token request gave status {status}")
        token = self._json(body, "Login")
        if not isinstance(token, dict) or not token.get("access_token"):
            raise MaConsoLinkyApiError("Login: no access token in the answer")
        self._token = token["access_token"]

    async def _api(self, method: str, path: str, **kwargs: Any) -> bytes:
        """Call the REST API, and log in again once if the token expired."""
        if self._token is None:
            await self.async_login()
        for attempt in (1, 2):
            status, _, body = await self._request(
                method,
                f"{API_URL}{path}",
                headers={"Authorization": f"Bearer {self._token}"},
                **kwargs,
            )
            if status == 200:
                return body
            if status == 204:
                return b""
            if status not in (401, 403) or attempt == 2:
                break
            # The portal revokes a token after about a day.
            await self.async_login()
        raise MaConsoLinkyApiError(f"{method} {path}: unexpected status {status}")

    async def async_get_delivery_points(self) -> list[DeliveryPoint]:
        """Return the delivery points attached to the account."""
        body = await self._api(
            "GET",
            "/rest/produits/pointsAccesServicesClient",
            params={"expand": "pointDeService(espaceDeLivraison)"},
        )
        items = self._json(body, "Delivery points")
        if not isinstance(items, list):
            raise MaConsoLinkyApiError("Delivery points: the answer is not a list")
        return [
            DeliveryPoint(id=reference, raw=item)
            for item in items
            if isinstance(item, dict)
            and item.get("id") is not None
            and (reference := _reference(item))
        ]

    async def async_get_load_curve(
        self, point: DeliveryPoint, start: datetime, end: datetime
    ) -> list[LoadCurvePoint]:
        """Return the load curve of a delivery point between two moments."""
        body = await self._api(
            "POST",
            "/rest/interfaces/aelgrd/historiqueDeMesure/exporter",
            json={
                "typeObjet": "DonneesHistoriqueMesureRepresentation",
                "dateDebut": _iso(start),
                "dateFin": _iso(end),
                "pointAccesServicesClient": {
                    "typeObjet": "produit.PointAccesServicesClient",
                    "id": point.raw["id"],
                },
                "groupesDeGrandeurs": [
                    {
                        "typeObjet": "produit.GroupeGrandeur",
                        "codeGroupeGrandeur": {"code": _LOAD_CURVE_GROUP},
                    }
                ],
            },
        )
        # The portal also gives the row with the time of `dateDebut`: the slot
        # that ends there. Alone, it would pass for the whole hour before.
        return [
            slot
            for slot in parse_load_curve(decode_export(body))
            if slot.start >= start
        ]
