"""遭遇战目录读写。所有阶段共用角色编号和技能表。"""
import ctypes
import os
from pathlib import Path
from contextlib import contextmanager
from shutil import rmtree
from tempfile import mkdtemp
from uuid import uuid4

from . import model as m


def marked(folder):
    return (Path(folder) / '.encounter').is_file()


def scripts_in(folder):
    names = {f'p{i}.hbrf' for i in range(1, 6)}
    return [p for p in folder.iterdir() if p.name.lower() in names and p.is_file()]


def validate_phase(script, number):
    if len(script.roles) != 6 or any(isinstance(a, (m.TeamEvent, m.ChangeTeamEvent, m.SkipEvent))
                                     for a in script.actions):
        raise ValueError(f'P{number} 只支持一队，不能包含异时层行动')
    if not script.actions or not isinstance(script.actions[-1], m.BattleTurn):
        raise ValueError(f'P{number} 必须以战斗回合结束')
    m.validate_hbrf(script)


def load_phases(folder):
    if not marked(folder):
        raise ValueError('文件夹缺少名为 .encounter 的空文件，无法打开遭遇战脚本。')
    files = sorted(scripts_in(folder))
    if not 1 <= len(files) <= 5 or any(p.name.lower() != f'p{i}.hbrf'
                                      for i, p in enumerate(files, 1)):
        raise ValueError('阶段文件必须从 P1.hbrf 开始连续编号，最多到 P5.hbrf。')
    phases = []
    for i, path in enumerate(files, 1):
        script = m.load_hbrf(path)
        validate_phase(script, i)
        if phases and script.roles != phases[0].roles:
            raise ValueError(f'P{i} 的角色或技能顺序与 P1 不一致')
        phases.append(script)
    return phases


def load(folder):
    phases = load_phases(folder)
    actions, starts = [], {}
    for i, script in enumerate(phases, 1):
        starts[len(actions)] = i
        actions.extend(script.actions)
    return m.BattleScript(phases[0].roles, actions), starts


@contextmanager
def _staging_directory(folder):
    # Windows 同卷移动会保留 ACL。用普通目录继承目标权限，避免
    # TemporaryDirectory 的 0o700 使管理员保存的文件仅管理员可用。
    stage = folder / f'.encounter-stage-{uuid4().hex}'
    stage.mkdir()
    try:
        yield stage
    finally:
        rmtree(stage)


def save(folder, phases, metadata):
    if not 1 <= len(phases) <= 5:
        raise ValueError('遭遇战需要 1 至 5 个阶段')
    folder.mkdir(exist_ok=True)
    marker = folder / '.encounter'
    with _staging_directory(folder) as stage:
        for i, script in enumerate(phases, 1):
            validate_phase(script, i)
            m.save_hbrf(script, stage / f'P{i}.hbrf', metadata)
        pending = list(stage.glob('*.hbrf'))
        if not marker.exists():
            flag = stage / '.encounter'
            flag.touch()
            if os.name == 'nt' and not ctypes.windll.kernel32.SetFileAttributesW(str(flag), 2):
                raise ctypes.WinError()
            pending.append(flag)
        elif not marker.is_file():
            raise ValueError('.encounter 必须是文件')
        # 单独保留备份，回滚失败时也不会被临时目录自动清理。
        backup = Path(mkdtemp(dir=folder, prefix='.encounter-backup-'))
        moved, installed = [], []
        try:
            for path in scripts_in(folder):
                path.rename(backup / path.name)
                moved.append(path)
            for path in pending:
                dest = folder / path.name
                path.rename(dest)
                installed.append(dest)
        except Exception:
            for path in installed:
                path.unlink()
            for path in moved:
                (backup / path.name).rename(path)
            backup.rmdir()
            raise
        for path in moved:
            (backup / path.name).unlink()
        backup.rmdir()
