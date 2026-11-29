"""Setup and card upgrade regressions using Home Assistant Core 2026.11.3.

Run with a Python 3.14 environment containing homeassistant==2026.11.3 and
voluptuous. No controller or running Home Assistant installation is contacted.
"""

import os
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from homeassistant import loader
from homeassistant.config_entries import ConfigEntries, ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr, entity_registry as er, frame


class SetupTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.hass = HomeAssistant(self.temp.name)
        loader.async_setup(self.hass)
        frame.async_setup(self.hass)
        self.hass.config_entries = ConfigEntries(self.hass, {})
        await self.hass.config_entries.async_initialize()
        dr.async_setup(self.hass)
        await dr.async_load(self.hass)
        await er.async_load(self.hass)

    async def asyncTearDown(self):
        await self.hass.async_stop()

    async def add_entry(self, options):
        entry = ConfigEntry(
            version=1, minor_version=1, domain="oelo_lights", title="Oelo lights",
            data={"ip_address": "192.0.2.10"}, options=options, source="user",
            unique_id="192.0.2.10", discovery_keys={}, subentries_data=[],
        )
        with (
            patch("custom_components.oelo_lights.async_setup", return_value=True),
            patch("custom_components.oelo_lights.async_setup_entry", return_value=None),
        ):
            await self.hass.config_entries.async_add(entry)
        return entry

    async def test_setup_asks_for_zones_before_creating_entities(self):
        with (
            patch(
                "custom_components.oelo_lights.config_flow.validate_input",
                new=AsyncMock(return_value={"title": "Oelo lights"}),
            ),
            patch("custom_components.oelo_lights.async_setup", return_value=True),
            patch("custom_components.oelo_lights.async_setup_entry", return_value=None),
        ):
            result = await self.hass.config_entries.flow.async_init(
                "oelo_lights", context={"source": "user"}
            )
            result = await self.hass.config_entries.flow.async_configure(
                result["flow_id"], {"ip_address": "192.0.2.10"}
            )
            self.assertEqual(
                result["type"], FlowResultType.FORM,
                "Setup created an entry with all six zones before asking which zones to enable",
            )
            self.assertEqual(result["step_id"], "zones")
            self.assertEqual(self.hass.config_entries.async_entries("oelo_lights"), [])

            result = await self.hass.config_entries.flow.async_configure(
                result["flow_id"], {"zones": ["1", "2"]}
            )
            self.assertEqual(result["step_id"], "spotlight")
            self.assertEqual(self.hass.config_entries.async_entries("oelo_lights"), [])

            result = await self.hass.config_entries.flow.async_configure(
                result["flow_id"], {"max_leds": 200, "spotlight_plan_lights": "10,1,2,2"}
            )
            self.assertEqual(result["type"], FlowResultType.CREATE_ENTRY)
            self.assertEqual(result["result"].options["zones"], [1, 2])
            self.assertEqual(result["result"].options["spotlight_plan_lights"], "1,2,10")
            self.assertEqual(result["result"].options["max_leds"], 200)
            self.assertEqual(result["result"].options["command_timeout"], 10)
            await self.hass.async_block_till_done()

    async def test_upgrade_replaces_a_card_with_a_newer_timestamp(self):
        from custom_components.oelo_lights import _install_lovelace_card

        dest = Path(self.temp.name) / "www/oelo-patterns-card-simple.js"
        dest.parent.mkdir()
        dest.write_text("// Old card cached by an earlier installation\n")
        future = time.time() + 86400
        os.utime(dest, (future, future))

        with patch("custom_components.oelo_lights._register_lovelace_resource", new=AsyncMock()):
            await _install_lovelace_card(self.hass)

        shipped = Path(__file__).resolve().parents[1] / "custom_components/oelo_lights/www/oelo-patterns-card-simple.js"
        self.assertEqual(
            dest.read_bytes(), shipped.read_bytes(),
            "An old www copy survived the upgrade because it had a newer timestamp",
        )

    async def test_upgrade_registers_a_content_version_in_the_url(self):
        from custom_components.oelo_lights import _install_lovelace_card

        register = AsyncMock()
        with patch("custom_components.oelo_lights._register_lovelace_resource", new=register):
            await _install_lovelace_card(self.hass)
        self.assertEqual(register.call_count, 1)
        args = register.call_args.args
        self.assertTrue(
            len(args) == 2 and args[1].startswith("/local/oelo-patterns-card-simple.js?v="),
            "The unchanged URL lets browsers reuse an older card after an upgrade",
        )

    async def test_old_cards_can_list_patterns_without_requesting_a_response(self):
        from custom_components.oelo_lights.services import async_register_services

        async_register_services(self.hass)
        with patch(
            "custom_components.oelo_lights.services.get_entry_id_from_entity_id",
            return_value="controller",
        ):
            await self.hass.services.async_call(
                "oelo_lights", "list_patterns", {"entity_id": "light.porch"}, blocking=True
            )
            result = await self.hass.services.async_call(
                "oelo_lights", "list_patterns", {"entity_id": "light.porch"},
                blocking=True, return_response=True,
            )
        self.assertEqual(result, {"patterns": []})

    async def test_old_resources_are_replaced_without_duplicate_card_modules(self):
        from homeassistant.components.lovelace.resources import ResourceStorageCollection
        from custom_components.oelo_lights import _register_lovelace_resource

        resources = ResourceStorageCollection(
            self.hass, SimpleNamespace(async_load=AsyncMock(return_value={}))
        )
        self.hass.data["lovelace"] = SimpleNamespace(resources=resources)
        await resources.async_create_item({"url": "/local/oelo-patterns-card-simple.js", "res_type": "module"})
        await resources.async_create_item({"url": "/local/oelo-patterns-card.js?v=old", "res_type": "module"})
        await resources.async_create_item({"url": "/local/other-card.js", "res_type": "module"})
        url = "/local/oelo-patterns-card-simple.js?v=new"
        await _register_lovelace_resource(self.hass, url)
        with patch.object(resources, "async_update_item", new=AsyncMock()) as update:
            await _register_lovelace_resource(self.hass, url)
        update.assert_not_awaited()
        self.assertCountEqual(
            [item["url"] for item in resources.async_items()], [url, "/local/other-card.js"]
        )

    async def test_options_save_keeps_the_zone_and_spotlight_flow(self):
        entry = await self.add_entry({"zones": ["1", "2", "3"], "command_timeout": 17})
        result = await self.hass.config_entries.options.async_init(entry.entry_id)
        self.assertEqual(result["step_id"], "init")
        result = await self.hass.config_entries.options.async_configure(
            result["flow_id"], {"zones": ["1", "2"], "poll_interval": 60}
        )
        self.assertEqual(result["step_id"], "spotlight")
        result = await self.hass.config_entries.options.async_configure(
            result["flow_id"], {"max_leds": 150, "spotlight_plan_lights": "5,2"}
        )
        self.assertEqual(result["step_id"], "verification")
        result = await self.hass.config_entries.options.async_configure(result["flow_id"], {})
        self.assertEqual(result["step_id"], "advanced")
        result = await self.hass.config_entries.options.async_configure(result["flow_id"], {"debug_logging": True})
        self.assertEqual(result["type"], FlowResultType.CREATE_ENTRY)
        self.assertEqual(entry.options["zones"], [1, 2])
        self.assertEqual(entry.options["spotlight_plan_lights"], "2,5")
        self.assertEqual(entry.options["command_timeout"], 17)

    async def test_saving_zones_reloads_and_disables_only_the_unselected_zone_entities(self):
        from custom_components.oelo_lights import async_setup_entry

        entry = await self.add_entry({"zones": [1, 2]})
        registry = er.async_get(self.hass)
        entities = {
            zone: registry.async_get_or_create(
                "light", "oelo_lights", f"{entry.entry_id}_zone_{zone}",
                config_entry=entry, suggested_object_id=f"renamed_zone_{zone}",
            ) for zone in [1, 2, 3]
        }
        registry.async_update_entity(entities[2].entity_id, disabled_by=er.RegistryEntryDisabler.USER)
        with (
            patch("custom_components.oelo_lights._install_lovelace_card", new=AsyncMock()),
            patch("custom_components.oelo_lights._add_card_to_dashboard", new=AsyncMock()),
            patch.object(self.hass.config_entries, "async_forward_entry_setups", new=AsyncMock()),
            patch.object(self.hass.config_entries, "async_reload", new=AsyncMock(return_value=True)) as reload,
        ):
            await async_setup_entry(self.hass, entry)
            self.assertEqual(registry.async_get(entities[3].entity_id).disabled_by, er.RegistryEntryDisabler.INTEGRATION)
            self.hass.config_entries.async_update_entry(entry, options={"zones": [1, 3]})
            await self.hass.async_block_till_done()
            reload.assert_awaited_once_with(entry.entry_id)
            await async_setup_entry(self.hass, entry)
        self.assertIsNone(registry.async_get(entities[3].entity_id).disabled_by)
        self.assertEqual(registry.async_get(entities[2].entity_id).disabled_by, er.RegistryEntryDisabler.USER)

    async def test_automatically_added_card_uses_the_actual_entity_id(self):
        from custom_components.oelo_lights import _add_card_to_dashboard

        entry = await self.add_entry({"zones": [1, 2]})
        entity = er.async_get(self.hass).async_get_or_create(
            "light", "oelo_lights", f"{entry.entry_id}_zone_1",
            config_entry=entry, suggested_object_id="front_porch",
        )
        self.hass.config.components.add("lovelace")
        with patch("homeassistant.components.lovelace.dashboard.LovelaceStorage", autospec=True) as storage_class:
            storage = storage_class.return_value
            storage.async_load.return_value = {"views": [{"cards": []}]}
            await _add_card_to_dashboard(self.hass, entry)
        card = storage.async_save.call_args.args[0]["views"][0]["cards"][0]
        self.assertEqual(card["entity"], entity.entity_id)


if __name__ == "__main__":
    unittest.main()
