# OpenVPN Monitor

Monitor your OpenVPN server and connected clients directly from Home Assistant.

## Why OpenVPN Monitor?

Remote access to Home Assistant is useful, but you may prefer not to expose your Home Assistant instance directly to the internet.

A VPN is one way to access Home Assistant and other services on your home network remotely. OpenVPN is one of the available options.

If you already use OpenVPN, wouldn't it be useful to monitor your VPN connections in Home Assistant as well?

- Who is connected to your home network?
- When did a client connect or disconnect?
- Which VPN and remote IP addresses are clients using?
- How much traffic are they generating?
- Are there unexpected connections or frequent connection problems?

OpenVPN Monitor helps you understand VPN activity, troubleshoot connectivity issues, notice unusual connection patterns, and create automations and notifications when clients connect or disconnect.

Everything runs locally in Home Assistant. There is no need for a cloud service, Prometheus, MQTT, or a separate monitoring container.

## Features

- Automatically discovers VPN clients and creates Home Assistant devices for them.
- Shows connection status, IP addresses, active sessions, connection time, traffic, and transfer speeds.
- Remembers previously discovered clients across Home Assistant restarts.
- Detects missing or stale status data.
- Updates when OpenVPN writes its status file, using Linux inotify instead of periodic file polling.
- Uses read-only access to the status file and an inotify watch on its parent directory.
- Setup through the Home Assistant UI, without editing `configuration.yaml`.

## Requirements

| Component | Requirement |
| --- | --- |
| Home Assistant | 2026.12.2 or later |
| OpenVPN | 2.6, with `status-version 2` (CSV) |
| Operating system | Linux, with inotify support |
| Access | Read access to the local status file, read and search (`x`) access to its parent directory, and search access to each ancestor directory |

Version 0.1.0 is currently in development. This guide covers Home Assistant Container and existing native Linux installations with a local status file.

## Installation

Enable the OpenVPN status file, make it accessible to Home Assistant, install the integration, and complete setup in the Home Assistant UI.

### 1. Enable the OpenVPN status file

Add or update these settings in your OpenVPN server configuration (for example, `/etc/openvpn/server/server.conf` on Ubuntu):

```conf
status /var/lib/openvpn-monitor/status.log 60
status-version 2
```

This tells OpenVPN to write its status every 60 seconds in CSV format.

Use a dedicated directory so that Home Assistant does not need access to the entire `/var/log` or `/etc/openvpn` directory.

#### Set up read-only access

The following example is for a Linux server where OpenVPN starts as root, even if it later runs as an unprivileged user.

Create a dedicated group (skip `groupadd` if the group already exists), directory, and status file:

```bash
sudo groupadd --system openvpn-monitor

sudo tee /etc/tmpfiles.d/openvpn-monitor.conf >/dev/null <<'TMPFILES'
d /var/lib/openvpn-monitor 0750 root openvpn-monitor -
f /var/lib/openvpn-monitor/status.log 0640 root openvpn-monitor -
TMPFILES

sudo systemd-tmpfiles --create /etc/tmpfiles.d/openvpn-monitor.conf
```

Expected permissions:

```text
drwxr-x--- root openvpn-monitor /var/lib/openvpn-monitor/
-rw-r----- root openvpn-monitor /var/lib/openvpn-monitor/status.log
```

OpenVPN creates new status files with restrictive permissions (0600). Creating the file in advance allows members of the dedicated group to read it without granting them write access. Changing the process umask alone is not enough.

The standard `systemd-tmpfiles-setup.service` prepares these paths during boot. Ubuntu's standard `openvpn-server@server` service normally starts after it. If you use a different service, check the ordering and adjust ownership for the account that opens the status file.

Restart OpenVPN to apply the configuration. Do this when a temporary loss of VPN connections is acceptable:

```bash
sudo systemctl restart openvpn-server@server
sudo ls -l /var/lib/openvpn-monitor/status.log
```

