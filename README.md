# MaConsoLinky for Home Assistant

> [!WARNING]
> **THIS IS FULLY CLAUDED. DON'T USE IT (yet).**
>
> Every line here was written by an AI (Claude), and it has run against one real MaConsoLinky account only (one meter, tariff without off-peak hours), since 2026-12-11.
> It may not work at all, and it may write wrong data into your energy statistics.

A Home Assistant integration for [MaConsoLinky](https://maconsolinky.strasbourg-electricite-reseaux.fr), the portal
where Strasbourg Électricité Réseaux (SER) publishes what your Linky meter measured. It brings your electricity use
into the energy dashboard, hour by hour.

SER runs the electricity network in and around Strasbourg. If your network operator is Enedis, this integration is
not for you.

The login and the data request follow what [docs/api.md](docs/api.md) describes. The tests cover them against
recorded shapes, not the live portal.

## What you get

- **Consumption statistics** per hour, for the energy dashboard. The portal publishes a day of data on the next day,
  so the integration writes the hours where they belong instead of adding them to "now".
- **Cost statistics**, when you set a price per kWh.
- Three sensors per meter:

  | Sensor | What it shows |
  | --- | --- |
  | Last day consumption | Energy used on the most recent complete day, in kWh |
  | Last day peak power | Highest 30-minute average power of that day, in W |
  | Last measurement | When the most recent data of the portal ends (diagnostic) |

Use it to see when you use electricity, to compare days, and to check your bill. It is not for automations that react
to what you use right now: the data is a day old. For live data you need a reader on the meter itself.

## Before you start

1. Create an account on the [portal](https://maconsolinky.strasbourg-electricite-reseaux.fr).
2. Attach your meter to it. The portal sends a key by post to the address of the meter.
3. On the portal, turn on the collection and recording of the load curve ("courbe de charge"). Without it, the portal
   may have no hourly data. On the one account this was tried with, the portal had two years of it from before
   that day.

## Install

In Home Assistant, open the Marketplace, choose **Add from link**, and give the address of this repository. Or copy
`custom_components/maconsolinky` to the `custom_components` folder of your configuration, and restart.

Needs Home Assistant 2026.10 or newer.

## Set up

Go to **Settings** > **Devices & services** > **Add integration**, and pick **MaConsoLinky**.

| Field | |
| --- | --- |
| Email address | The email address you log in to the portal with |
| Password | The password of your MaConsoLinky account |

The first update imports the last 30 days. Then add the statistic **Linky consumption** to the energy dashboard, under
**Electricity grid** > **Grid consumption**. With a price set, pick **Linky cost** under "Use an entity tracking the
total costs".

### Options

| Option | |
| --- | --- |
| Price per kWh | What you pay per kWh, all taxes included. Hours imported from then on get this price, hours already imported keep theirs. Leave it empty to not track cost. |

## Actions

### `maconsolinky.import_history`

Imports older data from the portal. Missing hours are filled in, and hours the portal has corrected since are
updated. If the portal fails halfway, what was fetched until then is still imported.

| Field | |
| --- | --- |
| `config_entry_id` | The account to import from |
| `days` | How many days to go back, up to 1095. The import stops by itself where the data of the portal starts. |

```yaml
action: maconsolinky.import_history
data:
  config_entry_id: 01JABCDEFGHJKMNPQRSTVWXYZ0
  days: 365
```

## How data is updated

Every 6 hours, the integration asks the portal for the last 7 days, in one request. New hours are added, and hours
the portal has corrected or delivered late are fixed. After a longer time without updates it goes back to where the
statistics stop, up to 30 days. The portal itself gets new data once a day.

## Example

Tell yourself when a day used much more than usual:

```yaml
automation:
  - alias: "High electricity use yesterday"
    triggers:
      - trigger: numeric_state
        entity_id: sensor.linky_last_day_consumption
        above: 15
    actions:
      - action: notify.notify
        data:
          message: "The last day used {{ states('sensor.linky_last_day_consumption') }} kWh."
```

## Known limitations

- Data is a day old, and has steps of 30 minutes.
- Only the load curve is used. The daily meter index and the maximum power, which the portal also has, are not.
- Tariffs with peak and off-peak hours get one price.
- A meter you attach to the account later shows up after you reload the integration.
- The portal has no public API. A change on its side can break the integration until it is updated.

## Troubleshooting

- **"This account has no meter attached yet"**: attach your meter on the portal first. See "Before you start".
- **The sensors stay unknown, and there are no statistics**: the load curve is probably not turned on, or was turned
  on less than two days ago.
- **Home Assistant asks to log in again**: the portal refused the stored password. Enter the current one.
- For anything else, download the diagnostics of the integration and open an issue. They show the structure of what
  the portal answers, not the values, so no names, addresses or meter numbers. Have a look before you post them.

## Remove

Go to **Settings** > **Devices & services** > **MaConsoLinky**, and delete the entry from its menu. The imported
statistics stay. To remove them too, delete them under **Developer tools** > **Statistics**.

## Develop

```shell
uv sync
uv run pytest
uv run ruff check . && uv run mypy
```

`custom_components/maconsolinky/quality_scale.yaml` tracks the integration against the rules of the
[integration quality scale](https://contributors.home-assistant.io/core/quality-scale/).

## Credits

The login flow and the load curve request were first worked out by
[environ314/ha-linky-ser-strasbourg](https://github.com/environ314/ha-linky-ser-strasbourg) (MIT). This integration
shares no code with it.

Not affiliated with Strasbourg Électricité Réseaux.
