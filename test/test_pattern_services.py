"""Exercise real pattern handlers through a small Home Assistant boundary double.

Run with: python -m unittest discover -s test -p test_pattern_services.py
Only aiohttp and voluptuous are required. No Home Assistant or controller is used.
"""

import copy
from enum import Enum
import importlib
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch

import aiohttp


class SupportsResponse(Enum):
    NONE = 0
    OPTIONAL = 1
    ONLY = 2


class HomeAssistantError(Exception):
    pass


class MemoryStore:
    def __init__(self, hass, version, key):
        self.hass = hass
        self.key = key

    async def async_load(self):
        return copy.deepcopy(self.hass.data.get(self.key))

    async def async_save(self, value):
        self.hass.data[self.key] = copy.deepcopy(value)


class ServiceRegistry:
    def __init__(self):
        self.handlers = {}

    def async_register(self, domain, name, handler, schema, supports_response=SupportsResponse.NONE):
        self.handlers[name] = (handler, schema, supports_response)

    async def call(self, name, data, return_response=False):
        handler, schema, support = self.handlers[name]
        if return_response and support is SupportsResponse.NONE:
            raise HomeAssistantError(f"{name} does not support response data")
        return await handler(SimpleNamespace(data=schema(data)))


class Response:
    def __init__(self, data):
        self.data = data

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    def raise_for_status(self):
        pass

    async def json(self, **kwargs):
        return self.data

    async def text(self):
        return "Command Received"


class ControllerSession:
    def __init__(self):
        self.requests = []
        self.error = None
        self.zones = [
            {"num": 1, "isOn": True, "pattern": "march", "numberOfColors": 2,
             "colorStr": "255,0,0,255,255,255", "speed": 3, "direction": "F"},
            {"num": 2, "isOn": True, "pattern": "stationary", "numberOfColors": 1,
             "colorStr": "0,0,255", "speed": 0, "direction": "F"},
        ]

    def get(self, url, *, timeout):
        if not isinstance(timeout, aiohttp.ClientTimeout):
            raise AssertionError("The controller request did not receive an aiohttp timeout")
        self.requests.append((url, timeout.total))
        if self.error:
            raise self.error
        return Response(self.zones)


def homeassistant_modules():
    names = ["homeassistant", "homeassistant.core", "homeassistant.helpers",
             "homeassistant.helpers.entity_registry", "homeassistant.helpers.aiohttp_client",
             "homeassistant.helpers.storage", "homeassistant.exceptions"]
    modules = {name: ModuleType(name) for name in names}
    modules["homeassistant"].__path__ = []
    modules["homeassistant.helpers"].__path__ = []
    core = modules["homeassistant.core"]
    core.HomeAssistant = object
    core.ServiceCall = SimpleNamespace
    core.callback = lambda function: function
    core.SupportsResponse = SupportsResponse
    modules["homeassistant.exceptions"].HomeAssistantError = HomeAssistantError
    modules["homeassistant.helpers.storage"].Store = MemoryStore
    modules["homeassistant.helpers.entity_registry"].async_get = lambda hass: hass.registry
    modules["homeassistant.helpers.aiohttp_client"].async_get_clientsession = lambda hass: hass.session
    return modules


