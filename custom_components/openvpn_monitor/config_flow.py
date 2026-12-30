"""Configure OpenVPN Monitor through the UI."""

from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, TypedDict, override

import probatio as vol
from homeassistant import config_entries
from homeassistant.core import callback

from .const import (
    CONF_SERVER_NAME,
    CONF_STALE_AFTER,
    CONF_STATUS_PATH,
    DEFAULT_NAME,
    DEFAULT_PATH,
    DEFAULT_STALE_AFTER,
    DOMAIN,
)
from .parser import StatusError, parse_status
from .watcher import check_directory_watch

if TYPE_CHECKING:
    from .coordinator import OpenVPNConfigEntry

_OPENVPN_SETUP_URL = "https://github.com/lfactory/ha-openvpn-monitor#configure-openvpn"


class _OptionsInput(TypedDict):
    stale_after: int


def validate_status_path(path: Path) -> tuple[Path, str | None]:
    """Check actual read and inotify access using Home Assistant's credentials."""
    if not path.is_absolute():
        return path, "absolute_path"
    try:
        path = path.resolve(strict=True)
        parse_status(path)
    except PermissionError:
        return path, "permission_denied"
    except FileNotFoundError, NotADirectoryError:
        return path, "file_not_found"
    except StatusError:
        return path, "invalid_status"
    except RuntimeError, ValueError:
        return path, "invalid_path"
    except OSError:
        return path, "cannot_read"

    try:
        check_directory_watch(path)
    except PermissionError:
        return path, "directory_permission_denied"
    except FileNotFoundError, NotADirectoryError:
        return path, "file_not_found"
    except OSError:
        return path, "cannot_watch"

    return path, None


class OpenVPNConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Validate a mounted status file and create an entry."""

    VERSION = 1

    @override
    async def async_step_user(
        self, user_input: dict[str, object] | None = None
    ) -> config_entries.ConfigFlowResult:
        errors = {}
        if user_input is not None:
            # Home Assistant validates these fields against the form schema first.
            status_path = user_input[CONF_STATUS_PATH]
            assert isinstance(status_path, str)
            path, error = await self.hass.async_add_executor_job(
                validate_status_path, Path(status_path)
            )
            if error:
                errors[CONF_STATUS_PATH] = error
            else:
                await self.async_set_unique_id(str(path))
                self._abort_if_unique_id_configured()
                data = user_input.copy()
                data[CONF_STATUS_PATH] = str(path)
                server_name = data[CONF_SERVER_NAME]
                assert isinstance(server_name, str)
                return self.async_create_entry(title=server_name, data=data)
        values: Mapping[str, object] = user_input or {}
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_SERVER_NAME,
                        default=values.get(CONF_SERVER_NAME, DEFAULT_NAME),
                    ): vol.All(str, vol.Length(min=1, max=80)),
                    vol.Required(
                        CONF_STATUS_PATH,
                        default=values.get(CONF_STATUS_PATH, DEFAULT_PATH),
                    ): str,
                    vol.Required(
                        CONF_STALE_AFTER,
                        default=values.get(CONF_STALE_AFTER, DEFAULT_STALE_AFTER),
                    ): vol.All(vol.Coerce(int), vol.Range(min=10, max=86400)),
                }
            ),
            errors=errors,
            description_placeholders={"openvpn_setup_url": _OPENVPN_SETUP_URL},
        )

    @staticmethod
    @override
    @callback
    def async_get_options_flow(
        config_entry: OpenVPNConfigEntry,
    ) -> config_entries.OptionsFlow:
        return OpenVPNOptionsFlow()


class OpenVPNOptionsFlow(config_entries.OptionsFlowWithReload):
    """Allow changing the freshness timeout without YAML."""

    async def async_step_init(
        self, user_input: _OptionsInput | None = None
    ) -> config_entries.ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)
        current = self.config_entry.options.get(
            CONF_STALE_AFTER, self.config_entry.data[CONF_STALE_AFTER]
        )
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_STALE_AFTER, default=current): vol.All(
                        vol.Coerce(int), vol.Range(min=10, max=86400)
                    ),
                }
            ),
        )
