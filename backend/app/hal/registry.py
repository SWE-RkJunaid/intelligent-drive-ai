"""Maps driver names in the configuration to adapter classes."""

from collections.abc import Callable
from typing import Any

from app.core.config import Settings
from app.core.event_bus import EventBus
from app.hal.hardware.webcam import WebcamCamera
from app.hal.interfaces import SensorAdapter
from app.hal.replay.video import VideoFileCamera
from app.hal.simulated import outputs, sensors
from app.hal.simulated.camera import SimulatedCamera
from app.hal.simulated.world import ScenarioPlayer

CAMERAS = ("road_camera", "driver_camera")

# driver name -> (sensor names it can serve, class, needs the scenario player)
SENSOR_DRIVERS: dict[str, tuple[tuple[str, ...], type[SensorAdapter], bool]] = {
    "simulated.camera": (CAMERAS, SimulatedCamera, True),
    "simulated.radar": (("radar",), sensors.SimulatedRadar, True),
    "simulated.gps": (("gps",), sensors.SimulatedGps, True),
    "simulated.imu": (("imu",), sensors.SimulatedImu, True),
    "simulated.obd": (("obd",), sensors.SimulatedObd, True),
    "simulated.microphone": (("microphone",), sensors.SimulatedMicrophone, True),
    "opencv.webcam": (CAMERAS, WebcamCamera, False),
    "opencv.video_file": (CAMERAS, VideoFileCamera, False),
}
OUTPUT_DRIVERS = {
    "simulated.buzzer": ("buzzer", outputs.SimulatedBuzzer),
    "simulated.display": ("display", outputs.SimulatedDisplay),
    "simulated.haptic": ("haptic", outputs.SimulatedHaptic),
}


def _check_mode(name: str, driver: str, mode: str, simulation: bool) -> None:
    if not simulation and mode != "real":
        raise ValueError(f"{name}: '{driver}' is {mode} and this profile is not a simulation")


def sensor_factories(
    settings: Settings, player: ScenarioPlayer
) -> dict[str, Callable[[], SensorAdapter]]:
    """Validate every configured sensor now; adapters are rebuilt after faults."""
    factories: dict[str, Callable[[], SensorAdapter]] = {}
    for name, config in settings.sensors.items():
        entry = SENSOR_DRIVERS.get(config.driver)
        if entry is None or name not in entry[0]:
            raise ValueError(f"No driver '{config.driver}' for sensor '{name}'")
        _, adapter_class, simulated = entry
        _check_mode(name, config.driver, adapter_class.mode, settings.simulation)
        arguments: dict[str, Any] = dict(config.options)
        if simulated:
            arguments["player"] = player

        def build(name=name, adapter_class=adapter_class, arguments=arguments):
            return adapter_class(name, **arguments)

        build()  # fails here on a misspelt option
        factories[name] = build
    return factories


def build_outputs(settings: Settings, bus: EventBus) -> dict[str, Any]:
    built = {}
    for name, config in settings.outputs.items():
        entry = OUTPUT_DRIVERS.get(config.driver)
        if entry is None or entry[0] != name:
            raise ValueError(f"No driver '{config.driver}' for output '{name}'")
        _check_mode(name, config.driver, entry[1].mode, settings.simulation)
        built[name] = entry[1](name, bus, **config.options)
    return built