Use the appropriate service name for your installation. Check that OpenVPN is updating the file. If the file is deleted between boots, rerun the `systemd-tmpfiles --create` command above before restarting OpenVPN.

### 2. Give Home Assistant access

#### Home Assistant Container (Docker Compose)

Add this read-only bind mount to your existing Home Assistant service. Keep all other existing mounts and settings.

```yaml
volumes:
  - /var/lib/openvpn-monitor:/openvpn-status:ro
```

If the container runs as an unprivileged user, it also needs access through the `openvpn-monitor` group. Find the numeric group ID on the host:

```bash
getent group openvpn-monitor
```

For example, if the group ID is 987, add the following to the Compose service:

```yaml
group_add:
  - "987"
```

Replace `987` with your actual group ID. Rootless Docker and user namespace remapping may require different ID mappings.

Mount the whole status directory, not just the file. A file-only bind mount can point to an old file if OpenVPN replaces it. Do not add privileged mode, extra capabilities, or access to the Docker socket or OpenVPN private keys for this integration.

Recreate the Home Assistant container after changing Compose:

```bash
docker compose up -d --force-recreate homeassistant
```

Check that the container can see and read the status file:

```bash
docker exec homeassistant ls -l /openvpn-status/status.log
docker exec homeassistant test -r /openvpn-status/status.log
```

The second command should exit successfully without printing anything.

#### Home Assistant running directly on Linux

Add the Home Assistant service account to the read-only group. Replace `homeassistant` with the actual service user if necessary:

```bash
sudo usermod -aG openvpn-monitor homeassistant
sudo -u homeassistant head -n 2 /var/lib/openvpn-monitor/status.log
```

Restart Home Assistant so that the service receives its new group membership. This is for existing native Linux installations, which are no longer an officially supported Home Assistant installation method. It does not apply to Home Assistant OS.

### 3. Install the integration

#### Manual installation

Download or clone this repository. For a development build, select the branch you want to test. Copy only `custom_components/openvpn_monitor/` into the `custom_components/` directory of your Home Assistant configuration.

For example, with the configuration stored at `/opt/homeassistant/config` on the Docker host, run the following from the repository root:

```bash
sudo mkdir -p /opt/homeassistant/config/custom_components
sudo cp -a custom_components/openvpn_monitor /opt/homeassistant/config/custom_components/
docker restart homeassistant
```

Adjust the configuration path and container name for your installation. When updating an existing manual installation, back up and replace the integration's directory with the new version to avoid leaving obsolete files behind. Keep Home Assistant's configuration and `.storage` directory intact.

This project is not yet listed in the Marketplace catalog. Use manual installation for this development build.

### 4. Add the integration in Home Assistant

1. Go to **Settings > Devices & services > Add integration**.
2. Search for **OpenVPN Monitor**.
3. Enter a server name and the status file path:
   - Docker: `/openvpn-status/status.log` (default).
   - Native Linux: `/var/lib/openvpn-monitor/status.log`.
4. Set the freshness timeout. The default is 180 seconds, which is suitable for a status interval of 60 seconds.
5. Complete setup and open the integration's devices and entities.

Home Assistant installs the required Python dependency, `asyncinotify`, when needed. No separate Python environment is required for the integration.

If setup fails, check the message shown in the form. The integration checks whether it can read the file and watch its parent directory, and reports missing files, permission errors, invalid status data, and other access problems.

## Devices and entities

The integration creates one server device and one client device for each defined certificate Common Name that it discovers. Client devices are linked to their server in Home Assistant. If the same certificate is used for multiple simultaneous connections, the client device shows the number of active sessions.

### VPN server

| Sensor | Description |
| --- | --- |
| Status freshness | Whether a recent, valid status snapshot is available |
| Connected clients | Number of distinct connected certificate identities; total active sessions are also available in attributes |
| Last status update | Timestamp of the latest status snapshot |
| Session upload / download | Traffic across active sessions |
| DCO and queue statistics | Optional OpenVPN diagnostic information |

### VPN client

