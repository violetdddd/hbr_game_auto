from window_operation import click_in_game
from config import settings
from config import positions as pos
from config import templates as tpl
from vision.images import load_template
from fight import fight
from utils import wait_and_click, detect_button, wait_until
import time
import logging

log = logging.getLogger('hbr.repetition')

# 定义一局最多等待20min
MAX_TIME = 20*60

# 用于反复多次刷体力
def repeat_fight(game, fight_config, times, ticket="stone", *, auto_mode="none"):
    if times < 1:
        raise ValueError("战斗次数必须至少为1")
    if ticket not in ("stone", "ticket", "spare"):
        raise Exception("入场券格式不正确，请填写stone, ticket或spare")
    """从使用体力位置开始循环"""
    def repeat_one_time():
        nonlocal counter
        time.sleep(1)
        if ticket == "ticket":  # 后续其他票要更新支持
            wait_and_click(game, load_template(tpl.ticket_orb_fig))
        elif ticket == "stone":
            wait_and_click(game, load_template(tpl.stone_tili_fig))
        elif ticket == "spare":
            wait_and_click(game, load_template(tpl.stone_spare_fig))
        wait_and_click(game, load_template(tpl.OK_fig))
        wait_and_click(game, load_template(tpl.use_most_fig))
        wait_and_click(game, load_template(tpl.OK_fig))

        log.info("进行第 %d 次战斗", counter)
        counter += 1

    counter = 1
    repeat_one_time()
    time.sleep(0.5)
    # 第一次战斗应用自动战斗设定
    wait_and_click(game, load_template(tpl.go_for_fight_fig))
    if fight_config is not None:
        fight(game, fight_config, auto_mode=auto_mode)

    # 后续战斗沿用游戏内的自动战斗状态
    for i in range(times-1):
        wait_and_click(game, load_template(tpl.again_fig), 
                       click_blank=True, timeout=MAX_TIME, 
                       warning="重复战斗中未匹配到重新开始按钮")

        repeat_one_time()
        if fight_config is not None:
            fight(game, fight_config)

def card_game(game, times):
    def home_condition():
        pt = detect_button(game, load_template(tpl.home_cardgame_fig))
        if pt:
            return pt

        click_in_game(game, pos.no_where)
        return None
    
    if times < 1:
        raise ValueError("刷取次数必须至少为1")
    for i in range(times):
        start_time = time.time()
        # 游戏每次会回到上次进入战斗的界面，认为一定能找到31C战斗
        wait_and_click(
            game,
            load_template(tpl.eazy_31C_fig),
            warning="未检测到31C战斗入口"
        )
        time.sleep(1)
        # 点击开始挑战
        wait_and_click(game, load_template(tpl.tiaozhan_fig))
        # 随便等一会自动打牌
        log.info("开始第 %d 次打牌，等待自动结束中", i+1)
        time.sleep(60)

        # 检测是否结束战斗，超20min没结束则报错退出
        wait_until(lambda: detect_button(game, load_template(tpl.end_cardgame_fig)),
                   timeout=MAX_TIME,
                   interval=5,
                   warning="没成功结束31C战斗")
        log.info("第 %d 次打牌自动战斗结束", i+1)

        # 等待奖励领取完毕并检测是否回到主页面
        wait_until(home_condition,
                   timeout=MAX_TIME,
                   interval=1,
                   warning="战斗结束后没回到主界面")
        log.info("第 %d 次打牌刷取完成，总计用时约 %.1f 分钟", i + 1, (time.time() - start_time) / 60)

if __name__ == "__main__":
    pass