"""遭遇战子进程入口。"""
import json
import logging
from pathlib import Path
import sys
import time

from config import positions as pos, settings, templates as tpl
from config.cards import CARD_DESCRIPTIONS
from hbrf.encounter import load_phases
from paths import ASSETS_DIR, TEMPLATE_DIR
from utils import detect_button, match_template, wait_and_click, wait_until
from vision.images import load_template
from window_operation import capture_window, click_in_game

log = logging.getLogger(__name__)
REFRESH_LIMIT = 5
MAX_ENCOUNTER_RESTARTS = 100

# 键为 GUI 传入的文件名。列表中各模板必须在同一列同时匹配。
CARD_DIR = ASSETS_DIR / 'encounter'
TEMPLATE_FOR_CARDS = {
    'debuff_attack300.png': ['attack.png', CARD_DIR / 'debuff_attack300.png'],
    'debuff_sp5.png': ['sp5.png', CARD_DIR / 'debuff_sp5.png'],
    'deffence.png': ['defence.png'],
    'DP.png': ['DP.png'],
    'enemy.png': ['enemy.png'],
    'high.png': ['high.png'],
    'morale.png': ['morale.png'],
    'OD50.png': ['OD.png', CARD_DIR / 'OD50.png'],
    'OD_attack500.png': ['attack.png', CARD_DIR / 'OD_attack500.png'],
    'OD_sp5.png': ['sp5.png', CARD_DIR / 'OD_sp5.png'],
    'quick.png': ['quick.png'],
    'remove_attack100.png': ['attack.png', CARD_DIR / 'remove_attack100.png'],
    'remove_debuff.png': ['remove_debuff.png'],
    'remove_OD20.png': ['OD.png', CARD_DIR / 'remove_OD20.png'],
    'remove_sp5.png': ['sp5.png', CARD_DIR / 'remove_sp5.png'],
}


def card_template(path):
    path = TEMPLATE_DIR / 'encounter' / path
    image = load_template(path)
    # 共享图标的卡牌额外匹配展示图下方的效果文字。
    return image[430:680, 40:430] if path.parent == CARD_DIR else image


class NoTargetCard(Exception):
    """最后一组卡牌也已确认没有目标。"""


