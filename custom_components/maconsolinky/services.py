"""Actions of the MaConsoLinky integration."""

from homeassistant.const import ATTR_CONFIG_ENTRY_ID
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv, service
import probatio

from .api import MaConsoLinkyAuthError, MaConsoLinkyError
from .const import DOMAIN, HISTORY_MAX_DAYS
from .coordinator import MaConsoLinkyConfigEntry

ATTR_DAYS = "days"
SERVICE_IMPORT_HISTORY = "import_history"

IMPORT_HISTORY_SCHEMA = probatio.Schema(
    {
        probatio.Required(ATTR_CONFIG_ENTRY_ID): cv.string,
        probatio.Required(ATTR_DAYS): probatio.All(
            probatio.Coerce(int), probatio.Range(min=1, max=HISTORY_MAX_DAYS)
        ),
    }
)


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the actions of the MaConsoLinky integration."""

    async def async_import_history(call: ServiceCall) -> ServiceResponse:
        """Import older data from the portal into the statistics."""
        entry: MaConsoLinkyConfigEntry = service.async_get_config_entry(
            hass, DOMAIN, call.data[ATTR_CONFIG_ENTRY_ID]
        )
        try:
            hours = await entry.runtime_data.async_import_history(call.data[ATTR_DAYS])
        except MaConsoLinkyAuthError as err:
            entry.async_start_reauth(hass)
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="invalid_auth"
            ) from err
        except MaConsoLinkyError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="import_failed",
                translation_placeholders={"error": str(err)},
            ) from err
        return {"hours": hours} if call.return_response else None

    hass.services.async_register(
        DOMAIN,
        SERVICE_IMPORT_HISTORY,
        async_import_history,
        schema=IMPORT_HISTORY_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
