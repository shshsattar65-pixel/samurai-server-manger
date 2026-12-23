# Samurai Server Manager

A local desktop control panel for managing Minecraft Java Edition servers.

**Version:** 8.0.0  
**Platform:** Windows (64-bit)  
**Interface:** Local browser-based dashboard

## Features

- Dashboard showing server state, uptime, port, add-ons and backups.
- Create and manage Paper, Purpur, Fabric and Vanilla servers.
- Support for Spigot and custom server JAR files.
- Start, stop, restart and force-stop server processes.
- Live console output, logs and player-management commands.
- RAM preferences and Minecraft `server.properties` settings.
- Modrinth add-on search and installation, plus local JAR import.
- ZIP backups.
- Six themes: Crimson, Ocean, Violet, Jade, Midnight and Light.
- Localhost-only control panel with session-token authentication.
- Explicit Minecraft EULA acknowledgement before creating a server.

## Download

For end users, download **SamuraiServerManager_Setup.exe** from the project's
GitHub Releases page. The installer package is distributed as a separate
release asset; it is not included in this source archive.

The setup package includes the application's runtime, so Python does not need
to be installed on the target computer. **Java is still required to run Minecraft
servers.** Install a Java version compatible with the Minecraft version you
intend to host.

## Run from source

Requirements:

- Windows 10/11, 64-bit
- Python 3.10 or newer
- Java, for running Minecraft servers (not required just to open the manager)

1. Download or clone this repository.
2. Run `Run_Source.bat`, or execute:

   ```powershell
   py -3 SamuraiServerManager.py
   ```

3. Open the local dashboard if it does not open automatically.

The Python backend uses the Python standard library. The dashboard is served
locally by the application.

## Build a standalone executable

To build a single-file executable with PyInstaller:

1. Install Python 3.10+ and ensure the Python launcher (`py`) is available.
2. Run `Build_Standalone.bat`.
3. Find the output at `dist\SamuraiServerManager.exe`.

The build script downloads PyInstaller through pip, so an internet connection
is required for the build. The resulting standalone executable does not require
Python on the target computer. Java remains necessary for Minecraft server
processes.

> The standalone PyInstaller build is an executable, not the same thing as the
> separately distributed Windows setup installer.

## Data and privacy

The application stores server data and settings under the current user's
application-data directory, in `SamuraiServerManager` (or uses the legacy data
directory when the migration condition in the source is met). The dashboard
is intended for local use and binds to the local computer.

Do not expose the management port directly to the public internet. Use a
properly secured remote-access solution if remote administration is required.

## Minecraft EULA

You must review and accept the Minecraft EULA yourself before creating a
Minecraft server. The application requires explicit acknowledgement.

Minecraft is a trademark of Mojang Studios. This project is not affiliated
with, endorsed by, or sponsored by Mojang or Microsoft. Paper, Purpur, Fabric,
Spigot and Modrinth are third-party projects/services.

## Testing notes

The source package was syntax-checked and the local management/API workflows
were tested in the development environment. The packaged installer has not
been verified by running it on a physical Windows machine. External downloads
and provider APIs may change over time.

## Repository contents

- `SamuraiServerManager.py` — application backend and local web server
- `panel.html` — dashboard interface
- `Run_Source.bat` — launch from source
- `Build_Standalone.bat` — PyInstaller build script
- `Samurai.ico` — application icon
- `README_FA.txt` — Persian usage notes
- `DISTLIB_LICENSE.txt` — bundled distribution-library license notice

## License

No open-source license is included in this repository yet. Unless a license is
added, the source remains under the copyright holder's default rights and
others do not automatically receive permission to redistribute or modify it.
Choose and add a license before describing this repository as open source.