def select_card(game, phase, filenames):
    """用同一帧从左到右检查三列，点击首个允许的卡牌。"""
    if not filenames:
        log.info('本轮没有特定卡牌需求，进行自动选牌')
        click_card_auto(game)
        time.sleep(3)
        return True

    targets = {}
    for name in filenames:
        if not TEMPLATE_FOR_CARDS.get(name):
            raise ValueError(f'未配置卡牌模板：{name}')
        targets[name] = [card_template(path) for path in TEMPLATE_FOR_CARDS[name]]
    screenshot = capture_window(game)
    width = screenshot.shape[1]
    for i, position in enumerate((pos.left_card, pos.middle_card, pos.right_card)):
        column = screenshot[:, width * i // 3:width * (i + 1) // 3]
        for name, templates in targets.items():
            if all(match_template(template, column) for template in templates):
                log.info('P%d 选择第 %d 张卡牌：%s', phase, i + 1,
                         CARD_DESCRIPTIONS.get(name, Path(name).stem))
                click_in_game(game, position)
                return True
    return False


def click_card_auto(game):
    width, height = settings.current_resolution
    wait_and_click(game, load_template(tpl.auto_off_fig), region=(0, 0, width // 4, height),
                   warning='选牌界面未检测到自动选牌按钮')


def refresh_cards(game):
    """在游戏窗口右侧三分之一点击刷新，等待卡牌动画结束。"""
    width, height = settings.current_resolution
    left = width * 2 // 3
    wait_and_click(game, load_template(tpl.refresh_card_fig),
                   region=(left, 0, width - left, height // 2), offset_x=30,
                   warning='未检测到刷新卡牌按钮')
    time.sleep(2.5)


def restart_encounter(game):
    """从选牌界面撤退，重新出击。P1 的战斗就绪检测由 fight 负责。"""
    from fight import detect_start_button

    click_card_auto(game)
    wait_until(lambda: detect_start_button(game), timeout=300, warning='撤退前未检测到回合结束按钮')
    for template, step in (
        (tpl.back_fig, '返回'),
        (tpl.retreat_fig, '撤退'),
        (tpl.OK_fig, '确认撤退'),
        (tpl.start_encounter_fig, '开始遭遇战'),
        (tpl.OK_fig, '确认开始遭遇战'),
    ):
        log.info('遭遇战重开：%s', step)
        wait_and_click(game, load_template(template), warning=f'未检测到「{step}」按钮')

    log.info('遭遇战重开：出击')
    deploy = load_template(tpl.go_for_fight_fig)
    if wait_and_click(game, deploy, timeout=2, raise_error=False) is None:
        wait_and_click(game, load_template(tpl.card_team_fig), warning='未检测到选队按钮')
        wait_and_click(game, deploy, warning='选队后未检测到出击按钮')


def choose_with_refresh(game, phase, filenames, remaining, no_card_policy='restart'):
    while True:
        result = select_card(game, phase, filenames)
        if result:
            return remaining
        if not filenames:
            raise RuntimeError('任意卡牌模式下未能选牌，请检查选牌界面')
        if remaining == 0:
            if phase == 4 and no_card_policy == 'restart_except_p4':
                log.info('P4 刷新次数已用完，未找到目标卡牌，自动选牌后继续运行')
                click_card_auto(game)
                time.sleep(3)
                return remaining
            raise NoTargetCard(phase)
        refresh_cards(game)
        remaining -= 1
        log.info('P%d 已刷新，本轮剩余 %d 次刷新机会', phase, remaining)


def wait_for_card_selection(game, phase):
    log.info('正在等待选牌界面')
    marker = load_template(tpl.card_selecting_fig)
    next_click = time.monotonic() + 1

    def check():
        nonlocal next_click
        if detect_button(game, marker):
            return True
        if time.monotonic() >= next_click:
            click_in_game(game, pos.no_where, jitter=5, sleep=False)
            next_click = time.monotonic() + 1
        return False

    wait_until(check, timeout=300, warning=f'P{phase} 未检测到选牌界面')
    time.sleep(1.5)


def run_round(game, phases, cards, auto_mode, no_card_policy='restart'):
    from run_battle import fight_with_od_retry

    positions = None
    remaining = REFRESH_LIMIT
    for number, script in enumerate(phases, 1):
        log.info('开始遭遇战 P%d（共 %d 阶段）', number, len(phases))
        positions = fight_with_od_retry(game, script, auto_mode=auto_mode if number == 1 else 'none',
                                        last_positions=positions)
        if number <= 4:
            wait_for_card_selection(game, number)
            remaining = choose_with_refresh(game, number, cards[number-1], remaining, no_card_policy)
    return positions


def run_encounter(game, phases, cards, auto_mode, no_card_policy='restart'):
    if no_card_policy not in ('restart', 'stop', 'restart_except_p4'):
        raise ValueError('未知的无目标卡牌处理方式')
    for restarts in range(MAX_ENCOUNTER_RESTARTS + 1):
        try:
            return run_round(game, phases, cards, auto_mode, no_card_policy)
        except NoTargetCard as error:
            log.info('P%d 未找到目标卡牌，已用完本轮刷新次数', error.args[0])
            if no_card_policy == 'stop':
                raise
            if restarts == MAX_ENCOUNTER_RESTARTS:
                log.info('已达到自动重开上限（%d 次），停止本次遭遇战', restarts)
                raise
            log.info('退出本轮遭遇战并重新开始（第 %d/%d 次重开）',
                     restarts + 1, MAX_ENCOUNTER_RESTARTS)
            restart_encounter(game)


def main():
    from window_operation import find_window

    logging.basicConfig(level=logging.INFO, format='%(asctime)s [%(levelname)s] %(message)s',
                        datefmt='%H:%M:%S', stream=sys.stdout, force=True)
    folder, auto_mode, title, raw_cards, no_card_policy = sys.argv[1:]
    phases = load_phases(Path(folder))
    cards = json.loads(raw_cards)
    if len(cards) != min(4, len(phases)):
        raise ValueError('遭遇战阶段数量已变化，请重新启动战斗')
    game = find_window(title)
    settings.set_resolution(settings.detect_resolution(game))
    try:
        run_encounter(game, phases, cards, auto_mode, no_card_policy)
    except NoTargetCard:
        sys.exit(20)


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        print('用户中断遭遇战', flush=True)
        sys.exit(130)
