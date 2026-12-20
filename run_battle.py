import sys
from hbrf import model as m
from window_operation import find_window
from config import settings
import logging


MAX_RETRY = 100


def fight_with_od_retry(game, script, auto_mode, last_positions=None):
    """OD 不足时重试当前战斗，每次沿用这场战斗的初始站位。"""
    from fight import fight, restart_battle

    for attempt in range(1, MAX_RETRY + 1):
        try:
            return fight(game, script, auto_mode=auto_mode if attempt == 1 else 'none',
                         last_positions=last_positions)
        except m.ODRetryRequired as error:
            if attempt == MAX_RETRY:
                raise RuntimeError(f"凹追击失败，已达到最大尝试次数 {MAX_RETRY}") from error
            restart_battle(game, attempt, error)


def main():
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s [%(levelname)s] %(name)s: %(message)s',
        datefmt='%H:%M:%S',
        stream=sys.stdout,
        force=True
    )

    path, repeated, count, ticket, auto_mode, title = sys.argv[1:]
    script = m.load_hbrf(path)
    game = find_window(title)
    settings.set_resolution(settings.detect_resolution(game))
    need_ao = any(isinstance(action, m.CheckOD) for action in script.actions)

    if repeated == '1':
        if need_ao:
            raise ValueError("重复刷取光球不支持凹追击检查")
        from repetition import repeat_fight
        repeat_fight(game, script, int(count), ticket=ticket, auto_mode=auto_mode)
    else:
        fight_with_od_retry(game, script, auto_mode)

if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        print('\n用户中断战斗', flush=True)
        sys.exit(130)
