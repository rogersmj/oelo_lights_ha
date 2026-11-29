"""Oelo Lights Home Assistant integration.

Controls Oelo Lights controllers via HTTP REST API. Supports multi-zone control,
effect capture/storage/management, spotlight plan handling (40-LED limitation).

Protocol:
    GET http://{IP}/getController - Returns zone statuses (JSON array)
    GET http://{IP}/setPattern?patternType={type}&zones={zone}&... - Sets pattern

Workflow:
    1. Create/set pattern in Oelo app
    2. Capture in HA (stores for reuse, shared across zones)
    3. Rename (optional)
    4. Apply to any zone

Storage: {DOMAIN}_patterns_{entry_id}.json (up to 200 patterns per controller)
"""

from __future__ import annotations
import hashlib
import logging
import asyncio
from pathlib import Path
from urllib.parse import urlsplit
from homeassistant.core import HomeAssistant
from homeassistant.config_entries import ConfigEntry
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er

from .const import DOMAIN, DEFAULT_ZONES, CONF_ZONES
from .services import async_register_services

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

_LOGGER = logging.getLogger(__name__)

async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Set up the Oelo Lights integration."""
    # Register services
    async_register_services(hass)
    return True

async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up the Oelo Lights integration from a config entry."""
    # Copy Lovelace card and register resource when integration is added
    await _install_lovelace_card(hass)
    _sync_zone_entities(hass, entry)
    await hass.config_entries.async_forward_entry_setups(entry, ["light"])
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    await _add_card_to_dashboard(hass, entry)
    return True


