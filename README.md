# Hunt Map Overlay by sKhaled modded by VibexC

A lightweight, real-time Windows overlay for Hunt: Showdown that
displays map POIs directly on screen.\
Designed to be click-through, configurable, and persistent, with all
data stored locally and no game file modification.

------------------------------------------------------------------------

## Security Notice

The only official repository for Hunt Map Overlay by sKhaled is:

https://github.com/uzpj/HuntOverlay-by-sKhaled

Official builds are distributed only through the Releases section of
this repository.

If you downloaded this program from another repository or website, it
may contain modified or unsafe code. Always verify the source before
running any executable.

If you encounter another repository distributing this project with
external downloads or modified binaries, treat it as untrusted unless
verified.

## Disclaimer

This project is not affiliated with or endorsed by Crytek.

Use at your own risk.\
No guarantees are provided.\
This overlay does not modify game files or memory.\
It is intended for informational and accessibility purposes.

Always comply with the game's terms of service.

## Special Thanks

-   Kamille (https://github.com/waibcam), and his amazing Discord
    community for providing the POI data.

------------------------------------------------------------------------

## Showcase

This YouTube video showcases the original features:

https://youtu.be/uo_AdHLiIgo

## Screenshots

### Overlay controls

<img src="screenshots/overlay-controls.png" alt="Hunt Overlay control panel and POI category settings" width="400">

### Crosshair customizer

<img src="screenshots/crosshair-customizer.png" alt="Crosshair customizer and saved crosshair previews" width="400">

### Map overlay with selected POIs

<img src="screenshots/map-overlay-selected-pois.png" alt="Map overlay displaying selected points of interest" width="520">

### Map overlay with all POIs

<img src="screenshots/map-overlay-all-pois.png" alt="Map overlay displaying all points of interest" width="520">

------------------------------------------------------------------------

------------------------------------------------------------------------

## Features

-   Real-time, click-through on-screen map overlay.
-   Supports Stillwater Bayou, Lawson Delta, DeSalle, and Mammon's
    Gulch.
-   POI categories with individual visibility, colors, shapes, and dot
    sizing.
-   HUD icon downloads with local caching, manual assignment, automatic
    matching, previews, and independent icon sizing.
-   Assigned category icons are saved and restored automatically between
    restarts.
-   Custom crosshair editor with a centered grid, square drawing, erase
    and color tools, saved PNG crosshairs, and selectable previews.
-   Crosshair visibility keybind, scale control, and X/Y positioning.
-   Configurable keybinds, language settings, and numeric map switching.
-   Presets for saving and restoring overlay configurations.
-   POI refresh and backup/restore options.
-   Resizable control panel; window size and user settings persist
    locally.
-   Runs as a Python application or can be packaged as a single-file
    Windows executable.

## How It Works

The overlay loads map POI data from JSON files and projects them onto a
configurable screen rectangle.\
Coordinates are converted from Hunt's 4096x4096 map grid into normalized
screen space and rendered as simple shapes for clarity and performance.

The overlay does not modify game files, inject into the game, or hook
any game process.\
It runs as a separate window layered above the game.

### Fullscreen compatibility

For the most reliable in-game display, set Hunt: Showdown to **Borderless Windowed** (or Windowed) mode. A true **Exclusive Fullscreen** mode can prevent Windows desktop overlays from appearing above the game; this is a Windows/graphics presentation limitation and cannot be reliably overridden by a normal desktop overlay. If the overlay is missing or only appears intermittently, switch the game to Borderless Windowed, restart the game, and then toggle the overlay again.

## File Storage

On first launch, the application creates the following directory:

`%LOCALAPPDATA%\HuntOverlay\`

This folder contains:

-   `data.json` --- Map POI coordinate data.
-   `poiData.json` --- POI style definitions such as radius and default
    colors.
-   `config.json` --- User settings, category visibility and colors,
    assigned icons, map selection, keybinds, presets, crosshair
    settings, and other preferences.
-   `hud_icons\` --- Cached downloaded HUD icons.
-   `crosshairs\` --- Custom crosshair PNG files.

User data is stored separately from the application folder so settings
and cached assets can persist across application restarts and updates.
Back up this folder before manually changing or deleting its contents.

## Controls

### Overlay Controls

-   Backtick (\`) --- Toggle master enable or disable.
-   Tab --- Show or hide the overlay (depending on the configured
    keybind and hold setting).
-   H --- Hide or show the POI overlay.
-   1, 2, 3, 4 --- Switch maps when numeric map switching is enabled.
-   5 --- Show or hide the crosshair by default.
-   Ctrl + Alt + Shift + Delete --- Hide the POI currently under the
    mouse.

The POI hide action is a soft hide.\
It only hides the POI for the category it was hidden from.\
It does not delete data from JSON files.\
Hidden state is saved in configuration.

Keybinds can be changed in the Keybinds tab. The crosshair can be
configured to hide together with the overlay in Settings; this option is
off by default.

## Control Panel

The control panel allows you to:

-   Enable or disable POI categories.
-   Change category colors, shapes, and marker sizes.
-   Assign HUD icons to categories, preview assigned icons, and adjust
    icon sizing independently from dot sizing.
-   Refresh POI data and manage local backups.
-   Switch maps manually and enable numeric map switching.
-   Configure keybinds, language, presets, and crosshair behavior.
-   Resize the control panel.

The panel stays on top and does not interfere with gameplay.

## POI and Icon Scaling

Dot size and HUD icon size are controlled independently. Changing dot
size affects POI dots even when an icon is assigned. Icon size affects
only the icon itself. When icons are hidden, the POI dots use their own
configured size.

The global and category-specific sizing controls are available in the
control panel. Settings and assigned icons are saved locally and
restored on startup.

## Crosshair Customizer

The Crosshair tab includes a grid-based editor. Drawing and erasing
operate on square grid cells, and the editor provides color selection
tools. Created crosshairs are saved as PNG files in the local
HuntOverlay data folder.

Saved crosshairs appear as selectable previews. The crosshair can be
shown or hidden with its keybind, scaled, and moved using X and Y
offsets. Crosshair visibility can optionally be linked to overlay
visibility through the Settings option **Hide Crosshair with overlay**
(off by default).

## Installation

### Option 1: Run from the ZIP / Python source

1.  Download and extract the complete ZIP into a normal folder.
2.  Install Python 3.11 or newer for Windows.
3.  Double-click `Start_HuntOverlay.bat`. It checks for the required
    PySide6 dependency and installs it if needed.
4.  Alternatively, run `HuntOverlay.py` directly. The application is
    configured to start without leaving a console window open.
5.  To keep the console visible for troubleshooting, set
    `HUNTOVERLAY_SHOW_CONSOLE=1` before launching.

You do not need to rename `HuntOverlay.py` to `.pyw`. Keep the complete
extracted project folder together.

### Option 2: Prebuilt Executable

If a prebuilt `HuntOverlay.exe` is provided:

1.  Download and extract the release package.
2.  Run `HuntOverlay.exe`.
3.  On first launch, required user data folders and files are created
    automatically.
4.  Launch Hunt: Showdown and use the configured keybinds to show the
    overlay.

## Building the Executable

To build a single-file Windows executable:

1.  Extract the complete project ZIP on Windows.
2.  Install Python 3.11 or newer and make sure Python is available on
    PATH.
3.  Double-click `Build_EXE.bat`.
4.  The builder prepares the required dependencies, clears old build
    output, and runs PyInstaller.
5.  After a successful build, the executable is saved to
    `dist\HuntOverlay.exe`. The `dist` folder is opened automatically.

The builder is designed to handle project folder paths containing spaces
and parentheses. Keep the build window open if an error occurs and
review the messages; the script only reports success if the expected EXE
file exists. An internet connection may be required to install PySide6
or PyInstaller. Build the Windows executable on Windows.

## Windows SmartScreen Warning

Because this application is unsigned, Windows may show a SmartScreen
warning on first run.

This is expected behavior for unsigned executables.

Click:

**More info → Run anyway**

To remove this warning permanently, the executable must be code signed
with a trusted certificate.

## Credits and References

-   Original Hunt Map Overlay project and base README: **sKhaled** ---
    https://github.com/uzpj/HuntOverlay-by-sKhaled
-   Hunt: Showdown POI/map data and category metadata: **Kamille** ---
    https://github.com/waibcam and https://hunt.kamille.ovh/
-   HUD icon reference/source: https://huntshowdown.wiki.gg/wiki/HUD

## License

This project is licensed under the MIT License.

You are free to:

-   Use
-   Modify
-   Redistribute
-   Include in other projects

As long as:

-   Credit is preserved.
-   The license remains included.

See the `LICENSE` file for full details.

------------------------------------------------------------------------

## Author

**sKhaled modded by VibexC**

If you improve this project, contributions and forks are welcome.
