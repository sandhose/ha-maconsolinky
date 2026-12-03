# The API of the MaConsoLinky portal

The portal has no published API. This is what is known about the one its own pages use, where each piece of
knowledge comes from, and what is still a guess. Last checked on 2026-12-03, against version `15.30.400` of the portal
(the `frontInfo` header of its answers).

Sources:

- **Capture**: the browser traffic recorded by the author of
  [ha-linky-ser-strasbourg](https://github.com/environ314/ha-linky-ser-strasbourg) on 2026-11-19, as written down in
  that project's client.
- **Probe**: requests without a login, sent on 2026-12-03.
- **Scripts**: the JavaScript the portal serves to everyone.

Nothing here was checked with a logged-in account yet.

## Basics

- Portal: `https://maconsolinky.strasbourg-electricite-reseaux.fr`, an Angular application.
- API: `https://maconsolinky.strasbourg-electricite-reseaux.fr/efluidES_PORTAIL`. All paths below start there.
- The product behind it is an "agence en ligne" of efluid. Its client ID for this portal is `aelGRD`.
- A request without a valid token gets status 401 with an empty body (probe).
- The default `User-Agent` of Home Assistant is accepted (probe, on the login endpoint only).

## Logging in

An OAuth 2.0 authorization code flow with PKCE, where the password goes to the first request and a session cookie
carries the login to the second. Source: capture, except where noted.

1. `POST /auth/externe/authentification`, as a form: `username`, `password`, `client_id=aelGRD`.
   - Success: status 200, JSON `{"code": "0"}`, and a session cookie.
   - Wrong login: status 401, JSON `{"error": "access_denied", "error_description": "identifiants invalides"}`
     (probe). Only this counts as a refused login. What other statuses, or a `code` other than `"0"`, mean is not
     known: the integration reports those as an error of the portal, and does not ask for a new password.
2. `GET /auth/authorize-internet` with the query `redirect_uri=<portal>/autorisation-callback.html`,
   `response_type=code`, `code_challenge=<S256 of the verifier>`, `code_challenge_method=S256`, `client_id=aelGRD`.
   Answers with a redirect (303) whose `Location` has `?code=`.
3. `POST /auth/tokenUtilisateurInternet`, as a form: `client_id`, `code`, `redirect_uri`,
   `grant_type=authorization_code`, `code_verifier`. Answers with JSON that has an `access_token`.

Send the token as `Authorization: Bearer <token>`. The portal revokes it after about a day. There is a
`POST /auth/revoke` (scripts), not used.

## Delivery points

`GET /rest/produits/pointsAccesServicesClient?expand=pointDeService(espaceDeLivraison)` returns a JSON list. Each item
has an `id` (capture). The other fields are not known yet: the diagnostics of the integration show their structure.

## Load curve

`POST /rest/interfaces/aelgrd/historiqueDeMesure/exporter`, with JSON (capture):

```json
{
  "typeObjet": "DonneesHistoriqueMesureRepresentation",
  "dateDebut": "2026-11-26T23:00:00.000Z",
  "dateFin": "2026-12-03T10:00:00.000Z",
  "pointAccesServicesClient": {
    "typeObjet": "produit.PointAccesServicesClient",
    "id": 4242
  },
  "groupesDeGrandeurs": [
    {
      "typeObjet": "produit.GroupeGrandeur",
      "codeGroupeGrandeur": { "code": "0" }
    }
  ]
}
```

The answer is a CSV file with `;` as separator, one row per 30 minutes. The capture says Latin-1. The integration
tries UTF-8 first and falls back to Latin-1:

```text
Date;Heure;Calendrier;Poste;Puissance (W)
01/12/2026;00:00:00;Base;Base;400
```

`Puissance (W)` is the average power during the slot. Date and time are French local time.

## Open questions

To answer with a real account:

- Is `Heure` the start or the end of the slot? The integration assumes the start (`SLOT_TIME_IS_END` in `api.py`).
  A whole day that starts with `00:00:00` and ends with `23:30:00` confirms it.
- What do the values of `Calendrier` and `Poste` look like, with a peak and off-peak tariff?
- How does the day the clocks go back look: is the hour from 02:00 to 03:00 there twice?
- What does the export answer when the load curve is not turned on: an empty file, or an error?
- How far back does the history go, and how long may one request be? The integration asks for 30 days at most.
- Which `code` do the other groups have? The scripts name three: "énergie et index" (`INDEXCONSO`), "puissances
  maximales" (`PMAXCONSO`) and "courbe de charge" (`CCCONSO`). Only `"0"` is known, for the load curve. The daily
  index is the number on the bill, so it is the most useful one to add.
- What does a delivery point look like, and where is its reference (the number on the bill)?

## Other endpoints

Named in the scripts, never called by the integration. Paths under a resource take the ID of the delivery point,
which is an assumption for the first six.

| Path | Probably |
| --- | --- |
| `…/pointsAccesServicesClient/{id}/visualisationCourbeDeChargePossible` | Whether the load curve can be shown |
| `…/{id}/activationCourbeDeChargePossible`, `…/{id}/desactivationCourbeDeChargePossible` | Whether collection can be turned on or off |
| `…/{id}/activerCollecteCourbeDeCharge` (POST) | Turn collection on |
| `…/{id}/determinerEtatCollecte`, `…/{id}/determinerEtatEnregistrement` | State of collection and recording |
| `/rest/produits/pointsAccesServicesClient/{id}/souscrireServiceDeMesure` | Subscribe to data by email |
| `/rest/produits/servicesSouscritsDeMesure`, `/rest/produits/groupesGrandeur` | The data services and groups |
| `/rest/produits/pointsAccesServicesClient/rechercherAvecCleEtReferencePDS`, `…/associerClient` | Attach a meter with the key |
| `/rest/produits/contrats`, `/rest/produits/espacesDeLivraison`, `/rest/produits/pointsDeService` | Contract and site details |
| `/rest/produits/comptesInternet`, `/rest/produits/acteurs`, `/rest/produits/contacts` | The account and its user |
| `/rest/produits-public/…` | Sign-up, password rules and reset, without a login |
