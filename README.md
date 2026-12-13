# Fujitsu Airstage Home Assistant component

![Version](https://img.shields.io/github/v/release/danielkaldheim/ha_airstage?style=for-the-badge)
![Contributors](https://img.shields.io/github/contributors/danielkaldheim/ha_airstage?style=for-the-badge)
[![hacs_badge](https://img.shields.io/badge/HACS-Default-41BDF5.svg?style=for-the-badge)](https://github.com/hacs/integration)

Connects your Fujitsu Airstage air conditioner to Home Assistant.

![Example](./docs/Screenshot-device.png)

[!["Buy Me A Coffee"](https://www.buymeacoffee.com/assets/img/custom_images/orange_img.png)](https://www.buymeacoffee.com/danielkaldheim)


## Local diagnostics

Local entries expose the reported error code and, when available, indoor main and EEPROM versions. The optional **Consumption counter (raw)** uses the existing poll. Its unit and electrical coverage are unknown. Keep it out of Energy.

On compatible heads, open the device in Home Assistant and enable the desired disabled diagnostic entities. Compressor frequency, current, fan feedback and service temperatures are raw adapter values. They have no assigned engineering units or long-term statistics. Discovery adds one read at local setup. If it fails, the integration retries after two minutes, even while idle. Further service reads only run with enabled service entities while the reporting head is on.

The first numeric sample is a baseline. A change or a blank followed by a number makes that field available. The `last_observed_refresh` attribute records when the integration saw that evidence. Unchanged values expire after six minutes, even if a fan really is holding steady. Switching off the reporting head clears the readings even if other heads are running. A missing reading cannot establish that the outdoor unit is idle.

HA displays the combined temperature range across modes so a single action can change both mode and target. The integration checks the target against the requested mode, or the existing mode if none is requested. For local temperature changes from off, enable **Turn on device before setting temperature** if automatic startup is wanted. Power, mode and target are separate commands, so the unit can briefly use its previous setting.

### Shared outdoor units

For multi-split systems covered by the [ASEH12KMCG manual, En-13–14](https://webstore.uk.generalww.com/product/attachment/ASEH12KMCG/operation%20manual.pdf#page=14), the first head to start heating, cooling or drying sets the outdoor mode. Heating conflicts with cooling, drying and fan-only. A conflicting head can enter standby while HA still shows its selected mode. Fan-only does not establish priority and can enter standby when heating starts. Selecting a low fan speed in heat mode is compatible with other heating heads. This integration cannot infer which heads share a system.

## Installation

### HACS Installation

1. Open HACS
2. Select Integrations, then select the 3-dots in the upper-right corner, then select Custom Repositories.
3. Put the Reposity URL in the Repository field, then select Integration in the Category dropdown list and click Add.
4. Now you can search for Airstage in HACS and install it
5. After the installation you need to restart Home Assistent
6. Now you can skip Configuration and proceed with Usage

### Custom components

1. Download or clone the ha_airstage Integration to your local machine.
2. Navigate to the custom_components directory in your Home Assistant installation directory.
3. Copy the folder custom_components/fujitsu_airstage from the downloaded ha_airstage Integration to the Home Assistant custom_components directory.
5. Restart Home Assistant.

## Configuration

After install go to "Add integration" and search after Fujitsu Airstage.

### Control modes

To add a local device you need the IP Address and Device ID. On my device the MAC address was stated so it was easy to find the IP address on my local network.
The device id is the same as the MAC address exept the ":". Or you can scan the wifi SSID and remove the "AP-WH3X-" the device id is the last 12 characters.

![Local mode](./docs/Screenshot-step2-local.png)
