"""
HBRTool desktop GUI. Put this file in the project root beside fight.py and hbrf/.
Requires: pip install PySide6. Game automation dependencies are only imported when running a fight.
"""
from __future__ import annotations
import json
from functools import lru_cache
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QMenu, QProgressBar
from ui_theme import MAIN_STYLE, OD_COLORS, SUCCESS, WARNING, DANGER
import re
import subprocess
import signal
import os
import sys
import ctypes
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Thread
from PySide6.QtCore import Qt, QThread, Signal, QSize, QTimer, QEvent
from PySide6.QtGui import QIcon, QPixmap, QPainter, QPainterPath
from PySide6.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QGridLayout, QLabel, QPushButton, QComboBox, QSpinBox, QDoubleSpinBox, QLineEdit, QScrollArea,
    QFileDialog, QMessageBox, QDialog, QCheckBox, QGroupBox,
    QTabWidget, QTabBar, QTextEdit, QFormLayout, QInputDialog, QSizePolicy,
    QDialogButtonBox)
from config import settings
from config.cards import CARD_DESCRIPTIONS
from updater import APP_VERSION, install_after_exit, is_update_ready, prepare_update

from paths import APP_DIR, ROOT_DIR, SCRIPTS_DIR
ROOT = ROOT_DIR
SCRIPTS = SCRIPTS_DIR
DATA = ROOT / 'assets' / 'char-data'
IMAGES = ROOT / 'assets' / 'char-images'
ICONS = ROOT / 'assets' / 'icons'

# Database layout: each team JSON maps character names to character records.
# Each character has style, skill.common, and skill[style_name].
# 优先采用国服命名
def display_name(record, fallback=''):
    names = record.get('names', {})
    return names.get('zh-CN-CN') or names.get('zh-CN') or record.get('value', fallback)

# 获得主动技能列表
def active_skill_names(group):
    # Nested "passive skill" and "command action" are not normal skill buttons.
    if not isinstance(group, dict):
        return []
    return [skill.get('value', name) for name, skill in group.items()
            if isinstance(skill, dict) and 'sp' in skill and name not in ('passive skill', 'command action')]


@dataclass
class Style:
    name: str                   # canonical character name (HBRF identifier)
    english: str
    sid: str
    title: str                  # canonical style title
    team: str
    tier: str
    elements: list[str] = field(default_factory=list)
    skills: list[str] = field(default_factory=list)  # 风格特有技能
    image: Path | None = None
    label: str = ''             # 保存国服角色名
    localized_title: str = ''   # 保存国服风格名


class Catalog:
    def __init__(self):
        self.styles: list[Style] = []
        self.common_global: list[str] = []  # 光球等通用技能的value
        self.common_by_name: dict[str, list[str]] = {}  # 角色特有的技能value
        self.skill_data = {}  # 技能value查找技能名称、sp等数据
        self.command_styles = set()  # 保存是ADM的角色名和风格名
        self.switch_pairs = {}  # [角色名，技能名] = 切换后技能名
        self.special_styles = {}  # 保存所有'exclude'中字典
        special_file = DATA / 'special_skills.json'
        if special_file.exists():
            special = json.loads(special_file.read_text(encoding='utf-8'))
            self.special_styles = special.get('exclude', {})
            for character, groups in special.get('switchable', {}).items():
                for style_name, entries in groups.items():
                    for name, entry in entries.items():
                        self.switch_pairs[(character, entry["value"])] = entry['link']
        if not DATA.exists():
            return
        for path in sorted(DATA.glob('*.json')):
            raw = json.loads(path.read_text(encoding='utf-8'))
            if path.stem == 'common_skills':
                self.common_global = [x['value'] for x in raw.get('defaultSkills', [])
                                      if isinstance(x, dict) and 'value' in x]
                for x in raw.get('defaultSkills', []):
                    if isinstance(x, dict) and 'value' in x: self.skill_data[x['value']] = x
            elif path.stem != 'special_skills':
                self._load_team(raw, path.stem)

    def _load_team(self, raw, team):
        # 对每个角色
        for character_key, ch in raw.items():
            if not isinstance(ch, dict):
                continue
            name = ch.get('value', character_key)
            english = ch.get('english name', '')
            # 存储角色通用的技能
            groups = ch.get('skill', {})
            common = active_skill_names(groups.get('common', {}))
            self.common_by_name[name] = list(dict.fromkeys(common))
            for group in groups.values():
                if isinstance(group, dict):
                    for key, entry in group.items():
                        if isinstance(entry, dict) and 'sp' in entry:
                            self.skill_data[entry.get('value', key)] = entry
            # 存储风格特有的技能
            for style_key, entry in ch.get('style', {}).items():
                sid_value = entry.get('id', '')
                ids = sid_value if isinstance(sid_value, list) else [sid_value]
                title = entry.get('value', style_key)
                skills = active_skill_names(groups.get(style_key, {}))
                # 司令的鬼神化和waki的魔界骑兵忽略
                if title == "希望的晨曦" and "鬼神化" in skills:
                    skills.remove("鬼神化")
                if title == "高傲魔王的凱旋歸來" and "魔界騎兵起動！" in skills:
                    skills.remove("魔界騎兵起動！")
                command_group = groups.get(style_key, {}).get('command action', {})
                if isinstance(command_group, dict) and command_group:
                    self.command_styles.add((name, title))
                    for key, entry_command in command_group.items():
                        # 会多次加入指挥行动进skill_data，但会覆盖没影响
                        if isinstance(entry_command, dict) and 'sp' in entry_command:
                            skills.insert(0, entry_command.get('value', key))
                            self.skill_data[entry_command.get('value', key)] = entry_command
                # 生成风格Style类
                for sid in ids:
                    # 可怜只保留009-1
                    if title == "CODE:Virtual Killer" and sid == "009-2":
                        continue
                    sid = str(sid)
                    image_path = IMAGES / team / english / f'{sid}.webp'
                    self.styles.append(Style(
                        name=name, english=english, sid=sid, title=title,
                        team=team, tier=str(entry.get('tier', '')),
                        elements=list(entry.get('ele', [])), skills=skills,
                        image=image_path if image_path.is_file() else None,
                        label=display_name(ch, name),
                        localized_title=display_name(entry, title)))

    # 风格可以使用的技能列表
    def skills_for(self, style):
        if style is None:
            return []
        return list(dict.fromkeys(style.skills +
                                  self.common_by_name.get(style.name, []) +
                                  self.common_global))

    # 确保ADM的默认是指挥行动   
    def default_action(self, style):
        if style is None: return '普通攻击'
        # Styles containing the command action cannot use an ordinary attack.
        return '指揮行動' if (style.name, style.title) in self.command_styles else '普通攻击'

    # 排除暗四妹的ex主动技能
    @staticmethod
    def is_dark_simei(style):
        return style is not None and style.english == 'Yotsuha_Ohshima' and style.title == '裊裊溫泉樂'

    def hbrf_skills_for(self, style):
        from hbrf.model import SIMEI_PURSUIT_SKILL
        excluded = [self.special_for(style)]
        if self.is_dark_simei(style):
            excluded.append(SIMEI_PURSUIT_SKILL)
        return [skill for skill in self.skills_for(style) if skill not in excluded]

    # 确认目标风格是否是有特殊前排技能的风格，并返回特殊技能名称
    def special_for(self, style):
        return self.special_styles.get(style.name, {}).get(style.title) if style else None

    # 给出选择技能下拉栏里的技能名称（有sp显示）
    def skill_label(self, name):
        if name == '普通攻击': return '普通攻击'
        if name == '指揮行動': return '指挥行动'
        if name in ('切换姿态', '鬼神化'): return f'{name}（特殊行动）'
        data = self.skill_data.get(name, {})
        localized = display_name(data, name)
        return f'{localized}（{data.get("sp", "?")} SP）'
    
    # 给出技能的国服简称
    def skill_zh(self, name):
        return display_name(self.skill_data.get(name, {}), name)

    # 确认目标风格的技能是否是可切换的
    def linked(self, style, skill):
        return self.switch_pairs.get((style.name, skill)) if style else None

    # 根据筛选条件找到目标风格，返回Style类
    def find_style(self, team, english, sid):
        return next((s for s in self.styles if s.team == team and
                     s.english == english and s.sid == str(sid)), None)

@lru_cache(maxsize=768)
def round_pixmap(path, size=76):
    ratio = 2
    pixel_size = size * ratio
    out = QPixmap(pixel_size, pixel_size)
    out.fill(Qt.GlobalColor.transparent)
    if path and Path(path).exists():
        src = QPixmap(str(path))
        if not src.isNull():
            src = src.scaled(
                pixel_size, pixel_size,
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation
            )
            painter = QPainter(out)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            mask = QPainterPath()
            mask.addEllipse(0, 0, pixel_size, pixel_size)
            painter.setClipPath(mask)
            painter.drawPixmap(0, 0, src)
            painter.end()
    out.setDevicePixelRatio(ratio)
    return out

TEAM_ORDER = ['31A', '31B', '31C', '31D', '31E', '31F',
              '31X', '30G', '19A', 'Command', '31AB', 'P5R']


class NoWheelComboBox(QComboBox):
    """Keep mouse-wheel scrolling from accidentally changing turn actions."""
    def wheelEvent(self, event):
        event.ignore()

ELEMENT = {"Fire": "火", "Ice": "冰", "Thunder": "雷", "Dark": "暗", "Light": "光", "Void": "虚"}
def element_zh(element):
    return ELEMENT.get(element, "无")

ENCOUNTER_CARDS = ROOT / 'assets' / 'encounter'


def card_name(filename):
    return CARD_DESCRIPTIONS.get(filename, Path(filename).stem) if filename else '任意'


def card_names(filenames):
    return '、'.join(card_name(name) for name in filenames) or '任意'


class EncounterCardButton(QPushButton):
    def __init__(self, source):
        super().__init__()
        ratio = 2
        size = source.size().scaled(300, 280, Qt.AspectRatioMode.KeepAspectRatio)
        self.preview = source.scaled(size * ratio, Qt.AspectRatioMode.KeepAspectRatio,
                                     Qt.TransformationMode.SmoothTransformation)
        self.preview.setDevicePixelRatio(ratio)
        self.setFixedSize(size + QSize(6, 6))
        self.setCheckable(True)
        self.setStyleSheet('QPushButton {padding: 0; border-radius: 0; border: 3px solid transparent;}'
                           'QPushButton:checked {border-color: #1976e8;}')

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawPixmap(self.rect().adjusted(3, 3, -3, -3), self.preview)
        painter.end()


class EncounterCardDialog(QDialog):
    def __init__(self, parent, phase, selected):
        super().__init__(parent)
        self.setWindowTitle(f'P{phase} · 选择卡牌效果')
        self.resize(810, 670)
        self.filenames = list(selected)
        self.card_buttons = []
        layout = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        panel = QWidget()
        grid = QGridLayout(panel)
        grid.setContentsMargins(3, 3, 3, 3)
        grid.setSpacing(4)
        grid.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter)
        scroll.setWidget(panel)
        layout.addWidget(scroll)
        for path in sorted(ENCOUNTER_CARDS.glob('*.png')):
            pixmap = QPixmap(str(path))
            if pixmap.isNull():
                continue
            button = EncounterCardButton(pixmap)
            button.setToolTip(card_name(path.name))
            button.setAccessibleName(card_name(path.name))
            button.setChecked(path.name in selected)
            button.toggled.connect(lambda checked, name=path.name: self.toggle_card(name, checked))
            self.card_buttons.append(button)
            grid.addWidget(button, *divmod(grid.count(), 4))
        if not grid.count():
            grid.addWidget(QLabel('暂无可用卡牌，请将 PNG 放入 assets/encounter 文件夹。'), 0, 0)
        buttons = QDialogButtonBox()
        buttons.addButton('清除选择', QDialogButtonBox.ButtonRole.ResetRole).clicked.connect(self.clear_cards)
        buttons.addButton('取消', QDialogButtonBox.ButtonRole.RejectRole)
        buttons.addButton('确定', QDialogButtonBox.ButtonRole.AcceptRole).setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def toggle_card(self, name, checked):
        if checked:
            self.filenames.append(name)
        else:
            self.filenames.remove(name)

    def clear_cards(self):
        for button in self.card_buttons:
            button.setChecked(False)
        self.filenames.clear()


