"""Config flow for the MaConsoLinky integration."""

from collections.abc import Mapping
import logging
from typing import Any

from homeassistant.config_entries import (
    SOURCE_RECONFIGURE,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
import probatio

from .api import (
    MaConsoLinkyAuthError,
    MaConsoLinkyClient,
    MaConsoLinkyConnectionError,
    MaConsoLinkyError,
)
from .const import CONF_PRICE, DOMAIN, PORTAL_URL
from .coordinator import MaConsoLinkyConfigEntry

_LOGGER = logging.getLogger(__name__)

PASSWORD_SELECTOR = TextSelector(
    TextSelectorConfig(type=TextSelectorType.PASSWORD, autocomplete="current-password")
)
USER_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_EMAIL): TextSelector(
            TextSelectorConfig(type=TextSelectorType.EMAIL, autocomplete="username")
        ),
        probatio.Required(CONF_PASSWORD): PASSWORD_SELECTOR,
    }
)
REAUTH_SCHEMA = probatio.Schema({probatio.Required(CONF_PASSWORD): PASSWORD_SELECTOR})
OPTIONS_SCHEMA = probatio.Schema(
    {
        probatio.Optional(CONF_PRICE): NumberSelector(
            NumberSelectorConfig(min=0, step="any", mode=NumberSelectorMode.BOX)
        )
    }
)
PLACEHOLDERS = {"portal_url": PORTAL_URL}


class MaConsoLinkyConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for MaConsoLinky."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: MaConsoLinkyConfigEntry) -> OptionsFlow:
        """Create the options flow."""
        return MaConsoLinkyOptionsFlow()

    async def _async_check(self, email: str, password: str) -> str | None:
        """Try to log in, and return the key of the error if that fails."""
        # A session of its own, for the cookies of the login.
        session = async_create_clientsession(self.hass, auto_cleanup=False)
        client = MaConsoLinkyClient(session, email, password)
        try:
            await client.async_login()
            points = await client.async_get_delivery_points()
        except MaConsoLinkyAuthError:
            return "invalid_auth"
        except MaConsoLinkyConnectionError:
            return "cannot_connect"
        except MaConsoLinkyError:
            _LOGGER.exception("Unexpected answer from the portal")
            return "unknown"
        finally:
            session.detach()
        return None if points else "no_delivery_point"

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the login of the portal. Also handles reconfiguration."""
        errors: dict[str, str] = {}
        reconfigure = self.source == SOURCE_RECONFIGURE

        if user_input is not None:
            email = user_input[CONF_EMAIL].strip()
            error = await self._async_check(email, user_input[CONF_PASSWORD])
            if error:
                errors["base"] = error
            else:
                data = {CONF_EMAIL: email, CONF_PASSWORD: user_input[CONF_PASSWORD]}
                if reconfigure:
                    # The email address of an account can change on the portal.
                    entry = self._get_reconfigure_entry()
                    if any(
                        other.unique_id == email.lower()
                        and other.entry_id != entry.entry_id
                        for other in self._async_current_entries()
                    ):
                        return self.async_abort(reason="already_configured")
                    return self.async_update_reload_and_abort(
                        entry, unique_id=email.lower(), title=email, data_updates=data
                    )
                await self.async_set_unique_id(email.lower())
                self._abort_if_unique_id_configured()
                return self.async_create_entry(title=email, data=data)

        suggested = user_input
        if suggested is None and reconfigure:
            suggested = {CONF_EMAIL: self._get_reconfigure_entry().data[CONF_EMAIL]}
        return self.async_show_form(
            step_id="reconfigure" if reconfigure else "user",
            data_schema=self.add_suggested_values_to_schema(USER_SCHEMA, suggested),
            errors=errors,
            description_placeholders=PLACEHOLDERS,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the login of an existing entry."""
        return await self.async_step_user(user_input)

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Start reauthentication."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the new password."""
        errors: dict[str, str] = {}
        entry = self._get_reauth_entry()

        if user_input is not None:
            error = await self._async_check(
                entry.data[CONF_EMAIL], user_input[CONF_PASSWORD]
            )
            if error:
                errors["base"] = error
            else:
                return self.async_update_reload_and_abort(
                    entry, data_updates=user_input
                )

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=REAUTH_SCHEMA,
            errors=errors,
            description_placeholders={"email": entry.data[CONF_EMAIL]},
        )


class MaConsoLinkyOptionsFlow(OptionsFlow):
    """Handle the options of MaConsoLinky."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the price of electricity."""
        if user_input is not None:
            return self.async_create_entry(data=user_input)

        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                OPTIONS_SCHEMA, self.config_entry.options
            ),
            description_placeholders={"currency": self.hass.config.currency},
        )