async def _async_options_updated(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Apply saved zone and controller options without requiring a restart."""
    await hass.config_entries.async_reload(entry.entry_id)


def _sync_zone_entities(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Disable deselected zones while preserving entity IDs and user choices."""
    registry = er.async_get(hass)
    zones = entry.options.get(CONF_ZONES, DEFAULT_ZONES)
    if not isinstance(zones, list):
        zones = DEFAULT_ZONES
    selected = {str(zone) for zone in zones}
    for zone in range(1, 7):
        entity_id = registry.async_get_entity_id("light", DOMAIN, f"{entry.entry_id}_zone_{zone}")
        if entity_id is None:
            continue
        entity = registry.async_get(entity_id)
        if str(zone) not in selected and entity.disabled_by is None:
            registry.async_update_entity(entity_id, disabled_by=er.RegistryEntryDisabler.INTEGRATION)
        elif str(zone) in selected and entity.disabled_by is er.RegistryEntryDisabler.INTEGRATION:
            registry.async_update_entity(entity_id, disabled_by=None)

async def _install_lovelace_card(hass: HomeAssistant) -> None:
    """Install the shipped card by content and give each revision a new URL."""
    try:
        integration_dir = Path(__file__).parent
        card_source = integration_dir / "www" / "oelo-patterns-card-simple.js"
        www_dir = Path(hass.config.path("www"))
        card_dest = www_dir / "oelo-patterns-card-simple.js"

        def _copy_card() -> str:
            content = card_source.read_bytes()
            www_dir.mkdir(parents=True, exist_ok=True)
            if not card_dest.exists() or card_dest.read_bytes() != content:
                card_dest.write_bytes(content)
            digest = hashlib.sha256(content).hexdigest()[:12]
            return f"/local/oelo-patterns-card-simple.js?v={digest}"

        resource_url = await hass.async_add_executor_job(_copy_card)
        await _register_lovelace_resource(hass, resource_url)
    except Exception:
        _LOGGER.exception("Could not install the Oelo pattern card")


def _is_oelo_card_resource(url: str) -> bool:
    parts = urlsplit(url)
    return not parts.scheme and not parts.netloc and parts.path in (
        "/local/oelo-patterns-card-simple.js", "/local/oelo-patterns-card.js"
    )


async def _register_lovelace_resource(hass: HomeAssistant, resource_url: str) -> None:
    """Migrate stored Oelo resources to one current module URL."""
    from homeassistant.components.lovelace.resources import ResourceStorageCollection

    lovelace = hass.data.get("lovelace")
    resources = getattr(lovelace, "resources", None)
    if isinstance(lovelace, dict):
        resources = lovelace.get("resources")
    if isinstance(resources, ResourceStorageCollection):
        if not resources.loaded:
            await resources.async_load()
            resources.loaded = True
        existing = [item for item in resources.async_items() if _is_oelo_card_resource(item.get("url", ""))]
        if existing:
            if existing[0].get("url") != resource_url or existing[0].get("type") != "module":
                await resources.async_update_item(
                    existing[0]["id"], {"url": resource_url, "res_type": "module"}
                )
            for duplicate in existing[1:]:
                await resources.async_delete_item(duplicate["id"])
        else:
            await resources.async_create_item({"url": resource_url, "res_type": "module"})
        return

    # YAML resources are user-managed. The frontend module also makes the card
    # available when no editable Lovelace resource collection exists.
    from homeassistant.components.frontend import add_extra_js_url

    add_extra_js_url(hass, resource_url, es5=False)

async def _add_card_to_dashboard(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Try to automatically add pattern management card to dashboard."""
    try:
        # Wait for Lovelace to be available
        max_attempts = 15
        for attempt in range(max_attempts):
            if "lovelace" in hass.config.components:
                break
            await asyncio.sleep(1)
        
        if "lovelace" not in hass.config.components:
            _LOGGER.warning("Lovelace not available after %d attempts - pattern management card not added", max_attempts)
            return
        
        # Read the actual entity ID, including user renames and HA suffixes.
        zones = entry.options.get(CONF_ZONES, DEFAULT_ZONES)
        if not isinstance(zones, list):
            zones = DEFAULT_ZONES
        registry = er.async_get(hass)
        entity_id = None
        for zone in zones:
            candidate = registry.async_get_entity_id("light", DOMAIN, f"{entry.entry_id}_zone_{zone}")
            if candidate and registry.async_get(candidate).disabled_by is None:
                entity_id = candidate
                break
        if entity_id is None:
            _LOGGER.debug("No enabled zone entity is available for the pattern card")
            return
        
        _LOGGER.info("Attempting to add pattern management card to dashboard for entity %s", entity_id)
        
        # Try to access Lovelace config storage
        try:
            from homeassistant.components.lovelace.dashboard import LovelaceStorage
            from homeassistant.components.lovelace.const import ConfigNotFound
            
            # Try to get dashboard storage
            storage = LovelaceStorage(hass, None)
            
            try:
                config = await storage.async_load(force=False)
            except ConfigNotFound:
                # Dashboard doesn't exist yet - create it
                _LOGGER.info("Dashboard config not found, creating new dashboard with pattern management card")
                config = {"views": []}
            
            if not config:
                _LOGGER.warning("Dashboard config is None - cannot add pattern management card")
                return
            
            if not isinstance(config, dict):
                _LOGGER.warning("Dashboard config is not a dict (type: %s) - cannot add pattern management card", type(config))
                return
            
            # Handle nested config structure (data.config)
            actual_config = config
            if "data" in config and isinstance(config["data"], dict):
                if "config" in config["data"]:
                    actual_config = config["data"]["config"]
                    _LOGGER.debug("Found nested config structure: data.config")
                else:
                    actual_config = config["data"]
                    _LOGGER.debug("Found nested config structure: data")
            
            # Check if using original-states strategy (auto-generated dashboard)
            strategy = actual_config.get("strategy", {})
            if isinstance(strategy, dict) and strategy.get("type") == "original-states":
                _LOGGER.info("Dashboard uses original-states strategy - switching to YAML mode to add card")
                # Switch to YAML mode by removing strategy and adding views
                actual_config.pop("strategy", None)
                actual_config["views"] = []
                # Update the config structure back
                if "data" in config and "config" in config["data"]:
                    config["data"]["config"] = actual_config
                elif "data" in config:
                    config["data"] = actual_config
                else:
                    config = actual_config
            
            views = actual_config.get("views", [])
            if not views:
                _LOGGER.info("No views found, creating default view")
                views = [{"title": "Home", "path": "home", "cards": []}]
                actual_config["views"] = views
                # Update back to main config
                if "data" in config and "config" in config["data"]:
                    config["data"]["config"] = actual_config
                elif "data" in config:
                    config["data"] = actual_config
                else:
                    config = actual_config
            
            # Check if pattern card exists, or if there's an old zones card to replace
            pattern_card_exists = False
            zones_card_index = None
            zones_card_view = None
            
            for view_idx, view in enumerate(views):
                cards = view.get("cards", [])
                for card_idx, card in enumerate(cards):
                    if card.get("type") == "custom:oelo-patterns-card":
                        pattern_card_exists = True
                        _LOGGER.info("Pattern management card already exists in view %d", view_idx)
                        break
                    # Check for old zones card (entities card showing zones)
                    if card.get("type") == "entities":
                        entities = card.get("entities", [])
                        if isinstance(entities, list):
                            entity_ids = [str(e).lower() for e in entities]
                            if any("oleo" in eid or DOMAIN in eid for eid in entity_ids):
                                zones_card_index = card_idx
                                zones_card_view = view_idx
                                _LOGGER.info("Found existing zones card at view %d, card %d", view_idx, card_idx)
                if pattern_card_exists:
                    break
            
            if not pattern_card_exists:
                card_config = {
                    "type": "custom:oelo-patterns-card",
                    "entity": entity_id,
                    "title": "Oelo Patterns"
                }
                
                # Replace old zones card if found, otherwise add to first view
                if zones_card_view is not None and zones_card_index is not None:
                    views[zones_card_view]["cards"][zones_card_index] = card_config
                    _LOGGER.info("✓ Pattern management card replaced old zones card in view %d", zones_card_view)
                else:
                    # Add to first view (Overview)
                    if "cards" not in views[0]:
                        views[0]["cards"] = []
                    views[0]["cards"].append(card_config)
                    _LOGGER.info("✓ Pattern management card added to Overview dashboard (view 0)")
                
                # Update views in the correct config structure
                actual_config["views"] = views
                # Update back to main config structure
                if "data" in config and "config" in config["data"]:
                    config["data"]["config"] = actual_config
                elif "data" in config:
                    config["data"] = actual_config
                else:
                    config["views"] = views
                
                _LOGGER.debug("Saving Oelo pattern card to the Overview dashboard")
                await storage.async_save(config)
                _LOGGER.info("✓ Dashboard config saved successfully - pattern management card should be visible")
                return
            else:
                _LOGGER.debug("Pattern management card already exists in dashboard")
                return
        except ImportError as e:
            _LOGGER.error("Lovelace storage API not available: %s", e)
            _LOGGER.warning("Pattern management card NOT added - Lovelace storage API import failed")
            return
        except Exception as e:
            # Catch any other exceptions (including ConfigNotFound if not caught above)
            try:
                from homeassistant.components.lovelace.const import ConfigNotFound
                from homeassistant.components.lovelace.dashboard import LovelaceStorage
                if isinstance(e, ConfigNotFound):
                    # Dashboard doesn't exist - create it
                    _LOGGER.info("Dashboard config not found (outer handler), creating new dashboard")
                    try:
                        storage = LovelaceStorage(hass, None)
                        config = {"views": [{"title": "Home", "path": "home", "cards": []}]}
                        card_config = {
                            "type": "custom:oelo-patterns-card",
                            "entity": entity_id,
                            "title": "Oelo Patterns"
                        }
                        config["views"][0]["cards"] = [card_config]
                        await storage.async_save(config)
                        _LOGGER.info("✓ Pattern management card added to new dashboard")
                        return
                    except Exception as e2:
                        _LOGGER.error("Failed to create dashboard with card: %s", e2, exc_info=True)
            except ImportError:
                pass  # ConfigNotFound not available
            _LOGGER.error("Failed to add pattern management card to dashboard: %s", e, exc_info=True)
            _LOGGER.warning("Pattern management card NOT added - check Home Assistant logs for error details")
    except Exception as outer_e:
        _LOGGER.error("Unexpected error in _add_card_to_dashboard: %s", outer_e, exc_info=True)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, ["light"])
