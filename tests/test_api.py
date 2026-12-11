"""Tests of the client of the portal."""

from datetime import UTC, datetime

import aiohttp
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_create_clientsession
import pytest
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)
from yarl import URL

from custom_components.maconsolinky.api import (
    API_URL,
    REDIRECT_URI,
    MaConsoLinkyApiError,
    MaConsoLinkyAuthError,
    MaConsoLinkyClient,
    MaConsoLinkyConnectionError,
    decode_export,
    parse_load_curve,
)

from .conftest import EMAIL, PASSWORD, POINT

LOGIN_URL = f"{API_URL}/auth/externe/authentification"
AUTHORIZE_URL = f"{API_URL}/auth/authorize-internet"
TOKEN_URL = f"{API_URL}/auth/tokenUtilisateurInternet"
POINTS_URL = f"{API_URL}/rest/produits/pointsAccesServicesClient"
EXPORT_URL = f"{API_URL}/rest/interfaces/aelgrd/historiqueDeMesure/exporter"

# As the portal sends it: an empty line first, and `;` at the end of a row.
HEADER = "\r\nDate;Heure;Calendrier;Poste;Puissance (W);\r\n"
CSV = (
    HEADER
    + "01/12/2026;00:30:00;FR Base;toutes heures banalisé;400;\r\n"
    + "01/12/2026;01:00:00;FR Base;toutes heures banalisé;1 250,5;\r\n"
    + "not a date;00:30:00;Base;Base;300\n"
    + "01/12/2026;01:30:00;Base;Base;n/a\n"
    + "short;row\n"
    + "01/12/2026;02:00;Base;Base;200\n"
)


def test_parse_load_curve() -> None:
    """Rows become slots in UTC, and unreadable rows are skipped.

    The time of a row is the end of its slot.
    """
    points = parse_load_curve(CSV)

    assert [(point.start, point.watts) for point in points] == [
        (datetime(2026, 11, 30, 23, 0, tzinfo=UTC), 400.0),
        (datetime(2026, 11, 30, 23, 30, tzinfo=UTC), 1250.5),
        (datetime(2026, 12, 1, 0, 30, tzinfo=UTC), 200.0),
    ]
    assert points[0].kwh == pytest.approx(0.2)


def test_parse_load_curve_clocks_go_back() -> None:
    """The hour that comes twice in autumn is kept twice."""
    points = parse_load_curve(
        HEADER
        + "25/10/2026;01:30:00;Base;Base;100\n"
        + "25/10/2026;02:00:00;Base;Base;200\n"
        + "25/10/2026;02:30:00;Base;Base;300\n"
        + "25/10/2026;02:00:00;Base;Base;400\n"
        + "25/10/2026;02:30:00;Base;Base;500\n"
        + "25/10/2026;03:00:00;Base;Base;600\n"
    )

    assert [
        (point.start.hour, point.start.minute, point.watts) for point in points
    ] == [
        (23, 0, 100.0),
        (23, 30, 200.0),
        (0, 0, 300.0),
        (0, 30, 400.0),
        (1, 0, 500.0),
        (1, 30, 600.0),
    ]


def test_parse_load_curve_empty() -> None:
    """An empty export has no slots."""
    assert parse_load_curve("") == []
    assert parse_load_curve(HEADER) == []


@pytest.mark.parametrize(
    "text",
    ["<html>Maintenance</html>", "Date;Heure;Calendrier;Poste\n01/12/2026;00:00;7;8\n"],
)
def test_parse_load_curve_not_the_export(text: str) -> None:
    """Something else than the export, or one without power, is an error."""
    with pytest.raises(MaConsoLinkyApiError):
        parse_load_curve(text)


def test_parse_load_curve_not_a_number() -> None:
    """Values that are not a real number are skipped."""
    points = parse_load_curve(
        HEADER
        + "01/12/2026;00:00:00;Base;Base;nan\n"
        + "01/12/2026;00:30:00;Base;Base;inf\n"
        + "01/12/2026;01:00:00;Base;Base;-inf\n"
        + "01/12/2026;01:30:00;Base;Base;1\u00a0250\n"
    )

    assert [point.watts for point in points] == [1250.0]


def test_parse_load_curve_clocks_go_forward() -> None:
    """A time in the hour that is skipped in spring is not a slot."""
    points = parse_load_curve(
        HEADER
        + "29/03/2026;01:30:00;Base;Base;100\n"
        + "29/03/2026;02:00:00;Base;Base;999\n"
        + "29/03/2026;02:30:00;Base;Base;999\n"
        + "29/03/2026;03:00:00;Base;Base;300\n"
        + "29/03/2026;03:30:00;Base;Base;400\n"
    )

    assert [
        (point.start.hour, point.start.minute, point.watts) for point in points
    ] == [
        (0, 0, 100.0),
        (0, 30, 300.0),
        (1, 0, 400.0),
    ]


