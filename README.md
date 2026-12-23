

# Samurai Server Manager

A modern desktop control panel for managing Minecraft Java Edition servers.

**Version:** 8.0.0  
**Platform:** Windows 10/11 (64-bit)

### Features
- Modern dashboard with six themes.
- Create and manage Paper, Purpur, Fabric and Vanilla servers.
- Support for Spigot and custom server JAR files.
- Start, stop, restart and force-stop server processes.
- Live console and server logs.
- Player management commands.
- RAM and server properties configuration.
- Modrinth add-on search and installation.
- ZIP backups.
- Local management interface with token authentication.

### Download
Download `SamuraiServerManager_Setup.exe` from the [GitHub Releases](../../releases) page.

Python does not need to be installed to use the setup package. Java is still required to run Minecraft servers.

### Run from source
Requirements:
- Windows 10/11 64-bit
- Python 3.10+
- Java for running Minecraft servers

Run `Run_Source.bat`, or execute:

```powershell
py -3 SamuraiServerManager.py
```

### Build
Run `Build_Standalone.bat` on Windows to build a standalone executable using PyInstaller.

### Important
- Review and accept the Minecraft EULA before creating a server.
- Do not expose the management interface directly to the public internet.
- This project is not affiliated with Mojang or Microsoft.

### License
No open-source license has been selected yet. A license should be added before the project is presented as open source.
