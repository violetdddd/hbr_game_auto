"""Shared Qt styles for the editor, simulator and runners."""
SUCCESS = '#15803D'
WARNING = '#B45309'
DANGER = '#DC2626'
MAIN_STYLE = '''QMainWindow{background: #F5F7FA;} QWidget{color: #1E293B;font-size: 10pt;}
            QGroupBox{border:1px solid #DCE3EC;border-radius:12px;margin-top:12px;padding:14px;background:white}
            QGroupBox[runnerBox="true"] {padding:7px 14px}
            QGroupBox::title{subcontrol-origin:margin;left:14px;padding:0 5px}
            QPushButton{background:white;border:1px solid #DCE3EC;border-radius:9px;padding:7px}
            /* Only apply the minimum to flexible buttons. Qt's default maximum is QWIDGETSIZE_MAX. */
            QPushButton[maximumWidth="16777215"] {min-width:3em}
            QPushButton:has-menu {padding-right:18px}
            QPushButton::menu-indicator {subcontrol-origin:padding;subcontrol-position:center right;right:5px}
            QPushButton:hover{background:#eaf0fc}
            QPushButton#normalAddButton {
                border-top-left-radius: 9px;
                border-bottom-left-radius: 9px;
                border-top-right-radius: 0px;
                border-bottom-right-radius: 0px;
            }
            QPushButton#batchAddButton {
                border-top-left-radius: 0px;
                border-bottom-left-radius: 0px;
                border-top-right-radius: 9px;
                border-bottom-right-radius: 9px;
                border-left: 0px;
            }
            QLineEdit,QComboBox,QSpinBox,QDoubleSpinBox,QTextEdit{
            background:white;border:1px solid #DCE3EC;border-radius:7px;padding:6px}
            QTabWidget::pane{border:0} QTabBar::tab {
                background: #f1f4f9;
                border: 1px solid #DCE3EC;
                border-bottom: 0;
                border-top-left-radius: 7px;
                border-top-right-radius: 7px;
                padding: 10px 18px;
                margin-right: 3px;
            }
            QTabBar::tab:selected {
                background: #dbeafe;
                color: #1d4ed8;
                font-weight: 600;
            }
            QTabBar::tab:hover:!selected {
                background: #eaf0fc;
            }
            QPushButton[primary="true"] {background:#2563eb;color:white;border-color:#1d4ed8;font-weight:600}
            QPushButton[primary="true"]:hover {background:#1d4ed8}
            QPushButton[danger="true"]:enabled {color:#dc2626;border-color:#fecaca}
            QPushButton[danger="true"]:hover:enabled {background:#fef2f2}
            QPushButton:disabled {background:#f1f5f9;color:#64748b}
            QStatusBar {background:white;border-top:1px solid #dce3ec}
            QStatusBar::item {border:0}
            QToolTip {background:white;color:#1e293b;border:1px solid #dce3ec;padding:4px}
            QProgressBar {border:1px solid #dce3ec;background:white;border-radius:4px}
            QProgressBar::chunk {background:#2563eb;border-radius:4px}
'''
BLUE_BUTTON = ('QPushButton{background:#2563eb;color:white;border:1px solid #1d4ed8;'
               'border-radius:7px;padding:3px 9px;font-weight:600}'
               'QPushButton:hover{background:#1d4ed8}'
               'QPushButton:disabled{background:#cbd5e1;border-color:#cbd5e1}')
WHITE_BUTTON = ('QPushButton{padding:2px 5px;min-height:0px;}')
OD_COLORS = {1: '#F8DFEA', 2: '#DDF5F1', 3: '#FAEFC6'}  # 与HBRF编辑器一致
COMPACT = """
QComboBox {
    padding: 2px 4px;
    min-height: 17px;
    border: 1px solid #DCE3EC;
    border-radius: 5px;
    background: white;
}

QSpinBox, QDoubleSpinBox {
    padding: 1px 1px;
    min-height: 17px;
    border: 1px solid #DCE3EC;
    border-radius: 5px;
    background: white;
}

/* 扩大上下箭头所在区域 */
QSpinBox::up-button, QDoubleSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::down-button  {
    width: 15px;
}

/* 鼠标悬停时突出显示 */
QSpinBox::up-button:hover,
QSpinBox::down-button:hover,
QDoubleSpinBox::up-button:hover,
QDoubleSpinBox::down-button:hover {
    background: #dbeafe;
}
"""

