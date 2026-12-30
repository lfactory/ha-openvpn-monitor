# OpenVPN Monitor

Monitor your [OpenVPN](https://openvpn.net/community/) server and connected
clients directly in [Home Assistant](https://www.home-assistant.io/).

## Why OpenVPN Monitor?

A VPN is one way to access your home network without exposing Home Assistant
directly to the internet. OpenVPN is one of the available VPN solutions.

OpenVPN Monitor helps you see who is connected, troubleshoot connection
problems, spot unexpected activity, and create notifications when clients
connect or disconnect.

## Features

- Automatically discovers VPN clients and remembers them across restarts.
- Shows connection status, VPN and remote IP addresses, connection time,
  active sessions, traffic, and transfer speeds.
- Detects missing or outdated status data.
- Uses Linux file-change notifications (inotify) instead of periodic polling.
- Runs locally, with no cloud service, Prometheus, MQTT, or extra container.
- Configured through the Home Assistant UI.

## Before you install

OpenVPN Monitor requires an existing OpenVPN server. Enable its status file
and make it accessible to Home Assistant before adding the integration.
Follow the [setup instructions below](#configure-openvpn).

### Requirements

- Home Assistant 2026.12.2 or later.
- OpenVPN 2.6 server using status format version 2 (CSV).
- A local Linux filesystem with inotify support.
- Read access to the status file and read/search access to its parent directory.

This guide covers Home Assistant Container and existing native Linux
installations, not Home Assistant OS.

## Installation

### Configure OpenVPN

Add or update these lines in your OpenVPN **server** configuration
(for example, `/etc/openvpn/server/server.conf`):

```conf
status /var/lib/openvpn-monitor/status.log 60
status-version 2
```

OpenVPN will write its status every 60 seconds in CSV format.
See the [OpenVPN manual](https://openvpn.net/community-docs/community-articles/openvpn-2-6-manual/).

Create a dedicated directory and file with read-only group access.
This example assumes a Linux system using systemd, where OpenVPN opens
the status file as root.

```bash
getent group openvpn-monitor || sudo groupadd --system openvpn-monitor

sudo tee /etc/tmpfiles.d/openvpn-monitor.conf >/dev/null <<'EOF_TMPFILES'
d /var/lib/openvpn-monitor 0750 root openvpn-monitor -
f /var/lib/openvpn-monitor/status.log 0640 root openvpn-monitor -
EOF_TMPFILES

sudo systemd-tmpfiles --create /etc/tmpfiles.d/openvpn-monitor.conf
```

OpenVPN normally creates status files with owner-only access. Preparing
the file in advance lets group members read it without write access.
Adjust ownership if OpenVPN opens the file as another user.

Systemd prepares these paths at boot. If the file is deleted, run the
tmpfiles command again before restarting OpenVPN.

Restart OpenVPN when a temporary loss of VPN connections is acceptable.
Use the service name for your installation:

```bash
sudo systemctl restart openvpn-server@server
sudo ls -l /var/lib/openvpn-monitor/status.log
```

Check that the file is updated regularly.

### Give Home Assistant access

#### Home Assistant Container

Add this read-only directory mount to your existing Docker Compose service:

```yaml
volumes:
  - /var/lib/openvpn-monitor:/openvpn-status:ro
```

Keep all existing mounts. Mount the directory rather than the individual
file, so Home Assistant can read it even if the file is replaced.

For a container running as a non-root user, find the host group ID:

```bash
getent group openvpn-monitor
```

Add the group to the Compose service:

```yaml
group_add:
  - "987"
```

Replace `987` with the actual numeric group ID. Rootless Docker or user
namespace remapping may require different ID mappings.

#### Home Assistant running directly on Linux

Add the Home Assistant service account to the read-only group:

```bash
sudo usermod -aG openvpn-monitor homeassistant
sudo -u homeassistant test -r /var/lib/openvpn-monitor/status.log
```

Replace `homeassistant` with the actual service user. Restart Home Assistant
after installation to apply the new group membership.

### Install the integration

Install OpenVPN Monitor from Home Assistant Marketplace.

<!-- ha-marketplace:exclude-start -->

#### Manual installation

Download or clone this repository. From its root, run the following,
replacing the configuration path with your own:

```bash
HA_CONFIG=/path/to/homeassistant/config
mkdir -p "$HA_CONFIG/custom_components"
cp -a custom_components/openvpn_monitor "$HA_CONFIG/custom_components/"
```

When updating, back up and replace only the existing integration directory
to avoid leaving old files behind.

<!-- ha-marketplace:exclude-end -->

### Apply changes and check access

Restart Home Assistant. If you changed Docker Compose, recreate the container
and check file access instead (adjust the service name if necessary):

```bash
docker compose up -d --force-recreate homeassistant
docker compose exec homeassistant test -r /openvpn-status/status.log
```

A successful read check prints nothing.

### Add OpenVPN Monitor

1. Open **Settings > Devices & services > Add integration**.
2. Search for **OpenVPN Monitor**.
3. Enter a server name and status file path:
   - Docker: `/openvpn-status/status.log` (default).
   - Native Linux: `/var/lib/openvpn-monitor/status.log`.
4. Keep the freshness timeout at 180 seconds for a 60-second status interval.
5. Complete setup.

No changes to `configuration.yaml` are needed. Home Assistant installs the
required Python dependency automatically.

## Devices and sensors

One device is created for the server and one for each discovered VPN client,
identified by its certificate name.

| Server | Client |
| --- | --- |
| Status freshness | Connection status |
| Connected clients | Active sessions |
| Last status update | VPN IP and connection time |
| Session traffic | Session traffic and transfer speeds |
| Optional diagnostic data | Remote IP, cipher and route activity |

Remote IP addresses exclude changing source ports. Client diagnostic sensors
are disabled by default. Missing or outdated status data makes client
sensors unavailable rather than reporting a false disconnection.

Use the sensors in dashboards, notifications, and automations.

## Troubleshooting

If setup fails or data stops updating:

- Check that OpenVPN is running and updating the status file.
- Check that Home Assistant can read the file and watch its parent directory.
- Review the error in the setup form or Home Assistant logs.

## Limitations and privacy

- Only local OpenVPN status-version 2 files are supported.
- Changes are visible after OpenVPN writes a snapshot; very short
  connections may be missed. File updates are not guaranteed to be atomic.
- Traffic counters cover active sessions, not lifetime usage.
- Status freshness is not a direct network health check or a security audit.

The integration only reads status data. It does not manage keys or disconnect
clients. Do not grant access to VPN private keys, the Docker socket, or
unnecessary host directories.

Home Assistant may store client names, IP addresses, and traffic data in
its history. Avoid publishing logs or backups containing private information.

## Development

See [TESTING.md](TESTING.md) for development and testing instructions.

## License

[Apache License 2.0](LICENSE).

OpenVPN Monitor is an independent community integration, not affiliated
with or endorsed by OpenVPN or Home Assistant.