class StyleDialog(QDialog):
    # Only dropdown filters persist between dialog instances; keyword searches do not.
    last_filters = ('SS/SSR', None, None)
    CELL = 100

    def __init__(self, catalog, occupied, parent=None):
        super().__init__(parent)
        self.catalog, self.chosen, self.occupied = catalog, None, occupied
        self.setWindowTitle('选择风格')
        self.resize(900, 650)
        # box行堆积排列控件，只负责管理位置，不负责显示widget
        layout = QVBoxLayout(self)  # 传self的顶层垂直布局
        filters = QHBoxLayout()  # 上端的筛选相关控件，水平布局
        # 搜索框建立与加入布局
        self.search = QLineEdit(); self.search.setPlaceholderText('搜索角色 / 风格')
        filters.addWidget(self.search, 3)
        self.tier = QComboBox(); self.element = QComboBox(); self.team = QComboBox()
        self.tier.addItem('稀有度：SS/SSR', 'SS/SSR')  # item有text和data和index三个属性
        self.tier.addItem('稀有度：全部', None)
        for tier in sorted({x.tier for x in catalog.styles if x.tier}):
            self.tier.addItem(f'稀有度：{tier}', tier)
        self.element.addItem('属性：全部', None)
        self.element.addItem('属性：无', 'None')
        for element in sorted({e for x in catalog.styles for e in x.elements if e}):
            self.element.addItem(f'属性：{element_zh(element)}', element)
        self.team.addItem('队伍：全部', None)
        for team in sorted({x.team for x in catalog.styles if x.team},
                           key=lambda x: (TEAM_ORDER.index(x) if x in TEAM_ORDER else len(TEAM_ORDER), x)):
            self.team.addItem(f'队伍：{team}', team)
        for combo, value in zip((self.tier, self.element, self.team), self.last_filters):
            ix = combo.findData(value)
            if ix >= 0: combo.setCurrentIndex(ix)
            filters.addWidget(combo)
        layout.addLayout(filters)
        # 下侧的风格显示，QScrollArea → content(QWidget) → QGridLayout
        self.scroll = QScrollArea(); self.scroll.setWidgetResizable(True)
        self.content = QWidget(); self.grid = QGridLayout(self.content)
        self.grid.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.grid.setSpacing(5)
        self.scroll.setWidget(self.content); layout.addWidget(self.scroll)
        self.buttons = []  # 存储风格图片
        self.columns = 0
        self.search.textChanged.connect(self.refresh)
        for c in (self.tier, self.element, self.team):
            c.currentIndexChanged.connect(self._filter_changed)
        self.refresh()
        # Initial viewport geometry is not valid until Qt has shown the dialog.
        QTimer.singleShot(0, self._reflow)
        self.scroll.viewport().installEventFilter(self)

    # 刚显示出时自动调用
    def showEvent(self, event):
        super().showEvent(event)
        QTimer.singleShot(0, self._reflow)

    # 监视滚动区域viewport面积变化
    def eventFilter(self, watched, event):
        if watched is self.scroll.viewport() and event.type() == QEvent.Type.Resize:
            QTimer.singleShot(0, self._reflow)
        return super().eventFilter(watched, event)

    def _filter_changed(self):
        StyleDialog.last_filters = (self.tier.currentData(), self.element.currentData(), self.team.currentData())
        self.refresh()

    def refresh(self):
        # 清除旧布局
        while self.grid.count():
            item = self.grid.takeAt(0)
            if item.widget(): item.widget().deleteLater()
        tier, element, team = self.tier.currentData(), self.element.currentData(), self.team.currentData()
        items = [s for s in self.catalog.styles if s.name not in self.occupied
                 and (tier is None or (s.tier in ('SS', 'SSR') if tier == 'SS/SSR' else s.tier == tier))
                 and (element is None or (not s.elements if element == 'None' else element in s.elements))
                 and (team is None or s.team == team)
                 and self.search.text().lower() in f'{s.name} {s.label} {s.title} {s.localized_title} {s.sid} {s.english}'.lower()]
        self.buttons = []
        if not items:
            self.grid.addWidget(QLabel('没有匹配的风格；请检查数据库字段或筛选条件。'), 0, 0)
        else:
            # Keep character/style order within each team; never order by filter results.
            items.sort(key=lambda s: TEAM_ORDER.index(s.team) if s.team in TEAM_ORDER else len(TEAM_ORDER))
            for style in items:
                b = QPushButton()
                b.setFixedSize(94, 94)
                b.setIcon(QIcon(round_pixmap(style.image, 80)))
                b.setIconSize(QSize(80, 80))
                b.setToolTip(f'{style.label} · {style.localized_title}\n{style.team} / {style.tier} / {style.sid}')
                b.clicked.connect(lambda _=False, selected=style: self.select(selected))
                self.buttons.append(b)
            self._reflow()

    # 面积变化时重新自适应调整布局
    def _reflow(self):
        if not self.buttons: return
        width = self.scroll.viewport().width()
        margins = self.grid.contentsMargins()
        available = max(1, width - margins.left() - margins.right())
        columns = max(1, (available + self.grid.horizontalSpacing()) // (94 + self.grid.horizontalSpacing()))
        # 面积变化但较小，不改变布局
        if columns == self.columns and self.grid.count() == len(self.buttons): return
        self.columns = columns
        while self.grid.count(): self.grid.takeAt(0)
        for i, button in enumerate(self.buttons):
            self.grid.addWidget(button, i // columns, i % columns)

    # 整个对话框尺寸变化时调用
    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._reflow()

    # 绑定在风格图片上，被点击时结束窗口返回accept并保存被选中的style
    def select(self, style):
        self.chosen = style
        self.accept()

class TurnRow(QGroupBox):
    # 一般回合内行动控件，能够向主界面emit删除、复制和自己的信号
    remove_requested = Signal(object)
    copy_requested = Signal(object)
    move_requested = Signal(object, int)
    def __init__(self, parent_editor, state=None):
        super().__init__('回合')
        self.setObjectName('turnRow')  # 用于单独改变背景颜色
        self.editor = parent_editor
        # turnrow中单独保存属于哪一个team，来源于state或当前tab
        self.team = (state or {}).get('team', parent_editor.current_team)
        outer = QVBoxLayout(self)
        # head包括turn，od，bonus，追加，发动od和凹追击，以及信号控件
        head = QHBoxLayout()
        self.turn_no = NoWheelComboBox(); self.turn_no.addItems([f'T{i}' for i in range(1, 21)])
        self.extra = NoWheelComboBox(); self.extra.addItems(['普通回合', '追加回合'])
        self.bonus = NoWheelComboBox(); self.bonus.setMinimumWidth(155); self.bonus.addItem('无 Bonus')
        self.bonus.currentIndexChanged.connect(self.update_background)
        # 需要把index的0到6映射为-3到3
        self.od = NoWheelComboBox(); self.od.addItems(['无 OD', '前置 OD1', '前置 OD2', '前置 OD3', '后置 OD1', '后置 OD2', '后置 OD3'])
        # od变化要影响bonus选择
        self.od.currentIndexChanged.connect(self.refresh_bonus)
        self.od.currentIndexChanged.connect(self.refresh_check_od)
        # OD发动设置和凹追击
        self.activate_od = QCheckBox('发动')
        self.activate_od.toggled.connect(self.refresh_check_od)
        self.check_od = QCheckBox('须凹追击')
        self.check_od.setEnabled(False)
        
        for w in (self.turn_no, self.extra, self.bonus, self.od, self.activate_od, self.check_od):
            head.addWidget(w)
        head.addStretch(1)
        for label, callback in [('↑',lambda: self.move_requested.emit(self,-1)),('↓',lambda: self.move_requested.emit(self,1)),
                                ('复制',lambda: self.copy_requested.emit(self)),('删除',lambda: self.remove_requested.emit(self))]:
            b = QPushButton(label); b.clicked.connect(callback); head.addWidget(b)
        # 右上角标index
        self.index_label = QLabel(); self.index_label.setStyleSheet('color: #7A8494; font-size: 9pt;'); head.addWidget(self.index_label)
        outer.addLayout(head)
        # body部分是role，skill和target
        body = QHBoxLayout()
        self._front_swap_source = None  # 存储第一次点击的source
        self.position_buttons = []
        self.roles, self.skills, self.targets = [], [], []
        for i in range(3):
            col = QVBoxLayout()
            r = NoWheelComboBox(); s = NoWheelComboBox(); t = NoWheelComboBox()
            # 角色变化要影响技能选择
            r.currentIndexChanged.connect(lambda _=0, index=i: self._role_changed(index))
            position_button = QPushButton(f'前排 {i+1}  ⇄')
            position_button.setToolTip('点击一个前排位置，再点击另一个位置以交换')
            position_button.clicked.connect(lambda _=False, index=i: self.select_front_swap(index))
            col.addWidget(position_button)
            self.position_buttons.append(position_button)
            # 技能变化（特殊技能）影响其他人技能选择
            s.currentIndexChanged.connect(lambda _=0, index=i: self._skill_changed(index))
            col.addWidget(r); col.addWidget(s); col.addWidget(t)
            body.addLayout(col)
            self.roles.append(r); self.skills.append(s); self.targets.append(t)
        outer.addLayout(body)
        if state: self.load_state(state)
        else: 
            self.refresh_roles()
            self.refresh_bonus()
            self.refresh_check_od()
        # 当tab不是当前turn row的team时冻结编辑
        self.set_team_frozen(self.team != self.editor.current_team)

    def set_team_frozen(self, frozen):
        """非当前编辑队伍的回合仅冻结角色/技能/目标，保留行操作。"""
        self._team_frozen = frozen
        for widget in [*self.roles, *self.skills, *self.position_buttons,
                       self.od, self.activate_od, self.check_od, self.bonus, self.extra, self.turn_no]:
            widget.setEnabled(not frozen)
        for i in range(len(self.targets)):
            self._skill_changed(i)
        # 由原有背景方法统一设置边框，避免OD背景覆盖冻结状态
        self.update_background()
        self.refresh_check_od()
        for button in self.findChildren(QPushButton):
            if button.text() in ('↑', '↓', '复制', '删除'):
                button.setEnabled(True)

    # 点击两个前排标题即可交换完整行动（角色、技能和目标）
    def select_front_swap(self, index):
        buttons = self.position_buttons
        # 第一次点击，储存在_front_swap_source中并显示选中样式
        if self._front_swap_source is None:
            self._front_swap_source = index
            buttons[index].setStyleSheet('QPushButton { background: #dbeafe; border: 1px solid #2563eb; }')
            return
        # 第二次点击，恢复_front_swap_source为空
        source = self._front_swap_source
        self._front_swap_source = None
        for button in buttons:
            button.setStyleSheet('')
        # 如果第二次和第一次点击相同则不换位
        if source == index:
            return
        # 第一次和第二次点击不同则换位
        moves = self.state()['moves']
        moves[source], moves[index] = moves[index], moves[source]
        self.refresh_roles(moves)

    # 所选角色去重，重复的旧的恢复为“选择角色”默认项，最后更新当前的skill
    def _role_changed(self, index):
        selected = self.roles[index].currentData()
        if selected:
            for j, other in enumerate(self.roles):
                if j != index and other.currentData() == selected:
                    other.blockSignals(True)
                    other.setCurrentIndex(0)
                    other.blockSignals(False)
                    self.update_skills(j)
        self.update_skills(index)

    def refresh_roles(self, saved=None):
        saved = saved or [(r.currentData(), s.currentData(), t.currentData()) for r,s,t in zip(self.roles,self.skills,self.targets)]
        # 更改现在可以选择的角色并还原已经选了的角色和技能
        for i, r in enumerate(self.roles):
            r.blockSignals(True); r.clear()
            r.addItem('选择角色', 0)
            # 确保只用当前tab的角色
            start = (self.team - 1) * 6
            for local, style in enumerate(self.editor.slots[start:start+6], 1):
                j = start + local
                if style: r.addItem(f'{local} · {self.editor.nickname(j)}', j)
            ix = r.findData(saved[i][0]); r.setCurrentIndex(ix if ix >= 0 else 0)
            r.blockSignals(False)
            self.update_skills(i, saved[i][1], saved[i][2])
        # 角色去重
        for i, r in enumerate(self.roles):
            if r.currentData():
                for j in range(i):
                    if self.roles[j].currentData() == r.currentData():
                        self.roles[j].blockSignals(True)
                        self.roles[j].setCurrentIndex(0)
                        self.roles[j].blockSignals(False)
                        self.update_skills(j)
        if getattr(self, '_team_frozen', False):  # frozen时不允许编辑
            for widget in [*self.roles, *self.skills, *self.targets, *self.position_buttons]:
                widget.setEnabled(False)

    def update_skills(self, i, skill=None, target=None):
        # 获取当前style，skill，target
        r, s = self.roles[i], self.skills[i]
        if skill is None: skill = s.currentData()
        slot = r.currentData() or 0
        style = self.editor.slots[slot - 1] if slot else None
        # 清除原skill并获取默认skill
        default = self.editor.catalog.default_action(style)
        s.blockSignals(True)
        s.clear()
        s.addItem(self.editor.catalog.skill_label(default) + '/无', default)
        # 添加其他skill
        for name in self.editor.catalog.hbrf_skills_for(style):
            if name != default: s.addItem(self.editor.catalog.skill_label(name), name)
        # 如果之前的选中的技能现在角色也有，则恢复技能，没有就默认技能
        ix = s.findData(skill)
        s.setCurrentIndex(ix if ix >= 0 else 0)
        s.blockSignals(False)
        self._skill_changed(i, target)

    # 普攻只允许选择敌人，指挥行动不指定目标
    def _skill_changed(self, i, target=None):
        skill = self.skills[i].currentData()
        t = self.targets[i]
        if target is None: target = t.currentData()
        t.blockSignals(True)
        t.clear(); t.addItem('无目标', None)
        command = skill == '指揮行動'
        if not command and skill != '普通攻击':
            for local, slot in enumerate(self.editor.team_indices(self.team), 1):
                if self.editor.slots[slot]:
                    t.addItem(f'{local} · {self.editor.nickname(slot + 1)}', slot + 1)
        if not command:
            # 怪物在内部先使用107, 108, 109避免和二队冲突
            t.addItem('左侧敌人', 107)
            t.addItem('中间敌人', 108)
            t.addItem('右侧敌人', 109)
        t.setCurrentIndex(max(0, t.findData(target)))
        t.blockSignals(False)
        t.setEnabled(not command and not getattr(self, '_team_frozen', False))

    # 更改od数时触发，用于更改bonus选项
    def refresh_bonus(self):
        previous = self.bonus.currentText()
        od = abs(self.od_value())
        self.bonus.blockSignals(True)
        self.bonus.clear()
        # 不处于od中
        if od == 0:
            self.bonus.addItem('无 Bonus')
            self.bonus.setEnabled(False)
        # 处于od中
        else:
            # 后置od多一个od前的选项
            if self.od_value() > 0:
                self.bonus.addItem(f'OD前')
            self.bonus.setEnabled(True)
            for j in range(1, od + 1):
                self.bonus.addItem(f'OD{od}-bonus{j}')

        selected = self.bonus.findText(previous)
        self.bonus.setCurrentIndex(selected if selected >= 0 else 0)
        self.bonus.blockSignals(False)
        self.update_background()

    # 根据head里的选项生成label
    def label_text(self):
        chunks = [self.turn_no.currentText()]
        
        if self.od_value() != 0: 
            prefix = "前置" if self.od_value() < 0 else "后置"
            bonus = self.bonus.currentText()
            chunks.append(prefix + (f'OD{abs(self.od_value())}-OD前' if bonus == 'OD前' else bonus))
        if self.extra.currentIndex(): chunks.append('追加')
        return '-'.join(chunks)

    # 传入实际写入hbrf的内容，匹配为head中相应选项
    @staticmethod
    def parse_label(label, execution_od=0):
        match = re.fullmatch(
            r'T(20|1\d|[1-9])(?:-(前置|后置)(OD([123])-bonus([123])|OD([123])-OD前))?(-追加)?',
            label
        )
        if not match:
            QMessageBox.warning(None, 'hbrf识别失败', f'无法识别回合标签：{label}\n已默认设置为T1。')
            return dict(turn=0, extra=0)

        turn, direction, bonus_text, level, bonus, post_level, extra = match.groups()
        level = int(level or post_level or 0)

        # bonus超出od范围
        if bonus and int(bonus) > level:
            QMessageBox.warning(None, 'hbrf识别失败', f'回合bonus超出OD范围：{label}\n已设置为默认bonus选项。')
            return dict(turn=int(turn)-1, extra=int(bool(extra)))

        # 前置od出现“OD”前选项
        if direction == '前置' and post_level:
            QMessageBox.warning(None, 'hbrf识别失败', f'无法识别回合标签：{label}\n已默认设置为T1。')
            return dict(turn=0, extra=0)

        # 把level还原为0-6的od
        if execution_od:
            if not direction or level != abs(execution_od) or (execution_od < 0) != (direction == '前置'):
                QMessageBox.warning(None, 'hbrf识别失败', f'无法识别回合标签：{label}\n已默认设置为T1。')
                return dict(turn=0, extra=0)
            od = -execution_od if execution_od < 0 else execution_od + 3
        else:
            od = (level if direction == '前置' else level + 3) if direction else 0

        return dict(
            turn=int(turn)-1,
            extra=int(bool(extra)),
            od=od,
            bonus_text='OD前' if post_level else (bonus_text or '无 Bonus'),
        )

    # index 0到6 转换为hbrf的 -3到3
    def od_value(self):
        ix = self.od.currentIndex()
        return 0 if ix == 0 else -ix if ix <= 3 else ix - 3

    # 若check了发动选框则返回hbrf中的-3到3指令，否则不发动od
    def execution_od(self):
        return self.od_value() if self.activate_od.isChecked() else 0

    # 凹追击需要在execution_od情况下才允许勾选
    def refresh_check_od(self):
        def set_checkbox_color(checkbox, enabled):
            if enabled:
                checkbox.setStyleSheet("QCheckBox { color: black; }")
            else:
                checkbox.setStyleSheet("""
                    QCheckBox {
                        color: gray;
                    }
                    QCheckBox::indicator:disabled {
                        background-color: #E0E0E0;
                        border: 1px solid #999999;
                        border-radius: 3px;
                    }
                """)
        # 无 OD 时禁止勾选发动
        has_od = self.od.currentIndex() != 0

        if not has_od:
            self.activate_od.setChecked(False)

        frozen = getattr(self, '_team_frozen', False)
        self.activate_od.setEnabled(has_od and not frozen)

        # 只有勾选发动后才能勾选凹追击
        enabled = has_od and self.activate_od.isChecked()

        if not enabled:
            self.check_od.setChecked(False)

        self.check_od.setEnabled(enabled and not frozen)  # 保证frozen时check_od不能触发

        set_checkbox_color(self.activate_od, has_od and not frozen)
        set_checkbox_color(self.check_od, enabled and not frozen)

    # 改变背景颜色的函数，被bonus更改（和od更改）触发
    def update_background(self):
        colors = OD_COLORS
        bonus = self.bonus.currentText()
        match = re.search(r'^OD([123])', bonus)
        color = colors[int(match.group(1))] if match else 'white'

        # 冻结的边框为红色
        border = 'border: 2px solid #dc2626;' if getattr(self, '_team_frozen', False) else ''
        self.setStyleSheet(f'QGroupBox#turnRow {{background-color: {color}; {border}}}')

    # 保存状态
    def state(self):
        return dict(team=self.team, turn=self.turn_no.currentIndex(), extra=self.extra.currentIndex(), bonus=self.bonus.currentIndex(), bonus_text=self.bonus.currentText(),
        od=self.od.currentIndex(), activate_od=self.activate_od.isChecked(), check_od=self.check_od.isChecked(),
        moves=[(r.currentData(),s.currentData(),t.currentData()) for r,s,t in zip(self.roles,self.skills,self.targets)])

    # 重新load已经存在的状态
    def load_state(self, state):
        self.turn_no.setCurrentIndex(state.get('turn',0))
        self.extra.setCurrentIndex(state.get('extra',0))
        self.od.setCurrentIndex(state.get('od',0))
        self.activate_od.setChecked(state.get('activate_od', False))
        self.check_od.setChecked(state.get('check_od', False))
        self.refresh_bonus()
        bonus = state.get('bonus_text', '')
        index = self.bonus.findText(bonus) if bonus else state.get('bonus', 0)
        self.bonus.setCurrentIndex(index if 0 <= index < self.bonus.count() else 0)
        self.refresh_roles(state.get('moves',[(0,'普通攻击',None)]*3))
        self.refresh_check_od()

class EventRow(QGroupBox):
    labels = {'waki': '魔界骑兵', 'attack': '总攻击', 'kelian': '切换姿态', 'siling': '鬼神化'}
    role_buttons = {'kelian', 'siling'}
    remove_requested = Signal(object)
    copy_requested = Signal(object)
    move_requested = Signal(object, int)

    def __init__(self, kind, state=None, available=None):
        super().__init__('特殊模式行动' if kind in ('yishi', 'phase') else '特殊角色行动')
        self.kind = kind
        state = state or {}
        self.team = state.get('team', 1)
        if kind == 'special':
            self.setTitle(f'特殊角色行动 · 队伍{self.team}')
        layout = QHBoxLayout(self)
        layout.addWidget(QLabel('阶段' if kind == 'phase' else '行动'))
        self.action = NoWheelComboBox()
        if kind == 'phase':
            for n in range(1, 6):
                self.action.addItem(f'P{n}', n)
        if kind == 'yishi':
            self.action.addItem('跳过剧情', 'skip')
            self.action.addItem('切换队伍', 'change')
        layout.addWidget(self.action, 1)
        if kind == 'special':
            self.timing_label = QLabel('发动时机')
            layout.addWidget(self.timing_label)
            self.timing = NoWheelComboBox()
            self.timing.addItem('前置OD前', False)
            self.timing.addItem('前置OD后', True)
            self.timing.setCurrentIndex(int(state.get('after_pre_od', False)))
            layout.addWidget(self.timing)
            self.position_label = QLabel('前排位置')
            self.position = NoWheelComboBox()
            for position in range(3):
                self.position.addItem(str(position + 1), position)
            self.position.setCurrentIndex(state.get('position', 0))
            layout.addWidget(self.position_label)
            layout.addWidget(self.position)
            self.action.currentIndexChanged.connect(self.refresh_action_fields)
            self.refresh_choices(available or [])
        for label, callback in [('↑',lambda: self.move_requested.emit(self,-1)),
                                ('↓',lambda: self.move_requested.emit(self,1)),
                                ('复制',lambda: self.copy_requested.emit(self)),
                                ('删除',lambda: self.remove_requested.emit(self))]:
            b=QPushButton(label); b.clicked.connect(callback); layout.addWidget(b)
        # 右上角index编号
        self.index_label = QLabel(); self.index_label.setStyleSheet('color: #7A8494; background: white; font-size: 9pt;'); layout.addWidget(self.index_label)
        ix = self.action.findData(state.get('action'))
        if ix >= 0: self.action.setCurrentIndex(ix)

    def refresh_action_fields(self):
        action = self.action.currentData()
        show_timing = action is not None and action != 'kelian'
        self.timing_label.setVisible(show_timing)
        self.timing.setVisible(show_timing)
        self.position_label.setVisible(action in self.role_buttons)
        self.position.setVisible(action in self.role_buttons)

    # 新建和slot选角变化时调用，available传入mainwindow中检测可行的小按钮
    def refresh_choices(self, available):
        current = self.action.currentData()
        self.action.blockSignals(True)
        self.action.clear()
        for command, label in self.labels.items():
            if command in available:
                self.action.addItem(label, command)
        # 有current就恢复，没有就清空/选择其他合法小按钮
        index = self.action.findData(current)
        if index >= 0: self.action.setCurrentIndex(index)
        # 此时没有可选择的action就不能展开选框
        have_choice = self.action.count() > 0
        self.action.setEnabled(have_choice)
        self.action.blockSignals(False)
        self.refresh_action_fields()
        # 用于弹窗提示，返回true则无弹窗，即有行动/一直没有行动，只有原来有现在没有才弹窗
        return current is None or have_choice

    def state(self):
        state = {'action': self.action.currentData(), 'kind': self.kind}
        if self.kind == 'special':
            state.update(team=self.team, after_pre_od=state['action'] != 'kelian' and self.timing.currentData(),
                         position=self.position.currentData())
        return state

def setup_worker_output():
    """EXE 子进程使用 UTF-8 向 GUI 的 PIPE 输出日志。"""
    import io
    import msvcrt
    import os
    import ctypes

    handle = ctypes.windll.kernel32.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
    if handle in (0, ctypes.c_void_p(-1).value):
        raise OSError('子进程标准输出管道不可用')

    fd = msvcrt.open_osfhandle(handle, os.O_WRONLY)
    binary = os.fdopen(fd, 'wb', buffering=0)
    sys.stdout = io.TextIOWrapper(
        binary,
        encoding='utf-8',
        errors='replace',
        write_through=True
    )
    sys.stderr = sys.stdout

# 被Qt调用的线程，这里实际开启了一个新进程，运行run_battle.py，并把报错等传回日志框中。等待添加logger
class Worker(QThread):
    log_text = Signal(str)
    finished_text = Signal(str)

    def __init__(self, path, repeated, count, ticket, auto_mode, title, mode='battle', cards=None,
                 no_card_policy='restart'):
        super().__init__()
        self.mode = mode
        self.total = count if repeated or mode == "card" else 1
        if mode == 'encounter':
            self.args = [str(path), auto_mode, title, json.dumps(cards, ensure_ascii=False), no_card_policy]
        elif mode == 'card':
            self.args = [str(count), title]
        else:
            self.args = [str(path), str(int(repeated)), str(count), ticket, auto_mode, title]
        self.process = None
        self.stopping = False

    def run(self):
        flags = subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == 'win32' else 0
        entry = {'card': 'run_card_game.py', 'battle': 'run_battle.py',
                 'encounter': 'run_encounter.py'}[self.mode]
        # 打包后用同一个 EXE 的子命令进入工作模式，不再执行独立的 py 文件
        if getattr(sys, 'frozen', False):
            cmd = [sys.executable, '--hbr-worker', self.mode, *self.args]
        else:
            cmd = [sys.executable, '-X', 'utf8', '-u', str(ROOT / entry), *self.args]
        try:
            self.process = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding='utf-8', errors='replace',
                bufsize=1, creationflags=flags,
                start_new_session=sys.platform != 'win32'
            )
            # 将子进程的 print、logging 和异常信息转发到当前 Tab 的日志窗口
            for line in self.process.stdout:
                self.log_text.emit(line.rstrip('\r\n'))
            code = self.process.wait()
            if self.stopping:
                self.finished_text.emit('打牌已终止' if self.mode == 'card' else '战斗已终止')
            elif self.mode == 'encounter' and code == 20:
                self.finished_text.emit('刷新次数已用完，未找到目标卡牌，已终止自动战斗。')
            elif code == 0:
                self.finished_text.emit('执行完成')
            else:
                self.finished_text.emit(f'执行失败，退出码：{code}')
        except Exception:
            self.finished_text.emit(traceback.format_exc())
        finally:
            if self.process and self.process.poll() is None:
                self.process.kill()
                self.process.wait()

    # 终止进程函数
    def stop(self):
        # 第二次进入强制kill
        if self.stopping:
            if self.process and self.process.poll() is None:
                self.process.kill()
            return

        # 首次先使用类Ctrl+C的终止信号
        self.stopping = True
        if not self.process or self.process.poll() is not None: return
        try:
            if sys.platform == 'win32':
                self.process.send_signal(signal.CTRL_BREAK_EVENT)
            else:
                os.killpg(self.process.pid, signal.SIGINT)
        except (OSError, ValueError):
            self.process.terminate()

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle('HBRTool')
        self.resize(1120, 800)
        self.catalog = Catalog()
        self.slots = [None] * 12  # 全局slot 1-6属于队伍1，7-12属于队伍2
        self.nicknames = [''] * 12
        self.current_team = 1  # 记录现在选择的tab对应team
        self.rows = []
        self.other_actions = [] # Legacy actions not yet supported by the editor
        self.current_path = None
        self.worker = None
        self._build()
        self.add_row()

    def _build(self):
        # 中央控件
        tabs = QTabWidget(); self.setCentralWidget(tabs)
        # 编辑器tab
        edit = QWidget(); tabs.addTab(edit, 'HBRF 编辑器')
        root = QVBoxLayout(edit)
        # 新建、打开、保存工具栏
        toolbar = QHBoxLayout()
        self.preferences = QSettings('HBRTool', 'Editor')
        new_button = QPushButton('新建')
        new_button.clicked.connect(self.new)
        toolbar.addWidget(new_button)
        open_button = QPushButton('打开')
        menu = QMenu(open_button)
        menu.addAction('打开 HBRF', self.open_file)
        menu.addAction('遭遇战文件夹', self.open_encounter)
        menu.addAction('导入 JPG', self.open_jpg)
        self.recent_menu = menu.addMenu('最近打开的文件')
        self.recent_menu.aboutToShow.connect(self.populate_recent)
        open_button.setMenu(menu)
        toolbar.addWidget(open_button)
        for title, callback in [('保存', self.save), ('另存为', lambda: self.save(True))]:
            button = QPushButton(title)
            button.clicked.connect(callback)
            toolbar.addWidget(button)
        toolbar.addStretch(); root.addLayout(toolbar)
        # 双队伍槽位 Tab。界面始终只显示当前队伍的6个槽位。
        self.team_tabs = QTabBar()
        self.team_tabs.addTab('队伍 1')
        self.team_tabs.addTab('队伍 2')
        self.team_tabs.currentChanged.connect(self.on_team_tab_changed)
        root.addWidget(self.team_tabs)
        # 角色slot
        slots_box = QGroupBox('队伍1 · 选择6名角色（左键选择，右键交换）')
        self.slots_box = slots_box
        slots_layout = QHBoxLayout(slots_box)
        self.slot_buttons = []
        self.slot_swap_source = None  # 储存第一次点击的角色
        self.encounter = False
        self.mode_box = NoWheelComboBox()
        self.mode_box.addItems(['普通战斗', '遭遇战'])
        self.mode_box.activated.connect(self.change_mode)
        toolbar.addWidget(self.mode_box)
        self.editor_tips = QPushButton('温馨提示')
        self.editor_tips.setStyleSheet('' if settings.tips_seen('editor') else settings.TIPS_STYLE)
        self.editor_tips.clicked.connect(self.show_editor_tips)
        toolbar.addWidget(self.editor_tips)
        for i in range(6):
            col = QVBoxLayout()
            b = QPushButton('＋'); b.setFixedSize(92,92)
            # 左键选风格，右键依次选择两个槽位进行交换
            b.clicked.connect(lambda _=False, ix=i: self.handle_slot_click(ix))
            b.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            b.customContextMenuRequested.connect(lambda _=None, ix=i: self.handle_slot_swap(ix))
            # 昵称
            label = QLineEdit(); label.setPlaceholderText(f'Slot {i+1} · 昵称（可选）')
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            label.editingFinished.connect(lambda ix=i, w=label: self.change_nickname(ix, w.text()))
            col.addWidget(b, alignment=Qt.AlignmentFlag.AlignCenter); col.addWidget(label)
            slots_layout.addLayout(col); self.slot_buttons.append((b,label))
        root.addWidget(slots_box)
        # 创建可滚动的row编辑区
        self.scroll = QScrollArea(); self.scroll.setWidgetResizable(True)
        self.rows_holder = QWidget(); self.rows_layout = QVBoxLayout(self.rows_holder)
        self.rows_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.scroll.setWidget(self.rows_holder); root.addWidget(self.scroll)
        # 添加底部行动按钮：左侧追加一个行动，右侧按指定序号批量插入
        add_actions = QHBoxLayout()
        for title, kind in [('特殊模式行动', 'yishi'), ('添加回合', 'turn'), ('特殊角色行动', 'special')]:
            button_pair = QHBoxLayout()
            button_pair.setSpacing(0)  # 两个按钮紧贴
            b = QPushButton('＋ ' + title)
            b.setObjectName('normalAddButton')
            b.clicked.connect(lambda _=False, k=kind: self.add_row(kind=k))
            batch = QPushButton('批量添加')
            batch.setObjectName('batchAddButton')
            batch.clicked.connect(lambda _=False, k=kind: self.batch_add_rows(k))
            button_pair.addWidget(b, 7)
            button_pair.addWidget(batch, 3)
            add_actions.addLayout(button_pair, 1)
        root.addLayout(add_actions)
        # 普通战斗 tab，先设置窗口权限与脚本，再选择单次或重复战斗
        runner = QWidget(); tabs.addTab(runner, '普通战斗')
        form = QFormLayout(runner)
        config = settings.read_config()
        self.check_results = {}
        self.window_title = QLineEdit(config['window_title'])
        form.addRow(self.check_panel(self.window_title, lambda: self.log))
        self.run_path = QLineEdit()
        self.run_path.setPlaceholderText('未指定则使用当前编辑器脚本')
        self.run_path.editingFinished.connect(self.preview_run_file)
        select = QPushButton('选择脚本')
        select.clicked.connect(self.select_run_file)
        pathrow = QHBoxLayout(); pathrow.addWidget(self.run_path); pathrow.addWidget(select)
        print_skills = QPushButton('打印技能顺序')
        print_skills.clicked.connect(self.preview_run_file)
        pathrow.addWidget(print_skills)
        form.addRow('HBRF 路径', pathrow)
        self.auto_mode = QComboBox()
        for label, mode in (('关闭自动战斗', 'off'), ('开启FULL自动战斗', 'full'),
                            ('开启NORMAL自动战斗', 'normal'), ('无', 'none')):
            self.auto_mode.addItem(label, mode)
        auto_row = QHBoxLayout()
        auto_label = QLabel('自动战斗设置（只使用游戏内自动战斗时，可以选择空 HBRF 脚本，并开启对应自动战斗）')
        auto_label.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
        auto_row.addWidget(auto_label); auto_row.addWidget(self.auto_mode, 1)
        form.addRow(auto_row)

        # 等宽等高的两栏；高度只取右侧表单的建议高度，不占满页面
        battle_modes = QHBoxLayout()
        single_box = QGroupBox('执行单次战斗')
        single_box.setProperty('runnerBox', True)
        single_layout = QVBoxLayout(single_box)
        # 单次战斗按钮
        play = QPushButton('执行单次战斗')
        play.clicked.connect(lambda: self.start_run(False))
        # 尾部注意note
        single_note = QLabel('注意：请进入战斗后执行单次战斗')
        single_note.setWordWrap(True)
        # 按顺序加入layout
        single_layout.addWidget(QLabel('请先按脚本顺序装备主动技能。'))
        single_layout.addStretch(1)
        single_layout.addWidget(play)
        single_layout.addWidget(single_note)

        repeat_box = QGroupBox('光球重复刷取')
        repeat_box.setProperty('runnerBox', True)
        repeat_layout = QVBoxLayout(repeat_box)
        # 选择战斗次数和道具表单
        repeat_form = QHBoxLayout()
        self.run_count = QSpinBox()
        self.run_count.setRange(1, 9999); self.run_count.setValue(1)
        # 下拉栏显示中文，itemData 仍传给 repetition.py 的英文参数
        self.ticket = QComboBox()
        self.ticket.addItem('体力石', 'stone')
        self.ticket.addItem('门票', 'ticket')
        self.ticket.addItem('备用体力石', 'spare')
        repeat_form.addWidget(QLabel('重复次数'))
        repeat_form.addWidget(self.run_count, 1)
        repeat_form.addSpacing(8)
        repeat_form.addWidget(QLabel('体力类型'))
        repeat_form.addWidget(self.ticket, 1)
        # 执行重复战斗按钮
        repeat = QPushButton('执行重复战斗')
        repeat.clicked.connect(lambda: self.start_run(True))
        # 尾部的note
        repeat_note = QLabel('注意：进入「选择要使用的道具」界面后执行重复战斗')
        repeat_note.setWordWrap(True)
        # 按顺序加入layout
        repeat_layout.addLayout(repeat_form)
        repeat_layout.addStretch(1)
        repeat_layout.addWidget(repeat)
        repeat_layout.addWidget(repeat_note)

        for group in (single_box, repeat_box):
            group.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        battle_modes.addWidget(single_box, 1)
        battle_modes.addWidget(repeat_box, 1)
        form.addRow(battle_modes)

        # 子进程执行期间允许中断，结束后自动恢复按钮状态
        self.stop_button = QPushButton('终止当前战斗')
        self.stop_button.clicked.connect(self.stop_run)
        self.stop_button.setEnabled(False)
        form.addRow(self.stop_button)
        self.log = QTextEdit(); self.log.setReadOnly(True)
        form.addRow('当前运行状态', self.log)

        # 技术模拟战 tab：与普通战斗使用同一 Worker/中断机制，不需要 HBRF
        card_runner = QWidget(); tabs.addTab(card_runner, '技术模拟战')
        card_form = QFormLayout(card_runner)
        # 技术模拟战单独保留窗口标题和日志，但与普通战斗共用一个 Worker
        self.card_window_title = QLineEdit(config['window_title'])
        card_form.addRow(self.check_panel(self.card_window_title, lambda: self.card_log))
        # 重复次数传给 repetition.card_game，不需要加载 HBRF
        self.card_count = QSpinBox()
        self.card_count.setRange(1, 9999); self.card_count.setValue(1)
        card_form.addRow('重复次数', self.card_count)
        card_start = QPushButton('执行重复打牌')
        card_start.clicked.connect(self.start_card_game)
        card_form.addRow(card_start)
        # 说明技术模拟战的启动界面要求
        note = QLabel('注意：当前重复进行[31C]普通战斗，请保证屏幕中完整出现该战斗选项后执行重复打牌')
        note.setWordWrap(True)
        card_form.addRow(note)
        self.card_stop_button = QPushButton('终止重复打牌')
        self.card_stop_button.setEnabled(False)
        self.card_stop_button.clicked.connect(self.stop_run)
        card_form.addRow(self.card_stop_button)
        self.card_log = QTextEdit(); self.card_log.setReadOnly(True)
        card_form.addRow('当前运行状态', self.card_log)
        tabs.insertTab(2, self.make_encounter_tab(config), '遭遇战')
        # 战斗模拟：独立界面，Simulation 结算器后续接入
        from simulation_gui import SimulationTab
        self.simulation_tab = SimulationTab(self.catalog, StyleDialog, round_pixmap)
        tabs.insertTab(1, self.simulation_tab, '战斗模拟')
        tabs.addTab(self.make_settings_tab(config), '设置')
        # 样式表设置在主窗口上，会影响它的子控件
        self.setStyleSheet(MAIN_STYLE)
        self.task_status = QLabel('空闲')
        self.task_status.setStyleSheet('color:#64748b')
        self.global_stop = QPushButton('终止')
        self.global_stop.clicked.connect(self.stop_run)
        self.global_stop.hide()
        self.statusBar().addPermanentWidget(self.task_status)
        self.statusBar().addPermanentWidget(self.global_stop)
        for button in (select, play, repeat, card_start, self.encounter_start):
            button.setProperty('primary', True)
        for button in (self.global_stop, self.stop_button, self.card_stop_button, self.encounter_stop_button):
            button.setProperty('danger', True)
        # 左侧没有重复次数和体力类型，按右侧实际内容高度补齐
        single_box.setMinimumHeight(repeat_box.sizeHint().height())

    def make_encounter_tab(self, config):
        tab = QWidget()
        form = QFormLayout(tab)
        self.encounter_title = QLineEdit(config['window_title'])
        form.addRow(self.check_panel(self.encounter_title, lambda: self.encounter_log))
        self.encounter_path = QLineEdit()
        self.encounter_path.setPlaceholderText('请指定包含遭遇战脚本的文件夹')
        choose = QPushButton('选择文件夹')
        choose.setProperty('primary', True)
        choose.clicked.connect(self.select_encounter_folder)
        path_row = QHBoxLayout()
        path_row.addWidget(self.encounter_path)
        path_row.addWidget(choose)
        form.addRow('遭遇战脚本', path_row)
        group = QGroupBox('卡牌选择设置')
        group.setProperty('runnerBox', True)
        grid = QGridLayout(group)
        grid.setColumnStretch(1, 1)
        self.encounter_cards = [[] for _ in range(4)]
        self.encounter_labels = []
        for i in range(4):
            grid.addWidget(QLabel(f'P{i+1}'), i, 0)
            label = QLabel(card_name(None))
            label.setWordWrap(True)
            self.encounter_labels.append(label)
            grid.addWidget(label, i, 1)
            add = QPushButton('＋')
            add.clicked.connect(lambda _, index=i: self.choose_encounter_card(index))
            grid.addWidget(add, i, 2)
        form.addRow(group)
        self.no_card_policy = QComboBox()
        self.no_card_policy.addItem('自动退出并重新开始', 'restart')
        self.no_card_policy.addItem('终止自动战斗', 'stop')
        self.no_card_policy.addItem('前3阶段重新开始，P4任意选卡后继续运行', 'restart_except_p4')
        self.no_card_policy.setToolTip('P1～P4 共用 5 次刷新机会。')
        form.addRow('无目标卡牌时', self.no_card_policy)
        start = QPushButton('执行自动战斗')
        self.encounter_start = start
        start.clicked.connect(self.start_encounter)
        form.addRow(start)
        self.encounter_stop_button = QPushButton('终止当前战斗')
        self.encounter_stop_button.setEnabled(False)
        self.encounter_stop_button.clicked.connect(self.stop_run)
        form.addRow(self.encounter_stop_button)
        self.encounter_log = QTextEdit()
        self.encounter_log.setReadOnly(True)
        self.encounter_log.setPlaceholderText('从左到右选择首张符合条件的卡牌，未指定时使用游戏自动选牌。')
        form.addRow('当前运行状态', self.encounter_log)
        return tab

    def choose_encounter_card(self, index):
        dialog = EncounterCardDialog(self, index + 1, self.encounter_cards[index])
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.encounter_cards[index] = dialog.filenames
            self.encounter_labels[index].setText(card_names(dialog.filenames))

    def select_encounter_folder(self):
        folder = QFileDialog.getExistingDirectory(self, '选择遭遇战脚本文件夹', str(SCRIPTS))
        if not folder:
            return
        from hbrf.encounter import load_phases
        try:
            phases = load_phases(Path(folder))
        except Exception as error:
            QMessageBox.warning(self, '读取遭遇战脚本失败', str(error))
            return
        self.encounter_path.setText(folder)
        self.show_run_roles(folder, self.encounter_log, phases[0])

    def make_settings_tab(self, config):
        page = QWidget()
        form = QFormLayout(page)
        form.setContentsMargins(20, 20, 20, 20)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.setHorizontalSpacing(24)
        form.setVerticalSpacing(16)
        title = QLineEdit(config['window_title'])
        restart = QCheckBox()
        restart.setChecked(config['auto_restart_admin'])
        interval = QDoubleSpinBox()
        interval.setMinimumHeight(32)
        interval.setDecimals(2)
        interval.setRange(settings.MIN_CLICK_INTERVAL, settings.MAX_CLICK_INTERVAL)
        interval.setSingleStep(0.1)
        interval.setSuffix(' s')
        interval.setValue(config['click_interval'])
        form.addRow('默认游戏窗口标题', title)
        form.addRow('自动以管理员权限启动', restart)
        form.addRow('自动点击时间间隔', interval)
        update_button = QPushButton('检查更新')
        update_button.setFixedSize(112, 32)
        form.addRow(f'当前版本 v{APP_VERSION}', update_button)

        repo = QLabel('<a href="https://github.com/violetdddd/hbr_game_auto">HBRTool · GitHub 仓库</a>')
        repo.setOpenExternalLinks(True)
        form.addRow('关于', repo)
        update_result = SimpleQueue()
        update_timer = QTimer(page)
        update_box = QMessageBox(self)
        update_box.setWindowTitle('检查更新')
        update_box.setTextFormat(Qt.TextFormat.PlainText)
        update_box.setWindowModality(Qt.WindowModality.WindowModal)
        update_box.setStandardButtons(QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel)
        update_ok = update_box.button(QMessageBox.StandardButton.Ok)
        update_cancel = update_box.button(QMessageBox.StandardButton.Cancel)
        update_cancel.setText('关闭')
        update_box.setEscapeButton(update_cancel)
        update_box.setDefaultButton(QMessageBox.StandardButton.Cancel)
        progress = QProgressBar(page)
        progress.setTextVisible(False)
        progress.setFixedHeight(8)
        progress.hide()
        form.insertRow(form.rowCount() - 1, progress)
        release_summary = ''

        def display_release(version, notes):
            nonlocal release_summary
            notes = notes or '该版本未提供更新说明。'
            preview = '\n'.join(notes.splitlines()[:6])[:300].rstrip()
            expanded = preview != notes.replace('\r\n', '\n')
            release_summary = f'v{version} 更新说明\n{preview}' + ('…' if expanded else '')
            update_box.setInformativeText(release_summary + '\n\n关闭此窗口后，下载会继续在后台进行。')
            update_box.setDetailedText(notes if expanded else '')

        def finish_update(title, message, icon=QMessageBox.Icon.Information):
            update_box.setWindowTitle(title)
            update_box.setText(message)
            update_box.setInformativeText(release_summary)
            update_box.setIcon(icon)
            installing = bool(update_box.property('updateStaging'))
            update_ok.setVisible(installing)
            update_ok.setEnabled(installing)
            update_cancel.setText('稍后安装' if installing else '关闭')
            update_box.show()

        def show_update_result():
            while True:
                try:
                    event, value = update_result.get_nowait()
                except Empty:
                    return
                if event == 'release':
                    display_release(*value)
                    continue
                if event == 'download':
                    done, total = value
                    progress.show()
                    progress.setRange(0, 100 if total else 0)
                    info = f'{done / 1048576:.1f} MiB'
                    if total:
                        percent = min(100, done * 100 // total)
                        progress.setValue(percent)
                        info += f' / {total / 1048576:.1f} MiB（{percent}%）'
                    update_box.setText('正在下载更新包  ' + info)
                    continue
                progress.hide()
                if event == 'progress':
                    update_box.setText(value)
                    continue
                update_timer.stop()
                update_button.setText('检查更新')
                if event == 'error':
                    finish_update('更新失败', str(value), QMessageBox.Icon.Warning)
                elif value is None:
                    finish_update('已是最新版本', f'已是最新版本 v{APP_VERSION}。')
                else:
                    update_box.setProperty('updateStaging', str(value))
                    update_ok.setText('退出并安装')
                    finish_update('更新已就绪', '更新包已下载并解压。点击「退出并安装」，完成后请重新打开 HBRTool。')
                return

        def confirm_update(button):
            staging = update_box.property('updateStaging')
            if button != update_ok or not staging:
                return
            if self.worker and self.worker.isRunning():
                QTimer.singleShot(0, lambda: finish_update(
                    '更新失败', '请先结束当前自动化任务，再退出并安装。', QMessageBox.Icon.Warning))
                return
            try:
                install_after_exit(Path(staging))
            except FileNotFoundError as error:
                if is_update_ready(Path(staging)):
                    message = f'无法启动更新程序。\n{error}\n请重试退出并安装。'
                else:
                    update_box.setProperty('updateStaging', None)
                    message = '更新文件已丢失，请重新检查并下载更新。'
                QTimer.singleShot(0, lambda: finish_update('更新失败', message, QMessageBox.Icon.Warning))
                return
            except (OSError, KeyError, ValueError) as error:
                QTimer.singleShot(0, lambda message=str(error): finish_update(
                    '更新失败', f'无法启动更新程序。\n{message}\n请重试退出并安装。', QMessageBox.Icon.Warning))
                return
            QApplication.quit()

        def start_update():
            nonlocal release_summary
            if update_timer.isActive():
                update_box.show()
                return
            staging = update_box.property('updateStaging')
            if staging:
                if is_update_ready(Path(staging)):
                    finish_update('更新已就绪', '点击「退出并安装」，完成后请重新打开 HBRTool。')
                    return
                update_box.setProperty('updateStaging', None)
            release_summary = ''
            update_box.setDetailedText('')
            if self.worker and self.worker.isRunning():
                finish_update('更新失败', '请先结束当前自动化任务，再检查更新。', QMessageBox.Icon.Warning)
                return

            def run_update():
                try:
                    staging = prepare_update(
                        lambda value: update_result.put(('progress', value)),
                        on_download=lambda done, total: update_result.put(('download', (done, total))),
                        on_release=lambda version, notes: update_result.put(('release', (version, notes))),
                    )
                    update_result.put(('done', staging))
                except Exception as error:
                    update_result.put(('error', error))

            update_box.setWindowTitle('检查更新')
            update_box.setText('正在连接 GitHub…')
            update_box.setInformativeText('关闭此窗口后，检查和下载会继续在后台进行。')
            update_box.setIcon(QMessageBox.Icon.Information)
            update_ok.hide()
            update_cancel.setText('后台继续')
            update_box.show()
            update_button.setText('查看更新进度')
            Thread(target=run_update, daemon=True).start()
            update_timer.start(150)

        update_box.buttonClicked.connect(confirm_update)
        update_timer.timeout.connect(show_update_result)
        update_button.clicked.connect(start_update)

        def save_setting(key, value):
            try:
                settings.update_config(**{key: value})
            except OSError as error:
                if key == 'window_title':
                    title.setText(config[key])
                else:
                    widget, restore = (restart, restart.setChecked) if key == 'auto_restart_admin' else (interval, interval.setValue)
                    blocked = widget.blockSignals(True)
                    restore(config[key])
                    widget.blockSignals(blocked)
                QMessageBox.warning(self, '无法保存设置', str(error))
                return
            if key == 'window_title':
                for widget in (self.window_title, self.card_window_title, self.encounter_title):
                    if widget.text() == config[key]:
                        widget.setText(value)
            config[key] = value

        def save_title():
            value = title.text().strip() or settings.DEFAULT_CONFIG['window_title']
            title.setText(value)
            if value != config['window_title']:
                save_setting('window_title', value)

        title.editingFinished.connect(save_title)
        restart.toggled.connect(lambda checked: save_setting('auto_restart_admin', checked))
        interval.valueChanged.connect(lambda value: save_setting('click_interval', value))
        return page

    # 调整可使用的team角色
    def set_mode(self, encounter):
        self.encounter = encounter
        self.mode_box.setCurrentIndex(int(encounter))

    def change_mode(self, index):
        if bool(index) == self.encounter:
            return
        message = ('将删除所有异时层行动、二队行动和二队角色（包括昵称），并在开头添加 P1。若仅编辑了二队，其内容将全部清空。'
                   if index else '将删除所有遭遇战阶段标记，保留战斗回合和特殊角色行动，并恢复空二队。')
        if QMessageBox.question(self, '切换战斗模式', message + '是否继续？',
                                QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel,
                                QMessageBox.StandardButton.Cancel) != QMessageBox.StandardButton.Ok:
            self.set_mode(self.encounter)
            return
        self.team_tabs.setCurrentIndex(0)
        self.clear_slot_swap()
        for row in list(self.rows):
            if row.team == 2 or (isinstance(row, EventRow) and row.kind in ('phase', 'yishi')):
                self.remove_row(row)
        self.slots[6:] = [None] * 6
        self.nicknames[6:] = [''] * 6
        self.current_path = None
        self.set_mode(bool(index))
        if index:
            self.add_row(index=0, kind='phase', scroll=False)
        self.refresh_slots()
        self.refresh_row_team_states()

    def on_team_tab_changed(self, index):
        if index and self.encounter:
            self.team_tabs.setCurrentIndex(0)
            QMessageBox.information(self, '遭遇战', '遭遇战模式不支持第二队伍。')
            return
        self.current_team = index + 1  # 修改current_team，1和2
        self.clear_slot_swap()
        self.refresh_slots()  # 修改6个slot
        self.refresh_row_team_states()  # 修改turn row，主要是冻结
        self.slots_box.setTitle(f'队伍 {self.current_team} · 选择6名角色（左键选择，右键交换）')

    def team_indices(self, team):  # 获得team对应slots的工具函数
        start = (team - 1) * 6
        return range(start, start + 6)

    def refresh_row_team_states(self):  # 主要用于frozen的刷新
        for row in self.rows:
            if isinstance(row, TurnRow):
                row.set_team_frozen(row.team != self.current_team)
                if not row._team_frozen:
                    row.refresh_roles()

    def show_editor_tips(self):
        QMessageBox.information(
            self, '温馨提示',
            '左键选择风格，右键可交换队伍位置。\n'
            '每回合需要填写三名前排角色、技能、目标、OD以及凹追击等行动。\n'
            '从「特殊角色行动」添加切换姿态、鬼神化、魔界骑兵或总攻击。\n'
            '请自行确认技能和OD的发动条件，编辑器不会进行检查，条件不满足可能会偏离预期结果。\n'
            '自动战斗前指定好脚本文件或点击「打印技能顺序」按钮，请严格按日志中的顺序和数量装备技能。\n'
            '自动战斗中请尽量不要操作电脑，保证游戏窗口处于激活的焦点状态，否则运行将暂停。\n\n'
            '异时层\n'
            '「普通战斗」模式支持双队脚本，通过「特殊模式行动」指定异时层专属行动。骨龙自动换队不需要添加「切换队伍」来点击游戏内按钮。\n\n'
            '遭遇战\n'
            '「遭遇战」模式通过「特殊模式行动」指定遭遇战阶段，需从P1开始连续编号。首次保存或另存为时，请在系统窗口中新建并命名文件夹，或选择已有的遭遇战文件夹进行覆盖保存。\n'
        )
        try:
            settings.mark_tips_seen('editor')
        except OSError as error:
            QMessageBox.warning(self, '无法保存设置', str(error))
            return
        self.editor_tips.setStyleSheet('')

    def clear_slot_swap(self):
        if self.slot_swap_source is not None:
            self.slot_buttons[self.slot_swap_source][0].setStyleSheet('')
        self.slot_swap_source = None

    def handle_slot_click(self, index):
        self.clear_slot_swap()
        self.choose_style(index)

    def handle_slot_swap(self, index):
        if self.slot_swap_source is None:
            self.slot_swap_source = index
            self.slot_buttons[index][0].setStyleSheet('QPushButton { border: 3px solid #16a34a; background: #dcfce7; }')
            return
        # 第二次点击角色，若重复则重置样式，不重复则交换slot
        source = self.slot_swap_source
        self.clear_slot_swap()
        if source != index:
            self.swap_team_slots(source, index)

    # 交换slot
    def swap_team_slots(self, first, second):
        # 先交换队伍数据，再同步重映射行动，确保技能按交换后的角色校验。
        if not (0 <= first < 6 and 0 <= second < 6) or first == second:
            return
        # 保证交换的是当前tab
        offset = (self.current_team - 1) * 6
        a, b = offset + first + 1, offset + second + 1
        self.slots[a-1], self.slots[b-1] = self.slots[b-1], self.slots[a-1]
        self.nicknames[a-1], self.nicknames[b-1] = self.nicknames[b-1], self.nicknames[a-1]
        for row in self.rows:
            if isinstance(row, TurnRow) and row.team == self.current_team:
                moves = row.state()['moves']
                remapped = []
                for role, skill, target in moves:
                    if role == a: role = b
                    elif role == b: role = a
                    if target == a: target = b
                    elif target == b: target = a
                    remapped.append((role, skill, target))
                row.refresh_roles(remapped)

        self.refresh_slots()

    # 选择风格、清除风格、换位置、切换tab、新建的时候调用
    def refresh_slots(self):
        self.clear_slot_swap()
        # 保证当前使用tab的6个风格
        # 更新下面选技能的角色部分/重新判断特殊行动是否可用，不可用则弹出提示框删除
        offset = (self.current_team - 1) * 6
        for i, (b, label) in enumerate(self.slot_buttons):
            global_index = offset + i
            style = self.slots[global_index]
            # 有风格则存储风格图片
            if style:
                b.setText(''); b.setIcon(QIcon(round_pixmap(style.image, 80)))
                b.setIconSize(QSize(80,80))
                label.setPlaceholderText(f'{style.label}（可改昵称）')
                if label.text() != self.nicknames[global_index]: label.setText(self.nicknames[global_index])
            # 没有风格就清空
            else:
                b.setIcon(QIcon()); b.setText('＋'); label.setPlaceholderText(f'Slot {i+1}')
                label.clear(); self.nicknames[global_index] = ''
        # 这里只处理turn row，special row放在refresh_special_rows函数中处理
        for row in self.rows:
            if isinstance(row, TurnRow) and row.team == self.current_team:
                row.refresh_roles()
        self.refresh_special_rows()

    # 检测可用的global button
    def available_special_buttons(self, team):
        slots = [i for i in self.team_indices(team) if self.slots[i]]
        styles = [self.slots[i] for i in slots]
        allowed = {}
        if any(s.title == "高傲魔王的凱旋歸來" for s in styles):
            allowed['waki'] = None
        if any(s.team == 'P5R' for s in styles):
            allowed['attack'] = None
        for i in slots:
            button = {'切换姿态': 'kelian', '鬼神化': 'siling'}.get(self.catalog.special_for(self.slots[i]))
            if button:
                allowed[button] = i + 1
        return allowed

    # 更新特殊行动选项，保留原先不可用时询问是否删除的弹窗
    def refresh_special_rows(self):
        for row in list(self.rows):
            if isinstance(row, EventRow) and row.kind == 'special':
                valid = row.refresh_choices(self.available_special_buttons(row.team))
                if not valid:
                    box = QMessageBox(self)
                    box.setWindowTitle('特殊行动不可用')
                    box.setText(f'队伍{row.team}不再支持任何特殊行动。')
                    box.setInformativeText('是否删除该行动块？')
                    delete = box.addButton('删除行动块', QMessageBox.ButtonRole.DestructiveRole)
                    box.addButton('保留空行动块', QMessageBox.ButtonRole.RejectRole)
                    box.exec()
                    if box.clickedButton() == delete:
                        self.remove_row(row)

    # 获取目标slot的nickname，没有nickname就返回国服角色名
    def nickname(self, slot):
        style = self.slots[slot-1]
        return self.nicknames[slot-1] or (style.label if style else f'空位{slot}')

    # 更新目标index的nickname，更新后把所有TurnRow的选项都更新了
    def change_nickname(self, index, name):
        global_index = (self.current_team - 1) * 6 + index + 1
        if not self.slots[global_index-1]: return
        self.nicknames[global_index-1] = name.strip().replace(' ','').replace('　','')
        for row in self.rows:
            if isinstance(row, TurnRow) and row.team == self.current_team:
                row.refresh_roles()

    # 点击6个槽位之一进入风格选择界面
    def choose_style(self, index):
        # 用角色名集合防止角色重复
        # 选择了角色会accepted进而更改slots
        global_index = (self.current_team - 1) * 6 + index
        taken = {s.name for i, s in enumerate(self.slots) if s and i != global_index}
        dialog = StyleDialog(self.catalog, taken, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.slots[global_index] = dialog.chosen
            self.nicknames[global_index] = ''
            self.refresh_slots()

    # 新增一行，默认turn，连接删除复制移动行的功能，有index则可以在目标位置插入行
    def add_row(self, state=None, index=None, kind='turn', scroll=True):
        if kind == 'yishi' and self.encounter:
            kind = 'phase'
        if kind == 'phase' and state is None:
            count = sum(isinstance(r, EventRow) and r.kind == 'phase' for r in self.rows)
            state = {'action': min(count + 1, 5)}
        if kind == 'special':
            state = {'team': self.current_team, **(state or {})}
        available = self.available_special_buttons(state['team']) if kind == 'special' else None
        if kind == 'special' and not available:
            QMessageBox.information(self, '无法添加特殊角色行动', '请先在该队伍中选择可以使用特殊行动的风格。')
            return None
        if kind == 'turn':
            row = TurnRow(self, state)
            row.team = (state or {}).get('team', self.current_team)
            row.set_team_frozen(row.team != self.current_team)
        else:
            row = EventRow(kind, state, available)
        row.remove_requested.connect(self.remove_row)
        row.copy_requested.connect(self.copy_row)
        row.move_requested.connect(self.move_row)
        if index is None: index = len(self.rows)
        self.rows.insert(index,row)
        self.rows_layout.insertWidget(index,row)
        # 如果在最后一行插入，则滚动到最下方
        if scroll and index == len(self.rows)-1:
            QTimer.singleShot(10, lambda: self.scroll.verticalScrollBar().setValue(
                self.scroll.verticalScrollBar().maximum()
            ))
        # 刷新index
        self.refresh_row_indices()
        return row

    # 按原有行动序号批量插入：1 表示原第 1 行之前，超过原行数则追加到末尾
    def batch_add_rows(self, kind):
        # 特殊角色行动需要队伍支持；先检查，避免弹窗输入后只插入一部分
        if kind == 'special' and not self.available_special_buttons(self.current_team):
            QMessageBox.information(
                self, '无法添加特殊角色行动',
                '请先在该队伍中选择可以使用特殊行动的风格。'
            )
            return

        text, ok = QInputDialog.getText(
            self, '批量添加行动',
            '将在输入的位置前插入（从 1 开始，使用英文逗号分隔，例如 1,2,7）：'
        )
        if not ok:
            return
        parts = [part.strip() for part in text.split(',')]
        if not all(part.isascii() and part.isdecimal() and int(part) > 0 for part in parts):
            QMessageBox.warning(self, '输入错误', '请输入用英文逗号分隔的正整数，例如 1,2,7。')
            return

        # 所有位置都相对于插入前的行动列表；重复序号允许插入多个行动。
        original_count = len(self.rows)
        for position in sorted(map(int, parts), reverse=True):
            index = min(position - 1, original_count)
            self.add_row(index=index, kind=kind, scroll=False)

    # 删除row
    def remove_row(self, row):
        self.rows.remove(row); row.setParent(None); row.deleteLater()
        self.refresh_row_indices()

    # 复制row，位置是被复制的行下方
    def copy_row(self, row): self.add_row(row.state(), self.rows.index(row)+1, 'turn' if isinstance(row, TurnRow) else row.kind)

    # 移动row
    def move_row(self, row, shift):
        i = self.rows.index(row); j = i + shift
        if not 0 <= j < len(self.rows): return
        self.rows.pop(i); self.rows.insert(j,row)
        self.rows_layout.removeWidget(row); self.rows_layout.insertWidget(j,row)
        self.refresh_row_indices()

    # 新建页面，全部清除后加一行空turn row
    def new(self):
        self.set_mode(False)
        self.current_path = None; self.slots = [None]*12; self.nicknames=['']*12; self.other_actions=[]
        self.current_team = 1
        self.team_tabs.blockSignals(True)
        self.team_tabs.setCurrentIndex(0)
        self.team_tabs.blockSignals(False)
        for row in list(self.rows): self.remove_row(row)
        self.slots_box.setTitle(f'队伍 {self.current_team} · 选择6名角色（左键选择，右键交换）')
        self.refresh_slots(); self.add_row()

    # 刷新所有块右上角index编号
    def refresh_row_indices(self):
        for i, row in enumerate(self.rows, 1):
            row.index_label.setText(f'#{i}')

    # 匹配注释中的风格元数据，group(0)是整个匹配字符串，(1)是slot，(2)是字典
    @staticmethod
    def _style_notes(path):
        from hbrf.model import load_style_metadata
        return load_style_metadata(path)

    # 打开从 hbr-tool.com 保存的 SAV，转换后复用现有 HBRF 编辑器导入逻辑
    def open_sav(self):
        QMessageBox.information(
            self, 'SAV 文件来源',
            '仅支持从 https://www.hbr-tool.com/ 网站保存的 .sav 文件。\n'
            '转换结果不包含部分特殊行动等信息，导入后请检查并重新保存。'
        )
        sav_path, _ = QFileDialog.getOpenFileName(
            self, '选择 SAV 文件', str(APP_DIR), 'SAV (*.sav);;All files (*)'
        )
        if not sav_path: return
        # 转换结果先保存为 HBRF 文件，再交给原有编辑器载入
        output_path, _ = QFileDialog.getSaveFileName(
            self, '保存转换后的 HBRF',
            str(SCRIPTS / (Path(sav_path).stem + '.hbrf')),
            'HBRF (*.hbrf)'
        )
        if not output_path: return
        try:
            from hbrf import encounter
            if encounter.marked(Path(output_path).parent):
                raise ValueError('无法向遭遇战文件夹单独保存 HBRF 文件')
            # 直接调用转换模块，保留未匹配技能/风格的警告
            from hbrf.axisWebsite.sav_to_hbrf import main as convert_sav
            converted, warnings = convert_sav(sav_path, output_path=output_path)
            self.open_file(str(converted))  # 复用 HBRF 导入和风格匹配逻辑
            if warnings:
                unique = list(dict.fromkeys(warnings))
                details = '\n'.join(unique[:12])
                if len(unique) > 12:
                    details += f'\n……另有 {len(unique)-12} 条警告'
                QMessageBox.warning(self, 'SAV 转换提示', details)
        except Exception as e:
            QMessageBox.critical(self, 'SAV 转换失败', str(e))

    # 打开从 hbr-axletool.pages.dev 保存的 jpg，转换后复用现有 HBRF 编辑器导入逻辑
    def open_jpg(self):
        QMessageBox.information(
            self, 'jpg 文件来源',
            '仅支持从 https://hbr-axletool.pages.dev/ 网站保存的 .jpg 文件。\n'
            '转换结果不包含部分特殊行动等信息，导入后请检查并重新保存。'
        )
        jpg_path, _ = QFileDialog.getOpenFileName(
            self, '选择 jpg 文件', str(APP_DIR), 'JPG (*.jpg);;All files (*)'
        )
        if not jpg_path: return
        # 转换结果先保存为 HBRF 文件，再交给原有编辑器载入
        output_path, _ = QFileDialog.getSaveFileName(
            self, '保存转换后的 HBRF',
            str(SCRIPTS / (Path(jpg_path).stem + '.hbrf')),
            'HBRF (*.hbrf)'
        )
        if not output_path: return
        try:
            from hbrf import encounter
            if encounter.marked(Path(output_path).parent):
                raise ValueError('无法向遭遇战文件夹单独保存 HBRF 文件')
            # 直接调用转换模块，保留未匹配技能/风格的警告
            from hbrf.axletool.axle_jpg_to_hbrf import main as convert_jpg
            converted, warnings = convert_jpg(jpg_path, output_path=output_path)
            self.open_file(str(converted))  # 复用 HBRF 导入和风格匹配逻辑
            if warnings:
                unique = list(dict.fromkeys(warnings))
                details = '\n'.join(unique[:12])
                if len(unique) > 12:
                    details += f'\n……另有 {len(unique)-12} 条警告'
                QMessageBox.warning(self, 'jpg 转换提示', details)
        except Exception as e:
            QMessageBox.critical(self, 'jpg 转换失败', str(e))

    # 打开 HBRF；指定 path 时复用原来的解析流程，不再弹出文件选择框
    def populate_recent(self):
        self.recent_menu.clear()
        for filename in self.preferences.value('recent', [], type=list):
            path = Path(filename)
            if not filename or not path.exists():
                continue
            action = self.recent_menu.addAction(filename.replace('&', '&&'))
            action.triggered.connect(lambda checked=False, p=path: self._read_editor(p, True) if p.is_dir() else self.open_file(p))
        if self.recent_menu.isEmpty():
            self.recent_menu.addAction('暂无记录').setEnabled(False)

    def open_encounter(self):
        folder = QFileDialog.getExistingDirectory(self, '打开遭遇战脚本', str(SCRIPTS))
        if folder:
            self._read_editor(Path(folder), True)

    def open_file(self, path=None):
        # 用户取消选择时path为空
        if not isinstance(path, (str, Path)):
            path, _ = QFileDialog.getOpenFileName(self, '打开 HBRF', str(SCRIPTS), 'HBRF (*.hbrf);;All files (*)')
        if not path: return
        from hbrf import encounter
        path = Path(path)
        if encounter.marked(path.parent):
            if QMessageBox.question(self, '遭遇战', '无法单独打开阶段文件。是否打开完整遭遇战脚本？') == QMessageBox.StandardButton.Yes:
                self._read_editor(path.parent, True)
            return
        self._read_editor(path, False)

    def _read_editor(self, path, grouped):
        try:
            from hbrf import encounter, model as m
            if grouped:
                script, starts = encounter.load(path)
                notes = self._style_notes(path / 'P1.hbrf')
            else:
                script, starts = m.load_hbrf(path), {}
                notes = self._style_notes(path)
            chosen = [None] * 12  # list[Style]
            loaded_nicknames = [''] * 12
            occupied = set()
            # script.roles强制6/12名角色
            for i, role in enumerate(script.roles):
                note = notes.get(i+1)
                style = None
                if note is not None:
                    # 通过元数据找回风格
                    style = self.catalog.find_style(note.get('team'), note.get('english'), note.get('id'))
                # 没有元数据/出错风格寻找失败
                if style is None:
                    question = QMessageBox(self)
                    question.setWindowTitle('角色 / 风格未匹配')
                    question.setText(f'Slot {i+1}: {role.name}\n无法确定数据库中的对应风格。')
                    question.setInformativeText('请选择风格以继续导入，或取消导入。')
                    choose = question.addButton('选择风格', QMessageBox.ButtonRole.AcceptRole)
                    cancel = question.addButton('取消导入', QMessageBox.ButtonRole.RejectRole)
                    question.setDefaultButton(choose)
                    question.exec()
                    clicked = question.clickedButton()
                    if clicked != choose: return
                    dialog = StyleDialog(self.catalog, occupied, self)
                    if dialog.exec() != QDialog.DialogCode.Accepted: return
                    style = dialog.chosen
                if style and style.name in occupied:
                    raise ValueError(f'同一角色重复上场：{style.name}')
                chosen[i] = style
                # 成功恢复style则添加occupied并储存可能的nickname
                if style:
                    occupied.add(style.name)
                    canonical = style.label.replace(' ', '').replace('　', '')
                    loaded_nicknames[i] = role.name if role.name != canonical else ''

            # 新建并从0开始恢复每一行行动
            self.new()
            self.set_mode(grouped)
            self.current_path = Path(path)
            self.slots, self.nicknames = chosen, loaded_nicknames
            self.refresh_slots()
            for row in list(self.rows): self.remove_row(row)
            # active代表可切换技能目前启用的那一个
            active = {}
            for role in script.roles:
                for index, item in enumerate(role.skills, 1):
                    if '/' in item:
                        active[(role.slot, index)] = item.split('/', 1)[0]
            # 还原每一行行动
            current_team = 1
            check_next_turn = False  # CheckOD 对应下一条 BattleTurn
            for offset, a in enumerate(script.actions):
                if offset in starts:
                    self.add_row({'action': starts[offset]}, kind='phase', scroll=False)
                if isinstance(a, getattr(m, 'TeamEvent', ())):
                    current_team = a.team
                    continue
                # 需要check下一个BattleTurn
                if isinstance(a, m.CheckOD):
                    check_next_turn = True
                    continue
                # 有switch的技能要交换active
                if isinstance(a, m.SkillSwitch):
                    pair = script.roles[a.role-1].skills[a.skill-1].split('/')
                    if len(pair) == 2:
                        old = active.get((a.role,a.skill), pair[0])
                        active[(a.role,a.skill)] = pair[1] if old == pair[0] else pair[0]
                    continue
                # 按照team获取队伍角色存储开始位置
                base = (current_team - 1) * 6
                if isinstance(a, m.SpecialRoleButton):
                    if self.available_special_buttons(current_team).get(a.button) != a.role:
                        self.other_actions.append((len(self.rows), a))
                        continue
                    self.add_row({'action': a.button, 'team': current_team, 'position': a.position,
                                  'after_pre_od': a.button != 'kelian' and a.after_pre_od}, kind='special', scroll=False)
                    continue
                if isinstance(a, (m.SkipEvent,m.ChangeTeamEvent)):
                    self.add_row({'action':'skip' if isinstance(a,m.SkipEvent) else 'change'},kind='yishi'); continue
                if isinstance(a, m.SpecialGlobalButton):
                    if a.button not in self.available_special_buttons(current_team):
                        self.other_actions.append((len(self.rows), a))
                        continue
                    self.add_row({'action': a.button, 'team': current_team, 'after_pre_od': a.after_pre_od},
                                 kind='special', scroll=False)
                    continue
                # 什么都不是的行动扔到垃圾桶里
                if not isinstance(a, m.BattleTurn):
                    self.other_actions.append((len(self.rows), a)); continue
                # 是BattleTurn
                moves=[]
                for mv in a.actions:
                    role_index = mv.role - 1
                    if mv.skill == 0: text = self.catalog.default_action(chosen[role_index])
                    else:
                        value = script.roles[role_index].skills[mv.skill-1]
                        text = active.get((mv.role,mv.skill), value.split('/',1)[0])
                    # model中的友方目标为局部编号；GUI中使用当前队伍的全局slot编号
                    target = (base + mv.target) if mv.target in range(1,7) else (mv.target + 100 if mv.target in (7,8,9) else mv.target)
                    moves.append((mv.role if chosen[role_index] else 0, text,
                                  target if target in (107,108,109) or (target and chosen[target-1]) else None))
                state = TurnRow.parse_label(a.label, a.od)
                state.setdefault('od', -a.od if a.od < 0 else (a.od+3 if a.od > 0 else 0))  # 当od这个值不存在时添加默认值
                state.update(activate_od=a.od != 0, check_od=check_next_turn, moves=moves, team=current_team)
                self.add_row(state, scroll=False)
                check_next_turn = False
            self.team_tabs.setCurrentIndex(0)
            self.refresh_slots(); self.refresh_row_team_states(); self.refresh_special_rows()
            self.run_path.setText('' if grouped else str(path))
            recent = self.preferences.value('recent', [], type=list)
            self.preferences.setValue('recent', [str(path)] + [p for p in recent if Path(p) != path][:9])
            self.statusBar().showMessage(f'已打开：{path}')
        except Exception as e:
            QMessageBox.critical(self, '读取失败', str(e))

    def build_script(self):
        from hbrf import model as m
        if self.encounter:
            expected = 1
            for i, row in enumerate(self.rows):
                if isinstance(row, EventRow) and row.kind == 'phase':
                    if i and not isinstance(self.rows[i-1], TurnRow):
                        raise ValueError(f'第 {i+1} 行阶段前必须紧邻战斗回合')
                    if row.action.currentData() != expected:
                        raise ValueError(f'第 {i+1} 行应为 P{expected}，阶段必须从 P1 连续编号且不能重复' if expected <= 5 else '遭遇战最多支持五个阶段')
                    expected += 1
                elif not i:
                    raise ValueError('遭遇战第一行必须是阶段 P1')
            if not self.rows or not isinstance(self.rows[-1], TurnRow):
                raise ValueError('遭遇战每个阶段必须至少包含一个战斗回合，并以战斗回合结束')
        # 先判断用到几个队伍
        used_teams = set()
        for row in self.rows:
            if isinstance(row, TurnRow) and any(slot for slot, _, _ in row.state()['moves']):
                used_teams.add(row.team)
            elif isinstance(row, EventRow) and row.kind == 'special':
                used_teams.add(row.team)
        # 单队模式下即使只使用Tab2，也压缩为HBRF的1-6
        dual = len(used_teams) > 1
        team_order = [1, 2] if dual else [next(iter(used_teams), 1)]  # 提取该set中的唯一team
        styles = []  # 储存用到的Style类
        slot_map = {}  # 主要用于对tab2队伍但却只是单队轴时的映射
        roles = []  # 储存用到的m.Role类
        # 处理2队的slot编号问题
        for source_team in team_order:
            if any(self.slots[i] is None for i in self.team_indices(source_team)):
                raise ValueError(f'队伍{source_team}未满6名角色，无法保存')
        for output_team, source_team in enumerate(team_order, 1):
            for local_new, old in enumerate(self.team_indices(source_team), 1):
                new = (output_team-1)*6 + local_new
                slot_map[old+1] = new
                styles.append(self.slots[old])
                roles.append(m.Role(new, (self.nicknames[old] or self.slots[old].label).replace(' ','').replace('　',''), []))
        # 加入昵称/国服名/空位，技能初始化为空
        if len({r.name for r in roles}) != len(roles): raise ValueError('角色昵称不能重复')
        # 异常判断和使用的技能收集
        used = [[] for _ in roles]  # 记录使用过的技能，方便hbrf技能部分写入
        used_pairs = {}  # (compact slot, unordered pair) -> (selected names)  # 记录用过的可切换技能，方便提示框显示
        for row in self.rows:
            if not isinstance(row, TurnRow): continue
            seen = set()
            moves = row.state()['moves']
            if row.team not in team_order and any(slot for slot, _, _ in moves):
                raise ValueError(f'{row.label_text()}：该回合使用的队伍未纳入导出')
            for position,(slot,skill,target) in enumerate(moves):
                if not slot or not self.slots[slot-1]: raise ValueError(f'{row.label_text()}：有未选择的角色')
                if slot in seen: raise ValueError(f'{row.label_text()}：角色重复')
                seen.add(slot)
                style=self.slots[slot-1]
                if skill == '指揮行動':
                    if target is not None: raise ValueError(f'{row.label_text()}：指挥行动不能指定目标')
                elif skill == '普通攻击':
                    pass
                else:
                    if skill not in self.catalog.hbrf_skills_for(style): raise ValueError(f'{self.nickname(slot)} 无法使用 {skill}')
                    # 如果是可切换技能，和切换后的技能名放一起作为元组存储，键是(角色slot, 技能pair的set)
                    link=self.catalog.linked(style,skill)
                    if link:
                        key=(slot_map[slot], frozenset((skill,link)))
                        used_pairs.setdefault(key, (skill,link))
                        item=key[1]
                    else: item=skill
                    if item not in used[slot_map[slot]-1]: used[slot_map[slot]-1].append(item)
        # 四妹追击弹窗
        pursuit_slots = set()
        for index in range(len(roles)):
            if self.catalog.is_dark_simei(styles[index]):
                answer = QMessageBox.question(
                    self, '温泉通行木牌',
                    f'队伍{team_order[index // 6]}的{roles[index].name}是否使用「温泉通行木牌」被动？\n'
                    '选择「是」将添加猫咪喷射打靶技能。',
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No | QMessageBox.StandardButton.Cancel,
                    QMessageBox.StandardButton.Cancel,
                )
                if answer == QMessageBox.StandardButton.Cancel:
                    return
                if answer == QMessageBox.StandardButton.Yes:
                    pursuit_slots.add(index)
        # 收集switchable pair初始默认选择
        defaults = {}  # (角色slot, 技能pair的set) → 初始选择
        for (slot,pair),(a,b) in used_pairs.items():
            options=[self.catalog.skill_label(a),self.catalog.skill_label(b)]
            selection,ok=QInputDialog.getItem(self, '选择初始切换技能',
                f'{roles[slot-1].name}：请选择初始默认技能', options, 0, False)
            if not ok: raise ValueError('已取消技能初始状态选择')
            defaults[(slot,pair)] = a if selection == options[0] else b
        # hbrf技能部分写入
        for index, items in enumerate(used):
            names=[]
            for item in items:
                if isinstance(item,frozenset):
                    first=defaults[(index+1,item)]; second=next(x for x in item if x!=first)
                    names.append(first+'/'+second)
                else: names.append(item)
            if index in pursuit_slots:
                names.append(m.SIMEI_PURSUIT_SKILL)
            roles[index].skills=names
        # 开始遍历所有rows来构建BattleScript
        starts = []
        current = dict(defaults)
        actions=[]
        current_output_team = 1  # 存储当前使用队伍
        for row in self.rows:
            if isinstance(row, EventRow) and row.kind == 'phase':
                starts.append(len(actions))
                continue
            # EventRow存储为action
            if isinstance(row, EventRow) and row.kind == 'yishi':
                action=row.action.currentData()
                if action == 'skip': actions.append(m.SkipEvent())
                elif action == 'change': actions.append(m.ChangeTeamEvent())
                continue
            # TurnRow存储为action之前的处理
            output_team = team_order.index(row.team) + 1 if row.team in team_order else 1
            if dual and output_team != current_output_team:
                actions.append(m.TeamEvent(output_team))
                current_output_team = output_team
            if isinstance(row, EventRow):
                state = row.state()
                button = state['action']
                available = self.available_special_buttons(row.team)
                if button not in available:
                    raise ValueError('特殊角色行动与当前队伍不匹配，请重新选择角色或删除该行动')
                role = available[button]
                if role is None:
                    actions.append(m.SpecialGlobalButton(button, state['after_pre_od']))
                else:
                    actions.append(m.SpecialRoleButton(slot_map[role], state['position'], button, state['after_pre_od']))
                continue
            moves=[]
            for position,(slot,skill,target) in enumerate(row.state()['moves']):
                new_slot=slot_map[slot]; style=self.slots[slot-1]
                default=self.catalog.default_action(style)
                # 默认技能，不存在技能列表中，skill_id设为0
                if skill in (default,'普通攻击'):
                    skill_id=0
                # 其他需要使用的技能
                else:
                    link=self.catalog.linked(style,skill)
                    # 如果是可切换技能，判断其确实切换了，则切换skill的指向并加入SkillSwitch
                    if link:
                        pair=frozenset((skill,link)); key=(new_slot,pair)
                        skill_id=used[new_slot-1].index(pair)+1
                        if current[key]!=skill:
                            actions.append(m.SkillSwitch(new_slot, skill_id, position))
                            current[key]=skill
                    # 不是可切换的普通技能
                    else: skill_id=used[new_slot-1].index(skill)+1
                if target is None: target_id=None
                elif target in (107,108,109): target_id=target-100
                else:
                    # GUI目标是全局slot；HBRF目标是当前队伍局部slot。
                    if (target - 1) // 6 + 1 != row.team:
                        raise ValueError(f'{row.label_text()}：不能指定其他队伍的目标')
                    target_id = (slot_map[target] - 1) % 6 + 1
                moves.append(m.SkillAction(new_slot,skill_id,target_id))
            # 先看是否需要凹追击check od
            if row.check_od.isChecked():
                if row.execution_od() == 0:
                    raise ValueError(
                        f'{row.label_text()}：凹追击要求本回合发动 OD'
                    )
                actions.append(m.CheckOD())
            actions.append(m.BattleTurn(row.label_text(),row.execution_od(),moves))
        # 垃圾桶里真有东西
        if self.other_actions:
            raise ValueError('有无法表示的原始 Action，已拒绝保存以免丢失信息')
        # 调用m.BattleScript将action储存为BattleScript
        script=m.BattleScript(roles,actions)
        m.validate_hbrf(script)
        if self.encounter:
            starts.append(len(actions))
            return [m.BattleScript(roles, actions[a:b]) for a, b in zip(starts, starts[1:])], styles
        return script, styles

    # 保存文件
    def save(self, save_as=False):
        try: result = self.build_script()
        except Exception as e:
            QMessageBox.warning(self,'无法保存',str(e)); return False
        if result is None: return False
        script, styles = result
        path = self.current_path
        if self.encounter and (save_as or not path):
            folder = QFileDialog.getExistingDirectory(
                self, '选择遭遇战保存文件夹（可新建文件夹）', str(path.parent if path else SCRIPTS))
            if not folder: return False
            path = Path(folder)
        elif save_as or not path:
            filename,_ = QFileDialog.getSaveFileName(
                self, '保存 HBRF', str(SCRIPTS / (path.name if path else 'new.hbrf')), 'HBRF (*.hbrf)')
            if not filename: return False
            path=Path(filename)
        try:
            from hbrf import model as m
            metadata = [dict(team=style.team, english=style.english, id=style.sid) if style else None
                        for style in styles]
            from hbrf import encounter
            if self.encounter:
                encounter.save(path, script, metadata)
            else:
                if encounter.marked(path.parent):
                    raise ValueError('无法向遭遇战文件夹单独保存 HBRF 文件')
                m.save_hbrf(script, path, metadata)
            # Keep the GUI view's slots and actions untouched on save.
            self.current_path=path
            self.statusBar().showMessage(f'已保存：{path}')
            return True
        except Exception as e:
            QMessageBox.critical(self,'保存失败',str(e)); return False

    # 在手动输入好hbrf文件路径后触发输出角色和技能顺序要求
    def preview_run_file(self):
        path = self.run_path.text().strip()
        if not path: return
        try:
            self.show_run_roles(path)
        except Exception as e:
            QMessageBox.warning(self, '读取脚本失败', str(e))

    # 输出角色和技能顺序要求
    def show_run_roles(self, path, output=None, script=None):
        from hbrf import model as m
        if script is None:
            script = m.load_hbrf(path)
        log = output if output is not None else self.log
        log.append(f'\n脚本：{Path(path).name}')
        for role in script.roles:
            if role.name.startswith(('空位', '__EMPTY_SLOT_')):
                log.append(f'位置{role.slot}：空位')
                continue
            skills = ['/'.join(self.catalog.skill_zh(s) for s in skill.split('/'))
                    for skill in role.skills]
            log.append(f'位置{role.slot}：{role.name}：{"、".join(skills) if skills else "无"}')
        log.append('[注意] 请严格按上方顺序装备主动技能，切换技能以斜杠左侧为开局形态。')
        log.append('[注意] 游戏内装备的技能数量应与上方列表一致，以匹配点击位置。\n')

    # 选择战斗脚本，选好后触发输出角色和技能顺序要求
    def select_run_file(self):
        p, _ = QFileDialog.getOpenFileName(self, '选择战斗脚本', str(SCRIPTS), 'HBRF (*.hbrf)')
        if not p: return
        self.run_path.setText(p)
        try:
            self.show_run_roles(p)
        except Exception as e:
            QMessageBox.warning(self, '读取脚本失败', str(e))

    # 判断是否有管理员权限
    @staticmethod
    def is_admin():
        if sys.platform!='win32': return False
        try: return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception: return False

    @staticmethod
    def launch_admin():
        args = sys.argv[1:] if getattr(sys, 'frozen', False) else [str(Path(sys.argv[0]).resolve()), *sys.argv[1:]]
        return ctypes.windll.shell32.ShellExecuteW(None, 'runas', sys.executable,
                                                   subprocess.list2cmdline(args), str(APP_DIR), 1)

    # 重启以获得管理员权限
    def restart_admin(self):
        if sys.platform!='win32':
            QMessageBox.information(self,'提示','管理员提权仅适用于 Windows'); return
        if self.is_admin():
            QMessageBox.information(self,'提示','当前已经以管理员身份运行'); return
        if QMessageBox.question(self,'重启确认','未保存的 GUI 编辑内容将丢失，确定以管理员权限重启？') != QMessageBox.StandardButton.Yes: return
        result = self.launch_admin()
        if result>32: QApplication.quit()
        else: QMessageBox.warning(self,'提权失败',f'ShellExecuteW 返回 {result}')

    # 尝试寻找游戏界面
    def check_panel(self, title, get_log):
        panel = QGroupBox('运行前检查')
        panel.setProperty('runnerBox', True)
        grid = QGridLayout(panel)
        admin = self.is_admin()
        permission = QLabel('管理员权限已获取' if admin else '未获取管理员权限')
        permission.setStyleSheet(f'color:{SUCCESS if admin else WARNING}')
        grid.addWidget(permission, 0, 0)
        if not admin:
            restart = QPushButton('以管理员身份重启')
            restart.clicked.connect(self.restart_admin)
            grid.addWidget(restart, 0, 2)
        grid.addWidget(QLabel('窗口失去焦点时将暂停操作'), 0, 1)
        grid.addWidget(QLabel('游戏窗口标题'), 1, 0)
        grid.addWidget(title, 1, 1)
        test = QPushButton('检查并激活窗口')
        test.clicked.connect(lambda: self.test_window(title, get_log()))
        grid.addWidget(test, 1, 2)
        result = QLabel('窗口与分辨率尚未检测（鼠标悬停查看支持的分辨率）')
        result.setToolTip('支持的分辨率顺序：' + '、'.join(f'{w}×{h}' for w, h in settings.RESOLUTIONS))
        self.check_results[title] = result

        def reset_result():
            result.setText('窗口与分辨率尚未检测（鼠标悬停查看支持的分辨率）')
            result.setStyleSheet('')

        title.textChanged.connect(reset_result)
        grid.addWidget(result, 2, 0, 1, 3)
        grid.setColumnStretch(1, 1)
        return panel

    def test_window(self, title_widget=None, log_widget=None):
        title_widget = title_widget or self.window_title
        log_widget = log_widget or self.log
        try:
            from window_operation import find_window
            game = find_window(title_widget.text().strip())
            resolution = settings.detect_resolution(game)
            log_widget.append(f'已找到：{game.title}，坐标=({game.left},{game.top})，分辨率={resolution[0]}×{resolution[1]}')
            settings.set_resolution(resolution=resolution)
            result = self.check_results[title_widget]
            result.setText(f'已检测到 {game.title} · {resolution[0]}×{resolution[1]} · 分辨率支持')
            result.setStyleSheet(f'color:{SUCCESS}')
        except Exception as e:
            result = self.check_results[title_widget]
            result.setText('窗口或分辨率检测失败')
            result.setStyleSheet(f'color:{DANGER}')
            QMessageBox.warning(self, '窗口或分辨率检测失败', str(e))

    # 通过参数判断单次/repeat战斗，启动worker进行战斗
    def start_run(self, repeated):
        if self.worker and self.worker.isRunning():
            QMessageBox.warning(self,'运行中','已有任务正在运行'); return
        # 未取得管理员权限则不允许启动战斗
        if not self.is_admin():
            QMessageBox.warning(
                self,
                '操作游戏需要管理员权限',
                '请先点击“以管理员身份重启 GUI（Windows）”，'
                '获得管理员权限后再执行战斗。'
            )
            return

        path=self.run_path.text().strip()
        from hbrf import encounter
        if (not path and self.encounter) or (path and encounter.marked(Path(path).parent)):
            QMessageBox.warning(self, '遭遇战', '普通战斗无法单独运行遭遇战阶段。')
            return
        # 没有输入hbrf文件path则用编辑器刚刚保存的current_path
        if not path:
            if not self.save(): return
            path=str(self.current_path)
        # 编辑器和脚本位置一致，询问是否保存再用新保存的script
        else:
            if self.current_path and Path(path).resolve()==self.current_path.resolve():
                if QMessageBox.question(self,'文件确认','将按磁盘上已保存的 HBRF 运行。是否先保存编辑器内容？') == QMessageBox.StandardButton.Yes:
                    if not self.save(): return  # 保存失败不进行战斗
        try:
            from hbrf import model as m
            script=m.load_hbrf(path)
            if any(r.name.startswith(('__EMPTY_SLOT_', '空位')) for r in script.roles):
                raise ValueError('当前存在空队伍位置；运行前必须补全 6 个角色（老板位可以随便选）')
        except Exception as e:
            QMessageBox.warning(self,'脚本无效',str(e)); return
        self.log.append('开始执行：'+('重复战斗' if repeated else '单次战斗'))
        self.worker=Worker(path,repeated,self.run_count.value(),self.ticket.currentData(),
                           self.auto_mode.currentData(),self.window_title.text().strip())
        self.worker.finished_text.connect(self.log.append)
        self.worker.log_text.connect(self.log.append)
        self.card_stop_button.setEnabled(False)
        self.stop_button.setText('终止当前战斗')
        self.stop_button.setEnabled(True)
        self.launch_worker()

    def start_encounter(self):
        if self.worker and self.worker.isRunning():
            QMessageBox.warning(self, '运行中', '已有任务正在运行')
            return
        raw = self.encounter_path.text().strip()
        if not raw:
            QMessageBox.warning(self, '未指定脚本', '请先选择遭遇战脚本文件夹。')
            return
        folder = Path(raw).resolve()
        if self.encounter and self.current_path and folder == self.current_path.resolve():
            answer = QMessageBox.question(self, '文件确认', '将运行磁盘上的遭遇战脚本。是否先保存编辑器内容？',
                                          QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No |
                                          QMessageBox.StandardButton.Cancel)
            if answer == QMessageBox.StandardButton.Cancel:
                return
            if answer == QMessageBox.StandardButton.Yes and not self.save():
                return
        from hbrf.encounter import load_phases
        try:
            phases = load_phases(folder)
            if any(r.name.startswith(('__EMPTY_SLOT_', '空位')) for r in phases[0].roles):
                raise ValueError('运行前必须补全 6 名角色。')
        except Exception as error:
            QMessageBox.warning(self, '读取遭遇战脚本失败', str(error))
            return
        if not self.is_admin():
            QMessageBox.warning(self, '操作游戏需要管理员权限', '请先以管理员身份重启 GUI。')
            return
        count = len(phases)
        self.encounter_log.append(f'开始遭遇战：{folder.name}，共 {count} 个阶段。')
        for i, card in enumerate(self.encounter_cards[count:], count + 1):
            if card:
                self.encounter_log.append(f'脚本没有 P{i}，本次忽略 P{i} 卡牌设置：{card_names(card)}')
        self.worker = Worker(folder, False, 1, None, 'off',
                             self.encounter_title.text().strip(), mode='encounter',
                             cards=self.encounter_cards[:count], no_card_policy=self.no_card_policy.currentData())
        self.worker.log_text.connect(self.encounter_log.append)
        self.worker.finished_text.connect(self.encounter_log.append)
        self.encounter_stop_button.setEnabled(True)
        self.launch_worker()

    def start_card_game(self):
        if self.worker and self.worker.isRunning():
            QMessageBox.warning(self, '运行中', '已有任务正在运行'); return
        # 未取得管理员权限则不允许启动打牌
        if not self.is_admin():
            QMessageBox.warning(
                self,
                '操作游戏需要管理员权限',
                '请先点击“以管理员身份重启 GUI（Windows）”，'
                '获得管理员权限后再执行重复打牌。'
            )
            return
        
        self.card_log.append('开始执行：技术模拟战重复打牌')
        # mode='card' 时 Worker 运行 run_card_game.py，而不是 run_battle.py
        self.worker = Worker(None, False, self.card_count.value(), 'stone', False,
                             self.card_window_title.text().strip(), mode='card')
        self.worker.log_text.connect(self.card_log.append)
        self.worker.finished_text.connect(self.card_log.append)
        self.stop_button.setEnabled(False)
        self.card_stop_button.setText('终止重复打牌')
        self.card_stop_button.setEnabled(True)
        self.launch_worker()

    def launch_worker(self):
        self.task_name = {'battle': '普通战斗', 'card': '技术模拟战', 'encounter': '遭遇战'}[self.worker.mode]
        if self.worker.mode == 'battle' and self.worker.total > 1:
            self.task_name = '光球重复刷取'
        self.task_status.setText(f'{self.task_name} · 运行中')
        self.task_status.setStyleSheet(f'color:{SUCCESS}')
        self.global_stop.setText('终止')
        self.global_stop.show()
        self.worker.log_text.connect(self.task_progress)
        self.worker.finished_text.connect(self.task_result)
        self.worker.finished.connect(self.run_finished)
        self.worker.start()

    def task_progress(self, line):
        match = re.search(r'(?:进行|开始)第\s*(\d+)\s*次(?:战斗|打牌)', line)
        if match and not self.worker.stopping:
            self.task_status.setText(f'{self.task_name} · {match[1]} / {self.worker.total}')

    def task_result(self, message):
        success = message == '执行完成'
        color = SUCCESS if success else WARNING if '终止' in message else DANGER
        self.task_status.setStyleSheet(f'color:{color}')
        self.task_status.setText(f'{self.task_name} · {message if len(message) < 45 else "执行失败，请查看日志"}')

    def stop_run(self):
        if not self.worker or not self.worker.isRunning(): return
        force = self.worker.stopping
        # 根据当前运行模式选择正确的终止按钮和日志区
        button, log = {
            'encounter': (self.encounter_stop_button, self.encounter_log),
            'card': (self.card_stop_button, self.card_log),
            'battle': (self.stop_button, self.log),
        }[self.worker.mode]
        button.setText('强制结束' if not force else ('终止重复打牌' if self.worker.mode == 'card' else '终止当前战斗'))
        log.append('正在强制结束子进程' if force else '已发送中断请求')
        self.task_status.setText(f'{self.task_name} · 正在终止')
        self.task_status.setStyleSheet(f'color:{WARNING}')
        self.global_stop.setText('强制结束')
        self.worker.stop()

    # 子进程结束时恢复按钮文字并禁用终止操作
    def run_finished(self):
        self.global_stop.hide()
        for button in (self.stop_button, self.card_stop_button, self.encounter_stop_button):
            if button != self.card_stop_button:
                button.setText('终止当前战斗')
            else:
                button.setText('终止重复打牌')
            button.setEnabled(False)

if __name__=='__main__':
    # EXE 子进程通过指定参数直接运行战斗函数，不创建 Qt 窗口
    if len(sys.argv) >= 3 and sys.argv[1] == '--hbr-worker':
        try:
            # 打包后的子进程先恢复 UTF-8 标准输出
            if getattr(sys, 'frozen', False):
                setup_worker_output()

            mode = sys.argv[2]
            sys.argv = [sys.argv[0], *sys.argv[3:]]
            if mode == 'battle':
                from run_battle import main
            elif mode == 'card':
                from run_card_game import main
            elif mode == 'encounter':
                from run_encounter import main
            else:
                raise ValueError(f'未知的工作模式：{mode}')
            main()
        except KeyboardInterrupt:
            print('用户中断任务', flush=True)
            sys.exit(130)
        except Exception:
            traceback.print_exc(file=sys.stdout)
            sys.exit(1)
    else:
        app=QApplication(sys.argv)

        if sys.platform == 'win32' and settings.read_config()['auto_restart_admin'] and not MainWindow.is_admin():
            result = MainWindow.launch_admin()
            if result > 32:
                sys.exit(0)
            QMessageBox.warning(None, '提权失败', f'ShellExecuteW 返回 {result}')

        # 统一设置所有 Qt 窗口的图标
        app.setWindowIcon(QIcon(str(ROOT / 'logo.ico')))

        window=MainWindow()
        window.show()
        sys.exit(app.exec())