class PatternServicesTest(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        package = ModuleType("oelo_pattern_tests")
        package.__path__ = [str(Path(__file__).resolve().parents[1] / "custom_components" / "oelo_lights")]
        cls.module_patch = patch.dict(sys.modules, {**homeassistant_modules(), "oelo_pattern_tests": package})
        cls.module_patch.start()
        cls.services = importlib.import_module("oelo_pattern_tests.services")

    @classmethod
    def tearDownClass(cls):
        cls.module_patch.stop()

    def setUp(self):
        self.events = []
        entry = SimpleNamespace(data={"ip_address": "controller.invalid"}, options={})
        self.hass = SimpleNamespace(
            data={}, session=ControllerSession(), services=ServiceRegistry(),
            registry=SimpleNamespace(async_get=lambda entity_id: SimpleNamespace(config_entry_id="controller")),
            config_entries=SimpleNamespace(async_get_entry=lambda entry_id: entry),
            bus=SimpleNamespace(async_fire=lambda *event: self.events.append(event)),
        )
        self.services.async_register_services(self.hass)

    async def test_registered_capture_saves_and_lists_each_zone(self):
        for zone in [1, 2]:
            entity = f"light.oelo_lights_ha_zone_{zone}"
            await self.hass.services.call("capture_effect", {"entity_id": entity, "effect_name": f"Zone {zone} pattern"})
        response = await self.hass.services.call("list_effects", {"entity_id": entity}, return_response=True)
        self.assertEqual([pattern["name"] for pattern in response["patterns"]], ["Zone 1 pattern", "Zone 2 pattern"])
        self.assertEqual([pattern["url_params"]["zones"] for pattern in response["patterns"]], ["1", "2"])
        self.assertEqual(self.hass.session.requests, [("http://controller.invalid/getController", 10)] * 2)
        self.assertEqual(len(self.events), 2)

    async def test_capture_handler_passes_timeout_to_request(self):
        await self.services.async_capture_pattern(self.hass, SimpleNamespace(data={
            "entity_id": "light.oelo_lights_ha_zone_1", "effect_name": "Holiday"}))
        patterns = await self.services.PatternStorage(self.hass, "controller").async_list_patterns()
        self.assertEqual(patterns[0]["name"], "Holiday")

    async def test_capture_connection_failure_saves_nothing(self):
        self.hass.session.error = aiohttp.ClientConnectionError("Controller unavailable")
        with self.assertRaisesRegex(HomeAssistantError, "Failed to connect to controller"):
            await self.services.async_capture_pattern(self.hass, SimpleNamespace(data={
                "entity_id": "light.oelo_lights_ha_zone_1"}))
        self.assertEqual(await self.services.PatternStorage(self.hass, "controller").async_list_patterns(), [])
        self.assertEqual(self.events, [])

    async def test_off_zone_is_not_captured(self):
        self.hass.session.zones[0]["isOn"] = False
        with self.assertLogs(self.services._LOGGER, level="ERROR"), self.assertRaisesRegex(HomeAssistantError, "off or has no pattern"):
            await self.services.async_capture_pattern(self.hass, SimpleNamespace(data={
                "entity_id": "light.oelo_lights_ha_zone_1"}))
        self.assertEqual(await self.services.PatternStorage(self.hass, "controller").async_list_patterns(), [])

    async def test_registered_apply_rename_delete_use_saved_pattern(self):
        pattern = self.services.extract_pattern_from_zone_data(self.hass.session.zones[0], 1)
        await self.services.PatternStorage(self.hass, "controller").async_add_pattern(pattern)
        data = {"entity_id": "light.oelo_lights_ha_zone_2", "effect_id": pattern["id"]}
        for action in ["apply_effect", "on_and_apply_effect"]:
            await self.hass.services.call(action, data)
            self.assertIn("zones=2", self.hass.session.requests[-1][0])
        await self.hass.services.call("rename_effect", {**data, "new_name": "Renamed"})
        stored = await self.services.PatternStorage(self.hass, "controller").async_get_pattern(pattern["id"])
        self.assertEqual(stored["name"], "Renamed")
        await self.hass.services.call("delete_effect", data)
        self.assertEqual(await self.services.PatternStorage(self.hass, "controller").async_list_patterns(), [])

    async def test_both_list_action_names_support_response_data(self):
        for name in ["list_effects", "list_patterns"]:
            result = await self.hass.services.call(name, {"entity_id": "light.oelo_lights_ha_zone_1"}, return_response=True)
            self.assertEqual(result, {"patterns": []})


if __name__ == "__main__":
    unittest.main()