@pytest.mark.parametrize(
    "body",
    [
        CSV.encode("latin-1"),
        b"\xef\xbb\xbf" + CSV.encode("utf-8"),
    ],
)
def test_decode_export(body: bytes) -> None:
    """The export is read as UTF-8, with or without a mark, or as Latin-1."""
    text = decode_export(body)

    assert text.startswith("\r\nDate;Heure")
    assert "banalisé" in text
    assert len(parse_load_curve(text)) == 3


@pytest.fixture
def portal(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> MaConsoLinkyClient:
    """Return a client, with the login of the portal answering."""
    aioclient_mock.post(LOGIN_URL, json={"code": "0"})
    aioclient_mock.get(
        AUTHORIZE_URL, status=303, headers={"Location": f"{REDIRECT_URI}?code=abc"}
    )
    aioclient_mock.post(TOKEN_URL, json={"access_token": "token-1"})
    return MaConsoLinkyClient(async_create_clientsession(hass), EMAIL, PASSWORD)


async def test_login(
    portal: MaConsoLinkyClient, aioclient_mock: AiohttpClientMocker
) -> None:
    """Logging in sends the password, then trades a code for a token."""
    aioclient_mock.get(
        POINTS_URL,
        json=[
            {
                "id": "changes.every-time",
                "reference": "1234567",
                "pointDeService": {"reference": "67482/E1/0814002"},
            },
            {"id": "other", "reference": 7654321, "pointDeService": None},
            {"id": "no reference"},
            {"no": "id"},
            "junk",
        ],
    )

    points = await portal.async_get_delivery_points()

    # The reference names a point: the ID of the portal changes all the time.
    assert [point.id for point in points] == ["67482/E1/0814002", "7654321"]
    assert points[0].raw["id"] == "changes.every-time"
    login, authorize, token, call = aioclient_mock.mock_calls
    assert login[2] == {"username": EMAIL, "password": PASSWORD, "client_id": "aelGRD"}
    assert authorize[1].query["code_challenge_method"] == "S256"
    assert token[2]["code"] == "abc"
    assert token[2]["code_verifier"]
    assert call[3]["Authorization"] == "Bearer token-1"


async def test_login_follows_redirects(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """The code may come after an extra redirect."""
    aioclient_mock.post(LOGIN_URL, json={"code": "0"})
    aioclient_mock.get(AUTHORIZE_URL, status=302, headers={"Location": "/next"})
    aioclient_mock.get(
        "https://maconsolinky.strasbourg-electricite-reseaux.fr/next",
        status=302,
        headers={"Location": f"{REDIRECT_URI}?code=abc"},
    )
    aioclient_mock.post(TOKEN_URL, json={"access_token": "token-1"})
    client = MaConsoLinkyClient(async_create_clientsession(hass), EMAIL, PASSWORD)

    await client.async_login()

    assert aioclient_mock.mock_calls[-1][2]["code"] == "abc"


@pytest.mark.parametrize(
    ("status", "answer", "error"),
    [
        (401, {"error": "access_denied"}, MaConsoLinkyAuthError),
        # Only a 401 is known to mean a wrong login.
        (200, {"code": "12", "libelle": "locked"}, MaConsoLinkyApiError),
        (200, ["odd"], MaConsoLinkyApiError),
        (403, {}, MaConsoLinkyApiError),
        (503, {}, MaConsoLinkyApiError),
    ],
)
async def test_login_refused(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    status: int,
    answer: object,
    error: type[Exception],
) -> None:
    """A refused login is told apart from a broken portal."""
    aioclient_mock.post(LOGIN_URL, status=status, json=answer)
    client = MaConsoLinkyClient(async_create_clientsession(hass), EMAIL, "wrong")

    with pytest.raises(error):
        await client.async_login()


async def test_login_answer_not_json(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """A login page instead of JSON is an error."""
    aioclient_mock.post(LOGIN_URL, text="<html>")
    client = MaConsoLinkyClient(async_create_clientsession(hass), EMAIL, PASSWORD)

    with pytest.raises(MaConsoLinkyApiError):
        await client.async_login()


async def test_login_no_code(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """No authorization code is an error."""
    aioclient_mock.post(LOGIN_URL, json={"code": "0"})
    aioclient_mock.get(AUTHORIZE_URL, status=200)
    client = MaConsoLinkyClient(async_create_clientsession(hass), EMAIL, PASSWORD)

    with pytest.raises(MaConsoLinkyApiError, match="no authorization code"):
        await client.async_login()


@pytest.mark.parametrize(
    ("status", "answer"), [(500, {}), (200, {"no": "token"}), (200, ["list"])]
)
async def test_login_no_token(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    status: int,
    answer: object,
) -> None:
    """No access token is an error."""
    aioclient_mock.post(LOGIN_URL, json={"code": "0"})
    aioclient_mock.get(
        AUTHORIZE_URL, status=303, headers={"Location": f"{REDIRECT_URI}?code=abc"}
    )
    aioclient_mock.post(TOKEN_URL, status=status, json=answer)
    client = MaConsoLinkyClient(async_create_clientsession(hass), EMAIL, PASSWORD)

    with pytest.raises(MaConsoLinkyApiError):
        await client.async_login()


@pytest.mark.parametrize("exc", [aiohttp.ClientError("down"), TimeoutError()])
async def test_portal_unreachable(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, exc: Exception
) -> None:
    """Network trouble has its own error."""
    aioclient_mock.post(LOGIN_URL, exc=exc)
    client = MaConsoLinkyClient(async_create_clientsession(hass), EMAIL, PASSWORD)

    with pytest.raises(MaConsoLinkyConnectionError, match=r": (down|TimeoutError)$"):
        await client.async_login()


async def test_delivery_points_not_a_list(
    portal: MaConsoLinkyClient, aioclient_mock: AiohttpClientMocker
) -> None:
    """Something else than a list of delivery points is an error."""
    aioclient_mock.get(POINTS_URL, json={"error": "nope"})

    with pytest.raises(MaConsoLinkyApiError):
        await portal.async_get_delivery_points()


async def test_load_curve(
    portal: MaConsoLinkyClient, aioclient_mock: AiohttpClientMocker
) -> None:
    """The load curve is asked for one delivery point and a period."""
    aioclient_mock.post(EXPORT_URL, content=CSV.encode("latin-1"))

    points = await portal.async_get_load_curve(
        POINT, datetime(2026, 11, 30, 23, tzinfo=UTC), datetime(2026, 12, 2, tzinfo=UTC)
    )

    assert len(points) == 3
    request = aioclient_mock.mock_calls[-1][2]
    assert request["dateDebut"] == "2026-11-30T23:00:00.000Z"
    assert request["dateFin"] == "2026-12-02T00:00:00.000Z"
    assert request["pointAccesServicesClient"]["id"] == 4242

    # The portal also sends the slot that ends at the start: it is left out.
    points = await portal.async_get_load_curve(
        POINT,
        datetime(2026, 11, 30, 23, 30, tzinfo=UTC),
        datetime(2026, 12, 2, tzinfo=UTC),
    )
    assert [point.start for point in points] == [
        datetime(2026, 11, 30, 23, 30, tzinfo=UTC),
        datetime(2026, 12, 1, 0, 30, tzinfo=UTC),
    ]


async def test_expired_token(
    portal: MaConsoLinkyClient, aioclient_mock: AiohttpClientMocker
) -> None:
    """An expired token leads to one new login, and a second try."""
    tokens = iter(["token-1", "token-2"])

    async def token(method: str, url: URL, data: object) -> AiohttpClientMockResponse:
        return AiohttpClientMockResponse(
            method, url, json={"access_token": next(tokens)}
        )

    async def points(method: str, url: URL, data: object) -> AiohttpClientMockResponse:
        if aioclient_mock.mock_calls[-1][3]["Authorization"] == "Bearer token-1":
            return AiohttpClientMockResponse(method, url, status=401)
        return AiohttpClientMockResponse(
            method, url, json=[{"id": 4242, "reference": "1234567"}]
        )

    aioclient_mock.clear_requests()
    aioclient_mock.post(LOGIN_URL, json={"code": "0"})
    aioclient_mock.get(
        AUTHORIZE_URL, status=303, headers={"Location": f"{REDIRECT_URI}?code=abc"}
    )
    aioclient_mock.post(TOKEN_URL, side_effect=token)
    aioclient_mock.get(POINTS_URL, side_effect=points)

    assert [point.id for point in await portal.async_get_delivery_points()] == [
        "1234567"
    ]
    # Login, a refused request, a new login, and the request again.
    assert len(aioclient_mock.mock_calls) == 3 + 1 + 3 + 1


async def test_expired_token_twice(
    portal: MaConsoLinkyClient, aioclient_mock: AiohttpClientMocker
) -> None:
    """A token that is refused right after a new login is an error."""
    aioclient_mock.get(POINTS_URL, status=401)
    await portal.async_login()
    logins = len(aioclient_mock.mock_calls)

    with pytest.raises(MaConsoLinkyApiError, match="401"):
        await portal.async_get_delivery_points()

    # Two attempts, and one login in between.
    assert len(aioclient_mock.mock_calls) == logins + 2 + 3


async def test_no_content(
    portal: MaConsoLinkyClient, aioclient_mock: AiohttpClientMocker
) -> None:
    """An answer without content is a load curve without slots."""
    aioclient_mock.post(EXPORT_URL, status=204)
    now = datetime(2026, 12, 2, tzinfo=UTC)

    assert await portal.async_get_load_curve(POINT, now, now) == []


async def test_server_error(
    portal: MaConsoLinkyClient, aioclient_mock: AiohttpClientMocker
) -> None:
    """A server error is not retried."""
    aioclient_mock.get(POINTS_URL, status=500)

    with pytest.raises(MaConsoLinkyApiError, match="500"):
        await portal.async_get_delivery_points()

    assert len(aioclient_mock.mock_calls) == 4
