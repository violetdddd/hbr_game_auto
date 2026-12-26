"""Check GitHub Releases and download a verified Windows update package."""

import base64
import ctypes
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from http.client import HTTPException
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import uuid4
from zipfile import ZipFile


APP_VERSION = '1.4.0'
REPOSITORY = 'violetdddd/hbr_game_auto'
VERSION_PATTERN = re.compile(r'v?(\d+)\.(\d+)\.(\d+)')


def manual_filename(version):
    return f'HBRTool-v{version.removeprefix("v")}-说明.html'


def _version_tuple(version):
    match = VERSION_PATTERN.fullmatch(version)
    if match is None:
        raise ValueError(f'无法识别版本号：{version}')
    return tuple(map(int, match.groups()))


def _open_github(url):
    try:
        return urlopen(url, timeout=15)
    except HTTPError:
        raise
    except (URLError, TimeoutError, OSError) as error:
        raise ValueError(f'无法连接 GitHub，请检查网络或代理设置。\n{error}') from error


def check_and_download_update(download_dir: Path, report=lambda _: None, on_release=None, on_download=None) -> Path | None:
    request = Request(
        f'https://api.github.com/repos/{REPOSITORY}/releases/latest',
        headers={'Accept': 'application/vnd.github+json', 'User-Agent': 'HBRTool'},
    )
    try:
        with _open_github(request) as response:
            release = json.load(response)
    except HTTPError as error:
        if error.code == 404:
            raise ValueError('无法读取 GitHub 上的正式版，请确认仓库公开且已发布 Release。') from error
        raise
    except (OSError, HTTPException) as error:
        raise ValueError(f'读取 GitHub 版本信息时连接中断。\n{error}') from error

    version = release['tag_name']
    if _version_tuple(version) <= _version_tuple(APP_VERSION):
        return None

    if on_release is not None:
        on_release(version.removeprefix('v'), (release.get('body') or '').strip())
    report(f'检查并下载中\n发现新版本 v{version.removeprefix("v")}，更新可能需要几分钟。')
    filename = f'HBRTool-v{version.removeprefix("v")}-win64.zip'
    asset = next((item for item in release['assets'] if item['name'] == filename), None)
    if asset is None:
        raise ValueError(f'GitHub Release {version} 缺少 {filename}。')
    expected_digest = asset.get('digest') or ''
    if not re.fullmatch(r'sha256:[a-f0-9]{64}', expected_digest):
        raise ValueError(f'GitHub 未提供 {filename} 的 SHA-256 校验值。')

    download_dir.mkdir(parents=True, exist_ok=True)
    destination = download_dir / filename
    partial_path = None
    digest = hashlib.sha256()
    try:
        with _open_github(asset['browser_download_url']) as response:
            with NamedTemporaryFile(dir=download_dir, suffix='.part', delete=False) as partial:
                partial_path = Path(partial.name)
                total = asset.get('size') or int(response.headers.get('Content-Length') or 0)
                downloaded = 0
                while True:
                    try:
                        chunk = response.read(1024 * 1024)
                    except (OSError, HTTPException) as error:
                        raise ValueError(f'从 GitHub 下载更新包时连接中断，请重试。\n{error}') from error
                    if not chunk:
                        break
                    partial.write(chunk)
                    digest.update(chunk)
                    downloaded += len(chunk)
                    if on_download:
                        on_download(downloaded, total)
        report('正在校验更新包')
        if f'sha256:{digest.hexdigest()}' != expected_digest:
            raise ValueError('下载的更新包校验失败，请重试。')
        partial_path.replace(destination)
    finally:
        if partial_path is not None:
            partial_path.unlink(missing_ok=True)
    return destination


def prepare_update(report, on_release=None, on_download=None) -> Path | None:
    """Download and extract the application files beside the current executable."""
    if sys.platform != 'win32' or not getattr(sys, 'frozen', False):
        raise ValueError('请在 Windows 打包版 HBRTool.exe 中运行自动更新。')
    # Windows 同卷移动会保留 ACL。让解压文件继承安装目录权限，
    # 避免管理员更新时将 mkdtemp 的受限权限带到 EXE 和 _internal。
    staging = Path(sys.executable).parent / f'.hbr-update-{uuid4().hex}'
    staging.mkdir()
    ready = False
    try:
        package = check_and_download_update(staging, report, on_release, on_download)
        if package is None:
            return None
        report('正在解压更新包')
        version = package.name.removeprefix('HBRTool-v').removesuffix('-win64.zip')
        _version_tuple(version)
        with ZipFile(package) as archive:
            _extract_application(archive, staging / 'new', Path(sys.executable).name,
                                 manual_filename(version))
        package.unlink()
        ready = True
        return staging
    finally:
        if not ready:
            shutil.rmtree(staging, ignore_errors=True)