| Sensor | Description |
| --- | --- |
| Connected | Whether the client has an active VPN session |
| Active sessions | Number of simultaneous sessions |
| VPN IP | Assigned VPN IP address |
| Connected since | Earliest connection time among active sessions |
| Session upload / download | Traffic across the client's active sessions |
| Upload / download speed | Average transfer speed between status snapshots |
| Real address | Peer IP address, without the changing source port (diagnostic) |
| Cipher | Data channel cipher (diagnostic) |
| Last route activity | Last routing-table activity (diagnostic) |

Diagnostic client entities are disabled by default. For multiple sessions, address sensors show the first sorted address, and the distinct addresses are available in their attributes.

Discovered client devices remain registered after disconnection and Home Assistant restarts. If the status file is missing or stale, client status and counters become unavailable rather than incorrectly reporting that everyone disconnected. Only a fresh, valid snapshot can confirm that a client has no active session.

Traffic counters represent active sessions, not lifetime usage or billing totals. Transfer speeds are unavailable until enough valid data is collected, and are reset when the session changes or counters reset.

## Automations and troubleshooting

You can use the integration's entities in standard Home Assistant automations, for example:

- Notify yourself when a VPN client connects or disconnects.
- Alert when the status file has stopped updating.
- Display VPN connection status and traffic on a dashboard.

If data stops updating, check that OpenVPN is running, that it still writes the configured status file, and that Home Assistant can read and watch its directory. Check Home Assistant logs for integration errors.

VPN activity can help reveal unusual connections, but this integration is not an intrusion detection system or a complete security audit log.

## Privacy and security

OpenVPN Monitor only reads status information. It never changes server configuration or file permissions, manages keys, or disconnects clients.

The integration stores discovered client names locally to remember devices across restarts. It does not store IP addresses or traffic counters in its own persistent storage. Home Assistant's Recorder may retain enabled entity states and attributes, including IP addresses.

VPN client names, remote addresses, and traffic details can be sensitive. Avoid publishing logs, screenshots, or backups that contain private information.

## How it works

After an initial read, the integration watches the parent directory through Linux inotify. It waits briefly (100 ms) after relevant filesystem events, then reads and parses the CSV in an executor instead of blocking Home Assistant's event loop. It uses bounded retries for invalid snapshots and backoff when a directory watch is lost. Status freshness is checked without recurring file polling.

Clients are identified by certificate Common Name. Placeholder rows with the exact Common Name `UNDEF` are ignored; an undefined Username does not exclude a valid certificate identity. Placeholder devices and entities from earlier development builds are cleaned up without removing real client identities or shared devices.

Session identity is based on Common Name, Client ID, and connection timestamp. A change of source port alone does not change the Real address sensor or reset speed calculations. Traffic rates are calculated only when the session set, timestamps, and counters allow a valid comparison.

## Limitations

- Only OpenVPN status-version 2 CSV files are supported.
- The status file must be a local regular file with an inotify-capable parent directory.
- Changes become visible when OpenVPN writes a new status snapshot. Very short connections between snapshots may not be recorded.
- OpenVPN can rewrite the status file in place, so partial snapshots are possible. Debouncing and validation reduce this risk but cannot guarantee an atomic read.
- Status freshness is not a direct check of the OpenVPN process or network reachability.
- Compatibility with other Home Assistant and OpenVPN versions has not been verified. The current development build still needs verification on the actual Raspberry Pi Home Assistant installation.

## Development and testing

Development checks run Home Assistant Core 2026.12.2 in a disposable Linux Python Docker container with Python 3.14.10 and asyncinotify 4.4.4. The current release still needs a separate deployment test on the official Home Assistant Container image. No Python packages or virtual environments are required on the development host.

See [TESTING.md](TESTING.md) for local checks, strict typing, unit and integration tests, and Marketplace validation.

## License

Licensed under the [Apache License 2.0](LICENSE).

OpenVPN Monitor is an independent community integration and is not affiliated with or endorsed by OpenVPN or Home Assistant. Its brand artwork is original.
