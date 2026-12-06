from __future__ import annotations

import ctypes
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.parse
import urllib.request
import winreg
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4


DATA = Path(os.getenv("LOCALAPPDATA", str(Path.home()))) / "OyunMerkezi"
PROGRAM_DATA = Path(os.getenv("PROGRAMDATA", r"C:\ProgramData"))
STORES = {
    "Steam": "steam://open/games",
    "Epic": "com.epicgames.launcher://store/library",
    "Microsoft Store": "ms-windows-store://mylibrary",
}
NO_WINDOW = subprocess.CREATE_NO_WINDOW


@dataclass(frozen=True)
class Action:
    target: str
    args: tuple[str, ...] = ()
    command: bool = False
    cwd: str | None = None

    def open(self):
        if self.command:
            subprocess.Popen(
                [self.target, *self.args], cwd=self.cwd,
                creationflags=subprocess.CREATE_NEW_CONSOLE if self.args and
                self.args[0] in ("auth", "install") else 0,
            )
        else:
            os.startfile(self.target, cwd=self.cwd)


@dataclass(frozen=True)
class Game:
    key: str
    title: str
    platform: str
    installed: bool
    play: Action | None = None
    install: Action | None = None
    folder: str = ""
    store_namespace: str = ""


def read_json(path, default):
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, type(default)) else default
    except (ValueError, OSError):
        return default


def write_settings(settings):
    DATA.mkdir(parents=True, exist_ok=True)
    pending = DATA / (str(uuid4()) + ".tmp")
    try:
        pending.write_text(json.dumps(settings, indent=2, ensure_ascii=False), encoding="utf-8")
        pending.replace(DATA / "ayarlar.json")
    finally:
        pending.unlink(missing_ok=True)


def registry_value(hive, path, name, view=0):
    try:
        with winreg.OpenKey(hive, path, 0, winreg.KEY_READ | view) as key:
            value, _ = winreg.QueryValueEx(key, name)
            return value if isinstance(value, str) else ""
    except OSError:
        return ""


def registry_children(hive, path, view):
    try:
        with winreg.OpenKey(hive, path, 0, winreg.KEY_READ | view) as key:
            return [winreg.EnumKey(key, index) for index in range(winreg.QueryInfoKey(key)[0])]
    except OSError:
        return []


def vdf(path):
    try:
        source = path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return {}
    tokens = re.findall(r'"((?:\\.|[^"\\])*)"|([{}])|(?m://[^\r\n]*)', source)
    stack = [{}]
    key = None
    for value, symbol in tokens:
        if symbol == "}" and len(stack) > 1:
            stack.pop()
            key = None
        elif symbol == "{" and key is not None:
            child = {}
            stack[-1][key] = child
            stack.append(child)
            key = None
        elif not symbol:
            value = re.sub(r'\\(["\\])', r'\1', value)
            if key is None:
                key = value.casefold()
            else:
                stack[-1][key] = value
                key = None
    return stack[0]


