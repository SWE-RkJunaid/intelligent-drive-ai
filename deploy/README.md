# Jetson / edge deployment

**Never built or run.** These files were written on a Mac. The Python packages have ARM64
builds for Python 3.10, and the compose files parse; nothing else is verified.

## What works on a vehicle today

| Works with the two cameras | Does **not** work: no driver written |
|----------------------------|--------------------------------------|
| vehicle detection, camera distance, driver monitoring, fog/night, dashboard, manual SOS, blackbox | GPS position, so no hospital/police lookup; IMU, so **no crash detection**; radar; OBD-II speed; microphone; buzzer and seat, so **no audible warning** |

Detection uses the CPU (ONNX Runtime). GPU and TensorRT are not packaged, and the frame
rate on a Jetson has not been measured. It is advisory only and must not be relied on.

## Install

On the Jetson, with Docker and the compose plugin:

1. Copy the project to `/opt/intelligent-drive-ai`, including `models/` (weights are not in git).
2. Create `/etc/intelligent-drive/env`, readable by root only:

   ```
   IDAI_API_TOKEN=<16 or more random characters>
   IDAI_PROFILE=jetson-vehicle
   # IDAI_BIND=192.168.1.20     # to open the dashboard from another device
   ```

3. Build (needs internet once):

   ```bash
   cd /opt/intelligent-drive-ai/deploy/docker && sudo docker compose --env-file /etc/intelligent-drive/env -f compose.yaml build
   ```

4. Start at boot:

   ```bash
   sudo cp /opt/intelligent-drive-ai/deploy/systemd/intelligent-drive.service /etc/systemd/system/ && sudo systemctl daemon-reload && sudo systemctl enable --now intelligent-drive
   ```

Open `http://127.0.0.1:8010` and enter the token under **Settings**.

**Without cameras (demo):** set `IDAI_PROFILE=mac-sim` and use `compose.yaml` alone.

**Camera order** can change between boots. Use `/dev/v4l/by-id/...` paths in
`IDAI_ROAD_DEVICE` and `IDAI_DRIVER_DEVICE`.

**Network:** traffic is plain HTTP. The token and camera pictures are readable by others on
the same network, so use only a network you trust. Do not expose the port to the internet.

**Android:** open the same address in the phone's browser. There is no separate app.

Recordings and the database are in the `intelligent-drive_drive-data` volume.