def _extract_application(archive, destination, exe_name, manual_name=None):
    exe_paths = [
        entry.filename.split('/') for entry in archive.infolist()
        if not entry.is_dir() and entry.filename.split('/')[-1] == exe_name
    ]
    if len(exe_paths) != 1:
        raise ValueError(f'更新包必须包含一个 {exe_name}。')
    prefix = exe_paths[0][:-1]
    has_internal = False
    for entry in archive.infolist():
        parts = entry.filename.rstrip('/').split('/')
        if parts[:len(prefix)] != prefix:
            continue
        relative = parts[len(prefix):]
        if not relative or (relative not in ([exe_name], [manual_name]) and relative[0] != '_internal'):
            continue
        if any(not part or part.endswith(('.', ' ')) or part in ('.', '..')
               or re.search(r'[\\:<>"|?*\x00-\x1f]', part) for part in relative):
            raise ValueError(f'更新包包含无效路径：{entry.filename}')
        if entry.is_dir():
            continue
        if relative == ['_internal']:
            raise ValueError('更新包中的 _internal 必须是文件夹。')
        target = destination.joinpath(*relative)
        target.parent.mkdir(parents=True, exist_ok=True)
        with archive.open(entry) as source, target.open('xb') as output:
            shutil.copyfileobj(source, output)
        has_internal |= relative[0] == '_internal'
    if not has_internal:
        raise ValueError('更新包缺少 _internal 文件夹中的程序文件。')


