# The API of the MaConsoLinky portal

The portal has no published API. This is what is known about the one its own pages use, where each piece of
knowledge comes from, and what is still a guess. Last checked on 2026-12-11. On 2026-12-03 the portal was at version `15.30.400`
(the `frontInfo` header of its answers).

Sources:

- **Capture**: the browser traffic recorded by the author of
  [ha-linky-ser-strasbourg](https://github.com/environ314/ha-linky-ser-strasbourg) on 2026-11-19, as written down in
  that project's client.
- **Probe**: requests without a login, sent on 2026-12-03.
- **Scripts**: the JavaScript the portal serves to everyone.
- **Account**: requests with one real account, on 2026-12-11: one meter, single-phase, tariff "Base" (no off-peak
  hours), load curve collection asked for on the same day. The whole login, the delivery points and the export work
  as described here.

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

`GET /rest/produits/pointsAccesServicesClient?expand=pointDeService(espaceDeLivraison)` returns a JSON list (account).
Of each item:

| Field | |
| --- | --- |
| `id` | A text like `HI34mLSEVsCU.AF1oi…`. **It is different in every answer**, also within one login. An old one still worked an hour later, in another login; for how long is not known. Do not use it to name a point. |
| `reference` | A number of 7 digits, of this access to the point. Stays the same. |
| `pointDeService.reference` | The reference of the point as printed on the bill, like `67482/E1/0814002`. Stays the same. The integration names a point with it, and falls back to `reference`. |
| `pointDeService.referenceExterne` | Another reference, 11 characters |
| `pointDeService.espaceDeLivraison` | The site: floor, flat, links to address and occupant |
| `statut`, `dateDebut`, `dateFin` | Whether and since when the access is active |
| `refusCollecteCourbeDeCharge`, `refusEnregistrementCourbeDeCharge` | Whether the customer refused the load curve |

`pointDeService` has about 115 fields. Most answers hold names, addresses and meter numbers.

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

The answer is a CSV file in Latin-1 with `;` as separator and CRLF line ends, one row per 30 minutes (account). It
starts with an empty line, and every row ends with a `;`. The integration tries UTF-8 first and falls back to
Latin-1:

```text

Date;Heure;Calendrier;Poste;Puissance (W);
01/12/2026;00:30:00;FR Base;toutes heures banalisé;400;
01/12/2026;01:00:00;FR Base;toutes heures banalisé;1 250;
```

All of this is from the account:

- `Puissance (W)` is the average power during the slot, a whole number, with a space between the thousands.
- Date and time are French local time, and **the time is the end of the slot**: a day runs from the row of `00:30:00`
  to the row of `00:00:00` of the next day, and the last row the portal has is always one of `00:00:00`. Checked with
  the daily maximum power (group `4`, below), which has the minute of the peak: on 38 of 39 days the row after that
  minute is higher than the row before it.
- The sum of the rows matches the meter index: 388.2 kWh against 389 kWh, over 39 days.
- A request may be long: 400 days came in one answer of 1.1 MB, after about 20 seconds. 1095 days gave status 502.
  The integration asks for 30 days at most.
- The history went back about two years (to November 2024), with a point in service since 2023, and collection only
  asked for on the day of the check. The meter records the load curve by itself, it seems.
- The answer starts with the row that has the time of `dateDebut`, which is the slot that ends there: half an hour
  before the period asked for. The client leaves it out.
- A period without data, in the future or before the history, gives status 200 and only the header.
- The day the clocks go forward has 46 rows: `02:00:00` and `02:30:00` are not there, and no slot is missing.
- The day the clocks go back has 48 rows, not 50, and no time comes twice: the portal loses an hour of that day.
  The integration reads those rows as the first of the two possible times, so the hour from 02:30 to 03:30 (summer
  time) has no data.

## Other groups of the export

The same request with another `code` (account). `GET /rest/produits/groupesGrandeur` lists them: `0` `CCCONSO` (load
curve), `1` `CCPROD`, `2` `INDEXCONSO`, `3` `INDEXPROD`, `4` `PMAXCONSO`. The names themselves, sent as `code`, give
status 400. The integration uses none of these yet.

Group `2`, the daily index. One row per day, the date with `-`. `Index` is the meter index at the start of that day
in kWh, and `Consommation (kWh)` what was used during it (`NC` for the day that is not over):

```text
;;FR Base FR Base;FR Base FR Base;;;;;;;;;;;;;;;;
Date;Nature relève;Consommation (kWh);Index;;;;;;;;;;;;;;;;
02-11-2026;evt réelle;7;9 512;;;;;;;;;;;;;;;;
```

Group `4`, the maximum power of each day, with the time it was reached:

```text
Date mesure;Heure mesure;Puissance (kVA);
02/11/2026;12:20:00;2,56;
```

## Open questions

- What do the values of `Calendrier` and `Poste` look like, with a peak and off-peak tariff? With "Base" they are
  `FR Base` and `toutes heures banalisé`.
- What does the export answer when the meter has no load curve at all?
- For how long does an `id` of a delivery point work? The integration takes the new ones at every update.
- How long does the portal keep the load curve: two years?
- What does an account with several delivery points, or with production, look like?

## Other endpoints

Named in the scripts, never called by the integration. Paths under a resource take the ID of the delivery point,
which the account confirmed for the ones marked "checked".

| Path | Probably |
| --- | --- |
| `…/pointsAccesServicesClient/{id}/visualisationCourbeDeChargePossible` | Whether the load curve can be shown. Checked: `{"visualisationCourbeDeChargePossible": true}` |
| `…/{id}/activationCourbeDeChargePossible`, `…/{id}/desactivationCourbeDeChargePossible` | Whether collection can be turned on or off. Checked: same form of answer |
| `…/{id}/activerCollecteCourbeDeCharge` (POST) | Turn collection on |
| `…/{id}/determinerEtatCollecte`, `…/{id}/determinerEtatEnregistrement` | State of collection and recording. Checked: `{"code": "3", "libelle": "en cours d'activation"}` on the day collection was asked for, and `{"code": "0", "libelle": "activé"}` for recording |
| `/rest/produits/pointsAccesServicesClient/{id}/souscrireServiceDeMesure` | Subscribe to data by email |
| `/rest/produits/servicesSouscritsDeMesure`, `/rest/produits/groupesGrandeur` | The data services and groups. Checked: lists; a service has a `statut` (`en cours de souscription`) |
| `/rest/produits/pointsAccesServicesClient/rechercherAvecCleEtReferencePDS`, `…/associerClient` | Attach a meter with the key |
| `/rest/produits/contrats`, `/rest/produits/espacesDeLivraison`, `/rest/produits/pointsDeService` | Contract and site details. `contrats` checked: an empty list |
| `/rest/produits/comptesInternet`, `/rest/produits/acteurs`, `/rest/produits/contacts` | The account and its user |
| `/rest/produits-public/…` | Sign-up, password rules and reset, without a login |