def steam_libraries(override):
    roots = set()
    candidates = [
        override,
        registry_value(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
        registry_value(winreg.HKEY_LOCAL_MACHINE, r"Software\Valve\Steam", "InstallPath",
                       winreg.KEY_WOW64_32KEY),
        str(Path(os.getenv("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Steam"),
    ]
    for candidate in filter(None, candidates):
        root = Path(candidate)
        steamapps = root if root.name.casefold() == "steamapps" else root / "steamapps"
        roots.add(steamapps)
        library_data = vdf(steamapps / "libraryfolders.vdf")
        folders = library_data.get("libraryfolders", {})
        if not isinstance(folders, dict):
            continue
        for slot, folder in folders.items():
            if slot.isdecimal():
                path = folder.get("path") if isinstance(folder, dict) else folder
                if path:
                    roots.add(Path(path) / "steamapps")
    return roots


def steam_game(appid, name, folder=""):
    return Game(
        "steam:" + appid, name, "Steam", bool(folder),
        Action(f"steam://rungameid/{appid}") if folder else None,
        Action(f"steam://install/{appid}"), folder,
    )


def scan_steam(settings):
    games = {}
    for steamapps in steam_libraries(settings.get("steam_path", "")):
        for manifest in steamapps.glob("appmanifest_*.acf"):
            record = vdf(manifest).get("appstate", {})
            if not isinstance(record, dict):
                continue
            appid, name = record.get("appid", ""), record.get("name", "")
            install_dir = record.get("installdir", "")
            state = record.get("stateflags", "0")
            if not (numeric_id(appid) and isinstance(name, str) and name
                    and isinstance(install_dir, str) and install_dir and numeric_id(state)):
                continue
            if appid == "228980":  # Steamworks Common Redistributables
                continue
            folder = steamapps / "common" / install_dir
            installed = bool(int(state) & 4 and folder.is_dir())
            if installed or "steam:" + appid not in games:
                game = steam_game(appid, name, str(folder) if installed else "")
                games[game.key] = game
    return games


def numeric_id(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9]{1,20}", value) is not None


def steam_owned(settings):
    query = urllib.parse.urlencode(dict(
        key=settings["steam_key"], steamid=settings["steam_id"],
        include_appinfo=1, include_played_free_games=1,
    ))
    url = "https://api.steampowered.com/IPlayerService/GetOwnedGames/v1/?" + query
    try:
        with urllib.request.urlopen(url, timeout=12) as response:
            result = json.load(response)["response"]
        if "game_count" not in result:
            raise ValueError
        return [steam_game(str(game["appid"]), game["name"])
                for game in result.get("games", [])
                if numeric_id(str(game.get("appid"))) and game.get("name")]
    except (OSError, ValueError, KeyError, TypeError):
        raise RuntimeError("Steam hesabı okunamadı. SteamID64, API anahtarı, ağ ve oyun ayrıntıları gizliliğini kontrol et.") from None


def epic_uri(app, action):
    return Action("com.epicgames.launcher://apps/" + urllib.parse.quote(app, safe="")
                  + "?action=" + action)


def scan_epic():
    games = {}
    manifests = PROGRAM_DATA / "Epic" / "EpicGamesLauncher" / "Data" / "Manifests"
    for path in manifests.glob("*.item"):
        record = read_json(path, {})
        app, name = record.get("AppName"), record.get("DisplayName")
        if not app or not name or record.get("MainGameAppName") not in ("", None, app):
            continue
        if record.get("bIsFab") or not record.get("LaunchExecutable") or str(app).startswith("UE_"):
            continue
        folder = record.get("InstallLocation", "")
        installed = bool(folder and (Path(folder) / record["LaunchExecutable"]).is_file()
                         and not record.get("bIsIncompleteInstall"))
        namespace, item = record.get("CatalogNamespace"), record.get("CatalogItemId")
        launch_id = f"{namespace}:{item}:{app}" if namespace and item else app
        game = Game("epic:" + app, name, "Epic", installed,
                    epic_uri(launch_id, "launch&silent=true") if installed else None,
                    epic_uri(app, "install"), folder if installed else "",
                    store_namespace=namespace or "")
        if installed or game.key not in games:
            games[game.key] = game
    return games


def quiet_command(args, timeout):
    return subprocess.run(args, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          text=True, encoding="utf-8-sig", errors="replace",
                          timeout=timeout, creationflags=NO_WINDOW)


def legendary_path(setting=""):
    return (setting or shutil.which("legendary.exe")
            or shutil.which("legendary.exe", path=str(Path(sys.executable).parent / "Scripts"))
            or "")


def epic_owned(client):
    try:
        result = json.loads(quiet_command([client, "list-games", "--json"], 90).stdout)
        return [Game("epic:" + entry["app_name"], entry["app_title"], "Epic", False,
                     install=Action(client, ("install", entry["app_name"]), command=True),
                     store_namespace=(entry.get("metadata") or {}).get("namespace", ""))
                for entry in result if entry.get("app_name") and entry.get("app_title")
                and not entry["app_name"].startswith("-")]
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, AttributeError):
        raise RuntimeError("Epic hesabı okunamadı. Legendary ile Epic oturumu aç ve ağı kontrol et.") from None


def scan_legendary(client):
    try:
        result = json.loads(quiet_command([client, "list-installed", "--json"], 12).stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        return {}
    games = {}
    for entry in result if isinstance(result, list) else []:
        if not isinstance(entry, dict):
            continue
        app = entry.get("app_name", "")
        folder = entry.get("install_path", "")
        if entry.get("is_dlc") or not app or app.startswith("-") or not folder or not Path(folder).is_dir():
            continue
        game = Game("epic:" + app, entry.get("title") or app, "Epic", True,
                    Action(client, ("launch", app), command=True), folder=folder)
        games[game.key] = game
    return games


def fixed_drives():
    mask = ctypes.windll.kernel32.GetLogicalDrives()
    for index in range(26):
        if mask & (1 << index):
            root = f"{chr(65 + index)}:\\"
            if ctypes.windll.kernel32.GetDriveTypeW(root) == 3:
                yield Path(root)


XBOX_APPS = r"""
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$names = @{}
Get-StartApps | ForEach-Object { $names[$_.AppID] = $_.Name }
$games = foreach ($package in Get-AppxPackage -PackageTypeFilter Main -ErrorAction SilentlyContinue) {
    try {
        $manifest = Get-AppxPackageManifest -Package $package -ErrorAction Stop
        $config = Join-Path $package.InstallLocation 'MicrosoftGame.config'
        $hasConfig = Test-Path -LiteralPath $config -ErrorAction SilentlyContinue
        $storeId = ''
        if ($hasConfig) {
            try {
                [xml]$gdk = [IO.File]::ReadAllText($config)
                $storeId = [string]$gdk.Game.StoreId
            } catch {}
        }
        $gameExtension = $manifest.SelectSingleNode(
            "//*[local-name()='Extension' and (@Category='windows.gameConfig' or @Category='windows.xboxLive')]"
        )
        foreach ($app in $manifest.Package.Applications.Application) {
            $id = $package.PackageFamilyName + '!' + $app.Id
            if ($names.ContainsKey($id)) {
                [pscustomobject]@{ id = $id; title = $names[$id]; identity = $package.Name;
                    store = $storeId; game = [bool]($hasConfig -or $gameExtension) }
            }
        }
    } catch {}
}
ConvertTo-Json -InputObject @($games | Where-Object { $_ }) -Compress
"""


def xbox_config(path):
    try:
        root = ET.parse(path).getroot()
        for node in root.iter():
            node.tag = node.tag.split("}")[-1]
        shell = root.find("ShellVisuals")
        identity = root.find("Identity")
        executable = root.find("./ExecutableList/Executable")
        return (
            identity.get("Name", "") if identity is not None else "",
            shell.get("DefaultDisplayName", "") if shell is not None else "",
            root.findtext("StoreId", "").strip(),
            executable.get("Name", "") if executable is not None else "",
        )
    except (OSError, ET.ParseError):
        return "", "", "", ""


def appx_action(appid):
    return Action("explorer.exe", ("shell:AppsFolder\\" + appid,), command=True)


def store_action(product):
    return Action("ms-windows-store://pdp/?ProductId=" + product.upper())


def platform_actions():
    return {
        "Steam": Action(STORES["Steam"]),
        "Epic": Action(STORES["Epic"]),
        "Xbox": appx_action("Microsoft.GamingApp_8wekyb3d8bbwe!Microsoft.Xbox.App"),
        "Microsoft Store": Action(STORES["Microsoft Store"]),
    }


def scan_xbox(settings):
    powershell = str(Path(os.getenv("SystemRoot", r"C:\Windows")) /
                     "System32/WindowsPowerShell/v1.0/powershell.exe")
    try:
        output = quiet_command([powershell, "-NoProfile", "-NonInteractive", "-Command", XBOX_APPS], 30)
        packages = json.loads(output.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        packages = []
    by_identity = {}
    games = {}
    for entry in packages or []:
        if not isinstance(entry, dict):
            continue
        by_identity.setdefault(entry["identity"].casefold(), entry)
        if entry["game"]:
            key = "xbox:" + entry["id"]
            product = entry["store"]
            games[key] = Game(key, entry["title"], "Xbox", True, appx_action(entry["id"]),
                              store_action(product) if product_id(product) else None)

    roots = [drive / "XboxGames" for drive in fixed_drives()]
    if settings.get("xbox_path"):
        roots.append(Path(settings["xbox_path"]))
    for root in dict.fromkeys(roots):
        for config in root.glob("*/Content/MicrosoftGame.config"):
            identity, title, product, exe = xbox_config(config)
            entry = by_identity.get(identity.casefold())
            folder = config.parent
            fallback = next((p for p in [folder / "gamelaunchhelper.exe", folder / exe] if p.is_file()), None)
            if not (entry or fallback):
                continue
            play = appx_action(entry["id"]) if entry else Action(str(fallback), cwd=str(folder))
            if not title or title.startswith("ms-resource:"):
                title = entry["title"] if entry else folder.parent.name
            key = "xbox:" + (entry["id"] if entry else product or identity or str(folder))
            games[key] = Game(key, title, "Xbox", True, play,
                              store_action(product) if product_id(product) else None, str(folder))
    return games


def product_id(value):
    return isinstance(value, str) and re.fullmatch(r"[A-Z0-9]{12}", value, re.I) is not None


def scan_gog():
    games = {}
    path = r"Software\GOG.com\Games"
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        for view in (winreg.KEY_WOW64_32KEY, winreg.KEY_WOW64_64KEY):
            for app in registry_children(hive, path, view):
                if not numeric_id(app) or app == "1801418160":
                    continue
                sub = path + "\\" + app
                folder = registry_value(hive, sub, "path", view)
                name = registry_value(hive, sub, "gameName", view)
                exe = registry_value(hive, sub, "exe", view).strip('"')
                target = Path(folder) / exe
                if folder and exe and name and target.is_file():
                    key = "gog:" + app
                    galaxy = Path(os.getenv("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "GOG Galaxy/GalaxyClient.exe"
                    play = (Action(str(galaxy), ("/command=runGame", f"/gameId={app}", f"/path={folder}"), True)
                            if galaxy.is_file() else Action(str(target), cwd=str(target.parent)))
                    games[key] = Game(key, name, "GOG", True, play, folder=folder)
    return games


def scan_ubisoft():
    games = {}
    base = r"SOFTWARE\Ubisoft\Launcher\Installs"
    uninstall = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
    hive = winreg.HKEY_LOCAL_MACHINE
    for view in (winreg.KEY_WOW64_32KEY, winreg.KEY_WOW64_64KEY):
        for app in registry_children(hive, base, view):
            if not numeric_id(app):
                continue
            folder = registry_value(hive, base + "\\" + app, "InstallDir", view)
            if not folder or not Path(folder).is_dir():
                continue
            name = registry_value(hive, uninstall + "\\Uplay Install " + app, "DisplayName", view)
            key = "ubisoft:" + app
            games[key] = Game(key, name or Path(folder).name, "Ubisoft", True,
                              Action(f"uplay://launch/{app}"), folder=folder)
    return games


def manual_games(settings, detected):
    games = {}
    xbox_products = {game.install.target for game in detected.values()
                     if game.platform == "Xbox" and game.install}
    for item in settings.get("manual", []):
        key, title, kind, value = (item[name] for name in ("key", "title", "kind", "value"))
        if kind == "xbox":
            action = store_action(value)
            if action.target not in xbox_products:
                games[key] = Game(key, title, "Xbox", False, install=action)
        elif kind == "steam":
            game = steam_game(value, title)
            if game.key not in detected:
                games[game.key] = game
        else:
            path = Path(value)
            found = path.is_file()
            games[key] = Game(key, title, "Yerel", found,
                              Action(value, cwd=str(path.parent)) if found else None,
                              folder=str(path.parent) if found else "")
    return games


def discover(settings, online=True, accounts=None):
    jobs = {
        "Steam": (scan_steam, (settings,)), "Epic": (scan_epic, ()),
        "Xbox": (scan_xbox, (settings,)), "GOG": (scan_gog, ()),
        "Ubisoft": (scan_ubisoft, ()),
    }
    legendary = legendary_path(settings.get("legendary", ""))
    if legendary:
        jobs["Epic yerel"] = (scan_legendary, (legendary,))
    enabled_accounts = {}
    if legendary and settings.get("legendary_online"):
        enabled_accounts["Epic hesabı"] = (epic_owned, (legendary,))
    if settings.get("steam_key") and settings.get("steam_id"):
        enabled_accounts["Steam hesabı"] = (steam_owned, (settings,))
    accounts = {name: games for name, games in (accounts or {}).items() if name in enabled_accounts}
    if online:
        jobs.update(enabled_accounts)
    games, errors = {}, []
    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        tasks = {name: pool.submit(fn, *args) for name, (fn, args) in jobs.items()}
        for name, task in tasks.items():
            try:
                result = task.result()
                if name in enabled_accounts:
                    accounts[name] = result
                    continue
                for game in result.values():
                    existing = games.get(game.key)
                    if existing is None or (game.installed and not existing.installed):
                        games[game.key] = game
            except RuntimeError as error:
                errors.append(str(error))
            except Exception:
                errors.append(f"{name} taraması tamamlanamadı.")
    games.update(manual_games(settings, games))
    for account_games in accounts.values():
        for game in account_games:
            games.setdefault(game.key, game)
    return games, errors, accounts
