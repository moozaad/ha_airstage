"""Offline tests against HA entities and pyairstage with a simulated adapter."""

import json
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from homeassistant.components.climate import HVACMode
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from pyairstage.airstageApi import ApiError, ApiLocal

from custom_components import fujitsu_airstage
from custom_components.fujitsu_airstage import sensor
from custom_components.fujitsu_airstage.climate import AirstageAC
from custom_components.fujitsu_airstage.const import (
    CONF_TURN_ON_BEFORE_SET_TEMP,
    DOMAIN,
)
from custom_components.fujitsu_airstage.models import AirstageData
from custom_components.fujitsu_airstage.service import SERVICE_FIELDS, LocalDiagnostics


class TestLocal(IsolatedAsyncioTestCase):
    def setUp(self):
        self.api = AsyncMock()
        self.api.set_parameter.return_value = {"result": "OK"}
        self.diagnostics = LocalDiagnostics()
        self.entry = SimpleNamespace(entry_id="test", options={})
        self.unit = {"model": "sample", "deviceName": "test"}
        self.coordinator = SimpleNamespace(
            data={"test": self.unit}, last_update_success=True
        )
        self.instance = AirstageData(self.coordinator, self.api, self.diagnostics)
        self.hass = SimpleNamespace(data={DOMAIN: {"test": self.instance}})
        self.parameters(iu_onoff="0", iu_op_mode="4")

    def parameters(self, **values):
        self.unit["parameters"] = [{"name": k, "value": v} for k, v in values.items()]

    async def sensors(self):
        entities = []
        await sensor.async_setup_entry(self.hass, self.entry, entities.extend)
        return {e.key: e for e in entities if isinstance(e, sensor.AirstageDiagnostic)}

    async def test_discovery_and_entity_defaults(self):
        self.api.get_parameters.return_value = {
            "iu_has_srv_mntr": "1",
            "iu_main_ver": "v1",
            "iu_eep_ver": "65535",
        }
        with patch("asyncio.sleep", new_callable=AsyncMock):
            await self.diagnostics.discover(self.api)
        self.assertLessEqual(len(self.api.get_parameters.call_args.args[0]), 20)
        self.parameters(iu_err_code="001", iu_pow_cons="0")
        entities = await self.sensors()
        self.assertEqual(
            set(entities),
            {*SERVICE_FIELDS, "iu_main_ver", "iu_err_code", "iu_pow_cons"},
        )
        self.assertEqual(entities["iu_main_ver"].native_value, "v1")
        self.assertEqual(entities["iu_err_code"].native_value, "001")
        self.assertEqual(entities["iu_pow_cons"].native_value, 0)
        for key in (*SERVICE_FIELDS, "iu_pow_cons"):
            entity = entities[key]
            self.assertEqual(entity.coordinator_context, key)
            self.assertFalse(entity.entity_registry_enabled_default)
            self.assertIsNone(entity.native_unit_of_measurement)
            self.assertIsNone(entity.state_class)
        for bad in (None, "", "65535", 65535):
            self.parameters(iu_err_code=bad, iu_pow_cons=bad)
            self.assertFalse(entities["iu_err_code"].available)
            self.assertFalse(entities["iu_pow_cons"].available)
        self.parameters(iu_err_code=0, iu_pow_cons="invalid")
        self.assertEqual(entities["iu_err_code"].native_value, "0")
        self.assertFalse(entities["iu_pow_cons"].available)
        self.coordinator.last_update_success = False
        self.assertFalse(entities["iu_err_code"].available)

    async def test_unsupported_and_cloud(self):
        self.diagnostics.metadata = {"iu_has_srv_mntr": "65535"}
        self.parameters(iu_pow_cons="", iu_err_code="0")
        self.assertEqual(set(await self.sensors()), {"iu_err_code"})
        self.instance.diagnostics = None
        self.assertFalse(await self.sensors())

    async def test_local_setup_and_poll_groups(self):
        """Exercise the actual ApiLocal payloads, without a network connection."""
        batches = []
        values = {"iu_onoff": "1", "iu_has_srv_mntr": "1", "iu_err_code": "0"}

        async def respond(method, url, **kwargs):
            self.assertTrue(url.endswith("/GetParam"))
            keys = json.loads(kwargs["json"])["list"]
            batches.append(keys)
            if "ou_current" in keys:
                raise TimeoutError
            return {"result": "OK", "value": {key: values.get(key, "") for key in keys}}

        self.entry.data = {"device_id": "test", "ip_address": "example.invalid"}
        self.hass.config_entries = AsyncMock()
        with (
            patch.object(fujitsu_airstage, "async_get_clientsession"),
            patch.object(fujitsu_airstage, "DataUpdateCoordinator") as factory,
            patch.object(ApiLocal, "async_call_api", side_effect=respond),
            patch("asyncio.sleep", new_callable=AsyncMock),
        ):
            coordinator = factory.return_value

            async def first_refresh():
                coordinator.data = await factory.call_args.kwargs["update_method"]()

            coordinator.async_config_entry_first_refresh = AsyncMock(
                side_effect=first_refresh
            )
            await fujitsu_airstage.async_setup_entry(self.hass, self.entry)
            self.assertEqual(list(map(len, batches)), [5, 19, 10])
            coordinator.async_contexts.return_value = [
                None,
                "iu_err_code",
                "ou_current",
            ]
            await first_refresh()
            self.assertEqual(batches[-1], ["iu_onoff", "ou_current"])
            self.assertEqual(len(coordinator.data["test"]["parameters"]), 24)
            self.assertIn("ou_current", await self.sensors())

    async def test_saved_mode_and_rejected_target(self):
        self.entry.options[CONF_TURN_ON_BEFORE_SET_TEMP] = True
        climate = AirstageAC(self.instance, "test", self.entry)
        await climate.async_set_temperature(temperature=16)
        self.assertEqual(self.api.set_parameter.await_count, 2)
        self.parameters(iu_onoff="1", iu_op_mode="4", iu_set_tmp="220")
        self.api.set_parameter.return_value = {"result": "NG"}
        with self.assertRaises(HomeAssistantError):
            await climate.async_set_temperature(temperature=20)

    async def test_per_field_expiry_and_partial_refresh(self):
        self.diagnostics.metadata = {"iu_fan_rot1": "0"}
        sensors = await self.sensors()
        current = sensors["ou_current"]
        outlet = sensors["ou_heat_ex_tmp_out"]
        keys = {current.key, outlet.key}
        with patch(
            "custom_components.fujitsu_airstage.service.monotonic", return_value=0
        ) as clock:
            self.diagnostics.observe({current.key: "510", outlet.key: ""}, keys)
            self.assertFalse(current.available)
            self.diagnostics.observe({current.key: "530", outlet.key: "-300"}, keys)
            self.assertEqual(current.native_value, 530)
            self.assertEqual(outlet.native_value, -300)
            observed = current.extra_state_attributes
            self.assertIn("last_observed_refresh", observed)
            clock.return_value = 300
            self.diagnostics.observe({current.key: "530", outlet.key: "-1300"}, keys)
            self.assertEqual(current.extra_state_attributes, observed)
            clock.return_value = 361
            self.assertFalse(current.available)
            self.assertTrue(outlet.available)
            self.diagnostics.observe({current.key: 65535}, keys)
            self.assertFalse(outlet.available)
            self.diagnostics.observe({current.key: 530}, keys)
            self.assertFalse(current.available)

    async def test_only_enabled_fields_and_clear_on_shutdown_or_error(self):
        key = "ou_cmp_freq"
        on = [{"name": "iu_onoff", "value": "1"}]
        self.api.get_parameters.side_effect = [
            {"iu_onoff": 1, key: ""},
            {"iu_onoff": 1, key: "80"},
            ApiError("offline"),
        ]
        with (
            patch("asyncio.sleep", new_callable=AsyncMock),
            patch(
                "custom_components.fujitsu_airstage.service.monotonic", return_value=0
            ) as clock,
        ):
            await self.diagnostics.update(self.api, set(), on)
            await self.diagnostics.update(self.api, {key}, self.unit["parameters"])
            self.api.get_parameters.assert_not_called()
            await self.diagnostics.update(self.api, {key}, on)
            await self.diagnostics.update(self.api, {key}, on)
            self.api.get_parameters.assert_awaited_once_with(["iu_onoff", key])
            clock.return_value = 31
            await self.diagnostics.update(self.api, {key}, on)
            self.assertEqual(self.diagnostics.sample(key)[0], 80)
            await self.diagnostics.update(self.api, {key}, self.unit["parameters"])
            self.assertIsNone(self.diagnostics.sample(key))
            self.diagnostics.observe({key: 80}, {key})
            self.assertIsNone(self.diagnostics.sample(key))
            self.diagnostics.observe({key: 56}, {key})
            clock.return_value = 62
            await self.diagnostics.update(self.api, {key}, on)
            self.assertIsNone(self.diagnostics.sample(key))
            clock.return_value = 93
            await self.diagnostics.update(self.api, {key}, on)
            self.assertEqual(self.api.get_parameters.await_count, 3)

    async def test_heat_from_off_validates_before_writes(self):
        self.entry.options[CONF_TURN_ON_BEFORE_SET_TEMP] = True
        climate = AirstageAC(self.instance, "test", self.entry)
        self.assertEqual(climate.min_temp, 16)
        with self.assertRaises(ServiceValidationError):
            await climate.async_set_temperature(temperature=16, hvac_mode=HVACMode.COOL)
        self.api.set_parameter.assert_not_called()
        await climate.async_set_temperature(temperature=16, hvac_mode=HVACMode.HEAT)
        self.assertEqual(
            [
                (str(c.args[1]), str(c.args[2]))
                for c in self.api.set_parameter.await_args_list
            ],
            [("iu_onoff", "1"), ("iu_op_mode", "4"), ("iu_set_tmp", "160")],
        )

    async def test_bounds_and_no_implicit_wake(self):
        climate = AirstageAC(self.instance, "test", self.entry)
        with self.assertRaises(ServiceValidationError):
            await climate.async_set_temperature(temperature=16)
        self.api.set_parameter.assert_not_called()
        self.parameters(iu_onoff="1", iu_op_mode="4")
        self.diagnostics.metadata = {"iu_tmp_lo_heat": "170", "iu_tmp_hi_heat": "280"}
        self.assertEqual((climate.min_temp, climate.max_temp), (17, 28))
        self.diagnostics.metadata["iu_tmp_hi_heat"] = 65535
        self.assertEqual((climate.min_temp, climate.max_temp), (16, 30))
        self.api.set_parameter.return_value = {"result": "NG"}
        with self.assertRaises(HomeAssistantError):
            await climate.async_set_temperature(temperature=22, hvac_mode=HVACMode.COOL)
        self.assertEqual(self.api.set_parameter.await_count, 1)