def _migrate_settings(old_path, new_path):
    try:
        old_settings = json.loads(old_path.read_text(encoding='utf-8-sig'))
    except (FileNotFoundError, ValueError):
        return
    if not isinstance(old_settings, dict):
        return
    preserved = {
        key: old_settings[key]
        for key, value_type in (
            ('window_title', (str,)),
            ('auto_restart_admin', (bool,)),
            ('click_interval', (int, float)),
        )
        if key in old_settings and type(old_settings[key]) in value_type
    }
    if not preserved:
        return
    try:
        new_settings = json.loads(new_path.read_text(encoding='utf-8-sig'))
    except FileNotFoundError:
        new_settings = {}
    if not isinstance(new_settings, dict):
        raise ValueError('新版 configs.json 格式无效。')
    new_settings.update(preserved)
    new_path.parent.mkdir(parents=True, exist_ok=True)
    replacement = new_path.with_suffix('.update-tmp')
    replacement.write_text(json.dumps(new_settings, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    replacement.replace(new_path)


def is_update_ready(staging: Path) -> bool:
    application = staging / 'new'
    internal = application / '_internal'
    try:
        return (application / Path(sys.executable).name).is_file() and any(internal.iterdir())
    except (FileNotFoundError, NotADirectoryError, PermissionError):
        return False


def install_after_exit(staging: Path):
    """Launch the installer outside the PyInstaller runtime before exiting."""
    executable = Path(sys.executable)
    if not is_update_ready(staging):
        raise FileNotFoundError('更新文件已丢失，请重新检查并下载更新。')
    config = Path('_internal/config/configs.json')
    _migrate_settings(executable.parent / config, staging / 'new' / config)
    arguments = json.dumps({
        'root': str(executable.parent), 'stage': str(staging),
        'exe': executable.name, 'processId': os.getpid(),
    }, ensure_ascii=True)
    # Base64 keeps user paths out of PowerShell source syntax.
    data = base64.b64encode(arguments.encode('ascii')).decode('ascii')
    script = f"$payload = '{data}'\n"
    encoded = base64.b64encode((script + _INSTALL_SCRIPT).encode('utf-16-le')).decode('ascii')
    powershell = Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    set_dll_directory = kernel32.SetDllDirectoryW
    set_dll_directory.argtypes = (ctypes.c_wchar_p,)
    if not set_dll_directory(None):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        subprocess.Popen(
            [str(powershell), '-NoProfile', '-NonInteractive', '-EncodedCommand', encoded],
            cwd=powershell.parent,
            creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP,
        )
    finally:
        set_dll_directory(sys._MEIPASS)


_INSTALL_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$data = $null
$progress = $null
$status = $null
function Show-Status($message) {
    $status.Text = $message
    $progress.Refresh()
    [System.Windows.Forms.Application]::DoEvents()
}
function Show-Result($message, $title) {
    try {
        [System.Windows.Forms.MessageBox]::Show($message, $title) | Out-Null
    } catch {
        $shell = New-Object -ComObject WScript.Shell
        $shell.Popup($message, 0, $title) | Out-Null
    }
}
$saved = @()
$installed = @()
try {
    $data = [Text.Encoding]::ASCII.GetString([Convert]::FromBase64String($payload)) | ConvertFrom-Json
    $backup = Join-Path $data.stage 'backup'
    $new = Join-Path $data.stage 'new'
    Add-Type -AssemblyName System.Windows.Forms
    $progress = New-Object System.Windows.Forms.Form
    $progress.Text = '正在安装 HBRTool 更新'
    $progress.StartPosition = 'CenterScreen'
    $progress.ClientSize = New-Object System.Drawing.Size(360, 75)
    $progress.ControlBox = $false
    $progress.FormBorderStyle = 'FixedDialog'
    $status = New-Object System.Windows.Forms.Label
    $status.Dock = 'Fill'
    $status.TextAlign = 'MiddleCenter'
    $progress.Controls.Add($status)
    $progress.Show()
    Show-Status '正在等待 HBRTool 退出…'
    $app = Get-Process -Id $data.processId -ErrorAction SilentlyContinue
    if ($app) {
        $deadline = [DateTime]::UtcNow.AddSeconds(60)
        while (!$app.WaitForExit(100)) {
            [System.Windows.Forms.Application]::DoEvents()
            if ([DateTime]::UtcNow -ge $deadline) { throw '等待 HBRTool 退出超时。' }
        }
    }
    if (!(Test-Path -LiteralPath (Join-Path $new $data.exe) -PathType Leaf) -or
        !(Test-Path -LiteralPath (Join-Path $new '_internal') -PathType Container)) {
        throw '更新文件已丢失，请重新打开 HBRTool 并检查更新。'
    }
    Show-Status '正在备份当前程序文件…'
    [IO.Directory]::CreateDirectory($backup) | Out-Null
    $files = @($data.exe, '_internal')
    $manual = Get-ChildItem -LiteralPath $new -File | Where-Object { $_.Name -cmatch '^HBRTool-v[0-9]+\.[0-9]+\.[0-9]+-说明\.html$' }
    if ($manual) { $files += $manual.Name }
    foreach ($name in $files) {
        $current = Join-Path $data.root $name
        if ($name -eq $manual.Name) {
            if (!(Test-Path -LiteralPath $current)) { continue }
            if (!(Test-Path -LiteralPath $current -PathType Leaf)) { throw '说明文件路径已被目录占用。' }
        }
        Move-Item -LiteralPath $current -Destination $backup
        $saved += $name
    }
    Show-Status '正在安装新版程序文件…'
    [array]::Reverse($files)
    foreach ($name in $files) {
        Move-Item -LiteralPath (Join-Path $new $name) -Destination $data.root
        $installed += $name
    }
} catch {
    $failure = $_.Exception.Message
    if ($saved.Count -or $installed.Count) {
        try { Show-Status '正在恢复原有程序文件…' } catch {}
    }
    $rollbackErrors = @()
    foreach ($name in $installed) {
        try { Move-Item -LiteralPath (Join-Path $data.root $name) -Destination $new }
        catch { $rollbackErrors += $_.Exception.Message }
    }
    foreach ($name in $saved) {
        try { Move-Item -LiteralPath (Join-Path $backup $name) -Destination $data.root }
        catch { $rollbackErrors += $_.Exception.Message }
    }
    if ($rollbackErrors.Count) {
        $failure += "`n恢复旧版时发生错误。备份位置：$backup`n$($rollbackErrors -join "`n")"
    } elseif ($data -and $data.stage) {
        try { [IO.Directory]::Delete($data.stage, $true) } catch {}
    }
    if ($progress) { try { $progress.Close() } catch {} }
    Show-Result $failure '更新失败'
    exit 1
}
try { Show-Status '正在清理更新文件…' } catch {}
try { [IO.Directory]::Delete($data.stage, $true) } catch {}
try { $progress.Close() } catch {}
Show-Result '更新已安装，请重新打开 HBRTool。' '更新完成'
"""
